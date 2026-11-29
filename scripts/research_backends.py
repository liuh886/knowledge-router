"""Retrieval adapters. Only this module knows QMD commands, file URIs and scores."""
from __future__ import annotations

import json
import os
import shutil
from urllib.parse import unquote

from research_contract import SearchBatch, SearchCandidate
from research_sources import run_command


class SQLiteBackend:
    def search(self, queries, catalog, limit):
        rows, total = catalog.lexical_candidates(queries, limit)
        return SearchBatch('sqlite-fts', tuple(SearchCandidate(row['chunk_id'], -row['score'])
                           for row in rows), total, total > len(rows))


def qmd_candidates(query: str, collection: str, command=None, *, runner=None) -> list[dict]:
    configured = command or json.loads(os.environ.get('KR_RESEARCH_QMD_COMMAND', 'null'))
    configured = configured or ([shutil.which('qmd')] if shutil.which('qmd') else None)
    if (not isinstance(configured, list) or not configured
            or not all(isinstance(part, str) and part for part in configured)):
        raise RuntimeError('QMD unavailable; configure KR_RESEARCH_QMD_COMMAND as JSON argv')
    payload = json.loads((runner or run_command)([*configured, 'search', query, '-c', collection,
                                                '-n', '50', '--json']))
    hits = payload if isinstance(payload, list) else payload.get('results')
    if not isinstance(hits, list):
        raise ValueError('Unexpected QMD search JSON shape')
    return hits


class QmdBackend:
    def __init__(self, collection, command=None, *, candidate_provider=None):
        if not collection:
            raise ValueError('QMD requires an explicit authorized collection')
        self.collection = collection
        self.command = command
        self.provider = candidate_provider or qmd_candidates

    def search(self, queries, catalog, limit):
        known = {record['mirror_file']: record['doc_id'] for record in catalog.records.values()}
        candidates = []
        seen = set()
        diagnostics = []
        hit_count = 0
        for query in queries[:32]:
            for hit in self.provider(query, self.collection, self.command):
                hit_count += 1
                filename = unquote(str(hit.get('file', '')).rsplit('/', 1)[-1])
                doc_id = known.get(filename)
                if doc_id is None:
                    diagnostics.append({'code': 'unmapped_or_old_qmd_source', 'file': filename})
                    continue
                chunks = catalog.document_chunks(doc_id, limit=1000)
                line = hit.get('line')
                anchored = [chunk for chunk in chunks if isinstance(line, int)
                            and chunk['mirror_line_start'] <= line <= chunk['mirror_line_end']]
                # Document-level hits have no precise passage: return bounded known chunks,
                # never pretend the backend's snippet is a verified quotation.
                for chunk in anchored or chunks:
                    if chunk['chunk_id'] not in seen:
                        seen.add(chunk['chunk_id'])
                        candidates.append(SearchCandidate(chunk['chunk_id'], float(hit.get('score', 0)),
                                                          {'qmd_candidate': True, 'scope': 'passage' if anchored else 'document'}))
        if hit_count and not candidates:
            raise RuntimeError('QMD hits cannot map to current corpus versions; refresh its explicit collection')
        return SearchBatch('qmd', tuple(candidates[:limit]), None,
                           len(candidates) > limit or hit_count >= 50, tuple(diagnostics))
