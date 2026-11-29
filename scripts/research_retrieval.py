"""Backend-independent discovery and evidence resolution. No QMD syntax or scoring rules."""
from __future__ import annotations

from pathlib import Path

from research_contract import SearchBackend, SearchCandidate
from research_index import EvidenceCatalog
from research_sources import evidence_card, load_record, sha, source_status


class EvidenceResolver:
    def __init__(self, catalog: EvidenceCatalog):
        self.catalog = catalog
        self.loaded = {}

    def resolve(self, candidate: SearchCandidate) -> dict:
        chunk = self.catalog.chunk(candidate.chunk_id)
        record = self.catalog.records.get(chunk['doc_id'])
        if record is None or record['source_sha256'] != chunk['source_sha256']:
            raise ValueError('Candidate source version is not in the active corpus')
        if chunk['doc_id'] not in self.loaded:
            self.loaded[chunk['doc_id']] = (load_record(self.catalog.directory, record), source_status(record))
        artifact, state = self.loaded[chunk['doc_id']]
        unit = artifact['units'][chunk['unit_index']]
        excerpt = unit['text'][chunk['start_char']:chunk['end_char']]
        if unit['locator'] != chunk['locator'] or sha(excerpt.encode()) != chunk['chunk_sha256']:
            raise ValueError('Candidate locator/content hash does not match the verified source projection')
        result = evidence_card(record, artifact, unit, chunk['start_char'], chunk['end_char'], state,
                               library_root=self.catalog.directory)
        result.update({'chunk_id': chunk['chunk_id'], 'chunk_sha256': chunk['chunk_sha256'],
                       'start_char': chunk['start_char'], 'end_char': chunk['end_char'],
                       'index_generation': self.catalog.generation, 'score': candidate.score,
                       'retrieval_metadata': candidate.metadata})
        result['evidence']['projection']['generation'] = self.catalog.generation
        result['evidence']['origins'][0]['chunk_id'] = chunk['chunk_id']
        return result


def discover_evidence(queries: list[str], mirror_dir: Path, backend: SearchBackend, *, limit=10,
                      fallback: SearchBackend | None = None) -> dict:
    if not 1 <= limit <= 100:
        raise ValueError('Search limit must be 1..100')
    diagnostics = []
    with EvidenceCatalog(mirror_dir) as catalog:
        try:
            batch = backend.search(queries, catalog, max(100, limit * 8))
        except (OSError, RuntimeError, ValueError) as error:
            if fallback is None:
                raise
            batch = fallback.search(queries, catalog, max(100, limit * 8))
            diagnostics.append({'backend': type(backend).__name__, 'error': str(error),
                                'fallback': batch.backend})
        diagnostics.extend(batch.diagnostics)
        resolver = EvidenceResolver(catalog)
        results = []
        errors = []
        seen = set()
        for candidate in batch.candidates:
            if candidate.chunk_id in seen:
                continue
            seen.add(candidate.chunk_id)
            try:
                card = resolver.resolve(candidate)
                card.update({'snippet': card['verbatim_quote'], 'retrieval_backend': batch.backend,
                             'matched_terms': [term for term in queries if term.casefold() in card['verbatim_quote'].casefold()]})
                results.append(card)
            except (OSError, ValueError, RuntimeError, KeyError, IndexError) as error:
                errors.append({'chunk_id': candidate.chunk_id, 'error': str(error)})
        results.sort(key=lambda card: card['stale'])  # preserve backend rank within freshness groups
        return {'original_query': queries[0], 'expanded_queries': queries,
                'backend': batch.backend, 'backend_diagnostics': diagnostics,
                'read_errors': errors, 'incomplete': bool(errors), 'total_hits': len(results),
                'total_hits_scope': 'verified_candidate_chunks', 'backend_total_candidates': batch.total_candidates,
                'candidate_truncated': batch.truncated, 'omitted_by_limit': max(0, len(results) - limit),
                'index_generation': catalog.generation, 'freshness_scope': 'returned_sources_only',
                'verified_document_count': len(resolver.loaded), 'results': results[:limit]}


def extract_chunk(mirror_dir: Path, chunk_id: str) -> dict:
    with EvidenceCatalog(mirror_dir) as catalog:
        return EvidenceResolver(catalog).resolve(SearchCandidate(chunk_id))
