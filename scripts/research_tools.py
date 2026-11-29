"""Research discovery, explicitly assessed evidence matrices and manuscript review candidates."""
from __future__ import annotations

import re
from pathlib import Path

from research_sources import (
    external_directory, extract_evidence, inspect_office_doc,
    evidence_card, load_record, locate_record, run_command, sha, source_bytes,
)
from evidence_contract import RELATIONS, caller_assessment

def expand_query(query: str, terms: dict | None = None) -> list[str]:
    if not query.strip() or len(query) > 2000:
        raise ValueError('Query must contain 1..2000 characters')
    expanded = [query.strip()]
    if terms is not None and not isinstance(terms, dict):
        raise ValueError('Concept map must be an object')
    for term, alternatives in (terms or {}).items():
        if (not isinstance(term, str) or not isinstance(alternatives, list)
                or not all(isinstance(item, str) for item in alternatives)):
            raise ValueError('Concept map must contain lists of strings')
        if any(item.casefold() in query.casefold() for item in [term, *alternatives]):
            expanded.extend([term, *alternatives])
    return list(dict.fromkeys(expanded))


def qmd_candidates(query: str, collection: str, command=None) -> list[dict]:
    """Compatibility entry; backend command/JSON handling is owned by the adapter."""
    from research_backends import qmd_candidates as adapter_candidates
    return adapter_candidates(query, collection, command, runner=run_command)


def search_literature(query: str, mirror_dir: Path, *, limit=10, terms=None,
                      collection=None, qmd_command=None, backend='auto', retriever=None) -> dict:
    """Compose a retriever, then use the same engine-independent evidence workflow."""
    from research_backends import QmdBackend, SQLiteBackend
    from research_retrieval import discover_evidence
    expanded = expand_query(query, terms)
    fallback = None
    if retriever is None:
        if backend not in {'auto', 'sqlite', 'qmd'}:
            raise ValueError('Unknown retrieval backend')
        if backend == 'qmd' or (backend == 'auto' and collection):
            retriever = QmdBackend(collection, qmd_command, candidate_provider=qmd_candidates)
            fallback = SQLiteBackend()
        else:
            retriever = SQLiteBackend()
    result = discover_evidence(expanded, mirror_dir, retriever, limit=limit, fallback=fallback)
    # Legacy CLI field is kept at the composition boundary, outside the research contract.
    for card in result['results']:
        card['qmd_candidate'] = bool(card['retrieval_metadata'].get('qmd_candidate'))
    return result


