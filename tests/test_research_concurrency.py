"""Cross-process library publication serialization, including repair and interruption."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from research_index import EvidenceCatalog
from research_sources import mirror_documents

WORKER = '''
import json,sys,time
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import research_sources as s
from research_index import sync_index
source,mirror,marker,release=map(Path,sys.argv[2:6])
operation=sys.argv[6]
original=s.parse_document
def pause(*args,**kwargs):
    marker.write_text('locked')
    deadline=time.monotonic()+30
    while not release.exists():
        if time.monotonic()>deadline:raise RuntimeError('coordination timeout')
        time.sleep(.02)
    return original(*args,**kwargs)
s.parse_document=pause
result=sync_index(mirror,rebuild=True) if operation=='index' else s.mirror_documents([source],mirror)
print(json.dumps(result))
'''


def wait_marker(marker, process):
    deadline = time.monotonic() + 15
    while not marker.exists():
        assert process.poll() is None, process.communicate()
        assert time.monotonic() < deadline, 'Writer never acquired the library lock'
        time.sleep(.02)


@pytest.mark.parametrize('second_operation', ['mirror', 'index'])
def test_mirror_and_index_share_one_cross_process_lock(tmp_path, monkeypatch, second_operation):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))
    files = [tmp_path / name for name in ['seed.md', 'a.md', 'b.md']]
    for file in files:
        file.write_text(file.stem + ' evidence', encoding='utf-8')
    mirror = tmp_path / 'mirror'
    mirror_documents([files[0]], mirror)
    marker = tmp_path / 'first-locked'
    other_marker = tmp_path / 'second-locked'
    release = tmp_path / 'release'
    prefix = [sys.executable, '-c', WORKER, str(Path(__file__).resolve().parents[1] / 'scripts')]
    first = subprocess.Popen([*prefix, str(files[1]), str(mirror), str(marker), str(release), 'mirror'],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    second = None
    try:
        wait_marker(marker, first)
        second = subprocess.Popen([*prefix, str(files[2]), str(mirror), str(other_marker),
                                   str(release), second_operation],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(.35)
        assert second.poll() is None, 'Second publisher bypassed the lock'
        assert not other_marker.exists(), 'Second publisher parsed before owning the lock'
        release.write_text('continue')
        for process in (first, second):
            output, errors = process.communicate(timeout=35)
            assert process.returncode == 0, errors
            assert not json.loads(output).get('incomplete', False)
        with EvidenceCatalog(mirror) as catalog:
            assert catalog.status()['indexed_documents'] == (3 if second_operation == 'mirror' else 2)
        assert all(file.read_text() == file.stem + ' evidence' for file in files)
    finally:
        release.touch(exist_ok=True)
        for process in (first, second):
            if process is not None and process.poll() is None:
                process.kill()
                process.communicate()


def test_lock_is_released_after_publisher_process_dies(tmp_path, monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ROUTER_STATE_ROOT', str(tmp_path / 'state'))
    source = tmp_path / 'a.md'
    source.write_text('original evidence', encoding='utf-8')
    mirror = tmp_path / 'mirror'
    marker = tmp_path / 'locked'
    process = subprocess.Popen([sys.executable, '-c', WORKER,
        str(Path(__file__).resolve().parents[1] / 'scripts'), str(source), str(mirror),
        str(marker), str(tmp_path / 'release'), 'mirror'], env=os.environ.copy(),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_marker(marker, process)
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate()
    assert mirror_documents([source], mirror)['processed'] == 1
