"""Content-addressed local release construction, verified selection and reversible activation."""
from __future__ import annotations

import os
from pathlib import Path
import sys

MANIFEST = 'RELEASE.json'
DIRECTORIES = {'scripts', 'tests', 'references', 'docs', 'assets', 'integrations'}
ROOT_FILES = {'README.md', 'SKILL.md', 'DESIGN.md', 'TASKS.md', 'EVALUATE.md',
              'pyproject.toml', 'LICENSE'}
SUFFIXES = {'.py', '.md', '.json', '.ps1'}


def verify_release(directory, *, expected=None):
    from runtime_launcher import verify_release as _verify_release
    return _verify_release(directory, expected=expected)


def source_files(source):
    from runtime_launcher import read_bytes, safe_path
    result = {}
    for name in sorted(ROOT_FILES):
        if (source / name).is_file():
            result[name] = read_bytes(source / name)
    for name in sorted(DIRECTORIES):
        directory = source / name
        if not directory.exists():
            continue
        safe_path(directory)
        for base, dirs, files in os.walk(directory, followlinks=False):
            dirs[:] = [name for name in dirs if name != '__pycache__' and not name.startswith('.')]
            for child in dirs:
                safe_path(Path(base) / child)
            for file in sorted(files):
                path = Path(base) / file
                if path.suffix in SUFFIXES:
                    result[path.relative_to(source).as_posix()] = read_bytes(path)
    if 'scripts/knowledge_router.py' not in result or 'pyproject.toml' not in result:
        raise ValueError('Source root must contain the Router entrypoint and pyproject.toml')
    return dict(sorted(result.items()))


