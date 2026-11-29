"""Tests for persistent research library registry management and default CLI resolution."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from registry import VaultRegistry


@pytest.fixture
def state_root(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    return root


def test_attach_and_list_research_library(state_root, tmp_path):
    registry = VaultRegistry(state_root)
    mirror = tmp_path / "mirror"
    source = tmp_path / "source"
    source.mkdir()

    config = registry.attach_research(
        mirror,
        name="climate",
        sources=[source],
        default_backend="sqlite",
        collection="test-col",
    )
    assert config.name == "climate"
    assert config.mirror_dir == str(mirror.resolve())
    assert config.sources == [str(source.resolve())]
    assert config.default_backend == "sqlite"
    assert config.collection == "test-col"
    assert mirror.is_dir()

    libraries = registry.list_research()
    assert len(libraries) == 1
    assert libraries[0].name == "climate"
    assert libraries[0].id == config.id


def test_attach_duplicate_name_denied(state_root, tmp_path):
    registry = VaultRegistry(state_root)
    mirror1 = tmp_path / "mirror1"
    mirror2 = tmp_path / "mirror2"

    registry.attach_research(mirror1, name="same_name")
    with pytest.raises(ValueError, match="already used"):
        registry.attach_research(mirror2, name="same_name")


def test_attach_updates_existing_library(state_root, tmp_path):
    registry = VaultRegistry(state_root)
    mirror = tmp_path / "mirror"
    source1 = tmp_path / "s1"
    source2 = tmp_path / "s2"
    source1.mkdir()
    source2.mkdir()

    first = registry.attach_research(mirror, name="initial", sources=[source1])
    second = registry.attach_research(mirror, name="updated", sources=[source2])

    assert first.id == second.id
    assert second.name == "updated"
    assert second.sources == [str(source2.resolve())]
    assert len(registry.list_research()) == 1


def test_resolve_single_default_library(state_root, tmp_path):
    registry = VaultRegistry(state_root)
    mirror = tmp_path / "mirror"
    config = registry.attach_research(mirror, name="single")

    resolved = registry.resolve_research()
    assert resolved.id == config.id


def test_resolve_multiple_libraries(state_root, tmp_path):
    registry = VaultRegistry(state_root)
    lib1 = registry.attach_research(tmp_path / "m1", name="Alpha")
    lib2 = registry.attach_research(tmp_path / "m2", name="Beta")

    # Omission with multiple raises KeyError
    with pytest.raises(KeyError, match="Multiple research libraries"):
        registry.resolve_research()

    # Case-insensitive resolution
    assert registry.resolve_research("alpha").id == lib1.id
    assert registry.resolve_research("BETA").id == lib2.id
    # ID resolution
    assert registry.resolve_research(lib1.id).id == lib1.id
    # Path resolution
    assert registry.resolve_research(str(tmp_path / "m1")).id == lib1.id

    with pytest.raises(KeyError, match="Unknown research library"):
        registry.resolve_research("Nonexistent")


def test_vaults_and_research_libraries_coexist(state_root, tmp_path):
    registry = VaultRegistry(state_root)
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    mirror_dir = tmp_path / "mirror"

    # Attach vault
    vault_cfg = registry.attach(vault_dir, name="my_vault")
    # Attach research library
    registry.attach_research(mirror_dir, name="my_research")

    # Verify both are preserved in file
    data = json.loads((state_root / "registry.json").read_text(encoding="utf-8"))
    assert len(data["vaults"]) == 1
    assert len(data["research_libraries"]) == 1
    assert data["vaults"][0]["name"] == "my_vault"
    assert data["research_libraries"][0]["name"] == "my_research"

    # Update vault and check research library is not lost
    registry.update_index(vault_cfg.id, filename="idx.db", generation="gen1")
    reloaded_data = json.loads((state_root / "registry.json").read_text(encoding="utf-8"))
    assert len(reloaded_data["vaults"]) == 1
    assert len(reloaded_data["research_libraries"]) == 1
    assert reloaded_data["vaults"][0]["active_index"] == "idx.db"
    assert reloaded_data["research_libraries"][0]["name"] == "my_research"


def test_cli_attach_and_parameterless_search(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    source_dir = tmp_path / "sources"
    source_dir.mkdir()
    (source_dir / "paper.md").write_text("AUTORESEARCH evidence citation.", encoding="utf-8")
    mirror_dir = tmp_path / "mirror"

    entry = SCRIPTS / "knowledge_router.py"
    cmd = [sys.executable, str(entry), "--state-root", str(state), "research"]

    # 1. Attach library with default sources
    res_attach = subprocess.run(
        [*cmd, "attach", str(mirror_dir), "--name", "quicklib", "--sources", str(source_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res_attach.returncode == 0, res_attach.stderr
    attach_data = json.loads(res_attach.stdout)
    assert attach_data["name"] == "quicklib"

    # 2. List libraries
    res_list = subprocess.run([*cmd, "list"], capture_output=True, text=True, encoding="utf-8")
    assert res_list.returncode == 0
    assert len(json.loads(res_list.stdout)["libraries"]) == 1

    # 3. Mirror without --sources or --mirror-dir (auto-resolves from library!)
    res_mirror = subprocess.run([*cmd, "mirror"], capture_output=True, text=True, encoding="utf-8")
    assert res_mirror.returncode == 0, res_mirror.stderr
    assert json.loads(res_mirror.stdout)["processed"] == 1

    # 4. Search without --mirror-dir
    res_search = subprocess.run([*cmd, "search", "AUTORESEARCH"], capture_output=True, text=True, encoding="utf-8")
    assert res_search.returncode == 0, res_search.stderr
    search_data = json.loads(res_search.stdout)
    assert search_data["total_hits"] == 1
    chunk_id = search_data["results"][0]["chunk_id"]

    # 5. Extract without --mirror-dir
    res_extract = subprocess.run([*cmd, "extract", chunk_id], capture_output=True, text=True, encoding="utf-8")
    assert res_extract.returncode == 0, res_extract.stderr
    extract_data = json.loads(res_extract.stdout)
    assert "AUTORESEARCH" in extract_data["verbatim_quote"]
