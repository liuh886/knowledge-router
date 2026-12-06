"""Regression tests for mixed CJK+English FTS retrieval, FTS perf, and research atomicity."""

# ruff: noqa: E402

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import fts_indexer as indexer
import research_sources as sources


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="")


@pytest.fixture
def mixed_vault(tmp_path: Path) -> tuple[Path, Path]:
    vault = tmp_path / "vault"
    _write(
        vault / "notes" / "rag_vector_both.md",
        "# 架构笔记\n本文总结 RAG 与向量检索系统的召回与重排实践。\n",
    )
    _write(
        vault / "notes" / "rag_only.md",
        "# RAG Overview\nRAG pipeline architecture and prompt templates.\n",
    )
    _write(
        vault / "notes" / "vector_only.md",
        "# 向量检索指南\n纯中文向量检索与倒排索引优化方法。\n",
    )
    _write(
        vault / "notes" / "org_change.md",
        "# 组织变革复盘\n跨部门协同与组织变革中的治理实践记录。\n",
    )
    _write(
        vault / "notes" / "python_perf_both.md",
        "# 后端调优记录\n通过分析热点函数完成 Python 性能优化与内存压缩。\n",
    )
    _write(
        vault / "notes" / "python_only.md",
        "# Python 入门\nPython 基础语法、虚拟环境与包管理说明。\n",
    )
    _write(
        vault / "notes" / "ml_chinese.md",
        "# 机器学习笔记\n监督学习、梯度下降与特征工程基础概念。\n",
    )
    index_path = tmp_path / "state" / "index.db"
    indexer.build_or_sync_index(vault, index_path)
    return vault, index_path


def test_mixed_rag_vector_ranks_dual_script_strictly_first(mixed_vault: tuple[Path, Path]) -> None:
    vault, index_path = mixed_vault
    results = indexer.search_index(index_path, "RAG 向量检索", limit=5, vault_root=vault)
    paths = [hit["path"] for hit in results]
    assert "notes/rag_vector_both.md" in paths
    assert paths[0] == "notes/rag_vector_both.md"
    assert results[0]["score"] > results[1]["score"]
    # Both single-script fallbacks are also discoverable below the dual-script hit.
    assert "notes/rag_only.md" in paths[1:]
    assert "notes/vector_only.md" in paths[1:]
    assert all(not hit["stale"] and hit["source_status"] == "current" for hit in results)


def test_mixed_unknown_english_token_still_recalls_cjk_note(mixed_vault: tuple[Path, Path]) -> None:
    vault, index_path = mixed_vault
    results = indexer.search_index(index_path, "ZZZTestToken 组织变革", limit=5, vault_root=vault)
    assert results
    assert results[0]["path"] == "notes/org_change.md"
    assert results[0]["source_status"] == "current"


def test_mixed_python_perf_ranks_dual_script_above_python_title_match(
    mixed_vault: tuple[Path, Path],
) -> None:
    vault, index_path = mixed_vault
    results = indexer.search_index(index_path, "Python 性能优化", limit=5, vault_root=vault)
    paths = [hit["path"] for hit in results]
    assert paths[0] == "notes/python_perf_both.md"
    assert "notes/python_only.md" in paths[1:]
    assert results[0]["score"] > results[1]["score"]


def test_mixed_two_char_cjk_ranks_dual_script_first(mixed_vault: tuple[Path, Path]) -> None:
    vault, index_path = mixed_vault
    results = indexer.search_index(index_path, "RAG 检索", limit=5, vault_root=vault)
    assert results
    assert results[0]["path"] == "notes/rag_vector_both.md"


def test_concept_alias_cjk_query_recalls_cjk_only_note(mixed_vault: tuple[Path, Path]) -> None:
    vault, index_path = mixed_vault
    results = indexer.search_index(index_path, "机器学习", limit=5, vault_root=vault)
    assert results
    assert results[0]["path"] == "notes/ml_chinese.md"


def test_mixed_abstention_still_returns_empty(mixed_vault: tuple[Path, Path]) -> None:
    vault, index_path = mixed_vault
    results = indexer.search_index(
        index_path, "ZZZNoSuchToken 不存在的紫色量子香蕉协议", limit=5, vault_root=vault
    )
    assert results == []


def test_sibling_freshness_reuses_parent_and_detects_stale_and_missing(
    mixed_vault: tuple[Path, Path],
) -> None:
    vault, index_path = mixed_vault
    (vault / "notes" / "rag_only.md").write_text("# RAG Overview\nModified!\n", encoding="utf-8")
    (vault / "notes" / "vector_only.md").unlink()
    results = indexer.search_index(index_path, "RAG 向量检索", limit=5, vault_root=vault)
    by_path = {hit["path"]: hit for hit in results}
    assert by_path["notes/rag_vector_both.md"]["source_status"] == "current"
    assert by_path["notes/rag_vector_both.md"]["stale"] is False
    assert by_path["notes/rag_only.md"]["source_status"] == "changed"
    assert by_path["notes/rag_only.md"]["stale"] is True
    assert by_path["notes/vector_only.md"]["source_status"] == "missing"
    assert by_path["notes/vector_only.md"]["stale"] is True


