"""Frozen runtime isolation, integrity refusal, atomic activation and rollback with real retrieval."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))
from runtime_release import (
    activate_release, build_release, install_launcher, rollback_release, source_files, verify_release,
)
from runtime_launcher import fingerprint


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))
    source = tmp_path / 'source'
    for name, content in source_files(REPO).items():
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    installed = tmp_path / 'installed'
    entry = installed / 'scripts' / 'knowledge_router.py'
    entry.parent.mkdir(parents=True)
    entry.write_bytes((REPO / 'scripts/runtime_launcher.py').read_bytes())
    descriptor = installed / 'references' / 'local_source.json'
    descriptor.parent.mkdir()
    descriptor.write_text(json.dumps({'source_root': str(source),
        'state_root': str(tmp_path / 'state'), 'vault': 'preserved', 'custom': {'x': 1}}))
    monkeypatch.setenv('KNOWLEDGE_ROUTER_RUNTIME_DESCRIPTOR', str(descriptor))
    return source, tmp_path / 'releases', descriptor, entry


def invoke(entry, *args, env=None):
    result = subprocess.run([sys.executable, '-B', str(entry), *map(str, args)],
        capture_output=True, text=True, encoding='utf-8', env=env, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_source_edits_do_not_change_active_runtime_and_rollback_can_search(runtime, tmp_path):
    source, store, descriptor, entry = runtime
    first = build_release(source, store)
    activate_release(first['release_root'], descriptor)
    vault = tmp_path / 'vault'
    vault.mkdir()
    (vault / 'note.md').write_text('# Original\nISOLATEDTARGET evidence.\n', encoding='utf-8')
    invoke(entry, 'attach', vault, '--name', 'isolated', '--json')
    before = (tmp_path / 'state' / 'registry.json').read_bytes()
    (source / 'README.md').write_text('Second release', encoding='utf-8')
    second = build_release(source, store)
    assert first['fingerprint'] != second['fingerprint']
    activate_release(second['release_root'], descriptor)
    (source / 'scripts/knowledge_router.py').write_text('raise RuntimeError("editable source broken")')
    assert invoke(entry, '--runtime-info')['fingerprint'] == second['fingerprint']
    assert 'files' not in invoke(entry, '--runtime-info')
    assert invoke(entry, 'search', 'ISOLATEDTARGET', '--vault', 'isolated', '--json')[0]['stale'] is False
    rollback_release(descriptor)
    assert invoke(entry, '--runtime-info')['fingerprint'] == first['fingerprint']
    assert invoke(entry, 'search', 'ISOLATEDTARGET', '--vault', 'isolated', '--json')
    activate_release(second['release_root'], descriptor)
    assert (tmp_path / 'state' / 'registry.json').read_bytes() == before
    config = json.loads(descriptor.read_text())
    assert config['source_root'] == str(source)
    assert config['custom'] == {'x': 1} and config['vault'] == 'preserved'


def test_corrupt_active_release_fails_closed_and_can_roll_back(runtime):
    source, store, descriptor, entry = runtime
    first = build_release(source, store)
    activate_release(first['release_root'], descriptor)
    (source / 'README.md').write_text('second')
    second = build_release(source, store)
    activate_release(second['release_root'], descriptor)
    (Path(second['release_root']) / 'scripts/knowledge_router.py').write_text('print("untrusted")')
    result = subprocess.run([sys.executable, '-B', str(entry), '--help'],
                            capture_output=True, text=True)
    assert result.returncode == 2 and 'checksum' in result.stderr
    assert 'untrusted' not in result.stdout
    rollback_release(descriptor)
    assert invoke(entry, '--runtime-info')['fingerprint'] == first['fingerprint']


def test_unmanaged_code_is_rejected_and_invalid_activation_preserves_pointer(runtime):
    source, store, descriptor, entry = runtime
    release = build_release(source, store)
    activate_release(release['release_root'], descriptor)
    assert install_launcher(entry, descriptor)['status'] == 'launcher_installed'
    before = descriptor.read_bytes()
    (Path(release['release_root']) / 'scripts/injected.py').write_text('raise RuntimeError()')
    with pytest.raises(ValueError, match='unmanaged'):
        activate_release(release['release_root'], descriptor)
    assert descriptor.read_bytes() == before


def test_pointer_publication_failure_keeps_previous_selection(runtime, monkeypatch):
    import registry
    source, store, descriptor, _ = runtime
    release = build_release(source, store)
    before = descriptor.read_bytes()
    def fail(*args, **kwargs):
        raise OSError('simulated descriptor failure')
    monkeypatch.setattr(registry, 'atomic_json_write', fail)
    with pytest.raises(OSError, match='simulated'):
        activate_release(release['release_root'], descriptor)
    assert descriptor.read_bytes() == before


def test_source_change_during_build_is_not_published(runtime, monkeypatch):
    import runtime_release
    source, store, _, _ = runtime
    real = runtime_release.source_files
    count = 0
    def change(root):
        nonlocal count
        count += 1
        if count == 2:
            (root / 'README.md').write_text('concurrent source edit')
        return real(root)
    monkeypatch.setattr(runtime_release, 'source_files', change)
    with pytest.raises(RuntimeError, match='changed during'):
        build_release(source, store)
    assert not list(store.glob('*/RELEASE.json'))


def test_bootstrap_bridge_console_and_shell_report_same_fingerprint(runtime, monkeypatch):
    source, store, descriptor, entry = runtime
    release = build_release(source, store)
    activate_release(release['release_root'], descriptor)
    expected = release['fingerprint']
    monkeypatch.setenv('KNOWLEDGE_ROUTER_ENTRYPOINT', str(entry))
    assert invoke(entry, '--runtime-info')['fingerprint'] == expected
    bridge = REPO / 'integrations/ductor/knowledge_router.py'
    assert invoke(bridge, '--runtime-info')['fingerprint'] == expected
    env = os.environ.copy()
    env.pop('KNOWLEDGE_ROUTER_SOURCE_MODE', None)
    console = subprocess.run([sys.executable, '-B', '-m', 'knowledge_router', '--runtime-info'],
        capture_output=True, text=True, encoding='utf-8', env=env, timeout=60)
    assert console.returncode == 0, console.stderr
    assert json.loads(console.stdout)['fingerprint'] == expected
    if shutil.which('pwsh'):
        script = str(REPO / 'integrations/powershell/knowledge-capture.ps1').replace("'", "''")
        shell = subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-Command',
            f". '{script}'; kr --runtime-info"], capture_output=True, text=True, encoding='utf-8',
            env=env, timeout=60)
        assert shell.returncode == 0, shell.stderr
        assert json.loads(shell.stdout)['fingerprint'] == expected


def test_release_build_is_reusable_and_corrupt_existing_release_is_not_blessed(runtime):
    source, store, _, _ = runtime
    release = build_release(source, store)
    assert build_release(source, store)['fingerprint'] == release['fingerprint']
    (Path(release['release_root']) / 'README.md').write_text('corrupt')
    with pytest.raises(ValueError, match='checksum'):
        verify_release(release['release_root'])


@pytest.mark.parametrize('member', ['../outside.py', '/outside.py', 'C:/outside.py'])
def test_manifest_cannot_redirect_reads_outside_release(runtime, member):
    source, store, _, _ = runtime
    release = build_release(source, store)
    path = Path(release['release_root']) / 'RELEASE.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    manifest['files'][member] = {'size': 0, 'sha256': '0' * 64}
    manifest['fingerprint'] = fingerprint(manifest['version'], manifest['files'])
    path.write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(ValueError, match='Unsafe runtime manifest'):
        verify_release(release['release_root'])


def test_same_bytes_hardlinked_runtime_member_is_refused(runtime, tmp_path):
    source, store, _, _ = runtime
    release = build_release(source, store)
    member = Path(release['release_root']) / 'README.md'
    external = tmp_path / 'external.md'
    external.write_bytes(member.read_bytes())
    member.unlink()
    os.link(external, member)
    with pytest.raises(ValueError, match='non-hardlinked'):
        verify_release(release['release_root'])


def test_reactivation_repairs_stale_descriptor_fingerprint(runtime):
    source, store, descriptor, entry = runtime
    release = build_release(source, store)
    activate_release(release['release_root'], descriptor)
    config = json.loads(descriptor.read_text())
    config['active_release_fingerprint'] = '0' * 64
    descriptor.write_text(json.dumps(config))
    activate_release(release['release_root'], descriptor)
    assert invoke(entry, '--runtime-info')['fingerprint'] == release['fingerprint']


def test_application_error_exit_codes_survive_every_forwarding_layer(runtime, monkeypatch):
    source, store, descriptor, entry = runtime
    release = build_release(source, store)
    activate_release(release['release_root'], descriptor)
    monkeypatch.setenv('KNOWLEDGE_ROUTER_ENTRYPOINT', str(entry))
    failed = ['search', 'MISSING_EVIDENCE', '--vault', 'unknown-vault', '--json']
    commands = [
        [sys.executable, '-B', str(entry), *failed],
        [sys.executable, '-B', '-m', 'knowledge_router', *failed],
        [sys.executable, '-B', str(REPO / 'integrations/ductor/knowledge_router.py'), *failed],
    ]
    if shutil.which('kr'):
        commands.append([shutil.which('kr'), *failed])
    if shutil.which('pwsh'):
        script = str(REPO / 'integrations/powershell/knowledge-capture.ps1').replace("'", "''")
        commands.append(['pwsh', '-NoProfile', '-NonInteractive', '-Command',
            f". '{script}'; kr search MISSING_EVIDENCE --vault unknown-vault --json; exit $LASTEXITCODE"])
    for command in commands:
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=60)
        assert result.returncode == 2, (command, result.stdout, result.stderr)
        assert 'KnowledgeRouter error' in result.stderr
