"""Zero-read local source scanner, 4-bucket triage classifier, and ledger cross-referencer.

Stdlib-only (Python 3.11+). By default, inspects filesystem metadata via ``os.lstat`` ONLY
without opening or reading any file content, making it safe to scan large local folders and
cloud-synced directories (e.g. OneDrive / Google Drive Files On-Demand) without triggering
cloud hydration.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
from collections import Counter
from collections.abc import Sequence
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from forest_intake import MAX_INTAKE_BYTES, ForestIngestLedger
from secure_io import SecureParent, is_reparse, secure_read_source_bytes

DEFAULT_SCAN_MAX_FILES = 2000
DEFAULT_RESEARCH_OFFICE_MIN_BYTES = 5 * 1024 * 1024

FOREST_TEXT_EXTENSIONS = frozenset({".md", ".txt", ".html", ".htm"})
FOREST_OFFICE_EXTENSIONS = frozenset({".docx", ".pptx", ".xlsx"})
RESEARCH_PDF_EXTENSIONS = frozenset({".pdf"})
NEEDS_EXPORT_CLOUD_EXTENSIONS = frozenset(
    {".gdoc", ".gslides", ".gsheet", ".gdraw", ".gform", ".gmap"}
)
NEEDS_EXPORT_LEGACY_EXTENSIONS = frozenset({".doc", ".wps", ".pages", ".key", ".numbers"})

DEFAULT_EXCLUDE_DIRS_FOLDED = frozenset(
    {
        ".git",
        ".obsidian",
        ".trash",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".claude",
        ".worktrees",
        "_资料",
        "_archived",
        "_迁移验收",
        ".knowledge_router",
    }
)

FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
CLOUD_PLACEHOLDER_ATTR_MASK = (
    FILE_ATTRIBUTE_OFFLINE
    | FILE_ATTRIBUTE_RECALL_ON_OPEN
    | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
)

BUCKET_ORDER = (
    "forest_ready",
    "research_candidate",
    "needs_export",
    "skip_non_knowledge",
)

IO_REPARSE_TAG_SYMLINK = getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)
IO_REPARSE_TAG_MOUNT_POINT = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][\w+.-]*://")
_COPY_STEM_SUFFIX_RE = re.compile(
    r"^(?P<base>.+?)"
    r"(?:"
    r"\s+\(\d+\)"
    r"|\s*-\s*copy(?:\s*\(\d+\))?"
    r"|\s+copy(?:\s+\d+|\s*\(\d+\))?"
    r"|_copy(?:[_\s]*\d+|\s*\(\d+\))?"
    r"|\s*-\s*副本(?:\s*\(\d+\))?"
    r")$",
    re.IGNORECASE,
)


def is_cloud_placeholder(info: os.stat_result) -> bool:
    """Return True if Windows stat attributes indicate an unhydrated cloud placeholder."""
    return bool(getattr(info, "st_file_attributes", 0) & CLOUD_PLACEHOLDER_ATTR_MASK)


def _is_cloud_reparse_tag(tag: int) -> bool:
    """Return True for Windows Cloud Files filter reparse tags (IO_REPARSE_TAG_CLOUD..CLOUD_F)."""
    return (tag & ~0x0000F000) == 0x9000001A


def _is_unsafe_link_or_reparse(info: os.stat_result) -> bool:
    """Return True for symlinks, junctions/mount points, or unknown/non-cloud reparse points."""
    reparse_tag = int(getattr(info, "st_reparse_tag", 0) or 0)
    if stat.S_ISLNK(info.st_mode) or reparse_tag in (
        IO_REPARSE_TAG_SYMLINK,
        IO_REPARSE_TAG_MOUNT_POINT,
    ):
        return True
    if not is_reparse(info):
        return False
    if (
        stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)
    ) and _is_cloud_reparse_tag(reparse_tag):
        return False
    if stat.S_ISREG(info.st_mode) and is_cloud_placeholder(info):
        return False
    return True


def _normalize_path_key(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _resolve_scan_root(source_path: str | Path) -> tuple[Path, bool]:
    """Validate and resolve a safe local file or directory root; fail-closed on links/URLs.

    Returns ``(resolved_path, is_dir)``.
    """
    raw = str(source_path).strip()
    if not raw:
        raise ValueError("Scan path cannot be empty")
    if _URL_SCHEME_RE.match(raw) or raw.startswith(("\\\\", "//")):
        raise ValueError("Scan accepts local paths only, not URLs or UNC paths")

    candidate = Path(raw)
    if ".." in candidate.parts:
        raise ValueError(f"Path traversal is not allowed in scan path: {raw!r}")

    ads_tail = raw[2:] if os.name == "nt" and len(raw) >= 2 and raw[1] == ":" else raw
    if ":" in ads_tail:
        raise ValueError(f"Alternate data streams / invalid colons are not allowed: {raw!r}")

    expanded = candidate.expanduser().absolute()
    try:
        root_info = os.lstat(expanded)
    except FileNotFoundError:
        raise FileNotFoundError(f"Scan path not found: {source_path}") from None

    has_cloud_reparse_ancestor = False
    for part in reversed([expanded, *expanded.parents]):
        try:
            part_info = os.lstat(part)
        except OSError:
            continue
        if _is_unsafe_link_or_reparse(part_info):
            raise ValueError(f"Linked or reparse scan paths are refused: {part}")
        if part != expanded and is_reparse(part_info):
            has_cloud_reparse_ancestor = True

    if not (stat.S_ISREG(root_info.st_mode) or stat.S_ISDIR(root_info.st_mode)):
        raise ValueError(f"Scan path must be a regular file or directory: {expanded}")

    is_dir = stat.S_ISDIR(root_info.st_mode)
    if not is_dir and (is_cloud_placeholder(root_info) or is_reparse(root_info)):
        if has_cloud_reparse_ancestor:
            resolved = Path(os.path.abspath(expanded))
        else:
            resolved = expanded.parent.resolve(strict=True) / expanded.name
    else:
        resolved = expanded.resolve(strict=True)
    return resolved, is_dir


def classify_scan_entry(
    name: str,
    size_bytes: int,
    *,
    research_office_min_bytes: int = DEFAULT_RESEARCH_OFFICE_MIN_BYTES,
) -> dict[str, str]:
    """Classify one filename and byte size into the 4-bucket Forest/Research triage taxonomy."""
    ext = Path(name).suffix.lower()

    if name.startswith("~$"):
        return {
            "bucket": "skip_non_knowledge",
            "reason": "office_temp_lock",
            "recommended_action": "skip",
            "extension": ext,
        }

    if ext in FOREST_TEXT_EXTENSIONS:
        return {
            "bucket": "forest_ready",
            "reason": "text_or_markup_knowledge_source",
            "recommended_action": "forest_ingest",
            "extension": ext,
        }

    if ext in FOREST_OFFICE_EXTENSIONS:
        if size_bytes <= research_office_min_bytes:
            return {
                "bucket": "forest_ready",
                "reason": "office_document_within_forest_threshold",
                "recommended_action": "forest_ingest",
                "extension": ext,
            }
        return {
            "bucket": "research_candidate",
            "reason": "large_office_document",
            "recommended_action": "research_attach_or_selective_ingest",
            "extension": ext,
        }

    if ext in RESEARCH_PDF_EXTENSIONS:
        return {
            "bucket": "research_candidate",
            "reason": "pdf_reference_document",
            "recommended_action": "research_attach_or_selective_ingest",
            "extension": ext,
        }

    if ext in NEEDS_EXPORT_CLOUD_EXTENSIONS:
        return {
            "bucket": "needs_export",
            "reason": "cloud_workspace_stub",
            "recommended_action": "manual_export_from_cloud",
            "extension": ext,
        }

    if ext in NEEDS_EXPORT_LEGACY_EXTENSIONS:
        return {
            "bucket": "needs_export",
            "reason": "legacy_office_format",
            "recommended_action": "manual_convert_to_modern_format",
            "extension": ext,
        }

    return {
        "bucket": "skip_non_knowledge",
        "reason": "non_knowledge_or_unsupported_extension",
        "recommended_action": "skip",
        "extension": ext,
    }


def _load_ledger_index(
    vault_id: str | None,
    *,
    db_path: Path | str | None = None,
    state_root: Path | str | None = None,
    vault_root: Path | str | None = None,
) -> dict[str, dict[str, list[dict[str, str]]]]:
    """Load existing ingest ledger records for ``vault_id`` strictly read-only.

    Never creates a SQLite database file if it does not already exist.
    """
    empty: dict[str, dict[str, list[dict[str, str]]]] = {
        "by_sha256": {},
        "by_norm_path": {},
        "by_name_folded": {},
    }
    if not vault_id:
        return empty

    ledger = ForestIngestLedger(db_path=db_path, state_root=state_root, vault_root=vault_root)
    if not ledger.db_path.is_file():
        return empty

    ro_uri = f"{ledger.db_path.as_uri()}?mode=ro"
    with closing(sqlite3.connect(ro_uri, uri=True, timeout=30.0)) as conn:
        conn.row_factory = sqlite3.Row
        table_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ingest_records'"
        ).fetchone()
        if not table_exists:
            return empty

        rows = conn.execute(
            """
            SELECT source_sha256, source_name, source_path, tree, branch, status, updated_at
            FROM ingest_records
            WHERE vault_id = ?
            ORDER BY updated_at DESC, id DESC
            """,
            (vault_id,),
        ).fetchall()

    by_sha256: dict[str, list[dict[str, str]]] = {}
    by_norm_path: dict[str, list[dict[str, str]]] = {}
    by_name_folded: dict[str, list[dict[str, str]]] = {}

    for row in rows:
        summary = {
            "tree": str(row["tree"]),
            "branch": str(row["branch"]),
            "status": str(row["status"]),
            "updated_at": str(row["updated_at"]),
        }
        sha = str(row["source_sha256"] or "").strip().lower()
        if sha:
            by_sha256.setdefault(sha, []).append(summary)

        raw_path = str(row["source_path"] or "").strip()
        if raw_path:
            by_norm_path.setdefault(_normalize_path_key(raw_path), []).append(summary)

        raw_name = str(row["source_name"] or "").strip()
        if raw_name:
            by_name_folded.setdefault(raw_name.casefold(), []).append(summary)

    return {
        "by_sha256": by_sha256,
        "by_norm_path": by_norm_path,
        "by_name_folded": by_name_folded,
    }


def _hash_local_file(path: Path) -> str:
    """Hash a verified local regular file via race-resistant secure I/O."""
    if path.name.startswith("."):
        with SecureParent(path.parent, path.name, allow_hidden=True) as parent:
            data = parent.read_bytes(allow_hardlinks=True)
    else:
        data = secure_read_source_bytes(path.parent, path.name)
    return hashlib.sha256(data).hexdigest()


def _match_ledger(
    file_path: Path,
    *,
    sha256: str | None,
    ledger_index: dict[str, dict[str, list[dict[str, str]]]],
) -> tuple[str, dict[str, str] | None, list[dict[str, str]]]:
    """Cross-reference one entry against the preloaded read-only ledger index."""
    norm_path = _normalize_path_key(file_path)
    name_key = file_path.name.casefold()

    by_sha = ledger_index["by_sha256"]
    by_path = ledger_index["by_norm_path"]
    by_name = ledger_index["by_name_folded"]

    if sha256 is not None:
        sha_matches = by_sha.get(sha256.lower())
        if sha_matches:
            return "digested_exact_hash", sha_matches[0], list(sha_matches)
        path_matches = by_path.get(norm_path)
        if path_matches:
            return "changed_since_digest", path_matches[0], list(path_matches)
        name_matches = by_name.get(name_key)
        if name_matches:
            return "possible_name_match", name_matches[0], list(name_matches)
        return "new", None, []

    path_matches = by_path.get(norm_path)
    if path_matches:
        return "digested_path", path_matches[0], list(path_matches)
    name_matches = by_name.get(name_key)
    if name_matches:
        return "possible_name_match", name_matches[0], list(name_matches)
    return "new", None, []


def _annotate_sibling_duplicates(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect zero-read sibling duplicate copy pairs in the same directory with equal size > 0."""
    groups: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for entry in entries:
        size_bytes = int(entry["size_bytes"])
        if size_bytes <= 0:
            continue
        parent_key = _normalize_path_key(Path(entry["path"]).parent)
        ext_key = str(entry["extension"]).lower()
        groups.setdefault((parent_key, ext_key, size_bytes), []).append(entry)

    hints: list[dict[str, Any]] = []
    for group in groups.values():
        if len(group) < 2:
            continue
        by_stem_folded: dict[str, dict[str, Any]] = {}
        for item in group:
            stem_key = Path(item["name"]).stem.casefold()
            by_stem_folded.setdefault(stem_key, item)

        for item in group:
            stem = Path(item["name"]).stem
            candidate_stem = stem
            matched_original: dict[str, Any] | None = None
            while True:
                match = _COPY_STEM_SUFFIX_RE.match(candidate_stem)
                if not match:
                    break
                base_stem = match.group("base").strip()
                if not base_stem:
                    break
                original = by_stem_folded.get(base_stem.casefold())
                if original is not None and original["path"] != item["path"]:
                    matched_original = original
                    break
                candidate_stem = base_stem

            if matched_original is not None:
                item["duplicate_copy_of"] = matched_original["relative_path"]
                hints.append(
                    {
                        "copy_path": item["path"],
                        "copy_relative_path": item["relative_path"],
                        "original_path": matched_original["path"],
                        "original_relative_path": matched_original["relative_path"],
                        "size_bytes": item["size_bytes"],
                        "bucket": item["bucket"],
                    }
                )

    hints.sort(key=lambda h: (h["copy_relative_path"].casefold(), h["copy_path"].casefold()))
    return hints


