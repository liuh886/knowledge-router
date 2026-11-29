"""Scoped query/expansion: compatibility, failure honesty and evidence-bound context."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import shutil

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from context_store import register_contexts
from evidence_contract import EvidenceEnvelope, NativeLocator, SourceRef
from evidence_expand import expand_record, expand_research
from query_service import query_evidence
from registry import VaultRegistry
import research_sources as sources
from research_tools import search_literature
from text_budget import estimate_tokens
from vault_service import search_vault, sync_vault


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))
    vault = tmp_path / 'vault'
    vault.mkdir()
    for index in range(3):
        (vault / f'note{index}.md').write_text(
            f'# SHAREDQUERY{index}\n' + ('SHAREDQUERY evidence and boundaries. ' * 60), encoding='utf-8')
    registry = VaultRegistry()
    config = registry.attach(vault, name='notes')
    sync_vault(registry, config)
    config = registry.resolve(config.id)
    register_contexts(registry, config, {'schema_version': 1, 'contexts': [
        {'id': 'project:test', 'name': 'Test', 'type': 'project', 'purpose': 'Read selected notes',
         'scopes': ['.'], 'include': ['note0.md']}]})
    mirror = tmp_path / 'mirror'
    registry.attach_research(mirror, name='papers', sources=[vault])
    sources.mirror_documents([vault], mirror)
    return registry, config, vault, mirror


def test_explicit_scope_and_context_filter_without_mandatory_context(corpus):
    registry, _, _, _ = corpus
    with pytest.raises(ValueError, match='explicit'):
        query_evidence(registry, 'SHAREDQUERY')
    with pytest.raises(ValueError, match='explicit Vault'):
        query_evidence(registry, 'SHAREDQUERY', context='project:test', libraries=['papers'])
    with pytest.raises(KeyError):
        query_evidence(registry, 'SHAREDQUERY', libraries=['unknown'])
    by_library = query_evidence(registry, 'SHAREDQUERY', libraries=['papers'])
    assert by_library['status'] == 'ok' and by_library['results']
    by_context = query_evidence(registry, 'SHAREDQUERY', vault='notes', context='project:test')
    assert all(Path(item['source']['path']).name == 'note0.md' for item in by_context['results'])
    assert by_context['scopes'][0]['read_basis'] == 'live_scoped_scan'
    assert by_context['scopes'][0]['freshness_scope'] == 'returned_sources_only'


def test_failed_library_is_partial_not_false_empty_and_other_scope_survives(corpus):
    registry, _, _, mirror = corpus
    assert query_evidence(registry, 'NO_SUCH_WORD', libraries=['papers'])['status'] == 'no_hits'
    (mirror / 'evidence-index.json').unlink()
    result = query_evidence(registry, 'SHAREDQUERY', vault='notes', libraries=['papers'])
    assert result['status'] == 'partial' and result['incomplete']
    assert result['results'] and result['scopes'][1]['status'] == 'failed'
    assert 'index missing' in result['scopes'][1]['error']


def test_rank_fusion_does_not_compare_engine_scores_and_merges_exact_references(corpus, monkeypatch):
    import query_service
    registry, config, _, _ = corpus
    hits = search_vault(registry, config, 'SHAREDQUERY', limit=3)
    paper_hits = deepcopy(hits[::-1])
    for hit in paper_hits:
        hit['evidence']['origins'] = [{'kind': 'research', 'collection_id': 'test'}]
    monkeypatch.setattr(query_service, 'search_vault', lambda *a, **k: hits)
    monkeypatch.setattr(query_service, 'search_literature', lambda *a, **k: {
        'results': paper_hits, 'index_generation': 'generation', 'backend': 'test',
        'backend_diagnostics': [], 'read_errors': [], 'incomplete': False,
        'candidate_truncated': False, 'omitted_by_limit': 0})
    first = query_evidence(registry, 'SHAREDQUERY', vault='notes', libraries=['papers'])
    for hit in hits:
        hit['score'] = -1e100
    for hit in paper_hits:
        hit['score'] = 1e100
    second = query_evidence(registry, 'SHAREDQUERY', vault='notes', libraries=['papers'])
    assert [row['evidence_id'] for row in first['results']] == [row['evidence_id'] for row in second['results']]
    assert len(first['results']) == 3
    assert all(len(row['origins']) == 2 for row in first['results'])
    assert all(len(row['retrieval']['ranks']) == 2 for row in first['results'])
    paper_hits[0]['evidence']['verification']['source_status'] = 'changed'
    changed = query_evidence(registry, 'SHAREDQUERY', vault='notes', libraries=['papers'])
    source_id = paper_hits[0]['evidence']['source']['id']
    assert all(row['verification']['source_status'] == 'changed'
               for row in changed['results'] if row['source']['id'] == source_id)


def test_complete_query_json_budget_discloses_omitted_evidence(corpus):
    registry, _, _, _ = corpus
    result = query_evidence(registry, 'SHAREDQUERY', vault='notes')
    metadata = {**result, 'results': []}
    budget = estimate_tokens(json.dumps(metadata, ensure_ascii=False, indent=2)) + 850
    bounded = query_evidence(registry, 'SHAREDQUERY', vault='notes', budget_tokens=budget)
    assert bounded['results_omitted_by_budget'] > 0
    assert bounded['returned_count'] == len(bounded['results'])
    assert estimate_tokens(json.dumps(bounded, ensure_ascii=False, indent=2) + '\n') == bounded['estimated_tokens'] <= budget


def test_text_expansion_reads_registered_current_version_and_preserves_quote(corpus):
    registry, _, vault, _ = corpus
    record = query_evidence(registry, 'SHAREDQUERY0', vault='notes')['results'][0]
    expanded = expand_record(registry, record)
    assert record['quote']['text'] in expanded['units'][0]['quote']['text']
    assert expanded['context_text_chars'] <= expanded['max_chars']
    assert expanded['anchor']['evidence_id'] == record['evidence_id']
    (vault / 'note0.md').write_text('external change', encoding='utf-8')
    with pytest.raises(ValueError, match='Source changed'):
        expand_record(registry, record)


def test_forged_reference_cannot_escape_registered_root_or_invent_quote(corpus, tmp_path):
    registry, config, vault, _ = corpus
    outside = tmp_path / 'outside.md'
    outside.write_text('SECRET_OUTSIDE_SCOPE', encoding='utf-8')
    forged = EvidenceEnvelope(SourceRef(str(outside), hashlib.sha256(outside.read_bytes()).hexdigest()),
        NativeLocator('source_lines', 'source', 1, 1), 'SECRET_OUTSIDE_SCOPE', 'current',
        ({'kind': 'vault', 'collection_id': config.id, 'native_path': '../outside.md'},), 'utf8').to_dict()
    with pytest.raises(ValueError):
        expand_record(registry, forged)
    file = vault / 'note0.md'
    fake_quote = EvidenceEnvelope(SourceRef(str(file), hashlib.sha256(file.read_bytes()).hexdigest()),
        NativeLocator('source_lines', 'source', 1, 1), 'invented text', 'current',
        ({'kind': 'vault', 'collection_id': config.id, 'native_path': 'note0.md'},), 'utf8').to_dict()
    with pytest.raises(ValueError, match='absent'):
        expand_record(registry, fake_quote)


def test_research_reference_expands_registered_chunk_and_rejects_source_change(corpus):
    registry, _, vault, mirror = corpus
    record = query_evidence(registry, 'SHAREDQUERY0', libraries=['papers'])['results'][0]
    expanded = expand_record(registry, record)
    assert expanded['anchor']['evidence_id'] == record['evidence_id']
    assert expanded['units'][0]['locator']['start_char'] is not None
    (vault / 'note0.md').write_text('external change', encoding='utf-8')
    with pytest.raises(ValueError, match='Source changed'):
        expand_research(mirror, record['origins'][0]['chunk_id'])


def test_native_office_expansion_includes_coordinate_context_without_reparse(tmp_path, monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))
    file = tmp_path / 'table.xlsx'
    file.write_bytes(b'synthetic adapter fixture, not an actual Office workbook')
    units = [{'locator': locator, 'kind': 'office_dom', 'physical_page': None,
              'printed_page': None, 'text': text, 'extraction_kind': 'extracted_text'}
             for locator, text in [('/Sheet1/A1', 'Region'), ('/Sheet1/B1', 'Revenue USD'),
                 ('/Sheet1/A2', 'North'), ('/Sheet1/B2', 'NATIVEAMOUNT100')]]
    monkeypatch.setattr(sources, 'parse_document', lambda *a, **k: {
        'title': 'Table', 'year': None, 'category': 'unknown', 'parser': 'officecli',
        'warnings': [], 'units': units})
    mirror = tmp_path / 'mirror'
    sources.mirror_documents([file], mirror)
    monkeypatch.setattr(sources, 'parse_document', lambda *a, **k: pytest.fail('Expansion reparsed Office'))
    hit = search_literature('NATIVEAMOUNT100', mirror)['results'][0]
    expanded = expand_research(mirror, hit['chunk_id'], before=0, after=0)
    by_locator = {row['locator']['value']: row for row in expanded['units']}
    assert by_locator['/Sheet1/B1']['quote']['text'] == 'Revenue USD'
    assert by_locator['/Sheet1/A2']['quote']['text'] == 'North'
    assert by_locator['/Sheet1/B2']['locator']['line_scope'] == 'extracted_unit'
    assert by_locator['/Sheet1/B1']['context_role'] == 'same_column_row_1'


def test_pdf_adjacent_pages_keep_physical_page_locations(tmp_path, monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))
    pymupdf = pytest.importorskip('pymupdf')
    source = tmp_path / 'paper.pdf'
    with pymupdf.open() as document:
        for text in ['Earlier qualification.', 'PHYSICALTARGET finding.', 'Following limitation.']:
            document.new_page().insert_text((72, 72), text)
        document.save(source)
    mirror = tmp_path / 'mirror'
    sources.mirror_documents([source], mirror)
    hit = search_literature('PHYSICALTARGET', mirror)['results'][0]
    expanded = expand_research(mirror, hit['chunk_id'])
    assert [row['locator']['physical_page'] for row in expanded['units']] == [1, 2, 3]
    assert all(row['locator']['line_scope'] == 'extracted_unit' for row in expanded['units'])


def test_shared_cli_query_json_can_be_reopened_by_evidence_id(corpus, tmp_path):
    _, config, _, _ = corpus
    command = [sys.executable, str(SCRIPTS / 'knowledge_router.py')]
    result = subprocess.run([*command, 'query', 'SHAREDQUERY', '--vault', config.name, '--json'],
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    file = tmp_path / 'query.json'
    file.write_text(result.stdout, encoding='utf-8')
    identity = payload['results'][0]['evidence_id']
    expanded = subprocess.run([*command, 'evidence', 'expand', '--record-file', str(file),
                              '--evidence-id', identity, '--json'],
                             capture_output=True, text=True, encoding='utf-8')
    assert expanded.returncode == 0, expanded.stderr
    assert json.loads(expanded.stdout)['anchor']['evidence_id'] == identity


def test_current_bytes_and_partial_extraction_are_separate_states(tmp_path, monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))
    pymupdf = pytest.importorskip('pymupdf')
    source = tmp_path / 'partial.pdf'
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), 'PARTIALEVIDENCE finding.')
        document.new_page()
        document.save(source)
    registry = VaultRegistry()
    mirror = tmp_path / 'mirror'
    registry.attach_research(mirror, name='partial', sources=[source])
    assert sources.mirror_documents([source], mirror)['incomplete']
    result = query_evidence(registry, 'PARTIALEVIDENCE', libraries=['partial'])
    assert result['status'] == 'partial' and result['scopes'][0]['status'] == 'partial'
    record = result['results'][0]
    assert record['verification']['source_status'] == 'current'
    assert record['projection']['complete'] is False
    assert record['assessment']['status'] == 'unassessed'


@pytest.mark.skipif(not shutil.which('officecli'), reason='Optional native OfficeCLI integration')
def test_real_excel_amount_expands_to_native_column_and_row_context(tmp_path, monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))
    executable = shutil.which('officecli')
    file = tmp_path / 'native.xlsx'
    def office(*args):
        return sources.run_command([executable, *map(str, args)])
    office('create', file)
    for cell, value in [('A1', 'Region'), ('B1', 'Revenue USD'), ('A2', 'North'), ('B2', '100.25')]:
        office('set', file, '/Sheet1/' + cell, '--prop', 'value=' + value)
    assert json.loads(office('validate', file, '--json'))['success']
    before = file.read_bytes()
    registry = VaultRegistry()
    mirror = tmp_path / 'mirror'
    registry.attach_research(mirror, name='native', sources=[file])
    assert not sources.mirror_documents([file], mirror)['incomplete']
    record = query_evidence(registry, '100.25', libraries=['native'])['results'][0]
    expanded = expand_record(registry, record, before=0, after=0)
    context = {item['locator']['value']: item['quote']['text'] for item in expanded['units']}
    assert context['/Sheet1/B2'] == '100.25'
    assert context['/Sheet1/B1'] == 'Revenue USD'
    assert context['/Sheet1/A2'] == 'North'
    assert file.read_bytes() == before


def test_expansion_does_not_promote_arbitrary_vault_files_to_note_sources(corpus):
    registry, config, vault, _ = corpus
    file = vault / 'not-a-note.txt'
    file.write_text('Outside Markdown selection', encoding='utf-8')
    reference = EvidenceEnvelope(SourceRef(str(file), hashlib.sha256(file.read_bytes()).hexdigest()),
        NativeLocator('source_lines', 'source', 1, 1), file.read_text(), 'current',
        ({'kind': 'vault', 'collection_id': config.id, 'native_path': file.name},), 'utf8').to_dict()
    with pytest.raises(ValueError, match='eligible Markdown'):
        expand_record(registry, reference)


def test_repository_expansion_requires_catalog_document_membership(corpus, tmp_path):
    from project_adapter import list_projects, sync_project_catalog
    registry, config, _, _ = corpus
    projects = tmp_path / 'projects'
    repo = projects / 'sample'
    repo.mkdir(parents=True)
    subprocess.run(['git', 'init', '-q', str(repo)], check=True, capture_output=True)
    (repo / 'README.md').write_text('# REPOSITORYEVIDENCE\nREPOSITORYEVIDENCE useful context.\n')
    secret = repo / 'uncataloged.txt'
    secret.write_text('Not a selected project document')
    config = registry.attach_projects(config.id, projects)
    sync_project_catalog(registry, config)
    config = registry.resolve(config.id)
    result = query_evidence(registry, 'REPOSITORYEVIDENCE', vault='notes', projects=True)
    record = next(item for item in result['results'] if item['origins'][0]['kind'] == 'repository')
    assert expand_record(registry, record)['source_status'] == 'current'
    identity = list_projects(registry, config)[0]
    forged = EvidenceEnvelope(SourceRef(str(secret), hashlib.sha256(secret.read_bytes()).hexdigest()),
        NativeLocator('source_lines', 'source', 1, 1), secret.read_text(), 'current',
        ({'kind': 'repository', 'collection_id': config.id, 'native_path': secret.name,
          'native_id': identity['repo_id'], 'project_id': identity['project_id']},), 'utf8').to_dict()
    with pytest.raises(ValueError, match='registered project catalog'):
        expand_record(registry, forged)