def _records(files):
    import hashlib
    return {name: {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
            for name, data in files.items()}


def build_release(source_root, release_root):
    from datetime import UTC, datetime
    import json
    import shutil
    import tempfile
    import tomllib
    from registry import FileLock
    from research_sources import external_directory
    from runtime_launcher import fingerprint, safe_path
    source = safe_path(source_root)
    target = safe_path(release_root, exists=False)
    if source == target or source in target.parents or target in source.parents:
        raise ValueError('Release store and editable source trees must be separate')
    target = external_directory(target, create=True)
    with FileLock(target / '.release-build.lock', timeout=120):
        files = source_files(source)
        version = tomllib.loads(files['pyproject.toml'].decode('utf-8'))['project']['version']
        if not isinstance(version, str) or not version or any(c not in '0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.-+' for c in version):
            raise ValueError('Unsafe release version')
        records = _records(files)
        digest = fingerprint(version, records)
        destination = target / f'{version}-{digest[:20]}'
        if destination.exists():
            return verify_release(destination, expected=digest)
        staging = Path(tempfile.mkdtemp(prefix='.build-', dir=target))
        try:
            for name, data in files.items():
                path = staging / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('xb') as stream:
                    stream.write(data)
            manifest = {'schema_version': 1, 'version': version, 'fingerprint': digest,
                        'source_root': str(source), 'built_at': datetime.now(UTC).isoformat(),
                        'files': records}
            (staging / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                           encoding='utf-8')
            if _records(source_files(source)) != records:
                raise RuntimeError('Editable source changed during release construction; retry')
            verify_release(staging, expected=digest)
            os.replace(staging, destination)
            return verify_release(destination, expected=digest)
        finally:
            if staging.exists():
                resolved = safe_path(staging)
                if resolved.parent != target or not resolved.name.startswith('.build-'):
                    raise ValueError('Refusing cleanup outside the verified staging directory')
                shutil.rmtree(resolved)


def activate_release(release, descriptor=None):
    from datetime import UTC, datetime
    import json
    from registry import FileLock, atomic_json_write
    from runtime_launcher import descriptor_path, read_bytes, safe_path
    descriptor = safe_path(descriptor or descriptor_path())
    candidate = verify_release(release)
    with FileLock(descriptor.with_suffix('.runtime.lock')):
        config = json.loads(read_bytes(descriptor))
        # Check the preserved bindings without creating/changing any Router state.
        safe_path(config['source_root'])
        safe_path(config['state_root'], exists=False)
        if (config.get('active_release') != candidate['release_root']
                or config.get('active_release_fingerprint') != candidate['fingerprint']):
            if config.get('active_release'):
                try:
                    previous = verify_release(config['active_release'],
                                              expected=config.get('active_release_fingerprint'))
                except (OSError, ValueError, KeyError, TypeError) as error:
                    config['rejected_release'] = {'path': config['active_release'], 'reason': str(error)}
                else:
                    config['previous_release'] = previous['release_root']
                    config['previous_release_fingerprint'] = previous['fingerprint']
            verify_release(release, expected=candidate['fingerprint'])
            config['active_release'] = candidate['release_root']
            config['active_release_fingerprint'] = candidate['fingerprint']
            config['runtime_updated_at'] = datetime.now(UTC).isoformat()
            atomic_json_write(descriptor, config)
    return {'status': 'activated', 'version': candidate['version'],
            'fingerprint': candidate['fingerprint'], 'release_root': candidate['release_root'],
            'descriptor': str(descriptor)}


def rollback_release(descriptor=None):
    from datetime import UTC, datetime
    import json
    from registry import FileLock, atomic_json_write
    from runtime_launcher import descriptor_path, read_bytes, safe_path
    descriptor = safe_path(descriptor or descriptor_path())
    with FileLock(descriptor.with_suffix('.runtime.lock')):
        config = json.loads(read_bytes(descriptor))
        if not config.get('previous_release') or not config.get('previous_release_fingerprint'):
            raise ValueError('No verified previous release recorded')
        previous = verify_release(config['previous_release'],
                                  expected=config['previous_release_fingerprint'])
        try:
            current = verify_release(config['active_release'],
                                     expected=config['active_release_fingerprint'])
        except (OSError, ValueError, KeyError, TypeError) as error:
            config['rejected_release'] = {'path': config.get('active_release'), 'reason': str(error)}
            current = None
        config.update({'active_release': previous['release_root'],
                       'active_release_fingerprint': previous['fingerprint'],
                       'runtime_updated_at': datetime.now(UTC).isoformat()})
        if current:
            config['previous_release'] = current['release_root']
            config['previous_release_fingerprint'] = current['fingerprint']
        else:
            config.pop('previous_release', None)
            config.pop('previous_release_fingerprint', None)
        atomic_json_write(descriptor, config)
    return {'status': 'rolled_back', 'fingerprint': previous['fingerprint'],
            'release_root': previous['release_root'], 'version': previous['version']}


def runtime_info(entry):
    import tomllib
    from runtime_launcher import fingerprint
    root = Path(entry).resolve().parent.parent
    if (root / MANIFEST).is_file():
        result = verify_release(root)
        return {key: result[key] for key in ('version', 'fingerprint', 'release_root', 'integrity')} | {'mode': 'release'}
    files = source_files(root)
    version = tomllib.loads(files['pyproject.toml'].decode('utf-8'))['project']['version']
    return {'mode': 'source', 'version': version, 'fingerprint': fingerprint(version, _records(files)),
            'release_root': str(root), 'integrity': 'unfrozen_source'}


def install_launcher(entry, descriptor=None):
    """Publish a generated self-contained bootstrap; subsequent selection is descriptor-only."""
    import hashlib
    from registry import atomic_text_write
    from research_sources import external_directory
    from runtime_launcher import descriptor_path, read_bytes, safe_path, selected_runtime
    entry = safe_path(entry, exists=False)
    descriptor = safe_path(descriptor or descriptor_path())
    if entry.parent.parent / 'references/local_source.json' != descriptor:
        raise ValueError('Launcher and descriptor must share the same installation root')
    external_directory(entry.parent)
    selected_runtime(descriptor)
    content = read_bytes(Path(__file__).resolve().with_name('runtime_launcher.py'))
    atomic_text_write(entry, content.decode('utf-8'))
    return {'status': 'launcher_installed', 'entry': str(entry),
            'sha256': hashlib.sha256(content).hexdigest(), 'descriptor': str(descriptor)}


def dispatch_packaged(entry, *, packaged=False):
    """Console scripts use the same descriptor as shell/bridge; direct source remains explicit."""
    if packaged and not os.environ.get('KNOWLEDGE_ROUTER_SOURCE_MODE'):
        from runtime_launcher import descriptor_path, selected_runtime
        descriptor = descriptor_path()
        if descriptor.is_file():
            selected, info = selected_runtime(descriptor)
            if info['mode'] == 'release' and selected.resolve() != Path(entry).resolve():
                import subprocess
                os.environ.setdefault('KNOWLEDGE_ROUTER_STATE_ROOT', info['state_root'])
                os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
                return subprocess.run([sys.executable, '-B', str(selected), *sys.argv[1:]],
                                      check=False).returncode
    root = Path(entry).resolve().parent.parent
    if (root / MANIFEST).is_file():
        verify_release(root)
        sys.dont_write_bytecode = True
    if sys.argv[1:] == ['--runtime-info']:
        import json
        print(json.dumps(runtime_info(entry), ensure_ascii=False))
        return 0
    return None


def add_runtime_commands(sub):
    parser = sub.add_parser('runtime', help='Build, verify, activate and roll back frozen local runtimes')
    commands = parser.add_subparsers(dest='runtime_command', required=True)
    build = commands.add_parser('build')
    build.add_argument('--source-root', type=Path, required=True)
    build.add_argument('--release-root', type=Path, required=True)
    verify = commands.add_parser('verify')
    verify.add_argument('release', type=Path)
    activate = commands.add_parser('activate')
    activate.add_argument('release', type=Path)
    install = commands.add_parser('install-launcher')
    install.add_argument('--entry', type=Path, required=True)
    for command in (activate, install, commands.add_parser('rollback'), commands.add_parser('status')):
        command.add_argument('--descriptor', type=Path)
    for command in commands.choices.values():
        command.add_argument('--json', action='store_true')


def run_runtime_command(args):
    import json
    operation = args.runtime_command
    if operation == 'build':
        result = build_release(args.source_root, args.release_root)
    elif operation == 'verify':
        result = verify_release(args.release)
    elif operation == 'activate':
        result = activate_release(args.release, args.descriptor)
    elif operation == 'install-launcher':
        result = install_launcher(args.entry, args.descriptor)
    elif operation == 'rollback':
        result = rollback_release(args.descriptor)
    else:
        from runtime_launcher import selected_runtime
        _, result = selected_runtime(args.descriptor)
    # File manifests can be explicitly inspected through RELEASE.json.
    payload = {k: v for k, v in result.items() if k != 'files'}
    if getattr(args, 'compact', False):
        print(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    add_runtime_commands(parser.add_subparsers(dest='command', required=True))
    try:
        raise SystemExit(run_runtime_command(parser.parse_args()))
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f'Runtime operation failed: {error}', file=sys.stderr)
        raise SystemExit(2)