def _folder_next_step(
    *,
    new_forest: int,
    new_research: int,
    needs_export: int,
    digested_count: int,
) -> str:
    if new_forest > 0 and new_research > 0:
        return "ingest_forest_ready_then_review_research_candidates"
    if new_forest > 0:
        return "run_forest_ingest_batch"
    if new_research > 0:
        return "review_research_candidates_or_attach"
    if needs_export > 0:
        return "export_or_convert_legacy_and_cloud_files"
    if digested_count > 0:
        return "already_digested_no_action_needed"
    return "skip_non_knowledge_only"


def _empty_bucket_counts() -> dict[str, int]:
    return {bucket: 0 for bucket in BUCKET_ORDER}


def scan_sources(
    paths: Sequence[str | Path],
    *,
    vault_id: str | None = None,
    exclude_dirs: Sequence[str] = (),
    max_files: int = DEFAULT_SCAN_MAX_FILES,
    max_depth: int | None = None,
    hash_local: bool = False,
    include_skipped: bool = False,
    research_office_min_bytes: int = DEFAULT_RESEARCH_OFFICE_MIN_BYTES,
    db_path: Path | str | None = None,
    state_root: Path | str | None = None,
    vault_root: Path | str | None = None,
) -> dict[str, Any]:
    """Scan local files/folders via metadata-only ``os.lstat`` and triage into 4 buckets."""
    if (
        isinstance(paths, (str, bytes, Path))
        or not isinstance(paths, Sequence)
        or not paths
    ):
        raise ValueError("paths must be a non-empty sequence of local file or directory paths")
    if type(max_files) is not int or max_files < 1:
        raise ValueError("max_files must be a positive integer")
    if max_depth is not None and (type(max_depth) is not int or max_depth < 0):
        raise ValueError("max_depth must be None or a non-negative integer")
    if type(research_office_min_bytes) is not int or research_office_min_bytes < 0:
        raise ValueError("research_office_min_bytes must be a non-negative integer")

    resolved_roots_with_kind: list[tuple[Path, bool]] = []
    seen_root_keys: set[str] = set()
    for raw_path in paths:
        resolved_root, is_dir = _resolve_scan_root(raw_path)
        root_key = _normalize_path_key(resolved_root)
        if root_key in seen_root_keys:
            continue
        seen_root_keys.add(root_key)
        resolved_roots_with_kind.append((resolved_root, is_dir))
    resolved_roots = [root for root, _ in resolved_roots_with_kind]

    normalized_vault_id = (
        vault_id.strip() if isinstance(vault_id, str) and vault_id.strip() else None
    )
    ledger_index = _load_ledger_index(
        normalized_vault_id,
        db_path=db_path,
        state_root=state_root,
        vault_root=vault_root,
    )

    excluded_folded = DEFAULT_EXCLUDE_DIRS_FOLDED | {
        str(d).strip().casefold() for d in exclude_dirs if str(d).strip()
    }

    all_entries: list[dict[str, Any]] = []
    seen_file_keys: set[str] = set()
    seen_dir_keys: set[str] = set()
    truncated = False
    skipped_symlinks = 0
    excluded_dirs_hit = 0

    def _record_file(
        file_path: Path,
        info: os.stat_result,
        *,
        root_path: Path,
        root_is_dir: bool,
    ) -> bool:
        nonlocal truncated
        file_key = _normalize_path_key(file_path)
        if file_key in seen_file_keys:
            return True
        if len(all_entries) >= max_files:
            truncated = True
            return False
        seen_file_keys.add(file_key)

        size_bytes = int(info.st_size)
        cloud_placeholder = is_cloud_placeholder(info)
        classification = classify_scan_entry(
            file_path.name,
            size_bytes,
            research_office_min_bytes=research_office_min_bytes,
        )
        bucket = classification["bucket"]

        sha256: str | None = None
        if (
            hash_local
            and bucket == "forest_ready"
            and not cloud_placeholder
            and size_bytes <= MAX_INTAKE_BYTES
        ):
            try:
                sha256 = _hash_local_file(file_path)
            except (OSError, ValueError):
                sha256 = None

        ledger_status, ledger_match, ledger_matches = _match_ledger(
            file_path,
            sha256=sha256,
            ledger_index=ledger_index,
        )

        if root_is_dir:
            rel_parts = file_path.relative_to(root_path).parts
            rel_posix = "/".join(rel_parts)
            if len(rel_parts) == 1:
                folder = "(root)"
                folder_path = str(root_path)
            else:
                folder = rel_parts[0]
                folder_path = str(root_path / rel_parts[0])
        else:
            rel_posix = file_path.name
            folder = "(root)"
            folder_path = str(file_path.parent)

        all_entries.append(
            {
                "path": str(file_path),
                "root": str(root_path),
                "relative_path": rel_posix,
                "folder": folder,
                "folder_path": folder_path,
                "name": file_path.name,
                "extension": classification["extension"],
                "size_bytes": size_bytes,
                "mtime_utc": datetime.fromtimestamp(info.st_mtime, tz=UTC).isoformat(),
                "bucket": bucket,
                "reason": classification["reason"],
                "recommended_action": classification["recommended_action"],
                "is_cloud_placeholder": cloud_placeholder,
                "sha256": sha256,
                "ledger_status": ledger_status,
                "ledger_match": ledger_match,
                "ledger_matches": ledger_matches,
                "duplicate_copy_of": None,
            }
        )
        return True

    for root_path, root_is_dir in resolved_roots_with_kind:
        if truncated:
            break
        if not root_is_dir:
            try:
                info = os.lstat(root_path)
            except OSError:
                continue
            if _is_unsafe_link_or_reparse(info):
                skipped_symlinks += 1
                continue
            if stat.S_ISREG(info.st_mode):
                _record_file(root_path, info, root_path=root_path, root_is_dir=False)
            continue

        # Iterative DFS over subdirectories to preserve deterministic ordering and bound FDs.
        stack: list[tuple[Path, int]] = [(root_path, 0)]
        while stack and not truncated:
            current_dir, depth = stack.pop()
            dir_key = _normalize_path_key(current_dir)
            if dir_key in seen_dir_keys:
                continue
            seen_dir_keys.add(dir_key)
            try:
                with os.scandir(current_dir) as it:
                    raw_entries = list(it)
            except OSError:
                continue

            raw_entries.sort(key=lambda e: (e.name.casefold(), e.name))

            child_files: list[tuple[Path, os.stat_result]] = []
            child_dirs: list[Path] = []

            for entry in raw_entries:
                entry_path = Path(entry.path)
                try:
                    info = os.lstat(entry_path)
                except OSError:
                    continue

                if _is_unsafe_link_or_reparse(info):
                    skipped_symlinks += 1
                    continue

                if stat.S_ISDIR(info.st_mode):
                    if entry.name.casefold() in excluded_folded:
                        excluded_dirs_hit += 1
                        continue
                    if max_depth is None or depth < max_depth:
                        child_dirs.append(entry_path)
                elif stat.S_ISREG(info.st_mode):
                    child_files.append((entry_path, info))

            for file_path, info in child_files:
                if not _record_file(
                    file_path,
                    info,
                    root_path=root_path,
                    root_is_dir=True,
                ):
                    break

            if not truncated:
                for subdir in reversed(child_dirs):
                    stack.append((subdir, depth + 1))

    duplicate_copy_hints = _annotate_sibling_duplicates(all_entries)

    bucket_counts = _empty_bucket_counts()
    ledger_counts = {
        "new": 0,
        "digested": 0,
        "changed_since_digest": 0,
        "possible_name_match": 0,
    }
    skipped_ext_counter: Counter[str] = Counter()
    total_bytes = 0
    cloud_placeholder_count = 0

    folder_groups: dict[tuple[str, str], dict[str, Any]] = {}

    for entry in all_entries:
        bucket = entry["bucket"]
        size_bytes = int(entry["size_bytes"])
        ledger_status = entry["ledger_status"]

        total_bytes += size_bytes
        bucket_counts[bucket] += 1
        if entry["is_cloud_placeholder"]:
            cloud_placeholder_count += 1

        if ledger_status in {"digested_path", "digested_exact_hash"}:
            ledger_counts["digested"] += 1
            is_digested = True
        elif ledger_status == "changed_since_digest":
            ledger_counts["changed_since_digest"] += 1
            is_digested = False
        elif ledger_status == "possible_name_match":
            ledger_counts["possible_name_match"] += 1
            is_digested = False
        else:
            ledger_counts["new"] += 1
            is_digested = False

        if bucket == "skip_non_knowledge":
            skipped_ext_counter[entry["extension"] or "<noext>"] += 1

        folder_key = (entry["root"], entry["folder"])
        group = folder_groups.get(folder_key)
        if group is None:
            group = {
                "root": entry["root"],
                "folder": entry["folder"],
                "folder_path": entry["folder_path"],
                "total_files": 0,
                "total_bytes": 0,
                "bucket_counts": _empty_bucket_counts(),
                "new_actionable_count": 0,
                "digested_count": 0,
                "_new_forest": 0,
                "_new_research": 0,
            }
            folder_groups[folder_key] = group

        group["total_files"] += 1
        group["total_bytes"] += size_bytes
        group["bucket_counts"][bucket] += 1
        if is_digested:
            group["digested_count"] += 1
        elif bucket == "forest_ready":
            group["new_actionable_count"] += 1
            group["_new_forest"] += 1
        elif bucket == "research_candidate":
            group["new_actionable_count"] += 1
            group["_new_research"] += 1

    folders: list[dict[str, Any]] = []
    for group in folder_groups.values():
        new_forest = group.pop("_new_forest")
        new_research = group.pop("_new_research")
        group["recommended_next_step"] = _folder_next_step(
            new_forest=new_forest,
            new_research=new_research,
            needs_export=group["bucket_counts"]["needs_export"],
            digested_count=group["digested_count"],
        )
        folders.append(group)

    folders.sort(
        key=lambda f: (
            -f["new_actionable_count"],
            -f["bucket_counts"]["forest_ready"],
            -f["bucket_counts"]["research_candidate"],
            f["folder"].casefold(),
            f["root"].casefold(),
        )
    )

    skipped_by_extension = {
        ext: count
        for ext, count in sorted(skipped_ext_counter.items(), key=lambda pair: (-pair[1], pair[0]))
    }

    if include_skipped:
        output_items = [
            {k: v for k, v in entry.items() if k != "folder_path"} for entry in all_entries
        ]
    else:
        output_items = [
            {k: v for k, v in entry.items() if k != "folder_path"}
            for entry in all_entries
            if entry["bucket"] != "skip_non_knowledge"
        ]

    return {
        "schema_version": 1,
        "scan_mode": "metadata_zero_read" if not hash_local else "metadata_plus_local_hash",
        "roots": [str(r) for r in resolved_roots],
        "vault": normalized_vault_id,
        "truncated": truncated,
        "max_files": max_files,
        "max_depth": max_depth,
        "skipped_symlinks": skipped_symlinks,
        "excluded_dirs_hit": excluded_dirs_hit,
        "summary": {
            "total_files": len(all_entries),
            "total_bytes": total_bytes,
            "bucket_counts": bucket_counts,
            "ledger_counts": ledger_counts,
            "cloud_placeholder_count": cloud_placeholder_count,
            "duplicate_copy_hint_count": len(duplicate_copy_hints),
            "skipped_by_extension": skipped_by_extension,
        },
        "folders": folders,
        "duplicate_copy_hints": duplicate_copy_hints,
        "items": output_items,
    }


