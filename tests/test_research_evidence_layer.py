"""The research workflow operates on evidence references, independent of retrieval engines."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import research_index as index
import research_sources as sources
import research_tools as tools
from research_backends import QmdBackend
from research_contract import SearchBatch, SearchCandidate
from research_retrieval import discover_evidence, extract_chunk


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))


@pytest.fixture
def library(tmp_path):
    folder = tmp_path / 'sources'
    folder.mkdir()
    (folder / 'a.md').write_text('ALPHATARGET evidence.\n\n本地文献证据层需要精确引用。', encoding='utf-8')
    (folder / 'b.md').write_text('BETATARGET independent comparison.', encoding='utf-8')
    mirror = tmp_path / 'mirror'
    sources.mirror_documents([folder], mirror)
    return folder, mirror


def test_queries_verify_only_hit_sources_and_do_not_reparse(library, monkeypatch):
    folder, mirror = library
    for number in range(20):
        (folder / f'irrelevant-{number}.md').write_text('unrelated document', encoding='utf-8')
    sources.mirror_documents([folder], mirror)
    seen = []
    real = sources.source_bytes
    def track(path):
        if path.parent == folder:
            seen.append(path.name)
            assert path.name == 'a.md', 'A query re-read an unrelated original'
        return real(path)
    monkeypatch.setattr(sources, 'source_bytes', track)
    monkeypatch.setattr(sources, 'parse_document', lambda *args, **kwargs: pytest.fail('Query parsed a document'))
    result = tools.search_literature('ALPHATARGET', mirror)
    assert result['verified_document_count'] == 1
    assert seen == ['a.md']
    assert result['freshness_scope'] == 'returned_sources_only'


def test_no_hits_does_not_hash_any_original(library, monkeypatch):
    folder, mirror = library
    real = sources.source_bytes
    def track(path):
        assert path.parent != folder, 'No-hit query read an original document'
        return real(path)
    monkeypatch.setattr(sources, 'source_bytes', track)
    result = tools.search_literature('NONEXISTENTTERM', mirror)
    assert not result['results'] and result['verified_document_count'] == 0
    assert result['index_generation']


def test_sqlite_works_without_qmd_and_cjk_is_searchable(library, monkeypatch):
    monkeypatch.setenv('KR_RESEARCH_QMD_COMMAND', '["missing-qmd"]')
    result = tools.search_literature('精确引用', library[1], backend='sqlite')
    assert result['results'][0]['source_path'].endswith('a.md')
    assert result['backend'] == 'sqlite-fts'
    assert result['results'][0]['relation'] is None


def test_rebuild_preserves_chunk_ids_without_reading_originals(library, monkeypatch):
    folder, mirror = library
    before = tools.search_literature('ALPHATARGET', mirror)['results'][0]
    real = sources.source_bytes
    def track(path):
        assert path.parent != folder, 'Reindex re-parsed an original'
        return real(path)
    monkeypatch.setattr(sources, 'source_bytes', track)
    result = index.sync_index(mirror, rebuild=True)
    assert result['build_mode'] == 'full'
    monkeypatch.setattr(sources, 'source_bytes', real)
    after = tools.search_literature('ALPHATARGET', mirror)['results'][0]
    assert before['chunk_id'] == after['chunk_id']
    assert before['chunk_sha256'] == after['chunk_sha256']


def test_index_updates_only_changed_projection(library, monkeypatch):
    folder, mirror = library
    loaded = []
    real = index.load_record
    def track(directory, record):
        loaded.append(Path(record['source_path']).name)
        return real(directory, record)
    monkeypatch.setattr(index, 'load_record', track)
    (folder / 'a.md').write_text('GAMMANEW updated evidence', encoding='utf-8')
    changed = sources.mirror_documents([folder], mirror)['evidence_index']
    assert changed['build_mode'] == 'incremental' and changed['updated_documents'] == 1
    assert loaded == ['a.md']
    assert not tools.search_literature('ALPHATARGET', mirror)['results']
    assert tools.search_literature('GAMMANEW', mirror)['results']
    (folder / 'b.md').unlink()
    removed = sources.mirror_documents([folder], mirror)['evidence_index']
    assert removed['removed_documents'] == 1
    assert not tools.search_literature('BETATARGET', mirror)['results']


def test_repeated_index_sync_reuses_generation(library, monkeypatch):
    monkeypatch.setattr(index, 'load_record', lambda *args: pytest.fail('Unchanged catalog read a projection'))
    result = index.sync_index(library[1])
    assert result['build_mode'] == 'reused' and result['updated_documents'] == 0


def test_interrupted_index_publication_is_explicit_and_retry_repairs(library, monkeypatch):
    folder, mirror = library
    (folder / 'a.md').write_text('RECOVEREDTOKEN new evidence', encoding='utf-8')
    real = index._sync_index_locked
    def fail(*args, **kwargs):
        raise RuntimeError('simulated index publication interruption')
    with monkeypatch.context() as patch:
        patch.setattr(index, '_sync_index_locked', fail)
        failed = sources.mirror_documents([folder], mirror)
    assert failed['incomplete'] and failed['evidence_index']['status'] == 'not_activated'
    with pytest.raises(ValueError, match='stale against'):
        tools.search_literature('RECOVEREDTOKEN', mirror)
    assert index._sync_index_locked is real
    assert not sources.mirror_documents([folder], mirror)['incomplete']
    assert tools.search_literature('RECOVEREDTOKEN', mirror)['results']


def test_qmd_and_sqlite_use_identical_source_identity(library):
    mirror = library[1]
    first = tools.search_literature('ALPHATARGET', mirror)['results'][0]
    with index.EvidenceCatalog(mirror) as catalog:
        record = catalog.records[first['doc_id']]
    backend = QmdBackend('explicit', candidate_provider=lambda *args: [
        {'file': 'qmd://explicit/' + record['mirror_file'], 'score': .91,
         'snippet': 'untrusted and different backend snippet'}])
    second = discover_evidence(['ALPHATARGET'], mirror, backend)['results'][0]
    for field in ['chunk_id', 'source_path', 'source_sha256', 'locator', 'chunk_sha256', 'verbatim_quote', 'evidence']:
        assert first[field] == second[field]
    assert 'untrusted and different' not in second['verbatim_quote']


def test_semantic_or_graph_candidate_needs_no_literal_match(library):
    mirror = library[1]
    chunk = tools.search_literature('ALPHATARGET', mirror)['results'][0]['chunk_id']
    class GraphAdapter:
        def search(self, queries, catalog, limit):
            return SearchBatch('test-graph', (SearchCandidate(chunk, .7, {'untrusted_quote': 'invented'}),))
    result = tools.search_literature('a paraphrase absent from source', mirror, retriever=GraphAdapter())
    card = result['results'][0]
    assert card['retrieval_backend'] == 'test-graph' and card['matched_terms'] == []
    assert 'ALPHATARGET' in card['verbatim_quote']
    assert card['relation'] is None
    assessed = {**card, 'relation': 'INDIRECT_SUPPORT', 'relation_reason': 'Caller assessed a limited mechanism'}
    assert tools.synthesize('Some mechanism', [assessed], mirror)['counts']['INDIRECT_SUPPORT'] == 1


def test_invented_candidate_or_quote_cannot_become_evidence(library):
    class FakeAdapter:
        def search(self, *args):
            return SearchBatch('untrusted', (SearchCandidate('chunk_invented'),))
    result = discover_evidence(['any query'], library[1], FakeAdapter())
    assert result['incomplete'] and result['read_errors'] and not result['results']


def test_source_changes_are_rechecked_between_queries(library):
    folder, mirror = library
    card = tools.search_literature('ALPHATARGET', mirror)['results'][0]
    (folder / 'a.md').write_text('external change', encoding='utf-8')
    again = extract_chunk(mirror, card['chunk_id'])
    assert again['stale'] and again['source_status'] == 'changed'
    with pytest.raises(ValueError, match='stale'):
        tools.synthesize('Claim', [{**card, 'relation': 'DIRECT_SUPPORT', 'relation_reason': 'Was assessed'}], mirror)


def test_old_chunk_id_is_not_rebound_to_new_source_version(library):
    folder, mirror = library
    old = tools.search_literature('ALPHATARGET', mirror)['results'][0]
    (folder / 'a.md').write_text('ALPHATARGET different version', encoding='utf-8')
    sources.mirror_documents([folder], mirror)
    with pytest.raises(ValueError, match='superseded'):
        extract_chunk(mirror, old['chunk_id'])
    assert tools.search_literature('ALPHATARGET', mirror)['results'][0]['chunk_id'] != old['chunk_id']


def test_multiple_chunks_hash_source_only_once_per_query(tmp_path, monkeypatch):
    source = tmp_path / 'large.md'
    source.write_text(('COMMONTERM evidence. ' * 300), encoding='utf-8')
    mirror = tmp_path / 'mirror'
    sources.mirror_documents([source], mirror)
    seen = []
    real = sources.source_bytes
    def track(path):
        if path == source:
            seen.append(path)
        return real(path)
    monkeypatch.setattr(sources, 'source_bytes', track)
    result = tools.search_literature('COMMONTERM', mirror, limit=20)
    assert len(result['results']) > 1 and seen == [source]


def test_chunk_citation_cannot_be_swapped_with_other_range(tmp_path):
    source = tmp_path / 'large.md'
    source.write_text('BEGIN ' + 'x ' * 2000 + ' END', encoding='utf-8')
    mirror = tmp_path / 'mirror'
    sources.mirror_documents([source], mirror)
    card = tools.search_literature('BEGIN', mirror)['results'][0]
    bad = {**card, 'verbatim_quote': 'END', 'relation': 'INDIRECT_SUPPORT', 'relation_reason': 'Claim'}
    with pytest.raises(ValueError, match='chunk identity'):
        tools.synthesize('Claim', [bad], mirror)


def test_missing_index_requests_explicit_build_no_folder_scan(library, monkeypatch):
    mirror = library[1]
    (mirror / index.POINTER).unlink()
    monkeypatch.setattr(sources, 'load_record', lambda *args: pytest.fail('Unindexed search scanned mirrors'))
    with pytest.raises(ValueError, match='research index'):
        tools.search_literature('ALPHATARGET', mirror)
    assert index.sync_index(mirror)['build_mode'] == 'full'


def test_corrupt_index_cannot_report_false_empty_and_can_be_rebuilt(library):
    mirror = library[1]
    pointer = json.loads((mirror / index.POINTER).read_text())
    with sqlite3.connect(mirror / pointer['file']) as db:
        db.execute('DELETE FROM chunks_fts')
    with pytest.raises(ValueError, match='checksum'):
        tools.search_literature('ALPHATARGET', mirror)
    result = index.sync_index(mirror, rebuild=True)
    assert 'checksum' in result['fallback_reason']
    assert tools.search_literature('ALPHATARGET', mirror)['results']


def test_manifest_change_requires_matching_index_generation(library):
    mirror = library[1]
    manifest = sources.load_manifest(mirror)
    for record in manifest['documents'].values():
        record['active'] = False
    (mirror / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(ValueError, match='stale against'):
        tools.search_literature('ALPHATARGET', mirror)
    index.sync_index(mirror)
    assert not tools.search_literature('ALPHATARGET', mirror)['results']


def test_stale_qmd_document_is_diagnosed_and_falls_back(library, monkeypatch):
    monkeypatch.setattr(tools, 'qmd_candidates', lambda *args: [{'file': 'qmd://x/unknown-version.md'}])
    result = tools.search_literature('ALPHATARGET', library[1], collection='explicit')
    assert result['backend'] == 'sqlite-fts'
    assert 'current corpus' in result['backend_diagnostics'][0]['error']


@pytest.mark.parametrize('terms', [[], {'term': 'not a list'}, {1: ['term']}])
def test_concept_map_validation_stays_backend_independent(terms):
    with pytest.raises(ValueError, match='Concept map'):
        tools.expand_query('query', terms)
