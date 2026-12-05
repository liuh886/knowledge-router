"""Unit tests for zero-read Forest source scanner, 4-bucket triage, and ledger cross-reference."""

from __future__ import annotations

import builtins
import hashlib
import json
import os
import sqlite3
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import forest_scan  # noqa: E402
import knowledge_router  # noqa: E402
from forest_intake import MAX_INTAKE_BYTES, ForestIngestLedger  # noqa: E402
from forest_scan import (  # noqa: E402
    DEFAULT_RESEARCH_OFFICE_MIN_BYTES,
    FILE_ATTRIBUTE_OFFLINE,
    FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS,
    FILE_ATTRIBUTE_RECALL_ON_OPEN,
    IO_REPARSE_TAG_MOUNT_POINT,
    IO_REPARSE_TAG_SYMLINK,
    classify_scan_entry,
    format_scan_report,
    scan_sources,
)
from registry import VaultRegistry  # noqa: E402


def _fake_stat_from(
    real_info: os.stat_result,
    *,
    st_size: int | None = None,
    st_mode: int | None = None,
    st_file_attributes: int | None = None,
    st_reparse_tag: int | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        st_mode=real_info.st_mode if st_mode is None else st_mode,
        st_size=real_info.st_size if st_size is None else st_size,
        st_mtime=real_info.st_mtime,
        st_file_attributes=(
            getattr(real_info, "st_file_attributes", 0)
            if st_file_attributes is None
            else st_file_attributes
        ),
        st_reparse_tag=(
            getattr(real_info, "st_reparse_tag", 0)
            if st_reparse_tag is None
            else st_reparse_tag
        ),
    )


class TestClassifyScanEntry:
    @pytest.mark.parametrize("name", ["notes.md", "README.MD", "memo.txt", "page.html", "doc.htm"])
    def test_forest_ready_text_extensions(self, name: str) -> None:
        result = classify_scan_entry(name, 1024)
        assert result["bucket"] == "forest_ready"
        assert result["recommended_action"] == "forest_ingest"

    @pytest.mark.parametrize("ext", [".docx", ".pptx", ".xlsx"])
    def test_office_threshold_boundary(self, ext: str) -> None:
        at_limit = classify_scan_entry(f"deck{ext}", DEFAULT_RESEARCH_OFFICE_MIN_BYTES)
        assert at_limit["bucket"] == "forest_ready"
        assert at_limit["recommended_action"] == "forest_ingest"

        above_limit = classify_scan_entry(f"deck{ext}", DEFAULT_RESEARCH_OFFICE_MIN_BYTES + 1)
        assert above_limit["bucket"] == "research_candidate"
        assert above_limit["reason"] == "large_office_document"
        assert above_limit["recommended_action"] == "research_attach_or_selective_ingest"

    def test_pdf_research_candidate(self) -> None:
        result = classify_scan_entry("paper.PDF", 2048)
        assert result["bucket"] == "research_candidate"
        assert result["reason"] == "pdf_reference_document"
        assert result["recommended_action"] == "research_attach_or_selective_ingest"

    @pytest.mark.parametrize(
        "name",
        ["a.gdoc", "b.gslides", "c.gsheet", "d.gdraw", "e.gform", "f.gmap"],
    )
    def test_cloud_stubs_needs_export(self, name: str) -> None:
        result = classify_scan_entry(name, 180)
        assert result["bucket"] == "needs_export"
        assert result["reason"] == "cloud_workspace_stub"
        assert result["recommended_action"] == "manual_export_from_cloud"

    @pytest.mark.parametrize(
        "name",
        ["old.doc", "draft.wps", "essay.pages", "talk.key", "budget.numbers"],
    )
    def test_legacy_office_needs_export(self, name: str) -> None:
        result = classify_scan_entry(name, 4096)
        assert result["bucket"] == "needs_export"
        assert result["reason"] == "legacy_office_format"
        assert result["recommended_action"] == "manual_convert_to_modern_format"

    def test_office_temp_lock_files_skipped(self) -> None:
        result = classify_scan_entry("~$quarterly_plan.docx", 162)
        assert result["bucket"] == "skip_non_knowledge"
        assert result["reason"] == "office_temp_lock"
        assert result["recommended_action"] == "skip"

    @pytest.mark.parametrize(
        "name",
        [
            "diagram.png",
            "recording.mp4",
            "dataset.parquet",
            "archive.zip",
            "config.json",
            "table.csv",
            "arch.drawio",
            "analysis.ipynb",
            "script.py",
            "Makefile",
        ],
    )
    def test_non_knowledge_extensions_skipped(self, name: str) -> None:
        result = classify_scan_entry(name, 512)
        assert result["bucket"] == "skip_non_knowledge"
        assert result["reason"] == "non_knowledge_or_unsupported_extension"


