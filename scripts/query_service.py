"""Explicitly scoped evidence queries with rank fusion and honest partial results."""
from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
import json
import sqlite3

from context_brief import brief_context
from forest_service import search_leaves
from project_adapter import search_projects
from research_tools import search_literature
from text_budget import estimate_tokens
from vault_service import search_vault

STATE_ORDER = {'current': 0, 'unverified': 1, 'changed': 2, 'missing': 3, 'unreadable': 4}


def _bounded(result, budget):
    if budget is None:
        return result
    if type(budget) is not int or budget < 128:
        raise ValueError('Query budget must be at least 128 estimated tokens')
    all_results = list(result['results'])
    total = len(all_results)
    result.update({'budget_tokens': budget, 'estimated_tokens': 0, 'results_omitted_by_budget': 0,
                   'budget_basis': 'complete JSON including newline; CJK=1, others=1/4; not a tokenizer'})

    def _measure(count: int) -> int:
        result['results'] = all_results[:count]
        result['returned_count'] = count
        result['results_omitted_by_budget'] = total - count
        result['estimated_tokens'] = 0
        cost = 0
        for _ in range(8):
            cost = estimate_tokens(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
            if cost == result['estimated_tokens']:
                break
            result['estimated_tokens'] = cost
        return cost

    if _measure(total) <= budget:
        return result
    if total == 0 or _measure(0) > budget:
        raise ValueError('Budget cannot fit query metadata; increase --budget-tokens')
    lo, hi = 0, total
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if _measure(mid) <= budget:
            lo = mid
        else:
            hi = mid
    _measure(lo)
    return result


def query_evidence(registry, text, *, vault=None, context=None, forest=False, tree=None,
                   libraries=(), projects=False, project=None, limit=10, budget_tokens=None):
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise ValueError('Query must contain 1..2000 characters')
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError('Query limit must be 1..50')
    if not vault and not libraries:
        raise ValueError('Select an explicit --vault or --library; no implicit all-source search')
    if (context or projects or project or forest or tree) and not vault:
        raise ValueError('Context/project/forest selection requires an explicit Vault')
    if context and (forest or tree):
        raise ValueError('Select either --context or --forest/--tree, not both')
    if project and not projects:
        raise ValueError('--project requires --projects')
    if isinstance(libraries, str) or len(libraries) > 8:
        raise ValueError('Select at most eight explicit research libraries')
    # Resolve selections before I/O so a misspelled library cannot silently broaden scope.
    config = registry.resolve(vault) if vault else None
    selected = {lib.id: lib for lib in (registry.resolve_research(name) for name in libraries)}
    started = datetime.now(UTC).isoformat()
    candidate_limit = min(50, max(10, limit * 2))
    groups, scopes = [], []

    def collect(kind, selection, reader):
        scope = {'kind': kind, 'selection': selection, 'freshness_scope': 'returned_sources_only'}
        try:
            hits, details = reader()
            scope.update(details)
            rows = []
            for hit in hits:
                item = deepcopy(hit['evidence'])
                item['title'] = hit.get('title', '')
                rows.append(item)
            extraction_incomplete = any(row['projection']['complete'] is False for row in rows)
            scope.update({'status': 'partial' if scope.get('incomplete') or extraction_incomplete else 'ok',
                          'returned_candidates': len(rows),
                          'extraction_incomplete': extraction_incomplete})
            groups.append(rows)
        except (OSError, ValueError, RuntimeError, KeyError, sqlite3.DatabaseError) as error:
            scope.update({'status': 'failed', 'incomplete': True,
                          'returned_candidates': 0, 'error': str(error)})
            groups.append([])
        scopes.append(scope)

    if config and context:
        def read_context():
            count = min(30, candidate_limit)
            brief = brief_context(registry, config, context, query=text, limit=count)
            return [*brief['evidence'], *brief.get('project_evidence', [])], {
                'generation': brief['source_generation'], 'view': brief['context']['id'],
                'incomplete': brief['incomplete'], 'candidate_truncated': None,
                'candidate_limit_reached': len(brief['evidence']) >= count,
                'read_basis': 'live_scoped_scan',
            }
        collect('context', context, read_context)
    elif config and (forest or tree):
        def read_forest():
            found = search_leaves(registry, config, text, tree=tree, limit=candidate_limit)
            return found['results'], {
                'generation': config.index_generation,
                'tree': tree,
                'speaking_rate_basis': found['speaking_rate_basis'],
                'candidate_truncated': found['total_matches'] > found['returned_count'],
                'candidate_limit_reached': found['returned_count'] >= candidate_limit,
                'incomplete': False,
                'read_basis': 'live_forest_scan',
            }
        collect('forest', tree or config.id, read_forest)
    elif config:
        def read_vault():
            hits = search_vault(registry, config, text, limit=candidate_limit)
            return hits, {'generation': config.index_generation, 'candidate_truncated': None,
                          'candidate_limit_reached': len(hits) >= candidate_limit, 'incomplete': False}
        collect('vault', config.id, read_vault)
    if projects:
        def read_projects():
            hits = [item.to_dict() for item in search_projects(
                registry, config, text, limit=candidate_limit, project_id=project)]
            return hits, {'generation': config.project_generation, 'candidate_truncated': None,
                          'candidate_limit_reached': len(hits) >= candidate_limit, 'incomplete': False}
        collect('repository', project or config.id, read_projects)
    for lib in selected.values():
        def read_library(lib=lib):
            found = search_literature(text, lib.mirror_path, limit=candidate_limit,
                                     collection=lib.collection or None, backend=lib.default_backend)
            return found['results'], {'generation': found['index_generation'],
                'backend': found['backend'], 'diagnostics': found['backend_diagnostics'],
                'read_errors': found['read_errors'], 'incomplete': found['incomplete'],
                'candidate_truncated': found['candidate_truncated'] or bool(found['omitted_by_limit'])}
        collect('research', lib.id, read_library)

    by_id, source_states = {}, {}
    for index, rows in enumerate(groups):
        for rank, row in enumerate(rows, 1):
            source_key = (row['source']['id'], row['source']['sha256'])
            state = row['verification']['source_status']
            prior = source_states.get(source_key, state)
            source_states[source_key] = max((prior, state), key=STATE_ORDER.__getitem__)
            identity = row['evidence_id']
            if identity not in by_id:
                row['retrieval'] = {'method': 'reciprocal_rank', 'fusion_score': 0.0, 'ranks': []}
                by_id[identity] = row
            target = by_id[identity]
            for origin in row['origins']:
                if origin not in target['origins']:
                    target['origins'].append(origin)
            target['retrieval']['fusion_score'] += 1 / (60 + rank)
            target['retrieval']['ranks'].append({'scope_index': index, 'rank': rank})
    for row in by_id.values():
        row['verification']['source_status'] = source_states[(row['source']['id'], row['source']['sha256'])]
    rows = sorted(by_id.values(), key=lambda row: (
        STATE_ORDER[row['verification']['source_status']], -row['retrieval']['fusion_score'], row['evidence_id']))
    incomplete = any(scope.get('incomplete') or scope.get('extraction_incomplete') for scope in scopes)
    current_count = sum(row['verification']['source_status'] == 'current' for row in rows)
    result = {'schema_version': 1, 'query': text, 'started_at': started,
              'completed_at': datetime.now(UTC).isoformat(),
              'status': 'partial' if incomplete else (
                  'no_hits' if not rows else 'ok' if current_count else 'no_current_evidence'),
              'incomplete': incomplete, 'freshness_scope': 'returned_sources_only',
              'scopes': scopes, 'total_evidence_observed': len(rows),
              'current_evidence_count_observed': current_count,
              'unique_sources_observed': len(source_states),
              'current_sources_observed': sum(state == 'current' for state in source_states.values()),
              'returned_count': min(limit, len(rows)),
              'omitted_by_limit': max(0, len(rows) - limit),
              'candidate_truncated': True if any(scope.get('candidate_truncated') for scope in scopes)
              else None if any(scope.get('candidate_truncated') is None for scope in scopes) else False,
              'results': rows[:limit],
              'assessment_note': 'Unassessed evidence; source currency is not semantic support or live-library completeness.'}
    return _bounded(result, budget_tokens)
