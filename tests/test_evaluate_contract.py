"""Metrics disclose hit-rate semantics and time the same verification path as correctness."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import evaluate


def test_required_evidence_and_timing_include_source_verification(tmp_path, monkeypatch):
    fixture = tmp_path / 'cases.json'
    fixture.write_text(json.dumps({'cases': [
        {'id': 'positive', 'query': 'hit', 'expected_paths': ['a.md', 'b.md'],
         'required_paths': ['a.md', 'b.md']},
        {'id': 'negative', 'query': 'none', 'abstain': True}],
        'thresholds': {'required_evidence_coverage': 1.0}}))
    calls = []
    def search(path, query, **kwargs):
        calls.append(kwargs.get('vault_root'))
        return [] if query == 'none' else [{'path': 'a.md', 'vault_id': 'vault',
            'source_sha256': 'a' * 64, 'index_generation': 'generation',
            'line_start': 1, 'line_end': 1, 'stale': False}]
    monkeypatch.setattr(evaluate, 'search_index', search)
    result = evaluate.run_benchmark(fixture, tmp_path / 'index', vault_root=tmp_path,
                                    repetitions=2, latency_target_ms=10000)
    assert calls == [tmp_path] * 8
    assert result['metrics']['document_hit_rate_at_k'] == 1
    assert result['metrics']['required_evidence_coverage'] == .5
    assert result['checks']['required_evidence_coverage'] is False
    assert result['latency_scope'] == 'in_process_search_with_source_verification'
