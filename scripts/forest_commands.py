"""Thin CLI dispatcher for `kr forest` subcommands."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from registry import VaultConfig, VaultRegistry

_DEFAULT_MIN_SIMILARITY = 0.38
_DEFAULT_TOP_REFURBISH = 15
_DEFAULT_MAX_BATCH_FILES = 50
_DEFAULT_MAX_CHUNK_CHARS = 12000
_DEFAULT_CJK_CPM = 300
_DEFAULT_EN_WPM = 150
_DEFAULT_SCAN_MAX_FILES = 2000


def _format_duration(seconds: float) -> str:
    """Format speaking duration cleanly across seconds, minutes, and hours."""
    s = max(0.0, float(seconds))
    if s < 120.0:
        return f"~{s:.1f}s"
    if s < 3600.0:
        return f"~{s / 60.0:.1f}m ({s:.0f}s)"
    hours, rem = divmod(int(s), 3600)
    minutes = rem // 60
    return f"~{hours}h{minutes:02d}m ({s:.0f}s)"


def _snippet_preview(text: str, max_chars: int = 120) -> str:
    """Collapse whitespace and truncate a leaf preview to at most `max_chars`."""
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max_chars - 3].rstrip() + "..."


def _load_text_arg(raw_value: str) -> str:
    """Read inline text, `@path` UTF-8 file, or `-` stdin."""
    if raw_value == "-":
        import sys

        return sys.stdin.read()
    if raw_value.startswith("@") and len(raw_value) > 1:
        from pathlib import Path
        from secure_io import secure_read_bytes

        path = Path(raw_value[1:]).expanduser().absolute()
        return secure_read_bytes(path.parent, path.name).decode("utf-8-sig")
    return raw_value


def _load_leaves_spec(raw_value: str) -> list[dict[str, Any]]:
    import json

    raw = _load_text_arg(raw_value)
    parsed = json.loads(raw)
    if not isinstance(parsed, list) or not parsed:
        raise ValueError(
            "--spec must decode to a non-empty JSON array of {heading, body[, level]} objects"
        )
    items: list[dict[str, Any]] = []
    for idx, entry in enumerate(parsed, start=1):
        if not isinstance(entry, dict) or "heading" not in entry or "body" not in entry:
            raise ValueError(f"Leaf spec entry #{idx} must be an object with 'heading' and 'body'")
        item: dict[str, Any] = {
            "heading": entry["heading"],
            "body": entry["body"],
        }
        if "level" in entry and entry["level"] is not None:
            item["level"] = entry["level"]
        items.append(item)
    return items


def _load_split_parts(args: argparse.Namespace) -> list[tuple[str, str]]:
    if getattr(args, "into_json", None):
        import json

        raw = _load_text_arg(args.into_json)
        parsed = json.loads(raw)
        if not isinstance(parsed, list) or len(parsed) < 2:
            raise ValueError("--into-json must decode to a list of at least 2 {heading, body} items")
        parts: list[tuple[str, str]] = []
        for item in parsed:
            if not isinstance(item, dict) or "heading" not in item or "body" not in item:
                raise ValueError("Each split item must have 'heading' and 'body'")
            parts.append((str(item["heading"]), str(item["body"])))
        return parts

    headings = getattr(args, "part_headings", None) or []
    bodies = getattr(args, "part_bodies", None) or []
    if len(headings) != len(bodies) or len(headings) < 2:
        raise ValueError(
            "Provide --into-json or at least 2 matching --part-heading / --part-body pairs"
        )
    return [(h, _load_text_arg(b)) for h, b in zip(headings, bodies)]


def add_forest_commands(sub: argparse._SubParsersAction) -> None:
    forest = sub.add_parser(
        "forest",
        help="Manage the 200_Area Book/Wiki Forest (type: branch notes, 30s SRP leaves, ephemeral assembly)",
    )
    fsub = forest.add_subparsers(dest="forest_command", required=True)

    def _add_rate_args(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--cjk-cpm", type=int, default=_DEFAULT_CJK_CPM)
        parser.add_argument("--en-wpm", type=int, default=_DEFAULT_EN_WPM)

    p_trees = fsub.add_parser("trees", help="List topic trees under 200_Area (folders with type: branch)")
    p_trees.add_argument("--vault")
    _add_rate_args(p_trees)
    p_trees.add_argument("--json", action="store_true")

    p_branches = fsub.add_parser("branches", help="List `type: branch` notes in the Forest or one tree")
    p_branches.add_argument("--vault")
    p_branches.add_argument("--tree")
    _add_rate_args(p_branches)
    p_branches.add_argument("--json", action="store_true")

    p_leaves = fsub.add_parser("leaves", help="List leaves with speaking duration and SRP bands")
    p_leaves.add_argument("--vault")
    p_leaves.add_argument("--tree")
    p_leaves.add_argument("--branch")
    p_leaves.add_argument("--band", choices=("short", "medium", "deep", "oversized", "empty"))
    _add_rate_args(p_leaves)
    p_leaves.add_argument("--json", action="store_true")

    p_search = fsub.add_parser("search", help="Search leaves at section granularity")
    p_search.add_argument("query")
    p_search.add_argument("--vault")
    p_search.add_argument("--tree")
    p_search.add_argument("--branch")
    p_search.add_argument("--band", choices=("short", "medium", "deep", "oversized", "empty"))
    p_search.add_argument("--limit", type=int, default=20)
    _add_rate_args(p_search)
    p_search.add_argument("--json", action="store_true")

    p_check = fsub.add_parser("check", help="Run non-blocking SRP and structural Forest health check")
    p_check.add_argument("--vault")
    p_check.add_argument("--tree")
    p_check.add_argument("--strict", action="store_true", help="Exit 1 on info hints as well as warnings")
    _add_rate_args(p_check)
    p_check.add_argument("--json", action="store_true")

    p_audit = fsub.add_parser(
        "audit",
        help="Run read-only quality grading, cross-leaf redundancy, and refurbishment queue audit",
    )
    p_audit.add_argument("--vault")
    p_audit.add_argument("--tree")
    p_audit.add_argument("--min-similarity", type=float, default=_DEFAULT_MIN_SIMILARITY)
    p_audit.add_argument("--top", type=int, default=_DEFAULT_TOP_REFURBISH)
    _add_rate_args(p_audit)
    p_audit.add_argument("--json", action="store_true")

    p_assemble = fsub.add_parser(
        "assemble",
        help="Ephemerally assemble selected leaves to stdout with total speaking duration (never persists)",
    )
    p_assemble.add_argument("--vault")
    p_assemble.add_argument("--leaf", action="append", required=True, dest="leaves")
    p_assemble.add_argument(
        "--format",
        choices=("markdown", "json", "slides"),
        default="markdown",
        dest="output_format",
    )
    p_assemble.add_argument("--no-headings", action="store_true")
    _add_rate_args(p_assemble)
    p_assemble.add_argument("--json", action="store_true")

    p_init = fsub.add_parser("init-tree", help="Create a new empty topic folder under 200_Area")
    p_init.add_argument("name")
    p_init.add_argument("--vault")
    p_init.add_argument("--preview", action="store_true")
    p_init.add_argument("--json", action="store_true")

    p_add_branch = fsub.add_parser("add-branch", help="Create a new `type: branch` .md in a topic folder")
    p_add_branch.add_argument("tree")
    p_add_branch.add_argument("branch")
    p_add_branch.add_argument("--vault")
    p_add_branch.add_argument("--title")
    p_add_branch.add_argument("--intro", default="")
    p_add_branch.add_argument(
        "--body",
        default="",
        help="Optional branch sections (inline, @file path, or - for stdin) for single-transaction creation",
    )
    p_add_branch.add_argument("--tag", action="append", default=[], dest="tags")
    _add_rate_args(p_add_branch)
    p_add_branch.add_argument("--preview", action="store_true")
    p_add_branch.add_argument("--idempotency-key")
    p_add_branch.add_argument("--json", action="store_true")

    p_add_leaf = fsub.add_parser(
        "add-leaf",
        help="Append or insert a ##..###### leaf into an existing `type: branch` note",
    )
    p_add_leaf.add_argument("tree")
    p_add_leaf.add_argument("branch")
    p_add_leaf.add_argument("--vault")
    p_add_leaf.add_argument("--heading", required=True)
    p_add_leaf.add_argument("--level", type=int, default=None, choices=(2, 3, 4, 5, 6))
    p_add_leaf.add_argument(
        "--under",
        dest="under_heading",
        help="Insert as a child at the end of this parent heading's subtree",
    )
    p_add_leaf.add_argument(
        "--after",
        dest="after_leaf_id",
        help="Insert immediately after an existing leaf id (<tree>/<branch>#<heading>)",
    )
    p_add_leaf.add_argument("--expected-sha256")
    p_add_leaf.add_argument("--body", required=True, help="Inline text, @file path, or - for stdin")
    _add_rate_args(p_add_leaf)
    p_add_leaf.add_argument("--preview", action="store_true")
    p_add_leaf.add_argument("--idempotency-key")
    p_add_leaf.add_argument("--json", action="store_true")

    p_add_leaves = fsub.add_parser(
        "add-leaves",
        help="Batch-append multiple leaves into an existing `type: branch` note in one transaction",
    )
    p_add_leaves.add_argument("tree")
    p_add_leaves.add_argument("branch")
    p_add_leaves.add_argument(
        "--spec",
        "--from-json",
        required=True,
        dest="spec",
        help="JSON array (inline, @file path, or - for stdin) of {heading, body[, level]} objects",
    )
    p_add_leaves.add_argument("--vault")
    p_add_leaves.add_argument("--expected-sha256")
    _add_rate_args(p_add_leaves)
    p_add_leaves.add_argument("--preview", action="store_true")
    p_add_leaves.add_argument("--idempotency-key")
    p_add_leaves.add_argument("--json", action="store_true")

    p_replace = fsub.add_parser("replace-leaf", help="Replace one leaf in a verified `type: branch` note")
    p_replace.add_argument("leaf_id")
    p_replace.add_argument("--vault")
    p_replace.add_argument("--new-heading")
    p_replace.add_argument("--body", required=True, help="Inline text, @file path, or - for stdin")
    p_replace.add_argument("--expected-sha256")
    _add_rate_args(p_replace)
    p_replace.add_argument("--preview", action="store_true")
    p_replace.add_argument("--idempotency-key")
    p_replace.add_argument("--json", action="store_true")

    p_split = fsub.add_parser("split-leaf", help="Split one leaf into >=2 ordered ## leaves")
    p_split.add_argument("leaf_id")
    p_split.add_argument("--vault")
    p_split.add_argument("--into-json", help="JSON array (or @file) of {heading, body} objects")
    p_split.add_argument("--part-heading", action="append", default=[], dest="part_headings")
    p_split.add_argument("--part-body", action="append", default=[], dest="part_bodies")
    p_split.add_argument("--expected-sha256")
    _add_rate_args(p_split)
    p_split.add_argument("--preview", action="store_true")
    p_split.add_argument("--idempotency-key")
    p_split.add_argument("--json", action="store_true")

    p_scan = fsub.add_parser(
        "scan",
        help="Zero-read local source scanner and 4-bucket Forest/Research triage report",
    )
    p_scan.add_argument(
        "paths",
        nargs="+",
        help="One or more local files or directories to scan (metadata-only, zero-download)",
    )
    p_scan.add_argument("--vault")
    p_scan.add_argument(
        "--exclude-dir",
        action="append",
        default=[],
        dest="exclude_dirs",
        help="Directory name to exclude (case-insensitive, repeatable)",
    )
    p_scan.add_argument("--max-files", type=int, default=_DEFAULT_SCAN_MAX_FILES)
    p_scan.add_argument("--max-depth", type=int, default=None)
    p_scan.add_argument(
        "--hash-local",
        action="store_true",
        help="Compute SHA-256 for local non-cloud forest_ready files to detect content duplicates/changes",
    )
    p_scan.add_argument(
        "--include-skipped",
        action="store_true",
        help="Include skip_non_knowledge items in output",
    )
    p_scan.add_argument("--json", action="store_true")

    p_ingest = fsub.add_parser(
        "ingest",
        help="Read-only preprocess of one or more local files or directories into a Forest intake bundle",
    )
    p_ingest.add_argument("paths", nargs="+", help="One or more local files or directories to ingest")
    p_ingest.add_argument("--vault")
    p_ingest.add_argument("--max-chunk-chars", type=int, default=_DEFAULT_MAX_CHUNK_CHARS)
    p_ingest.add_argument("--max-files", type=int, default=_DEFAULT_MAX_BATCH_FILES)
    p_ingest.add_argument("--ocr", action="store_true")
    p_ingest.add_argument("--xberg", default=None, help="Optional path to xberg OCR binary")
    p_ingest.add_argument("--officecli", default=None, help="Optional path to officecli binary")
    p_ingest.add_argument("--json", action="store_true")

    p_suggest = fsub.add_parser(
        "suggest",
        help="Suggest target Forest Tree, Branch, overlapping leaves, and dedup status",
    )
    p_suggest.add_argument("query", nargs="?", default=None)
    p_suggest.add_argument("--file", dest="source_path", help="Local material file to inspect")
    p_suggest.add_argument("--vault")
    p_suggest.add_argument("--top-trees", type=int, default=3)
    p_suggest.add_argument("--top-branches", type=int, default=5)
    p_suggest.add_argument("--top-leaves", type=int, default=8)
    p_suggest.add_argument("--json", action="store_true")

    p_attach = fsub.add_parser(
        "attach",
        help="Copy an external companion file into 200_Area/<Tree>/_资料/ (source untouched)",
    )
    p_attach.add_argument("path")
    p_attach.add_argument("--tree", required=True)
    p_attach.add_argument("--vault")
    p_attach.add_argument("--name", dest="target_name")
    p_attach.add_argument("--subdir")
    p_attach.add_argument("--preview", action="store_true")
    p_attach.add_argument("--json", action="store_true")

    p_extract_media = fsub.add_parser(
        "extract-media",
        help="Extract embedded images from selected .pptx slides into 200_Area/<Tree>/_资料/ (source untouched)",
    )
    p_extract_media.add_argument("source_path", help="Local path to a .pptx file")
    p_extract_media.add_argument("--tree", required=True)
    p_extract_media.add_argument(
        "--slide",
        action="append",
        type=int,
        default=[],
        dest="slides",
        help="Slide number(s) to extract media from (1-based, repeatable; omit for all slides with images)",
    )
    p_extract_media.add_argument("--subdir", default="")
    p_extract_media.add_argument("--min-bytes", type=int, default=4096)
    p_extract_media.add_argument("--vault")
    p_extract_media.add_argument("--preview", action="store_true")
    p_extract_media.add_argument("--json", action="store_true")

    p_moc = fsub.add_parser("moc", help="Non-destructive Forest MOC maintenance")
    moc_sub = p_moc.add_subparsers(dest="moc_command", required=True)
    p_moc_sync = moc_sub.add_parser(
        "sync",
        help="Non-destructively sync 200_Area/<Tree>/_MOC.md and 200_Area/_Forest_MOC.md",
    )
    p_moc_sync.add_argument("--tree")
    p_moc_sync.add_argument("--vault")
    p_moc_sync.add_argument("--preview", action="store_true")
    _add_rate_args(p_moc_sync)
    p_moc_sync.add_argument("--json", action="store_true")

    p_ledger = fsub.add_parser(
        "ledger",
        help="Inspect or record external Forest ingestion provenance & deduplication entries",
    )
    ledger_sub = p_ledger.add_subparsers(dest="ledger_command", required=True)

    p_ledger_list = ledger_sub.add_parser("list", help="List recent ingestion provenance entries")
    p_ledger_list.add_argument("--vault")
    p_ledger_list.add_argument("--tree")
    p_ledger_list.add_argument("--limit", type=int, default=50)
    p_ledger_list.add_argument("--json", action="store_true")

    p_ledger_find = ledger_sub.add_parser(
        "find", help="Find matching ingestion entries by source file, SHA-256, or filename"
    )
    p_ledger_find.add_argument("--vault")
    p_ledger_find.add_argument("--source", dest="source_path")
    p_ledger_find.add_argument("--sha256", dest="source_sha256")
    p_ledger_find.add_argument("--name", dest="source_name")
    p_ledger_find.add_argument("--tree")
    p_ledger_find.add_argument("--json", action="store_true")

    p_ledger_record = ledger_sub.add_parser(
        "record", help="Record or update an external Forest ingestion provenance entry"
    )
    p_ledger_record.add_argument("--tree", required=True)
    p_ledger_record.add_argument("--branch", required=True)
    p_ledger_record.add_argument("--source", dest="source_path")
    p_ledger_record.add_argument("--sha256", dest="source_sha256")
    p_ledger_record.add_argument("--name", dest="source_name")
    p_ledger_record.add_argument("--archive-path", default="")
    p_ledger_record.add_argument("--leaf-id", action="append", default=[], dest="leaf_ids")
    p_ledger_record.add_argument("--locator", action="append", default=[], dest="locators")
    p_ledger_record.add_argument("--status", default="ingested")
    p_ledger_record.add_argument("--notes", default="")
    p_ledger_record.add_argument("--vault")
    p_ledger_record.add_argument("--json", action="store_true")


def run_forest_command(
    args: argparse.Namespace,
    registry: VaultRegistry,
    config: VaultConfig | None,
    emit: Callable[..., Any],
) -> int:
    cmd = args.forest_command
    if cmd == "scan":
        from forest_scan import format_scan_report
        from forest_service import scan_sources_for_vault

        vault_ref = config if config is not None else getattr(args, "vault", None)
        res = scan_sources_for_vault(
            registry,
            args.paths,
            vault_ref=vault_ref,
            exclude_dirs=args.exclude_dirs,
            max_files=args.max_files,
            max_depth=args.max_depth,
            hash_local=args.hash_local,
            include_skipped=args.include_skipped,
        )
        emit(res, json_output=args.json, message=format_scan_report(res))
        return 0

    if config is None:
        config = registry.resolve(getattr(args, "vault", None))
    if cmd == "trees":
        from forest_service import list_trees

        res = list_trees(registry, config, cjk_cpm=args.cjk_cpm, en_wpm=args.en_wpm)
        lines = [
            f"{t['tree']} ({t['branch_count']} branches, {t['unmigrated_note_count']} unmigrated, "
            f"{t['leaf_count']} leaves, {_format_duration(t['total_duration_sec'])})"
            for t in res["trees"]
        ]
        if res["trees"]:
            total_branches = sum(t["branch_count"] for t in res["trees"])
            total_leaves = sum(t["leaf_count"] for t in res["trees"])
            total_duration = sum(float(t["total_duration_sec"]) for t in res["trees"])
            lines.append(
                f"Total: {len(res['trees'])} trees, {total_branches} branches, "
                f"{total_leaves} leaves ({_format_duration(total_duration)})"
            )
        emit(res, json_output=args.json, message="\n".join(lines) or "(no Forest trees found)")
        return 0

    if cmd == "branches":
        from forest_service import list_branches

        res = list_branches(
            registry, config, tree=args.tree, cjk_cpm=args.cjk_cpm, en_wpm=args.en_wpm
        )
        lines = [
            f"{b['tree']}/{b['branch']}.md ({b['leaf_count']} leaves, "
            f"{_format_duration(b['total_duration_sec'])})"
            for b in res["branches"]
        ]
        emit(res, json_output=args.json, message="\n".join(lines) or "(no branches found)")
        return 0

    if cmd == "leaves":
        from forest_service import list_leaves

        res = list_leaves(
            registry,
            config,
            tree=args.tree,
            branch=args.branch,
            size_band=args.band,
            cjk_cpm=args.cjk_cpm,
            en_wpm=args.en_wpm,
        )
        lines = [
            f"[{leaf['size_band']}:{leaf['duration_sec']}s] {leaf['leaf_id']}"
            for leaf in res["leaves"]
        ]
        emit(res, json_output=args.json, message="\n".join(lines) or "(no leaves found)")
        return 0

    if cmd == "search":
        from forest_service import search_leaves

        res = search_leaves(
            registry,
            config,
            args.query,
            tree=args.tree,
            branch=args.branch,
            size_band=args.band,
            limit=args.limit,
            cjk_cpm=args.cjk_cpm,
            en_wpm=args.en_wpm,
        )
        if res["results"]:
            lines = [f"Matches: showing {res['returned_count']} of {res['total_matches']}"]
            for item in res["results"]:
                lines.append(
                    f"[{item['score']}] [{item['size_band']}:{item['duration_sec']}s] {item['leaf_id']}"
                )
                preview = _snippet_preview(str(item.get("excerpt") or item.get("body") or ""))
                if preview:
                    lines.append(f"  {preview}")
            msg = "\n".join(lines)
        else:
            msg = "(no matching leaves)"
        emit(res, json_output=args.json, message=msg)
        return 0

    if cmd == "check":
        from forest_service import check_forest

        res = check_forest(
            registry, config, tree=args.tree, cjk_cpm=args.cjk_cpm, en_wpm=args.en_wpm
        )
        bands = res["band_counts"]
        lines = [
            f"Forest check: {res['tree_count']} trees, {res['branch_count']} branches, "
            f"{res['leaf_count']} leaves "
            f"(short={bands['short']}, medium={bands['medium']}, deep={bands['deep']}, "
            f"oversized={bands['oversized']}, empty={bands['empty']}) | "
            f"warnings={res['warning_count']}, info={res['info_count']}"
        ]
        for finding in res["findings"]:
            target = finding.get("leaf_id") or finding.get("relative_path")
            lines.append(f"- [{finding['severity']}:{finding['code']}] {target}: {finding['message']}")
        emit(res, json_output=args.json, message="\n".join(lines))
        if res["warning_count"] > 0 or (args.strict and res["info_count"] > 0):
            return 1
        return 0

    if cmd == "audit":
        from forest_service import audit_forest

        res = audit_forest(
            registry,
            config,
            tree=args.tree,
            min_similarity=args.min_similarity,
            top_refurbish=args.top,
            cjk_cpm=args.cjk_cpm,
            en_wpm=args.en_wpm,
        )
        summary = res["summary"]
        grades = summary["grade_distribution"]
        lines = [
            f"Forest audit: {summary['tree_count']} trees, {summary['branch_count']} branches, "
            f"{summary['leaf_count']} leaves | avg_score={summary['average_branch_score']} "
            f"(A={grades['A']}, B={grades['B']}, C={grades['C']}, D={grades['D']})",
            f"Findings: warnings={summary['warning_count']}, info={summary['info_count']}, "
            f"redundancy_pairs={summary['redundancy_pair_count']}, "
            f"refurbish_queue={summary['refurbishment_count']}",
        ]
        queue = res["refurbishment_queue"]
        if queue:
            lines.append("Refurbishment queue:")
            for item in queue:
                issue_str = ", ".join(f"{k}={v}" for k, v in item["issues"].items()) or "none"
                action_str = ", ".join(item["recommended_actions"]) or "review"
                lines.append(
                    f"  - [{item['grade']}:{item['score']:>3}] {item['tree']}/{item['branch']} "
                    f"({item['leaf_count']} leaves) | issues: {issue_str} | actions: {action_str}"
                )
        else:
            lines.append("Refurbishment queue: (all branches clean)")

        if res["redundancy_pairs"]:
            lines.append("Top redundant leaf pairs:")
            for pair in res["redundancy_pairs"][:5]:
                terms = ", ".join(pair["shared_terms"])
                lines.append(
                    f"  - [{pair['scope']} sim={pair['similarity']:.2f}] "
                    f"{pair['leaf_a']} <-> {pair['leaf_b']} ({terms})"
                )
        emit(res, json_output=args.json, message="\n".join(lines))
        return 0

    if cmd == "assemble":
        from forest_service import assemble_leaves

        res = assemble_leaves(
            registry,
            config,
            args.leaves,
            output_format=args.output_format,
            include_headings=not args.no_headings,
            cjk_cpm=args.cjk_cpm,
            en_wpm=args.en_wpm,
        )
        if args.json or args.output_format == "json":
            emit(res, json_output=True)
        elif args.output_format == "slides":
            print(res["rendered_slides_markdown"].rstrip())
        else:
            header = (
                f"<!-- Ephemeral assembly: {res['leaf_count']} leaves, "
                f"~{res['total_duration_sec']}s ({res['speaking_rate_basis']}) -->"
            )
            print(f"{header}\n\n{res['rendered_markdown']}".rstrip())
        return 0

    if cmd == "init-tree":
        from forest_service import init_tree

        res = init_tree(registry, config, args.name, preview=args.preview)
        emit(res, json_output=args.json, message=res.get("message"))
        return 0

    if cmd == "add-branch":
        from forest_service import add_branch

        body = _load_text_arg(args.body) if args.body else ""
        res = add_branch(
            registry,
            config,
            args.tree,
            args.branch,
            title=args.title,
            intro=args.intro,
            body=body,
            tags=tuple(args.tags),
            preview=args.preview,
            idempotency_key=args.idempotency_key,
            cjk_cpm=args.cjk_cpm,
            en_wpm=args.en_wpm,
        )
        emit(res, json_output=args.json, message=res.get("message"))
        return 2 if res.get("status") == "applied_pending_index" else 0

    if cmd == "add-leaf":
        from forest_service import add_leaf

        body = _load_text_arg(args.body)
        res = add_leaf(
            registry,
            config,
            args.tree,
            args.branch,
            heading=args.heading,
            body=body,
            level=args.level,
            under_heading=args.under_heading,
            after_leaf_id=args.after_leaf_id,
            expected_sha256=args.expected_sha256,
            preview=args.preview,
            idempotency_key=args.idempotency_key,
            cjk_cpm=args.cjk_cpm,
            en_wpm=args.en_wpm,
        )
        emit(res, json_output=args.json, message=res.get("message"))
        return 2 if res.get("status") == "applied_pending_index" else 0

    if cmd == "add-leaves":
        from forest_service import add_leaves

        leaves_spec = _load_leaves_spec(args.spec)
        res = add_leaves(
            registry,
            args.tree,
            args.branch,
            leaves_spec,
            vault_ref=config,
            preview=args.preview,
            expected_sha256=args.expected_sha256,
            idempotency_key=args.idempotency_key,
            cjk_cpm=args.cjk_cpm,
            en_wpm=args.en_wpm,
        )
        emit(res, json_output=args.json, message=res.get("message"))
        return 2 if res.get("status") == "applied_pending_index" else 0

    if cmd == "replace-leaf":
        from forest_service import replace_leaf

        body = _load_text_arg(args.body)
        res = replace_leaf(
            registry,
            config,
            args.leaf_id,
            new_heading=args.new_heading,
            body=body,
            expected_sha256=args.expected_sha256,
            preview=args.preview,
            idempotency_key=args.idempotency_key,
            cjk_cpm=args.cjk_cpm,
            en_wpm=args.en_wpm,
        )
        emit(res, json_output=args.json, message=res.get("message"))
        return 2 if res.get("status") == "applied_pending_index" else 0

    if cmd == "split-leaf":
        from forest_service import split_leaf

        parts = _load_split_parts(args)
        res = split_leaf(
            registry,
            config,
            args.leaf_id,
            parts=parts,
            expected_sha256=args.expected_sha256,
            preview=args.preview,
            idempotency_key=args.idempotency_key,
            cjk_cpm=args.cjk_cpm,
            en_wpm=args.en_wpm,
        )
        emit(res, json_output=args.json, message=res.get("message"))
        return 2 if res.get("status") == "applied_pending_index" else 0

    if cmd == "ingest":
        from forest_service import ingest_materials_for_vault

        res = ingest_materials_for_vault(
            registry,
            args.paths,
            vault_ref=config,
            max_chunk_chars=args.max_chunk_chars,
            max_files=args.max_files,
            ocr=args.ocr,
            xberg=args.xberg,
            officecli=args.officecli,
        )
        if res.get("mode") == "multi":
            agg = res["aggregate_stats"]
            lines = [
                f"Batch ingested {agg['succeeded_count']}/{agg['total_sources']} sources "
                f"(failed={agg['failed_count']}, clusters={len(res['source_clusters'])})",
                f"Totals: {agg['total_chars']} chars, {agg['total_chunks']} chunks, "
                f"~{agg['total_spoken_duration_sec']}s",
            ]
            if res.get("truncated_by_max_files"):
                lines.append(
                    f"Note: capped at --max-files={res['max_files']} "
                    f"({res['skipped_overflow_count']} extra files skipped)"
                )
            for src in res["sources"]:
                st = src["stats"]
                lines.append(
                    f"  - {src['source_name']} ({src['parser']}, {st['total_chars']} chars, "
                    f"{st['chunk_count']} chunks, dedup={src.get('dedup_status') or 'n/a'})"
                )
            if res["source_clusters"]:
                lines.append("Topic clusters:")
                for cl in res["source_clusters"]:
                    names = ", ".join(cl.get("source_names") or cl["sources"])
                    terms = ", ".join(cl["shared_terms"][:6])
                    suffix = f" | shared: {terms}" if terms else ""
                    lines.append(f"  - Cluster #{cl['cluster_id']}: {names}{suffix}")
            if agg["mineru_recommended_sources"]:
                lines.append(
                    "MinerU recommended: " + ", ".join(agg["mineru_recommended_sources"])
                )
            for fail in res["failed_sources"]:
                lines.append(f"Failed: {fail['source_path']} -> {fail['error']}")
            lines.append(f"Guidance: {res['synthesis_guidance']}")
            emit(res, json_output=args.json, message="\n".join(lines))
            return 0

        stats = res["stats"]
        lines = [
            f"Ingested {res['source_name']} ({res['parser']}, encoding={res['detected_encoding'] or 'n/a'})",
            f"Stats: {stats['total_chars']} chars, {stats['chunk_count']} chunks, ~{stats['spoken_duration_sec']}s",
            f"SHA-256: {res['source_sha256'][:16]}... | dedup={res.get('dedup_status') or 'n/a'}",
        ]
        if res.get("slides"):
            summary = res.get("slide_summary") or {}
            role_counts = summary.get("role_counts") or {}
            lines.append(
                f"Slides: {summary.get('total_slides', len(res['slides']))} total "
                f"(content={role_counts.get('content', 0)}, "
                f"section_divider={role_counts.get('section_divider', 0)}, "
                f"visual_heavy={role_counts.get('visual_heavy', 0)}, "
                f"title_cover={role_counts.get('title_cover', 0)}, "
                f"boilerplate={role_counts.get('boilerplate', 0)}) | "
                f"notes={summary.get('with_speaker_notes', 0)}, "
                f"images={summary.get('total_images', 0)}, "
                f"charts={summary.get('total_charts', 0)}"
            )
            for slide in res["slides"]:
                tags = [str(slide.get("role") or "content")]
                if slide.get("speaker_notes"):
                    tags.append("notes")
                img_count = int(slide.get("image_count") or 0)
                if img_count > 0:
                    tags.append(f"{img_count} img")
                tbl_count = len(slide.get("tables") or [])
                if tbl_count > 0:
                    tags.append(f"{tbl_count} tbl")
                chart_count = int(slide.get("chart_count") or 0)
                if chart_count > 0:
                    tags.append(f"{chart_count} chart")
                cont_of = slide.get("continuation_of_slide")
                if cont_of is not None:
                    tags.append(f"cont S{int(cont_of):02d}")
                title_text = _snippet_preview(
                    str(slide.get("title") or slide.get("section") or "(untitled)"),
                    max_chars=80,
                )
                lines.append(
                    f"  Slide S{int(slide['slide_no']):02d} [{' | '.join(tags)}]: {title_text}"
                )
            vh_slides = summary.get("visual_heavy_slides") or []
            if vh_slides:
                vh_str = ", ".join(f"S{int(n):02d}" for n in vh_slides)
                lines.append(f"Visual-heavy slides (extract-media recommended): {vh_str}")
            cont_slides = summary.get("continuation_slides") or []
            if cont_slides:
                cont_str = ", ".join(f"S{int(n):02d}" for n in cont_slides)
                lines.append(f"Continuation slides (consider N:1 merge): {cont_str}")
        if res.get("parser_handoff_hint"):
            lines.append(f"Hint: {res['parser_handoff_hint']}")
        for warn in res.get("warnings", []):
            lines.append(f"Warning: {warn}")
        emit(res, json_output=args.json, message="\n".join(lines))
        return 0

    if cmd == "suggest":
        from forest_service import suggest_placement

        if (args.query is None or not str(args.query).strip()) and not args.source_path:
            raise ValueError("Provide a query or --file <path> for `forest suggest`")
        res = suggest_placement(
            registry,
            query=args.query,
            source_path=args.source_path,
            vault_ref=config,
            top_trees=args.top_trees,
            top_branches=args.top_branches,
            top_leaves=args.top_leaves,
        )
        lines = [
            f"Forest suggest: dedup={res['dedup_status']}, action={res['action_hint']}"
        ]
        if res["candidate_trees"]:
            trees_str = ", ".join(
                f"{t['tree']} ({float(t['score']):.1f})" for t in res["candidate_trees"]
            )
            lines.append(f"Trees: {trees_str}")
        if res["candidate_branches"]:
            lines.append("Branches:")
            for b in res["candidate_branches"]:
                lines.append(f"  - {b['tree']}/{b['branch']} ({float(b['score']):.1f})")
        if res["overlapping_leaves"]:
            lines.append("Overlapping leaves:")
            for leaf in res["overlapping_leaves"][:5]:
                lines.append(f"  - [{float(leaf['score']):.1f}] {leaf['leaf_id']}")
        emit(res, json_output=args.json, message="\n".join(lines))
        return 0

    if cmd == "attach":
        from forest_service import attach_asset

        res = attach_asset(
            registry,
            args.path,
            tree=args.tree,
            target_name=args.target_name,
            subdir=args.subdir,
            preview=args.preview,
            vault_ref=config,
        )
        msg = f"[{res['status']}] {res['relative_path']} -> {res['wikilink']}"
        emit(res, json_output=args.json, message=msg)
        return 0

    if cmd == "extract-media":
        from forest_service import extract_pptx_media_for_vault

        res = extract_pptx_media_for_vault(
            registry,
            config,
            args.source_path,
            args.tree,
            slides=tuple(args.slides),
            subdir=args.subdir,
            min_bytes=args.min_bytes,
            preview=args.preview,
        )
        lines = [res["message"]]
        for item in res.get("extracted", []):
            lines.append(
                f"  - [{item['status']}] S{int(item['slide_no']):02d} -> "
                f"{item['relative_path']} ({item['embed']}, {item['size_bytes']} B)"
            )
        for item in res.get("skipped", []):
            lines.append(
                f"  - [skipped:{item['reason']}] S{int(item['slide_no']):02d} "
                f"{item['archive_path']} ({item['size_bytes']} B)"
            )
        emit(res, json_output=args.json, message="\n".join(lines))
        return 0

    if cmd == "moc":
        if args.moc_command == "sync":
            from forest_service import sync_moc

            res = sync_moc(
                registry,
                config,
                tree=args.tree,
                preview=args.preview,
                cjk_cpm=args.cjk_cpm,
                en_wpm=args.en_wpm,
            )
            emit(res, json_output=args.json, message=res.get("message"))
            return 2 if res.get("status") == "applied_pending_index" else 0
        raise ValueError(f"Unknown forest moc command: {args.moc_command}")

    if cmd == "ledger":
        lcmd = args.ledger_command
        if lcmd == "list":
            from forest_service import ledger_list

            res = ledger_list(
                registry,
                vault_ref=config,
                tree=args.tree,
                limit=args.limit,
            )
            lines = [
                f"#{rec['id']} [{rec['status']}] {rec['source_name']} -> "
                f"{rec['tree']}/{rec['branch']} ({rec['source_sha256'][:12]})"
                for rec in res["records"]
            ]
            emit(res, json_output=args.json, message="\n".join(lines) or "(no ledger records)")
            return 0

        if lcmd == "find":
            from forest_service import ledger_find

            res = ledger_find(
                registry,
                vault_ref=config,
                source_path=args.source_path,
                source_sha256=args.source_sha256,
                source_name=args.source_name,
                tree=args.tree,
            )
            lines = [
                f"Ledger find: dedup={res['dedup_status']} "
                f"(exact={len(res['exact_hash_matches'])}, "
                f"same_name_other_hash={len(res['same_name_other_hash_matches'])})"
            ]
            for rec in res["exact_hash_matches"]:
                lines.append(
                    f"  - [exact] {rec['source_name']} -> {rec['tree']}/{rec['branch']}"
                )
            for rec in res["same_name_other_hash_matches"]:
                lines.append(
                    f"  - [updated] {rec['source_name']} -> {rec['tree']}/{rec['branch']}"
                )
            emit(res, json_output=args.json, message="\n".join(lines))
            return 0

        if lcmd == "record":
            from forest_service import ledger_record

            res = ledger_record(
                registry,
                vault_ref=config,
                source_path=args.source_path,
                source_sha256=args.source_sha256,
                source_name=args.source_name,
                archive_path=args.archive_path,
                tree=args.tree,
                branch=args.branch,
                leaf_ids=tuple(args.leaf_ids),
                locators=tuple(args.locators),
                status=args.status,
                notes=args.notes,
            )
            emit(res, json_output=args.json, message=res.get("message"))
            return 0

        raise ValueError(f"Unknown forest ledger command: {lcmd}")

    raise ValueError(f"Unknown forest command: {cmd}")
