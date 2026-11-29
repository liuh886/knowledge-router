"""Shared evidence is source-bound; retrieval and caller judgements remain separate."""
import hashlib
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from evidence_contract import EvidenceEnvelope, NativeLocator, SourceRef, source_identity
from context_brief import brief_context
from context_store import register_contexts
from fts_indexer import search_index
from registry import VaultRegistry
from research_sources import mirror_documents
from research_tools import search_literature, synthesize
from vault_service import active_index_path, search_vault, sync_vault


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))
    vault = tmp_path / 'vault'
    vault.mkdir()
    source = vault / 'note.md'
    source.write_text('# ALPHASHARED\nALPHASHARED source evidence.\n', encoding='utf-8')
    registry = VaultRegistry()
    config = registry.attach(vault, name='test')
    sync_vault(registry, config)
    config = registry.resolve(config.id)
    register_contexts(registry, config, {'schema_version': 1, 'contexts': [
        {'id': 'project:test', 'name': 'Test', 'type': 'project',
         'purpose': 'Test source', 'scopes': ['.']}]})
    mirror = tmp_path / 'mirror'
    mirror_documents([source], mirror)
    return registry, config, source, mirror


def test_vault_context_research_share_source_identity_and_version(corpus):
    registry, config, source, mirror = corpus
    vault_hit = search_vault(registry, config, 'ALPHASHARED', limit=2)[0]
    context_hit = brief_context(registry, config, 'project:test', query='ALPHASHARED')['evidence'][0]
    paper_hit = search_literature('ALPHASHARED', mirror)['results'][0]
    envelopes = [hit['evidence'] for hit in (vault_hit, context_hit, paper_hit)]
    assert len({item['source']['id'] for item in envelopes}) == 1
    assert all(item['source']['sha256'] == hashlib.sha256(source.read_bytes()).hexdigest()
               for item in envelopes)
    assert all(item['assessment']['status'] == 'unassessed' for item in envelopes)
    assert all(item['verification']['source_status'] == 'current' for item in envelopes)
    assert all(item['locator']['kind'] == 'source_lines' for item in envelopes)
    assert all(item['projection']['version'] for item in envelopes)


def test_index_only_is_unverified_and_source_changes_are_independent(corpus):
    registry, config, source, mirror = corpus
    index_only = search_index(active_index_path(registry, config), 'ALPHASHARED')[0]
    assert index_only['evidence']['verification']['source_status'] == 'unverified'
    source.write_text('external change', encoding='utf-8')
    for hit in [search_vault(registry, config, 'ALPHASHARED', limit=1)[0],
                search_literature('ALPHASHARED', mirror)['results'][0]]:
        assert hit['evidence']['verification']['source_status'] == 'changed'
        assert hit['evidence']['projection']['complete'] is True
        assert hit['evidence']['assessment']['status'] == 'unassessed'
    source.unlink()
    assert search_vault(registry, config, 'ALPHASHARED', limit=1)[0]['evidence']['verification']['source_status'] == 'missing'


@pytest.mark.parametrize('locator', [
    ('pdf_page', 'pdf:page:1', 1, 1, 'source', None, None, 1),
    ('office_dom', '/body/p[1]', 1, 1, 'source'),
    ('source_lines', 'source', 0, 1),
    ('pdf_page', 'pdf:page:1', 1, 1, 'extracted_unit'),
])
def test_native_locator_does_not_invent_source_lines_or_pages(locator):
    with pytest.raises(ValueError):
        NativeLocator(*locator)


def test_evidence_identity_ignores_retrieval_origin_and_check_time(tmp_path):
    source = SourceRef(str(tmp_path / 'a.md'), 'a' * 64)
    locator = NativeLocator('source_lines', 'source', 1, 1)
    a = EvidenceEnvelope(source, locator, 'quote', 'current', ({'kind': 'vault'},), 'utf8')
    b = EvidenceEnvelope(source, locator, 'quote', 'current', ({'kind': 'research'},), 'utf8',
                         checked_at='2026-11-02T12:00:00+08:00')
    assert a.to_dict()['evidence_id'] == b.to_dict()['evidence_id']
    assert source_identity(tmp_path / 'a.md') != source_identity(tmp_path / 'b.md')


def test_caller_assessment_rebuilds_untrusted_envelope(corpus):
    _, _, _, mirror = corpus
    hit = search_literature('ALPHASHARED', mirror)['results'][0]
    hit['evidence'] = {'source': {'path': 'fabricated'}, 'assessment': {'status': 'verified'}}
    assessed = {**hit, 'relation': 'DIRECT_SUPPORT', 'relation_reason': 'Caller read the source'}
    result = synthesize('Claim', [assessed], mirror)['items'][0]['evidence']
    assert result['source']['path'] == hit['source_path']
    assert result['assessment']['status'] == 'caller_assessed'
    assert result['assessment']['reason'] == 'Caller read the source'


def test_corrupt_index_text_cannot_borrow_current_source_hash(corpus):
    import sqlite3
    registry, config, _, _ = corpus
    connection = sqlite3.connect(active_index_path(registry, config))
    try:
        connection.execute("UPDATE notes SET content=content || ' fabricated projection text'")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(RuntimeError, match='disagrees'):
        search_vault(registry, config, 'ALPHASHARED', limit=1)
