"""Bounded source context expansion: registered scopes, exact versions and native locators."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re

from evidence_contract import EvidenceEnvelope, NativeLocator, SourceRef, digest, source_identity


def _bounds(before, after, max_chars):
    if any(type(value) is not int or not 0 <= value <= 3 for value in (before, after)):
        raise ValueError('Native context radius must be 0..3 units on each side')
    if type(max_chars) is not int or not 128 <= max_chars <= 20000:
        raise ValueError('Context text budget must be 128..20000 characters')


def _window(text, start, end, budget):
    if end - start > budget:
        raise ValueError('Context budget cannot fit the cited anchor; increase --max-chars')
    if len(text) <= budget:
        return 0, len(text)
    offset = max(0, min(start - (budget - (end - start)) // 2, len(text) - budget))
    return offset, offset + budget


def expand_research(mirror_dir, chunk_id, *, before=1, after=1, max_chars=6000):
    from research_contract import SearchCandidate
    from research_index import EvidenceCatalog
    from research_retrieval import EvidenceResolver
    from research_sources import evidence_card, source_status
    _bounds(before, after, max_chars)
    with EvidenceCatalog(Path(mirror_dir)) as catalog:
        resolver = EvidenceResolver(catalog)
        anchor = resolver.resolve(SearchCandidate(chunk_id))
        if anchor['stale']:
            raise ValueError('Source changed or unavailable; re-query before expanding current context')
        chunk = catalog.chunk(chunk_id)
        artifact, _ = resolver.loaded[chunk['doc_id']]
        units = artifact['units']
        center = chunk['unit_index']
        selected = {center: 'anchor_unit'}
        # Excel coordinate context is explicit; row 1/A are candidates, not certified headers.
        def coordinate_neighbors(index):
            match = re.fullmatch(r'(.+)/([A-Z]+)([1-9]\d*)', units[index]['locator'])
            if not match or Path(anchor['source_path']).suffix.lower() != '.xlsx':
                return
            sheet, column, row = match.groups()
            targets = {f'{sheet}/{column}1': 'same_column_row_1',
                       f'{sheet}/A{row}': 'same_row_column_A'}
            for other, unit in enumerate(units):
                if unit['locator'] in targets and other not in selected:
                    selected[other] = targets[unit['locator']]
        coordinate_neighbors(center)
        for index in range(max(0, center - before), min(len(units), center + after + 1)):
            selected.setdefault(index, 'adjacent_unit')
        for index in list(selected):
            coordinate_neighbors(index)
        order = [center, *[index for index in selected if index != center]]
        remaining = max_chars
        rendered, omitted = [], 0
        record = catalog.records[chunk['doc_id']]
        for index in order:
            unit = units[index]
            if not remaining:
                omitted += 1
                continue
            first = chunk['start_char'] if index == center else 0
            last = chunk['end_char'] if index == center else min(len(unit['text']), remaining)
            start, end = _window(unit['text'], first, last, remaining)
            card = evidence_card(record, artifact, unit, start, end, 'current',
                                 library_root=catalog.directory)
            envelope = card['evidence']
            envelope['projection']['generation'] = catalog.generation
            envelope['context_role'] = selected[index]
            rendered.append((index, envelope))
            remaining -= len(envelope['quote']['text'])
        if source_status(record) != 'current':
            raise ValueError('Source changed during context expansion; re-query')
        output = [item for _, item in sorted(rendered)]
        return {'schema_version': 1, 'anchor': anchor['evidence'], 'units': output,
                'context_scope': 'one_verified_source_version',
                'context_text_chars': max_chars - remaining, 'max_chars': max_chars,
                'context_units_omitted': omitted, 'source_status': 'current',
                'incomplete': not anchor['evidence']['projection']['complete'],
                'budget_scope': 'sum of context-unit quote characters; anchor/metadata counted separately'}


def _validate_reference(record):
    if not isinstance(record, dict) or record.get('schema_version') != 1:
        raise ValueError('Unsupported evidence reference schema')
    if (not all(isinstance(record.get(field), dict) for field in ('source', 'locator', 'quote'))
            or not isinstance(record.get('origins'), (list, tuple)) or not record['origins']):
        raise ValueError('Malformed source, locator, quote or origins in evidence reference')
    source = record['source']
    if source['id'] != source_identity(source['path']):
        raise ValueError('Evidence reference source identity mismatch')
    try:
        locator = NativeLocator(**record['locator'])
    except TypeError as error:
        raise ValueError('Malformed native locator') from error
    quote = record['quote']
    if not isinstance(quote.get('text'), str) or not quote['text'] or digest(quote['text']) != quote.get('sha256'):
        raise ValueError('Evidence reference quote hash mismatch or empty quote')
    envelope = EvidenceEnvelope(SourceRef(source['path'], source['sha256']), locator, quote['text'],
        'unverified', tuple(record['origins']), 'unverified-reference').to_dict()
    if envelope['evidence_id'] != record['evidence_id']:
        raise ValueError('Evidence reference locator/quote identity mismatch')
    return locator


def expand_record(registry, record, *, origin_index=0, before=1, after=1, max_chars=6000):
    from project_adapter import project_document_root
    from secure_io import secure_read_source_bytes
    _bounds(before, after, max_chars)
    locator = _validate_reference(record)
    if type(origin_index) is not int or not 0 <= origin_index < len(record['origins']):
        raise ValueError('Select an existing origin index')
    origin = record['origins'][origin_index]
    kind = origin['kind']
    if kind == 'research':
        library = registry.resolve_research(origin['collection_id'])
        if not origin.get('chunk_id'):
            raise ValueError('Research expansion needs a chunk reference; search the selected library')
        result = expand_research(library.mirror_path, origin['chunk_id'], before=before,
                                 after=after, max_chars=max_chars)
        if result['anchor']['evidence_id'] != record['evidence_id']:
            raise ValueError('Research reference does not match the verified current chunk')
        return result
    if locator.kind != 'source_lines' or locator.value != 'source':
        raise ValueError('Text origins require source-line locations')
    config = registry.resolve(origin['collection_id'])
    relative = origin['native_path']
    if kind == 'repository':
        root = project_document_root(registry, config, origin['native_id'], origin.get('project_id'), relative)
    elif kind == 'vault':
        from fts_indexer import _is_eligible
        root = config.root_path
        if Path(relative).suffix.casefold() != '.md' or not _is_eligible(root / relative, root):
            raise ValueError('Evidence document is not an eligible Markdown source in this Vault')
    else:
        raise ValueError('Unsupported evidence origin')
    path = root / relative
    if os.path.normcase(os.path.abspath(path)) != os.path.normcase(record['source']['path']):
        raise ValueError('Evidence path disagrees with its registered origin')
    raw = secure_read_source_bytes(root, relative)
    if hashlib.sha256(raw).hexdigest() != record['source']['sha256']:
        raise ValueError('Source changed; query again before expanding its current context')
    text = raw.decode('utf-8-sig')
    lines = text.splitlines()
    if locator.line_end > len(lines):
        raise ValueError('Evidence line range exceeds the verified source')
    cited_text = '\n'.join(lines[locator.line_start - 1:locator.line_end])
    quote = record['quote']['text']
    if quote not in cited_text:
        raise ValueError('Evidence quote is absent from the cited source lines')
    if locator.start_char is not None and text[locator.start_char:locator.end_char] != quote:
        raise ValueError('Evidence character range disagrees with source bytes')
    first = max(0, locator.line_start - 1 - before)
    last = min(len(lines), locator.line_end + after)
    context_text = '\n'.join(lines[first:last])
    quote_start = context_text.index(quote)
    start, end = _window(context_text, quote_start, quote_start + len(quote), max_chars)
    selection = context_text[start:end]
    start_line = first + 1 + context_text[:start].count('\n')
    end_line = start_line + max(1, len(selection.splitlines())) - 1
    anchor_source = SourceRef(record['source']['path'], record['source']['sha256'])
    anchor = EvidenceEnvelope(anchor_source,
        locator, quote, 'current', (origin,), 'utf8', projection_version='utf8-lines/v1',
        extraction_complete=True, quote_truncated=record['quote'].get('truncated')).to_dict()
    unit = EvidenceEnvelope(anchor_source,
        NativeLocator('source_lines', 'source', start_line, end_line), selection, 'current', (origin,),
        'utf8', projection_version='utf8-lines/v1', extraction_complete=True,
        quote_truncated=start > 0 or end < len(context_text)).to_dict()
    unit['context_role'] = 'adjacent_lines'
    output = [unit]
    remaining = max_chars - len(selection)
    headings = [(index, line) for index, line in enumerate(lines[:locator.line_start - 1])
                if re.match(r'^#{1,6}\s+\S', line)]
    omitted = 0
    if headings and headings[-1][0] < first:
        index, heading = headings[-1]
        if len(heading) <= remaining:
            item = EvidenceEnvelope(anchor_source,
                NativeLocator('source_lines', 'source', index + 1, index + 1), heading, 'current',
                (origin,), 'utf8', projection_version='utf8-lines/v1', extraction_complete=True).to_dict()
            item['context_role'] = 'preceding_heading_candidate'
            output.insert(0, item)
            remaining -= len(heading)
        else:
            omitted += 1
    return {'schema_version': 1, 'anchor': anchor, 'units': output,
            'context_scope': 'one_verified_source_version', 'context_text_chars': max_chars - remaining,
            'max_chars': max_chars, 'context_units_omitted': omitted, 'source_status': 'current',
            'incomplete': False,
            'budget_scope': 'sum of context-unit quote characters; anchor/metadata counted separately'}