class TestZeroReadAndCloudSafety:
    def test_strict_zero_read_proof_default_mode(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "inbox"
        (root / "notes").mkdir(parents=True)
        (root / "notes" / "alpha.md").write_text("# Alpha\n", encoding="utf-8")
        (root / "notes" / "slides.pptx").write_bytes(b"PK\x03\x04dummy")
        (root / "notes" / "ref.pdf").write_bytes(b"%PDF-1.7\n")
        (root / "notes" / "cloud.gdoc").write_text("{}", encoding="utf-8")
        (root / "notes" / "legacy.doc").write_bytes(b"legacy")
        (root / "notes" / "~$slides.pptx").write_bytes(b"lock")
        (root / "notes" / "photo.png").write_bytes(b"\x89PNG")

        def _forbid_read(*args: object, **kwargs: object) -> None:
            raise AssertionError("must not read file content")

        monkeypatch.setattr(builtins, "open", _forbid_read)
        monkeypatch.setattr(Path, "read_bytes", _forbid_read)
        monkeypatch.setattr(forest_scan, "secure_read_source_bytes", _forbid_read)

        payload = scan_sources([root])

        assert payload["schema_version"] == 1
        assert payload["scan_mode"] == "metadata_zero_read"
        assert payload["summary"]["total_files"] == 7
        assert payload["summary"]["bucket_counts"] == {
            "forest_ready": 2,
            "research_candidate": 1,
            "needs_export": 2,
            "skip_non_knowledge": 2,
        }
        assert len(payload["items"]) == 5  # skip_non_knowledge omitted by default
        assert all(item["sha256"] is None for item in payload["items"])

    def test_cloud_placeholder_detected_and_never_read_even_with_hash_local(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "cloud_drive"
        root.mkdir()
        local_md = root / "local_ready.md"
        offline_md = root / "offline_stub.md"
        recall_open_md = root / "recall_open.md"
        onedrive_md = root / "onedrive_placeholder.md"
        pdf_file = root / "paper.pdf"
        huge_md = root / "huge.md"

        local_md.write_text("local content", encoding="utf-8")
        offline_md.write_text("cloud offline", encoding="utf-8")
        recall_open_md.write_text("cloud recall open", encoding="utf-8")
        onedrive_md.write_text("cloud reparse placeholder", encoding="utf-8")
        pdf_file.write_bytes(b"%PDF-1.7\n")
        huge_md.write_text("tiny on disk, mocked > MAX_INTAKE_BYTES", encoding="utf-8")

        real_lstat = os.lstat
        offline_norm = os.path.normcase(str(offline_md.resolve()))
        recall_norm = os.path.normcase(str(recall_open_md.resolve()))
        onedrive_norm = os.path.normcase(str(onedrive_md.resolve()))
        huge_norm = os.path.normcase(str(huge_md.resolve()))

        def _mock_lstat(path: str | os.PathLike[str]) -> object:
            info = real_lstat(path)
            norm = os.path.normcase(os.path.abspath(os.fspath(path)))
            if norm == offline_norm:
                return _fake_stat_from(info, st_file_attributes=FILE_ATTRIBUTE_OFFLINE)
            if norm == recall_norm:
                return _fake_stat_from(info, st_file_attributes=FILE_ATTRIBUTE_RECALL_ON_OPEN)
            if norm == onedrive_norm:
                return _fake_stat_from(
                    info,
                    st_file_attributes=0x400 | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS,
                    st_reparse_tag=0x9000101A,
                )
            if norm == huge_norm:
                return _fake_stat_from(info, st_size=MAX_INTAKE_BYTES + 1)
            return info

        real_secure_read = forest_scan.secure_read_source_bytes
        read_names: list[str] = []

        def _guarded_secure_read(parent: Path, name: str) -> bytes:
            read_names.append(name)
            if name != "local_ready.md":
                raise AssertionError(f"must not read non-eligible file: {name}")
            return real_secure_read(parent, name)

        def _forbid_open(*args: object, **kwargs: object) -> None:
            raise AssertionError("must not call builtins.open")

        monkeypatch.setattr(forest_scan.os, "lstat", _mock_lstat)
        monkeypatch.setattr(forest_scan, "secure_read_source_bytes", _guarded_secure_read)
        monkeypatch.setattr(builtins, "open", _forbid_open)
        monkeypatch.setattr(Path, "read_bytes", _forbid_open)

        payload = scan_sources([root], hash_local=True)

        assert payload["scan_mode"] == "metadata_plus_local_hash"
        assert read_names == ["local_ready.md"]
        assert payload["summary"]["cloud_placeholder_count"] == 3
        assert payload["skipped_symlinks"] == 0

        by_name = {item["name"]: item for item in payload["items"]}
        assert by_name["local_ready.md"]["is_cloud_placeholder"] is False
        assert (
            by_name["local_ready.md"]["sha256"]
            == hashlib.sha256(b"local content").hexdigest()
        )
        for placeholder_name in (
            "offline_stub.md",
            "recall_open.md",
            "onedrive_placeholder.md",
        ):
            assert by_name[placeholder_name]["is_cloud_placeholder"] is True
            assert by_name[placeholder_name]["sha256"] is None

        assert by_name["paper.pdf"]["sha256"] is None
        assert by_name["huge.md"]["sha256"] is None

    def test_large_office_file_via_lstat_classifies_as_research_candidate(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "office"
        root.mkdir()
        small_docx = root / "small.docx"
        large_docx = root / "large.docx"
        small_docx.write_bytes(b"small")
        large_docx.write_bytes(b"large")

        real_lstat = os.lstat
        large_norm = os.path.normcase(str(large_docx.resolve()))

        def _mock_lstat(path: str | os.PathLike[str]) -> object:
            info = real_lstat(path)
            if os.path.normcase(os.path.abspath(os.fspath(path))) == large_norm:
                return _fake_stat_from(info, st_size=DEFAULT_RESEARCH_OFFICE_MIN_BYTES + 1024)
            return info

        monkeypatch.setattr(forest_scan.os, "lstat", _mock_lstat)

        payload = scan_sources([root])
        by_name = {item["name"]: item for item in payload["items"]}
        assert by_name["small.docx"]["bucket"] == "forest_ready"
        assert by_name["large.docx"]["bucket"] == "research_candidate"
        assert by_name["large.docx"]["reason"] == "large_office_document"


class TestLedgerCrossReference:
    def test_readonly_scan_does_not_create_missing_ledger_db(self, tmp_path: Path) -> None:
        root = tmp_path / "docs"
        root.mkdir()
        (root / "note.md").write_text("# Note\n", encoding="utf-8")

        missing_db = tmp_path / "state" / "forest_ingest_ledger.sqlite3"
        assert not missing_db.exists()

        payload = scan_sources([root], vault_id="demo_vault", db_path=missing_db)

        assert not missing_db.exists()
        assert not missing_db.parent.exists()
        assert payload["vault"] == "demo_vault"
        assert payload["items"][0]["ledger_status"] == "new"
        assert payload["items"][0]["ledger_match"] is None

    def test_ledger_cross_reference_zero_read_and_hash_local(self, tmp_path: Path) -> None:
        root = tmp_path / "corpus"
        (root / "batch_a").mkdir(parents=True)
        (root / "batch_b").mkdir(parents=True)

        unchanged_path_file = root / "batch_a" / "unchanged.md"
        changed_file = root / "batch_a" / "edited.md"
        moved_exact_file = root / "batch_b" / "moved_copy.md"
        same_name_file = root / "batch_b" / "shared_title.md"
        brand_new_file = root / "batch_b" / "brand_new.md"

        unchanged_bytes = b"# Unchanged\nBody v1\n"
        edited_v1_bytes = b"# Edited\nOld body\n"
        edited_v2_bytes = b"# Edited\nNew updated body\n"
        moved_bytes = b"# Moved\nExact same bytes\n"
        same_name_v1_bytes = b"# Shared\nOld version\n"
        same_name_v2_bytes = b"# Shared\nDifferent version\n"

        unchanged_path_file.write_bytes(unchanged_bytes)
        changed_file.write_bytes(edited_v2_bytes)
        moved_exact_file.write_bytes(moved_bytes)
        same_name_file.write_bytes(same_name_v2_bytes)
        brand_new_file.write_text("# Brand New\n", encoding="utf-8")

        db_path = tmp_path / "ledger_state" / "forest_ingest_ledger.sqlite3"
        ledger = ForestIngestLedger(db_path=db_path)

        # Store with mixed slashes / case on Windows to verify path normalization
        recorded_unchanged_path = str(unchanged_path_file.resolve()).replace("\\", "/")
        if os.name == "nt":
            recorded_unchanged_path = recorded_unchanged_path.upper()

        ledger.record_ingestion(
            "vault_alpha",
            source_sha256=hashlib.sha256(unchanged_bytes).hexdigest(),
            source_name="unchanged.md",
            source_path=recorded_unchanged_path,
            tree="Systems",
            branch="Runtime_Notes",
            status="ingested",
        )
        ledger.record_ingestion(
            "vault_alpha",
            source_sha256=hashlib.sha256(edited_v1_bytes).hexdigest(),
            source_name="edited.md",
            source_path=str(changed_file.resolve()),
            tree="Systems",
            branch="Edited_Branch",
            status="ingested",
        )
        ledger.record_ingestion(
            "vault_alpha",
            source_sha256=hashlib.sha256(moved_bytes).hexdigest(),
            source_name="original_name.md",
            source_path=str(tmp_path / "elsewhere" / "original_name.md"),
            tree="Research",
            branch="Moved_Branch",
            status="ingested",
        )
        ledger.record_ingestion(
            "vault_alpha",
            source_sha256=hashlib.sha256(same_name_v1_bytes).hexdigest(),
            source_name="SHARED_TITLE.MD",
            source_path=str(tmp_path / "elsewhere" / "SHARED_TITLE.MD"),
            tree="Research",
            branch="Shared_Branch",
            status="ingested",
        )

        # 1) Default zero-read mode
        zero_read = scan_sources([root], vault_id="vault_alpha", db_path=db_path)
        zr_by_name = {item["name"]: item for item in zero_read["items"]}
        assert zr_by_name["unchanged.md"]["ledger_status"] == "digested_path"
        assert zr_by_name["unchanged.md"]["ledger_match"]["tree"] == "Systems"
        assert zr_by_name["unchanged.md"]["ledger_match"]["branch"] == "Runtime_Notes"
        assert zr_by_name["edited.md"]["ledger_status"] == "digested_path"
        assert zr_by_name["moved_copy.md"]["ledger_status"] == "new"
        assert zr_by_name["shared_title.md"]["ledger_status"] == "possible_name_match"
        assert zr_by_name["brand_new.md"]["ledger_status"] == "new"
        assert zero_read["summary"]["ledger_counts"] == {
            "new": 2,
            "digested": 2,
            "changed_since_digest": 0,
            "possible_name_match": 1,
        }

        # 2) hash_local=True mode
        hashed = scan_sources([root], vault_id="vault_alpha", db_path=db_path, hash_local=True)
        h_by_name = {item["name"]: item for item in hashed["items"]}
        assert h_by_name["unchanged.md"]["ledger_status"] == "digested_exact_hash"
        assert h_by_name["edited.md"]["ledger_status"] == "changed_since_digest"
        assert h_by_name["edited.md"]["ledger_match"]["branch"] == "Edited_Branch"
        assert h_by_name["moved_copy.md"]["ledger_status"] == "digested_exact_hash"
        assert h_by_name["moved_copy.md"]["ledger_match"]["tree"] == "Research"
        assert h_by_name["moved_copy.md"]["ledger_match"]["branch"] == "Moved_Branch"
        assert h_by_name["shared_title.md"]["ledger_status"] == "possible_name_match"
        assert h_by_name["brand_new.md"]["ledger_status"] == "new"
        assert hashed["summary"]["ledger_counts"] == {
            "new": 1,
            "digested": 2,
            "changed_since_digest": 1,
            "possible_name_match": 1,
        }

        # Folder-level counts reflect changed_since_digest as actionable, not digested
        folders_by_name = {f["folder"]: f for f in hashed["folders"]}
        assert folders_by_name["batch_a"]["digested_count"] == 1
        assert folders_by_name["batch_a"]["new_actionable_count"] == 1
        assert folders_by_name["batch_b"]["digested_count"] == 1
        assert folders_by_name["batch_b"]["new_actionable_count"] == 2


class TestSiblingDuplicateDetection:
    def test_detects_same_size_sibling_copies_only(self, tmp_path: Path) -> None:
        root = tmp_path / "workspace"
        sub = root / "reports"
        other = root / "other"
        sub.mkdir(parents=True)
        other.mkdir(parents=True)

        payload_pdf = b"%PDF-1.7\nsame-bytes-12345"
        (sub / "report.pdf").write_bytes(payload_pdf)
        (sub / "report (1).pdf").write_bytes(payload_pdf)
        (sub / "report (2).pdf").write_bytes(b"%PDF-1.7\ndifferent-size")

        payload_md = b"# Meeting Notes\nAction items\n"
        (sub / "notes.md").write_bytes(payload_md)
        (sub / "notes - Copy.md").write_bytes(payload_md)

        payload_pptx = b"PK\x03\x04deck-content"
        (sub / "deck.pptx").write_bytes(payload_pptx)
        (sub / "deck_copy.pptx").write_bytes(payload_pptx)

        # Zero-byte pair must NOT trigger
        (sub / "empty.txt").write_bytes(b"")
        (sub / "empty (1).txt").write_bytes(b"")

        # Cross-directory pair must NOT trigger
        (other / "report (1).pdf").write_bytes(payload_pdf)

        result = scan_sources([root])
        by_rel = {item["relative_path"]: item for item in result["items"]}

        assert by_rel["reports/report (1).pdf"]["duplicate_copy_of"] == "reports/report.pdf"
        assert by_rel["reports/report.pdf"]["duplicate_copy_of"] is None
        assert by_rel["reports/report (2).pdf"]["duplicate_copy_of"] is None
        assert by_rel["reports/notes - Copy.md"]["duplicate_copy_of"] == "reports/notes.md"
        assert by_rel["reports/deck_copy.pptx"]["duplicate_copy_of"] == "reports/deck.pptx"
        assert by_rel["reports/empty (1).txt"]["duplicate_copy_of"] is None
        assert by_rel["other/report (1).pdf"]["duplicate_copy_of"] is None

        assert result["summary"]["duplicate_copy_hint_count"] == 3
        hint_copies = {h["copy_relative_path"] for h in result["duplicate_copy_hints"]}
        assert hint_copies == {
            "reports/deck_copy.pptx",
            "reports/notes - Copy.md",
            "reports/report (1).pdf",
        }


class TestTraversalControlsAndSecurity:
    def test_folders_exclusions_limits_depth_and_include_skipped(self, tmp_path: Path) -> None:
        root = tmp_path / "campaign"
        (root / "01_Active").mkdir(parents=True)
        (root / "01_Active" / "deep").mkdir()
        (root / "02_ExportOnly").mkdir()
        (root / "03_MediaOnly").mkdir()
        (root / ".git").mkdir()
        (root / "node_modules").mkdir()
        (root / "_资料").mkdir()
        (root / "CustomScratch").mkdir()

        (root / "top_note.md").write_text("root file", encoding="utf-8")
        (root / "01_Active" / "a.md").write_text("a", encoding="utf-8")
        (root / "01_Active" / "b.pdf").write_bytes(b"%PDF")
        (root / "01_Active" / "deep" / "c.md").write_text("deep c", encoding="utf-8")
        (root / "02_ExportOnly" / "legacy.doc").write_bytes(b"doc")
        (root / "03_MediaOnly" / "img1.png").write_bytes(b"png1")
        (root / "03_MediaOnly" / "img2.png").write_bytes(b"png2")
        (root / "03_MediaOnly" / "Makefile").write_text("all:", encoding="utf-8")

        # Inside excluded dirs — must never be scanned
        (root / ".git" / "config.md").write_text("ignored", encoding="utf-8")
        (root / "node_modules" / "pkg.md").write_text("ignored", encoding="utf-8")
        (root / "_资料" / "asset.pdf").write_bytes(b"ignored")
        (root / "CustomScratch" / "temp.md").write_text("ignored", encoding="utf-8")

        full = scan_sources([root], exclude_dirs=["customscratch"])
        assert full["excluded_dirs_hit"] == 4
        assert full["truncated"] is False
        assert full["summary"]["total_files"] == 8
        assert full["summary"]["skipped_by_extension"] == {".png": 2, "<noext>": 1}
        assert len(full["items"]) == 5  # 3 skipped omitted

        folders = {f["folder"]: f for f in full["folders"]}
        assert set(folders.keys()) == {"(root)", "01_Active", "02_ExportOnly", "03_MediaOnly"}
        assert folders["01_Active"]["new_actionable_count"] == 3
        assert (
            folders["01_Active"]["recommended_next_step"]
            == "ingest_forest_ready_then_review_research_candidates"
        )
        assert folders["(root)"]["recommended_next_step"] == "run_forest_ingest_batch"
        assert (
            folders["02_ExportOnly"]["recommended_next_step"]
            == "export_or_convert_legacy_and_cloud_files"
        )
        assert folders["03_MediaOnly"]["recommended_next_step"] == "skip_non_knowledge_only"
        # Highest actionable folder sorted first
        assert full["folders"][0]["folder"] == "01_Active"

        # include_skipped=True exposes skip_non_knowledge entries
        with_skipped = scan_sources([root], exclude_dirs=["CustomScratch"], include_skipped=True)
        assert len(with_skipped["items"]) == 8

        # max_depth=0 scans immediate children of root only
        depth0 = scan_sources([root], max_depth=0)
        assert depth0["summary"]["total_files"] == 1
        assert [i["relative_path"] for i in depth0["items"]] == ["top_note.md"]

        # max_depth=1 scans root + 1 subfolder level, excludes 01_Active/deep/c.md
        depth1 = scan_sources([root], exclude_dirs=["CustomScratch"], max_depth=1)
        rel_paths = {i["relative_path"] for i in depth1["items"]}
        assert "01_Active/a.md" in rel_paths
        assert "01_Active/deep/c.md" not in rel_paths

        # max_files truncation
        capped = scan_sources([root], exclude_dirs=["CustomScratch"], max_files=3)
        assert capped["truncated"] is True
        assert capped["summary"]["total_files"] == 3

        # Exact max_files count should NOT set truncated=True
        exact = scan_sources([root], exclude_dirs=["CustomScratch"], max_files=8)
        assert exact["truncated"] is False
        assert exact["summary"]["total_files"] == 8

        # Report formatter smoke check
        report = format_scan_report(full)
        assert "# Forest Scan Report (metadata_zero_read)" in report
        assert "01_Active" in report

    def test_single_file_root_and_deduplicated_multi_roots(self, tmp_path: Path) -> None:
        root = tmp_path / "single"
        root.mkdir()
        note = root / "only.md"
        note.write_text("# Only\n", encoding="utf-8")

        single_payload = scan_sources([note])
        assert single_payload["summary"]["total_files"] == 1
        assert single_payload["items"][0]["folder"] == "(root)"
        assert single_payload["items"][0]["relative_path"] == "only.md"

        # Passing both directory and a file inside it must deduplicate
        dedup_payload = scan_sources([root, note])
        assert dedup_payload["summary"]["total_files"] == 1

    def test_traversal_skips_symlinks_and_reparse_points(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "links"
        (root / "linked_dir").mkdir(parents=True)
        (root / "linked_dir" / "secret.md").write_text("hidden", encoding="utf-8")
        (root / "normal.md").write_text("normal", encoding="utf-8")
        (root / "fake_symlink.md").write_text("link", encoding="utf-8")

        real_lstat = os.lstat
        linked_dir_norm = os.path.normcase(str((root / "linked_dir").resolve()))
        fake_symlink_norm = os.path.normcase(str((root / "fake_symlink.md").resolve()))

        def _mock_lstat(path: str | os.PathLike[str]) -> object:
            info = real_lstat(path)
            norm = os.path.normcase(os.path.abspath(os.fspath(path)))
            if norm == linked_dir_norm:
                return _fake_stat_from(info, st_file_attributes=0x400)
            if norm == fake_symlink_norm:
                return _fake_stat_from(info, st_mode=stat.S_IFLNK | 0o777)
            return info

        monkeypatch.setattr(forest_scan.os, "lstat", _mock_lstat)

        payload = scan_sources([root])
        assert payload["skipped_symlinks"] == 2
        assert payload["summary"]["total_files"] == 1
        assert [item["name"] for item in payload["items"]] == ["normal.md"]

    def test_fail_closed_on_invalid_missing_url_and_reparse_root(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(ValueError):
            scan_sources([])

        with pytest.raises(ValueError):
            scan_sources(["https://example.com/paper.pdf"])

        with pytest.raises(ValueError):
            scan_sources(["http://localhost:8000/doc.md"])

        with pytest.raises(ValueError):
            scan_sources([r"\\server\share\docs"])

        with pytest.raises(ValueError):
            scan_sources(["../escape"])

        with pytest.raises(FileNotFoundError):
            scan_sources([tmp_path / "does_not_exist"])

        with pytest.raises(ValueError):
            scan_sources([tmp_path], max_files=0)

        with pytest.raises(ValueError):
            scan_sources([tmp_path], max_depth=-1)

        reparse_root = tmp_path / "junction_root"
        reparse_root.mkdir()
        real_lstat = os.lstat
        reparse_norm = os.path.normcase(str(reparse_root.resolve()))

        def _mock_lstat(path: str | os.PathLike[str]) -> object:
            info = real_lstat(path)
            if os.path.normcase(os.path.abspath(os.fspath(path))) == reparse_norm:
                return _fake_stat_from(info, st_file_attributes=0x400)
            return info

        monkeypatch.setattr(forest_scan.os, "lstat", _mock_lstat)
        with pytest.raises(ValueError, match="Linked or reparse"):
            scan_sources([reparse_root])

    def test_onedrive_cloud_reparse_root_ancestor_subfolder_and_hydrated_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        onedrive_root = tmp_path / "OneDrive"
        synced_sub = onedrive_root / "Documents" / "SyncedSub"
        synced_sub.mkdir(parents=True)
        hydrated_md = synced_sub / "hydrated_note.md"
        hydrated_md.write_text("# Hydrated Cloud File\n", encoding="utf-8")

        real_lstat = os.lstat
        root_norm = os.path.normcase(str(onedrive_root.resolve()))
        docs_norm = os.path.normcase(str((onedrive_root / "Documents").resolve()))
        sub_norm = os.path.normcase(str(synced_sub.resolve()))
        hydrated_norm = os.path.normcase(str(hydrated_md.resolve()))

        def _mock_lstat(path: str | os.PathLike[str]) -> object:
            info = real_lstat(path)
            norm = os.path.normcase(os.path.abspath(os.fspath(path)))
            if norm in (root_norm, docs_norm, sub_norm):
                return _fake_stat_from(
                    info,
                    st_file_attributes=0x400,
                    st_reparse_tag=0x9000001A,
                )
            if norm == hydrated_norm:
                return _fake_stat_from(
                    info,
                    st_file_attributes=0x400,
                    st_reparse_tag=0x9000201A,
                )
            return info

        monkeypatch.setattr(forest_scan.os, "lstat", _mock_lstat)

        # Scanning OneDrive root itself (0x400 + IO_REPARSE_TAG_CLOUD) traverses SyncedSub
        # and includes the hydrated cloud file (0x400 + IO_REPARSE_TAG_CLOUD_2).
        payload = scan_sources([onedrive_root])
        assert payload["skipped_symlinks"] == 0
        assert payload["summary"]["total_files"] == 1
        assert payload["summary"]["cloud_placeholder_count"] == 0
        assert payload["items"][0]["relative_path"] == "Documents/SyncedSub/hydrated_note.md"
        assert payload["items"][0]["is_cloud_placeholder"] is False

        # Scanning a nested subfolder under a OneDrive cloud-reparse ancestor also succeeds.
        nested_payload = scan_sources([synced_sub])
        assert nested_payload["skipped_symlinks"] == 0
        assert nested_payload["summary"]["total_files"] == 1
        assert nested_payload["items"][0]["name"] == "hydrated_note.md"

    def test_single_file_cloud_placeholder_root_does_not_call_resolve_on_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cloud_dir = tmp_path / "OneDriveDir"
        cloud_dir.mkdir()
        stub_file = cloud_dir / "cloud_only.md"
        stub_file.write_text("# Cloud Stub\n", encoding="utf-8")

        real_lstat = os.lstat
        real_resolve = Path.resolve
        stub_norm = os.path.normcase(str(stub_file.resolve()))
        resolve_targets: list[str] = []

        def _mock_lstat(path: str | os.PathLike[str]) -> object:
            info = real_lstat(path)
            if os.path.normcase(os.path.abspath(os.fspath(path))) == stub_norm:
                return _fake_stat_from(
                    info,
                    st_file_attributes=0x400 | FILE_ATTRIBUTE_RECALL_ON_OPEN,
                    st_reparse_tag=0x9000001A,
                )
            return info

        def _guarded_resolve(self: Path, strict: bool = False) -> Path:
            norm = os.path.normcase(os.path.abspath(os.fspath(self)))
            resolve_targets.append(norm)
            if norm == stub_norm:
                raise AssertionError("must not call Path.resolve() on a cloud placeholder file")
            return real_resolve(self, strict=strict)

        def _forbid_read(*args: object, **kwargs: object) -> None:
            raise AssertionError("must not read cloud placeholder file")

        monkeypatch.setattr(forest_scan.os, "lstat", _mock_lstat)
        monkeypatch.setattr(Path, "resolve", _guarded_resolve)
        monkeypatch.setattr(builtins, "open", _forbid_read)
        monkeypatch.setattr(Path, "read_bytes", _forbid_read)
        monkeypatch.setattr(forest_scan, "secure_read_source_bytes", _forbid_read)

        payload = scan_sources([stub_file], hash_local=True)
        assert stub_norm not in resolve_targets
        assert payload["summary"]["total_files"] == 1
        assert payload["summary"]["cloud_placeholder_count"] == 1
        assert payload["items"][0]["is_cloud_placeholder"] is True
        assert payload["items"][0]["sha256"] is None

    def test_symlink_mount_point_and_unknown_reparse_tags_still_refused_and_skipped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "mixed_reparse"
        sym_dir = root / "sym_dir"
        mount_dir = root / "mount_dir"
        unknown_dir = root / "unknown_dir"
        for d in (sym_dir, mount_dir, unknown_dir):
            d.mkdir(parents=True)
            (d / "inside.md").write_text("must not enter", encoding="utf-8")
        (root / "safe.md").write_text("safe", encoding="utf-8")

        real_lstat = os.lstat
        sym_norm = os.path.normcase(str(sym_dir.resolve()))
        mount_norm = os.path.normcase(str(mount_dir.resolve()))
        unknown_norm = os.path.normcase(str(unknown_dir.resolve()))

        def _mock_lstat(path: str | os.PathLike[str]) -> object:
            info = real_lstat(path)
            norm = os.path.normcase(os.path.abspath(os.fspath(path)))
            if norm == sym_norm:
                return _fake_stat_from(
                    info,
                    st_file_attributes=0x400,
                    st_reparse_tag=IO_REPARSE_TAG_SYMLINK,
                )
            if norm == mount_norm:
                return _fake_stat_from(
                    info,
                    st_file_attributes=0x400,
                    st_reparse_tag=IO_REPARSE_TAG_MOUNT_POINT,
                )
            if norm == unknown_norm:
                return _fake_stat_from(info, st_file_attributes=0x400, st_reparse_tag=0)
            return info

        monkeypatch.setattr(forest_scan.os, "lstat", _mock_lstat)

        # During traversal, all 3 are skipped and counted in skipped_symlinks.
        payload = scan_sources([root])
        assert payload["skipped_symlinks"] == 3
        assert payload["summary"]["total_files"] == 1
        assert [item["name"] for item in payload["items"]] == ["safe.md"]

        # As roots, all 3 fail closed with ValueError.
        for forbidden_root in (sym_dir, mount_dir, unknown_dir):
            with pytest.raises(ValueError, match="Linked or reparse"):
                scan_sources([forbidden_root])

    def test_duplicate_and_overlapping_roots_deduplicated_without_double_counting(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "dup_root"
        sub = root / "sub"
        (sub / ".git").mkdir(parents=True)
        (sub / "note.md").write_text("# Note\n", encoding="utf-8")
        fake_link = sub / "fake_link.md"
        fake_link.write_text("link", encoding="utf-8")

        real_lstat = os.lstat
        fake_link_norm = os.path.normcase(str(fake_link.resolve()))

        def _mock_lstat(path: str | os.PathLike[str]) -> object:
            info = real_lstat(path)
            if os.path.normcase(os.path.abspath(os.fspath(path))) == fake_link_norm:
                return _fake_stat_from(info, st_mode=stat.S_IFLNK | 0o777)
            return info

        monkeypatch.setattr(forest_scan.os, "lstat", _mock_lstat)

        dup_variant = str(root).upper() if os.name == "nt" else str(root)
        payload = scan_sources([root, dup_variant, sub])
        assert len(payload["roots"]) == 2  # root deduplicated, sub kept as distinct root entry
        assert payload["summary"]["total_files"] == 1
        assert payload["excluded_dirs_hit"] == 1
        assert payload["skipped_symlinks"] == 1

    def test_existing_sqlite_db_without_ingest_records_table(self, tmp_path: Path) -> None:
        root = tmp_path / "notes"
        root.mkdir()
        (root / "doc.md").write_text("# Doc\n", encoding="utf-8")

        empty_db = tmp_path / "empty_ledger.sqlite3"
        conn = sqlite3.connect(str(empty_db))
        conn.execute("CREATE TABLE other_table (id INTEGER PRIMARY KEY)")
        conn.commit()
        conn.close()

        payload = scan_sources([root], vault_id="vault_empty", db_path=empty_db)
        assert payload["summary"]["total_files"] == 1
        assert payload["items"][0]["ledger_status"] == "new"
        assert payload["items"][0]["ledger_match"] is None

    def test_empty_directory_root(self, tmp_path: Path) -> None:
        empty_dir = tmp_path / "empty_folder"
        empty_dir.mkdir()

        payload = scan_sources([empty_dir])
        assert payload["truncated"] is False
        assert payload["summary"]["total_files"] == 0
        assert payload["summary"]["total_bytes"] == 0
        assert payload["folders"] == []
        assert payload["items"] == []
        assert payload["duplicate_copy_hints"] == []

    def test_ads_colon_path_rejected(self, tmp_path: Path) -> None:
        target = tmp_path / "file.md"
        target.write_text("# Target\n", encoding="utf-8")
        with pytest.raises(ValueError, match="Alternate data streams"):
            scan_sources([f"{target}:Zone.Identifier"])


class TestForestScanCLI:
    def test_cli_standalone_scan_without_vault_text_and_json(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        state_root = tmp_path / "empty_state"
        inbox = tmp_path / "inbox"
        (inbox / "Reading").mkdir(parents=True)

        body = b"# Notes\nKey takeaways for Forest\n"
        (inbox / "Reading" / "notes.md").write_bytes(body)
        (inbox / "Reading" / "notes - Copy.md").write_bytes(body)
        (inbox / "Reading" / "slides.docx").write_bytes(b"PK\x03\x04deck")
        (inbox / "Reading" / "paper.pdf").write_bytes(b"%PDF-1.7\n")
        (inbox / "Reading" / "shared.gdoc").write_text("{}", encoding="utf-8")
        (inbox / "Reading" / "legacy.doc").write_bytes(b"legacy")
        (inbox / "Reading" / "diagram.png").write_bytes(b"\x89PNG")

        # Text report mode without --vault and without any attached vault
        rc = knowledge_router.main(["--state-root", str(state_root), "forest", "scan", str(inbox)])
        captured = capsys.readouterr()
        assert rc == 0, captured.err
        assert "# Forest Scan Report (metadata_zero_read)" in captured.out
        assert "- Vault: (none)" in captured.out
        assert "**Reading**" in captured.out
        assert "## Sibling Duplicate Copy Hints" in captured.out
        assert "Reading/notes - Copy.md" in captured.out

        # JSON mode
        rc_json = knowledge_router.main(
            ["--state-root", str(state_root), "forest", "scan", str(inbox), "--json"]
        )
        captured_json = capsys.readouterr()
        assert rc_json == 0, captured_json.err
        payload = json.loads(captured_json.out)
        assert payload["schema_version"] == 1
        assert payload["scan_mode"] == "metadata_zero_read"
        assert payload["vault"] is None
        assert payload["summary"]["total_files"] == 7
        assert payload["summary"]["bucket_counts"] == {
            "forest_ready": 3,
            "research_candidate": 1,
            "needs_export": 2,
            "skip_non_knowledge": 1,
        }
        assert payload["summary"]["duplicate_copy_hint_count"] == 1
        assert len(payload["items"]) == 6  # skip_non_knowledge omitted by default
        assert not state_root.exists()

    def test_cli_vault_aware_scan_with_ledger_record_zero_read_and_hash_local(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        state_root = tmp_path / "state"
        vault = tmp_path / "vault"
        (vault / ".obsidian").mkdir(parents=True)
        (vault / "200_Area" / "Systems").mkdir(parents=True)

        registry = VaultRegistry(state_root)
        config = registry.attach(vault, name="notes", write_policy="append-create")

        inbox = tmp_path / "inbox"
        inbox.mkdir()
        unchanged = inbox / "unchanged.md"
        edited = inbox / "edited.md"
        moved = inbox / "moved_copy.md"
        brand_new = inbox / "brand_new.md"

        unchanged.write_text("# Unchanged\nStable content.\n", encoding="utf-8")
        edited.write_text("# Edited\nVersion 1.\n", encoding="utf-8")
        moved_bytes = b"# Moved\nExact byte match.\n"
        moved.write_bytes(moved_bytes)
        brand_new.write_text("# Brand New\nFresh note.\n", encoding="utf-8")

        # Record unchanged.md, edited.md (v1), and moved_bytes via `forest ledger record`
        for argv in (
            [
                "--state-root",
                str(state_root),
                "forest",
                "ledger",
                "record",
                "--vault",
                "notes",
                "--tree",
                "Systems",
                "--branch",
                "Runtime_Notes",
                "--source",
                str(unchanged),
            ],
            [
                "--state-root",
                str(state_root),
                "forest",
                "ledger",
                "record",
                "--vault",
                "notes",
                "--tree",
                "Systems",
                "--branch",
                "Edited_Notes",
                "--source",
                str(edited),
            ],
            [
                "--state-root",
                str(state_root),
                "forest",
                "ledger",
                "record",
                "--vault",
                "notes",
                "--tree",
                "Systems",
                "--branch",
                "Moved_Notes",
                "--sha256",
                hashlib.sha256(moved_bytes).hexdigest(),
                "--name",
                "original_before_rename.md",
            ],
        ):
            rc = knowledge_router.main(argv)
            captured = capsys.readouterr()
            assert rc == 0, captured.err

        # Mutate edited.md after ledger recording
        edited.write_text("# Edited\nVersion 2 with new findings.\n", encoding="utf-8")

        # 1) Default zero-read mode: path match -> digested_path
        rc_zr = knowledge_router.main(
            [
                "--state-root",
                str(state_root),
                "forest",
                "scan",
                str(inbox),
                "--vault",
                "notes",
                "--json",
            ]
        )
        cap_zr = capsys.readouterr()
        assert rc_zr == 0, cap_zr.err
        zr_payload = json.loads(cap_zr.out)
        assert zr_payload["vault"] == config.id
        assert zr_payload["scan_mode"] == "metadata_zero_read"
        zr_by_name = {item["name"]: item for item in zr_payload["items"]}
        assert zr_by_name["unchanged.md"]["ledger_status"] == "digested_path"
        assert zr_by_name["unchanged.md"]["ledger_match"]["branch"] == "Runtime_Notes"
        assert zr_by_name["edited.md"]["ledger_status"] == "digested_path"
        assert zr_by_name["moved_copy.md"]["ledger_status"] == "new"
        assert zr_by_name["brand_new.md"]["ledger_status"] == "new"

        # 2) --hash-local mode: exact hash & changed_since_digest detected
        rc_hl = knowledge_router.main(
            [
                "--state-root",
                str(state_root),
                "forest",
                "scan",
                str(inbox),
                "--vault",
                "notes",
                "--hash-local",
                "--json",
            ]
        )
        cap_hl = capsys.readouterr()
        assert rc_hl == 0, cap_hl.err
        hl_payload = json.loads(cap_hl.out)
        assert hl_payload["vault"] == config.id
        assert hl_payload["scan_mode"] == "metadata_plus_local_hash"
        hl_by_name = {item["name"]: item for item in hl_payload["items"]}
        assert hl_by_name["unchanged.md"]["ledger_status"] == "digested_exact_hash"
        assert hl_by_name["edited.md"]["ledger_status"] == "changed_since_digest"
        assert hl_by_name["edited.md"]["ledger_match"]["branch"] == "Edited_Notes"
        assert hl_by_name["moved_copy.md"]["ledger_status"] == "digested_exact_hash"
        assert hl_by_name["moved_copy.md"]["ledger_match"]["branch"] == "Moved_Notes"
        assert hl_by_name["brand_new.md"]["ledger_status"] == "new"

    def test_cli_scan_exclude_dir_max_files_max_depth_and_include_skipped(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        state_root = tmp_path / "empty_state"
        root = tmp_path / "corpus"
        (root / "Keep" / "Nested").mkdir(parents=True)
        (root / "Scratch").mkdir()
        (root / "ArchiveTemp").mkdir()

        (root / "top.md").write_text("# Top\n", encoding="utf-8")
        (root / "Keep" / "level1.md").write_text("# L1\n", encoding="utf-8")
        (root / "Keep" / "Nested" / "level2.md").write_text("# L2\n", encoding="utf-8")
        (root / "Keep" / "image.png").write_bytes(b"\x89PNG")
        (root / "Scratch" / "skip1.md").write_text("# Skip 1\n", encoding="utf-8")
        (root / "ArchiveTemp" / "skip2.md").write_text("# Skip 2\n", encoding="utf-8")

        # Repeatable --exclude-dir + --include-skipped
        rc = knowledge_router.main(
            [
                "--state-root",
                str(state_root),
                "forest",
                "scan",
                str(root),
                "--exclude-dir",
                "scratch",
                "--exclude-dir",
                "ARCHIVETEMP",
                "--include-skipped",
                "--json",
            ]
        )
        cap = capsys.readouterr()
        assert rc == 0, cap.err
        data = json.loads(cap.out)
        assert data["excluded_dirs_hit"] == 2
        assert data["summary"]["total_files"] == 4
        names = {item["name"] for item in data["items"]}
        assert names == {"top.md", "level1.md", "level2.md", "image.png"}

        # --max-depth 1 excludes level2.md
        rc_d1 = knowledge_router.main(
            [
                "--state-root",
                str(state_root),
                "forest",
                "scan",
                str(root),
                "--exclude-dir",
                "Scratch",
                "--exclude-dir",
                "ArchiveTemp",
                "--max-depth",
                "1",
                "--json",
            ]
        )
        cap_d1 = capsys.readouterr()
        assert rc_d1 == 0, cap_d1.err
        d1_names = {item["name"] for item in json.loads(cap_d1.out)["items"]}
        assert "level1.md" in d1_names
        assert "level2.md" not in d1_names

        # --max-files 2 sets truncated=True
        rc_cap = knowledge_router.main(
            [
                "--state-root",
                str(state_root),
                "forest",
                "scan",
                str(root),
                "--exclude-dir",
                "Scratch",
                "--exclude-dir",
                "ArchiveTemp",
                "--max-files",
                "2",
                "--json",
            ]
        )
        cap_max = capsys.readouterr()
        assert rc_cap == 0, cap_max.err
        max_data = json.loads(cap_max.out)
        assert max_data["truncated"] is True
        assert max_data["summary"]["total_files"] == 2

    def test_cli_scan_fail_closed_on_missing_path_and_unknown_vault(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        state_root = tmp_path / "empty_state"
        missing = tmp_path / "definitely_missing_dir"

        rc_missing = knowledge_router.main(
            ["--state-root", str(state_root), "forest", "scan", str(missing)]
        )
        cap_missing = capsys.readouterr()
        assert rc_missing != 0
        assert cap_missing.out == ""
        assert "KnowledgeRouter error:" in cap_missing.err

        existing = tmp_path / "existing"
        existing.mkdir()
        (existing / "a.md").write_text("# A\n", encoding="utf-8")
        rc_vault = knowledge_router.main(
            [
                "--state-root",
                str(state_root),
                "forest",
                "scan",
                str(existing),
                "--vault",
                "no_such_vault",
            ]
        )
        cap_vault = capsys.readouterr()
        assert rc_vault != 0
        assert cap_vault.out == ""
        assert "KnowledgeRouter error:" in cap_vault.err

        rc_url = knowledge_router.main(
            ["--state-root", str(state_root), "forest", "scan", "https://example.com/paper.pdf"]
        )
        cap_url = capsys.readouterr()
        assert rc_url != 0
        assert cap_url.out == ""
        assert "KnowledgeRouter error:" in cap_url.err