def test_generation_from_pairs_already_sorted_matches_unsorted() -> None:
    pairs = [("b/note.md", "b" * 64), ("a/note.md", "a" * 64), ("中文/笔记.md", "c" * 64)]
    expected = indexer._generation_from_pairs(pairs)
    sorted_pairs = sorted(pairs)
    assert indexer._generation_from_pairs(sorted_pairs, already_sorted=True) == expected


def test_fts_indexer_lazy_imports_concurrent_futures() -> None:
    code = (
        f"import sys; sys.path.insert(0, {str(SCRIPT_DIR)!r}); "
        "import fts_indexer; "
        "assert 'concurrent.futures' not in sys.modules"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_research_manifest_atomic_write_fsyncs_and_cleans_up_temp_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KNOWLEDGE_ROUTER_STATE_ROOT", str(tmp_path / "state"))
    src_dir = tmp_path / "sources"
    src_dir.mkdir()
    doc = src_dir / "paper.md"
    doc.write_text("# Paper\nInitial evidence.\n", encoding="utf-8")
    mirror = tmp_path / "mirror"

    fsync_calls: list[int] = []
    real_fsync = os.fsync

    def spy_fsync(fd: int) -> None:
        fsync_calls.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(sources.os, "fsync", spy_fsync)
    result = sources.mirror_documents([src_dir], mirror)
    assert result["processed"] == 1
    assert len(fsync_calls) >= 1
    original_manifest = (mirror / "manifest.json").read_bytes()
    assert list(mirror.glob("*.tmp")) == []

    # Force os.replace to fail on next mirror update and verify temp cleanup + intact manifest.
    doc.write_text("# Paper\nUpdated evidence.\n", encoding="utf-8")
    real_replace = os.replace

    def fail_manifest_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        if Path(dst).name == "manifest.json":
            raise OSError("simulated atomic replace failure")
        real_replace(src, dst)

    monkeypatch.setattr(sources.os, "replace", fail_manifest_replace)
    with pytest.raises(OSError, match="simulated atomic replace failure"):
        sources.mirror_documents([src_dir], mirror)

    assert (mirror / "manifest.json").read_bytes() == original_manifest
    assert list(mirror.glob("*.tmp")) == []


def test_local_path_rejects_broken_reparse_point_via_lstat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Broken Windows directory junctions return False for exists() and is_symlink()."""
    broken_junction = tmp_path / "broken_junction"
    target_under_junction = broken_junction / "nested.md"
    # Note: broken_junction does not exist via stat, so Path.exists() is False and
    # Path.is_symlink() is False — simulating a dangling NTFS mount point/junction.
    real_lstat = os.lstat

    def fake_lstat(path: str | os.PathLike[str]) -> object:
        if Path(path) == broken_junction:
            return SimpleNamespace(
                st_mode=stat.S_IFDIR | 0o755,
                st_file_attributes=0x400,  # FILE_ATTRIBUTE_REPARSE_POINT
            )
        return real_lstat(path)

    monkeypatch.setattr(sources.os, "lstat", fake_lstat)
    with pytest.raises(ValueError, match="Linked/reparse research paths are refused"):
        sources.local_path(target_under_junction, exists=False)
    with pytest.raises(ValueError, match="Linked/reparse research paths are refused"):
        sources.local_path(broken_junction, exists=False)


def test_local_path_rejects_real_broken_symlink_or_junction(tmp_path: Path) -> None:
    missing_target = tmp_path / "vanished_dir"
    missing_target.mkdir()
    link = tmp_path / "dangling_link"
    created = False
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(missing_target)],
            capture_output=True,
            text=True,
            check=False,
        )
        created = proc.returncode == 0
    else:
        try:
            link.symlink_to(missing_target, target_is_directory=True)
            created = True
        except OSError:
            created = False
    if not created:
        pytest.skip("Unable to create directory junction or symlink in this environment")
    missing_target.rmdir()
    try:
        with pytest.raises(ValueError, match="Linked/reparse research paths are refused"):
            sources.local_path(link / "paper.md", exists=False)
        with pytest.raises(ValueError, match="Linked/reparse research paths are refused"):
            sources.local_path(link, exists=False)
    finally:
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True, check=False)
        elif link.is_symlink():
            link.unlink()
