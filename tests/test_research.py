"""Research absorption behavior: real provenance, honest assessments, no source mutations."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import research_sources as sources
import research_tools as tools
from runtime_backup import create_source_checkpoint, restore_backup_archive


@pytest.fixture(autouse=True)
def isolate_state(tmp_path, monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))


@pytest.fixture
def corpus(tmp_path):
    original = tmp_path / 'sources'
    original.mkdir()
    note = original / 'paper.md'
    note.write_text('FIRST original condition.\n\nCCfD supports revenue certainty.\nTable 3 limits apply.\n', encoding='utf-8')
    mirror = tmp_path / 'mirror'
    result = sources.mirror_documents([original], mirror)
    assert not result['incomplete']
    return original, note, mirror


def test_mirror_content_hash_not_mtime_or_size(corpus):
    original, note, mirror = corpus
    info = note.stat()
    initial = sources.load_manifest(mirror)['documents'][str(note)]
    note.write_bytes(note.read_bytes().replace(b'FIRST', b'OTHER'))
    os.utime(note, ns=(info.st_atime_ns, info.st_mtime_ns))
    result = sources.mirror_documents([original], mirror)
    updated = sources.load_manifest(mirror)['documents'][str(note)]
    assert result['processed'] == 1
    assert initial['doc_id'] == updated['doc_id']
    assert initial['source_sha256'] != updated['source_sha256']
    assert tools.search_literature('FIRST', mirror)['results'] == []
    assert tools.search_literature('OTHER', mirror)['results']


def test_mirror_reuses_verified_artifact(corpus):
    original, note, mirror = corpus
    result = sources.mirror_documents([original], mirror)
    assert result['processed'] == 0 and result['unchanged'] == 1
    artifact = sources.load_record(mirror, sources.locate_record(mirror, note.name))
    assert artifact['year'] is None and artifact['category'] == 'unknown'


def test_same_bytes_different_sources_are_not_one_identity(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    a, b = source / 'a.md', source / 'b.md'
    a.write_text('same bytes', encoding='utf-8')
    b.write_bytes(a.read_bytes())
    mirror = tmp_path / 'mirror'
    sources.mirror_documents([source], mirror)
    records = list(sources.load_manifest(mirror)['documents'].values())
    assert len({record['doc_id'] for record in records}) == 2
    assert len({record['source_sha256'] for record in records}) == 1


def test_deletion_deactivates_search_but_preserves_historical_evidence(corpus):
    original, note, mirror = corpus
    note.unlink()
    result = sources.mirror_documents([original], mirror)
    assert result['active_documents'] == 0
    assert tools.search_literature('CCfD', mirror)['results'] == []
    assert sources.extract_evidence(mirror, 'paper.md')['source_status'] == 'missing'


def test_changed_source_disclosed_before_refresh(corpus):
    _, note, mirror = corpus
    note.write_text('changed bytes', encoding='utf-8')
    hit = tools.search_literature('CCfD', mirror)['results'][0]
    assert hit['stale'] and hit['source_status'] == 'changed'
    card = sources.extract_evidence(mirror, 'paper.md', keyword='CCfD')
    assert card['stale'] and card['provenance_status'] == 'CHANGED'


def test_mirror_tampering_is_not_empty_search(corpus):
    _, note, mirror = corpus
    record = sources.locate_record(mirror, note.name)
    (mirror / record['artifact_file']).write_text('{}', encoding='utf-8')
    result = tools.search_literature('CCfD', mirror)
    assert result['incomplete'] and result['read_errors']
    with pytest.raises(ValueError, match='checksum'):
        sources.extract_evidence(mirror, note.name)


def test_corrupt_manifest_never_silently_replaced(corpus):
    original, _, mirror = corpus
    (mirror / 'manifest.json').write_text('{broken', encoding='utf-8')
    with pytest.raises(ValueError):
        sources.mirror_documents([original], mirror)
    assert (mirror / 'manifest.json').read_text() == '{broken'


def test_evidence_preserves_first_character_and_unknown_pages(corpus):
    card = sources.extract_evidence(corpus[2], 'paper.md', keyword='original')
    assert card['verbatim_quote'].startswith('FIRST')
    assert card['printed_page'] is None and card['physical_page'] is None
    assert card['relation'] is None
    assert card['line_scope'] == 'source'
    assert card['source_sha256'] == sources.sha(corpus[1].read_bytes())


def test_keyword_window_in_long_paragraph_contains_the_match(tmp_path):
    note = tmp_path / 'long.md'
    note.write_text('prefix ' * 1000 + 'LATEKEYWORD exact evidence', encoding='utf-8')
    mirror = tmp_path / 'mirror'
    sources.mirror_documents([note], mirror)
    card = sources.extract_evidence(mirror, note.name, keyword='LATEKEYWORD', max_chars=200)
    assert 'LATEKEYWORD' in card['verbatim_quote']
    assert card['verbatim_quote'] in note.read_text(encoding='utf-8')


@pytest.mark.parametrize('options', [{'page': 99}, {'keyword': 'DOESNOTEXIST'}, {'locator': '/missing'}])
def test_no_fallback_on_missing_locator(corpus, options):
    with pytest.raises(ValueError, match='no fallback'):
        sources.extract_evidence(corpus[2], 'paper.md', **options)


def test_duplicate_basename_is_ambiguous(tmp_path):
    root = tmp_path / 'sources'
    for name in ['one', 'two']:
        folder = root / name
        folder.mkdir(parents=True)
        (folder / 'same.md').write_text('CCfD source', encoding='utf-8')
    mirror = tmp_path / 'mirror'
    sources.mirror_documents([root], mirror)
    with pytest.raises(ValueError, match='ambiguous'):
        sources.extract_evidence(mirror, 'same.md')


def test_expansion_is_explicit_and_searches_body_not_frontmatter(corpus):
    mirror = corpus[2]
    assert tools.search_literature('差价合约', mirror)['results'] == []
    result = tools.search_literature('差价合约', mirror, terms={'差价合约': ['CCfD']})
    assert result['results'][0]['matched_terms'] == ['CCfD']
    assert tools.search_literature('source_sha256', mirror)['results'] == []


@pytest.mark.parametrize('payload', [[], [{'file': 'qmd://research/a.md'}], {'results': [{'file': 'a.md'}]}])
def test_qmd_array_and_legacy_result_shapes(monkeypatch, payload):
    monkeypatch.setattr(tools, 'run_command', lambda command: json.dumps(payload))
    assert tools.qmd_candidates('term', 'explicit-collection', ['native-qmd']) == (
        payload if isinstance(payload, list) else payload['results'])


def test_qmd_failure_is_disclosed_and_local_evidence_is_retained(corpus, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError('unavailable')
    monkeypatch.setattr(tools, 'qmd_candidates', fail)
    result = tools.search_literature('CCfD', corpus[2], collection='explicit')
    assert result['results'] and result['backend_diagnostics'][0]['fallback'] == 'sqlite-fts'


def test_synthesis_does_not_invent_support_consensus_or_sample_quotes(corpus):
    card = sources.extract_evidence(corpus[2], 'paper.md')
    result = tools.synthesize('Revenue certainty', [card], corpus[2])
    assert result['counts']['UNASSESSED'] == 1
    assert result['counts']['DIRECT_SUPPORT'] == 0
    assert result['document_count'] == 1
    assert tools.synthesize('No inputs', [], corpus[2])['items'] == []
    with pytest.raises(ValueError, match='relation_reason'):
        tools.synthesize('Claim', [{**card, 'relation': 'DIRECT_SUPPORT'}], corpus[2])


def test_synthesis_checks_quote_and_source_basis(corpus):
    card = sources.extract_evidence(corpus[2], 'paper.md')
    assessed = {**card, 'relation': 'INDIRECT_SUPPORT', 'relation_reason': 'Only a bounded mechanism'}
    assert tools.synthesize('Claim', [assessed], corpus[2])['counts']['INDIRECT_SUPPORT'] == 1
    with pytest.raises(ValueError, match='Quotation'):
        tools.synthesize('Claim', [{**assessed, 'verbatim_quote': 'invented quote'}], corpus[2])
    corpus[1].write_text('new source', encoding='utf-8')
    with pytest.raises(ValueError, match='stale'):
        tools.synthesize('Claim', [assessed], corpus[2])


def test_gap_requires_search_scope(corpus):
    gap = {'relation': 'EVIDENCE_GAP', 'relation_reason': 'No observed follow-up data'}
    with pytest.raises(ValueError, match='scope'):
        tools.synthesize('Long term', [gap], corpus[2])
    result = tools.synthesize('Long term', [{**gap, 'search_scope': 'Only this synthetic corpus'}], corpus[2])
    assert result['document_count'] == 0 and result['counts']['EVIDENCE_GAP'] == 1


@pytest.mark.parametrize('bad', ['https://example.com/a.pdf', r'\\server\share\a.md', 'relative.md'])
def test_remote_and_implicit_source_paths_denied(bad):
    with pytest.raises(ValueError):
        sources.local_path(bad)


def test_vault_and_source_output_boundaries(tmp_path):
    vault = tmp_path / 'vault'
    vault.mkdir()
    (vault / '.obsidian').mkdir()
    note = vault / 'note.md'
    note.write_text('original', encoding='utf-8')
    with pytest.raises(ValueError, match='Vault'):
        sources.mirror_documents([note], vault / 'derived')
    with pytest.raises(ValueError, match='separate'):
        sources.mirror_documents([vault], vault / 'nested')
    assert note.read_text() == 'original'


def test_registered_non_obsidian_vault_also_protected(tmp_path):
    vault = tmp_path / 'plain-vault'
    vault.mkdir()
    state = tmp_path / 'state'
    state.mkdir()
    (state / 'registry.json').write_text(json.dumps({'vaults': [{'root': str(vault)}]}))
    with pytest.raises(ValueError, match='registered Vault'):
        sources.external_directory(vault / 'derived', create=True)


def test_limits_are_disclosed(tmp_path):
    original = tmp_path / 'sources'
    original.mkdir()
    for i in range(3):
        (original / f'{i}.md').write_text('keyword', encoding='utf-8')
    result = sources.mirror_documents([original], tmp_path / 'mirror', limit=2)
    assert result['incomplete'] and result['omitted_by_limit'] == 1
    search = tools.search_literature('keyword', tmp_path / 'mirror', limit=1)
    assert search['total_hits'] == 2 and search['omitted_by_limit'] == 1


def test_pdf_physical_page_and_page_label_are_not_printed_page(tmp_path):
    pymupdf = pytest.importorskip('pymupdf')
    source = tmp_path / 'sample.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((50, 50), 'PDFALPHA physical first page')
        doc.new_page().insert_text((50, 50), 'PDFBETA physical second page')
        doc.set_page_labels([{'startpage': 0, 'style': 'D', 'firstpagenum': 12}])
        doc.save(source)
    mirror = tmp_path / 'mirror'
    assert sources.mirror_documents([source], mirror)['processed'] == 1
    card = sources.extract_evidence(mirror, source.name, page=2)
    assert 'PDFBETA' in card['verbatim_quote']
    assert card['physical_page'] == 2 and card['printed_page'] is None
    with pytest.raises(ValueError, match='no fallback'):
        sources.extract_evidence(mirror, source.name, page=13)


def test_blank_pdf_reports_ocr_gap(tmp_path):
    pymupdf = pytest.importorskip('pymupdf')
    source = tmp_path / 'scan.pdf'
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(source)
    result = sources.mirror_documents([source], tmp_path / 'mirror')
    assert result['incomplete'] and result['partial_extractions']
    reused = sources.mirror_documents([source], tmp_path / 'mirror')
    assert reused['incomplete'] and reused['partial_extractions']


def test_ocr_config_uses_local_backend_and_combined_language_config(tmp_path, monkeypatch):
    import base64
    observed = []
    def fake(command):
        observed.extend(command)
        return json.dumps({'result': {'content': 'OCRALPHA'}})
    monkeypatch.setattr(sources, 'run_command', fake)
    assert sources._ocr_image(tmp_path / 'image.png', 'xberg.exe') == 'OCRALPHA'
    config = json.loads(base64.b64decode(observed[observed.index('--config-json-base64') + 1]))
    assert config['ocr'] == {'backend': 'tesseract', 'language': 'eng+chi_sim'}
    assert '--no-config-discovery' in observed and '--ocr-language' not in observed


def test_manuscript_match_never_certifies_support(corpus, monkeypatch, tmp_path):
    manuscript = tmp_path / 'draft.docx'
    manuscript.write_bytes(b'synthetic placeholder; inspection is mocked')
    monkeypatch.setattr(tools, 'inspect_office_doc', lambda *args: [
        {'path': '/body/p[2]', 'text': 'CCfD supports revenue certainty under limited conditions.'}])
    result = tools.verify_manuscript(manuscript, corpus[2])
    assert result['items'][0]['audit_action'] == 'CANDIDATE_UNREVIEWED'
    assert result['support_verified'] is False and result['source_modified'] is False


def test_source_checkpoint_includes_absorbed_templates(tmp_path):
    root = tmp_path / 'skill'
    template = root / 'assets' / 'research' / 'template.md'
    template.parent.mkdir(parents=True)
    template.write_text('Research evidence template', encoding='utf-8')
    archive = create_source_checkpoint(root, tmp_path / 'backups')
    target = tmp_path / 'restore'
    restore_backup_archive(Path(archive['archive']), target)
    assert (target / 'assets/research/template.md').read_text() == template.read_text()


def test_unified_cli_works_without_creating_runtime_state(tmp_path):
    source = tmp_path / 'source.md'
    source.write_text('UNIFIED evidence', encoding='utf-8')
    entry = SCRIPTS / 'knowledge_router.py'
    command = [sys.executable, str(entry), 'research']
    mirror = tmp_path / 'mirror'
    result = subprocess.run([*command, 'mirror', '--sources', str(source), '--mirror-dir', str(mirror)],
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr
    search = subprocess.run([*command, 'search', 'UNIFIED', '--mirror-dir', str(mirror)],
                            capture_output=True, text=True, encoding='utf-8')
    assert search.returncode == 0 and json.loads(search.stdout)['total_hits'] == 1
    assert not (tmp_path / 'state').exists()


@pytest.mark.skipif(not shutil.which('officecli'), reason='Optional OfficeCLI native integration')
@pytest.mark.parametrize('extension', ['docx', 'pptx', 'xlsx'])
def test_real_officecli_json_inspection_and_source_hash(tmp_path, extension):
    file = tmp_path / f'sample.{extension}'
    executable = shutil.which('officecli')
    def office(*args):
        return sources.run_command([executable, *map(str, args)])
    office('create', file)
    if extension == 'docx':
        office('add', file, '/body', '--type', 'paragraph', '--prop', 'text=OFFICEALPHA evidence')
    elif extension == 'pptx':
        office('add', file, '/', '--type', 'slide')
        office('add', file, '/slide[1]', '--type', 'shape', '--prop', 'text=OFFICEALPHA evidence')
    else:
        office('set', file, '/Sheet1/A1', '--prop', 'value=OFFICEALPHA evidence')
    before = file.read_bytes()
    nodes = sources.inspect_office_doc(file)
    assert any('OFFICEALPHA' in node['text'] for node in nodes)
    assert all(node['path'].startswith('/') for node in nodes)
    result = sources.mirror_documents([file], tmp_path / 'mirror')
    assert not result['errors'], result
    assert tools.search_literature('OFFICEALPHA', tmp_path / 'mirror')['results']
    assert file.read_bytes() == before
