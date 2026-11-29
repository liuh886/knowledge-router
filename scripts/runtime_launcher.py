"""Self-contained verified launcher; installed copies are generated from this canonical file."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
import sys

MANIFEST = 'RELEASE.json'


def safe_path(value, *, exists=True):
    raw = str(value)
    if raw.startswith(('\\\\', '//')) or '://' in raw or ':' in raw[2:]:
        raise ValueError('Runtime accepts local paths without ADS/UNC only')
    path = Path(value).expanduser()
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Runtime paths must be absolute without traversal')
    for candidate in reversed([path, *path.parents]):
        if candidate.exists() or candidate.is_symlink():
            info = candidate.lstat()
            if candidate.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError(f'Linked/reparse runtime path refused: {candidate}')
    return path.resolve(strict=exists)


def read_bytes(path):
    path = safe_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        raise ValueError(f'Expected a regular non-hardlinked runtime file: {path}')
    return path.read_bytes()


def fingerprint(version, files):
    return hashlib.sha256(json.dumps({'version': version, 'files': files},
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def verify_release(directory, *, expected=None):
    root = safe_path(directory)
    payload = json.loads(read_bytes(root / MANIFEST))
    if payload.get('schema_version') != 1 or not isinstance(payload.get('files'), dict):
        raise ValueError('Unsupported runtime manifest')
    digest = fingerprint(payload['version'], payload['files'])
    if digest != payload.get('fingerprint') or (expected is not None and digest != expected):
        raise ValueError('Runtime fingerprint mismatch')
    if 'scripts/knowledge_router.py' not in payload['files']:
        raise ValueError('Runtime entrypoint missing from manifest')
    for relative, record in payload['files'].items():
        parts = PurePosixPath(relative)
        if (parts.is_absolute() or '..' in parts.parts or '\\' in relative
                or ':' in relative or not parts.parts or relative == MANIFEST):
            raise ValueError('Unsafe runtime manifest member')
        data = read_bytes(root / relative)
        if len(data) != record['size'] or hashlib.sha256(data).hexdigest() != record['sha256']:
            raise ValueError(f'Runtime file checksum mismatch: {relative}')
    actual = set()
    for item in root.rglob('*'):
        safe_path(item)
        if item.is_file():
            actual.add(item.relative_to(root).as_posix())
    if actual != {*payload['files'], MANIFEST}:
        raise ValueError('Runtime contains missing or unmanaged files (including bytecode)')
    return {**payload, 'release_root': str(root), 'integrity': 'verified'}


def descriptor_path():
    override = os.environ.get('KNOWLEDGE_ROUTER_RUNTIME_DESCRIPTOR')
    return safe_path(override, exists=False) if override else (
        Path.home() / '.codex/skills/knowledge-router/references/local_source.json')


def selected_runtime(path=None):
    descriptor = safe_path(path or descriptor_path())
    config = json.loads(read_bytes(descriptor))
    source = safe_path(config['source_root'], exists=False)
    state = safe_path(config['state_root'], exists=False)
    active = config.get('active_release')
    if active:
        expected = config.get('active_release_fingerprint')
        if not expected:
            raise ValueError('Active runtime has no pinned fingerprint; activate a verified release')
        info = verify_release(active, expected=expected)
        root = Path(info['release_root'])
        info = {key: value for key, value in info.items() if key != 'files'} | {'mode': 'release'}
    else:
        root = source
        info = {'mode': 'source', 'version': None, 'fingerprint': None,
                'release_root': str(root), 'integrity': 'unfrozen_source'}
    entry = root / 'scripts/knowledge_router.py'
    if not entry.is_file():
        raise FileNotFoundError('Selected KnowledgeRouter entrypoint unavailable; no fallback')
    return entry, {**info, 'source_root': str(source), 'state_root': str(state),
                   'descriptor': str(descriptor)}


def launch(path=None, argv=None):
    entry, info = selected_runtime(path)
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ['--runtime-info']:
        print(json.dumps(info, ensure_ascii=False))
        return 0
    os.environ.setdefault('KNOWLEDGE_ROUTER_STATE_ROOT', info['state_root'])
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    return subprocess.run([sys.executable, '-B', str(entry), *args], check=False).returncode


if __name__ == '__main__':
    try:
        local = Path(__file__).resolve().parents[1] / 'references/local_source.json'
        raise SystemExit(launch(os.environ.get('KNOWLEDGE_ROUTER_RUNTIME_DESCRIPTOR') or local))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'KnowledgeRouter runtime refused: {error}', file=sys.stderr)
        raise SystemExit(2)