def format_scan_report(payload: dict[str, Any]) -> str:
    """Format a ``scan_sources`` payload into a concise Markdown campaign overview."""
    summary = payload["summary"]
    buckets = summary["bucket_counts"]
    ledger = summary["ledger_counts"]
    lines = [
        f"# Forest Scan Report ({payload['scan_mode']})",
        "",
        f"- Roots: {', '.join(payload['roots'])}",
        f"- Vault: {payload['vault'] or '(none)'}",
        f"- Total files: {summary['total_files']} ({summary['total_bytes']} bytes)"
        + (" [TRUNCATED]" if payload["truncated"] else ""),
        f"- Buckets: forest_ready={buckets['forest_ready']}, "
        f"research_candidate={buckets['research_candidate']}, "
        f"needs_export={buckets['needs_export']}, "
        f"skip_non_knowledge={buckets['skip_non_knowledge']}",
        f"- Ledger: new={ledger['new']}, digested={ledger['digested']}, "
        f"changed_since_digest={ledger['changed_since_digest']}, "
        f"possible_name_match={ledger['possible_name_match']}",
        f"- Cloud placeholders: {summary['cloud_placeholder_count']} | "
        f"Duplicate copy hints: {summary['duplicate_copy_hint_count']} | "
        f"Skipped symlinks: {payload['skipped_symlinks']} | "
        f"Excluded dirs hit: {payload['excluded_dirs_hit']}",
    ]

    if payload["folders"]:
        lines.extend(["", "## Folders", ""])
        for folder in payload["folders"]:
            fb = folder["bucket_counts"]
            lines.append(
                f"- **{folder['folder']}**: total={folder['total_files']}, "
                f"new_actionable={folder['new_actionable_count']}, "
                f"digested={folder['digested_count']}, "
                f"forest_ready={fb['forest_ready']}, "
                f"research={fb['research_candidate']}, "
                f"needs_export={fb['needs_export']} -> `{folder['recommended_next_step']}`"
            )

    if payload["duplicate_copy_hints"]:
        lines.extend(["", "## Sibling Duplicate Copy Hints", ""])
        for hint in payload["duplicate_copy_hints"]:
            lines.append(
                f"- `{hint['copy_relative_path']}` looks like a copy of "
                f"`{hint['original_relative_path']}` ({hint['size_bytes']} bytes)"
            )

    return "\n".join(lines)