def synthesize(claim: str, evidence_items: list[dict], mirror_dir: Path) -> dict:
    if not claim.strip() or not isinstance(evidence_items, list) or len(evidence_items) > 100:
        raise ValueError('Supply a claim and at most 100 explicit evidence cards')
    directory = external_directory(mirror_dir)
    counts = {relation: 0 for relation in sorted(RELATIONS)}
    counts['UNASSESSED'] = 0
    rows = []
    documents = set()
    for item in evidence_items:
        relation = item.get('relation') or 'UNASSESSED'
        if relation not in RELATIONS | {'UNASSESSED'}:
            raise ValueError(f'Unknown evidence relation: {relation}')
        if relation != 'UNASSESSED' and not item.get('relation_reason', '').strip():
            raise ValueError('Assessed relations require an explicit relation_reason')
        if relation == 'EVIDENCE_GAP' and not item.get('doc_id'):
            if not item.get('search_scope'):
                raise ValueError('Unsourced evidence gaps must describe the searched scope')
            row = {key: value for key, value in item.items() if key != 'evidence'}
            row.update({'relation': relation, 'source_status': 'not_applicable'})
        else:
            record = locate_record(directory, item['doc_id'])
            fresh = extract_evidence(directory, record['doc_id'], locator=item['locator'], max_chars=10000)
            if fresh['stale'] or fresh['source_sha256'] != item.get('source_sha256'):
                raise ValueError('Evidence source is stale; extract and assess again')
            if fresh['source_path'] != item.get('source_path'):
                raise ValueError('Evidence source identity mismatch')
            artifact = load_record(directory, record)
            unit = next(unit for unit in artifact['units'] if unit['locator'] == item['locator'])
            text = unit['text']
            quote = item.get('verbatim_quote', '')
            if not quote or quote not in text:
                raise ValueError('Quotation is missing or not present at the cited locator')
            if item.get('chunk_id'):
                from research_retrieval import extract_chunk
                chunk = extract_chunk(directory, item['chunk_id'])
                if (chunk['locator'] != item['locator'] or chunk['doc_id'] != item['doc_id']
                        or chunk['chunk_sha256'] != item.get('chunk_sha256')
                        or quote not in chunk['verbatim_quote']):
                    raise ValueError('Quotation does not match the cited chunk identity/range')
            start = (chunk['start_char'] + chunk['verbatim_quote'].index(quote)) if item.get('chunk_id') else text.index(quote)
            trusted = evidence_card(record, artifact, unit, start, start + len(quote), 'current',
                                    library_root=directory)
            trusted['evidence'] = caller_assessment(trusted['evidence'], relation, item.get('relation_reason'))
            if item.get('chunk_id'):
                trusted['evidence']['origins'][0]['chunk_id'] = item['chunk_id']
            row = {**item, **trusted, 'relation': relation, 'source_status': 'current'}
            documents.add(record['doc_id'])
        counts[relation] += 1
        rows.append(row)
    def cell(value):
        return str(value or '').replace('|', '\\|').replace('\n', '<br>')
    markdown = f'# 证据比较：{claim}\n\n'
    markdown += '| 来源 / 位置 | 原文 | 关系（研究者标注） | 理由 / 边界 |\n| --- | --- | --- | --- |\n'
    for item in rows:
        markdown += ('| ' + ' | '.join(cell(value) for value in [
            f'{item.get("source_path", "检索缺口")} {item.get("locator", "")}',
            item.get('verbatim_quote', ''), item['relation'],
            item.get('relation_reason', '') + ' / ' + item.get('boundary', '未知')]) + ' |\n')
    return {'claim': claim, 'evidence_count': len(rows), 'document_count': len(documents),
            'counts': counts, 'items': rows, 'markdown': markdown,
            'assessment_note': 'Relations are caller assessments. Provenance checks do not certify support or consensus.'}


def verify_manuscript(path: Path, mirror_dir: Path, *, limit=15, officecli=None) -> dict:
    if not 1 <= limit <= 100:
        raise ValueError('Manuscript paragraph limit must be 1..100')
    if path.suffix.lower() != '.docx':
        raise ValueError('Manuscript review requires DOCX')
    before = sha(source_bytes(path))
    nodes = inspect_office_doc(path, officecli)
    paragraphs = [node for node in nodes if len(node['text'].strip()) >= 15]
    items = []
    for node in paragraphs[:limit]:
        tokens = list(dict.fromkeys(re.findall(r'\w{3,}', node['text'])))[:6]
        candidates = {}
        for token in tokens:
            for hit in search_literature(token, mirror_dir, limit=3)['results']:
                candidates[(hit['doc_id'], hit['locator'])] = hit
        items.append({'dom_path': node['path'], 'draft_text': node['text'],
                      'candidates': list(candidates.values())[:5],
                      'audit_action': 'CANDIDATE_UNREVIEWED' if candidates else 'EVIDENCE_GAP',
                      'suggested_action': 'Read sources and assess support, contradiction and boundaries; no automatic edit.'})
    if sha(source_bytes(path)) != before:
        raise RuntimeError('Manuscript changed during review')
    return {'manuscript': str(path), 'source_sha256': before, 'items': items,
            'audited_paragraphs': len(items), 'omitted_by_limit': max(0, len(paragraphs) - limit),
            'support_verified': False, 'source_modified': False}
