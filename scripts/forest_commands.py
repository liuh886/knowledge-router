"""Thin CLI dispatcher for `kr forest` subcommands."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

from forest_parser import DEFAULT_CJK_CPM, DEFAULT_EN_WPM
from forest_service import (
    add_branch,
    add_leaf,
    assemble_leaves,
    check_forest,
    init_tree,
    list_branches,
    list_leaves,
    list_trees,
    replace_leaf,
    search_leaves,
    split_leaf,
)
from registry import VaultConfig, VaultRegistry
from secure_io import secure_read_bytes


def _load_text_arg(raw_value: str) -> str:
    """Read inline text, `@path` UTF-8 file, or `-` stdin."""
    if raw_value == "-":
        return sys.stdin.read()
    if raw_value.startswith("@") and len(raw_value) > 1:
        path = Path(raw_value[1:]).expanduser().absolute()
        return secure_read_bytes(path.parent, path.name).decode("utf-8-sig")
    return raw_value


def _load_split_parts(args: argparse.Namespace) -> list[tuple[str, str]]:
    if getattr(args, "into_json", None):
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
        parser.add_argument("--cjk-cpm", type=int, default=DEFAULT_CJK_CPM)
        parser.add_argument("--en-wpm", type=int, default=DEFAULT_EN_WPM)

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

    p_assemble = fsub.add_parser(
        "assemble",
        help="Ephemerally assemble selected leaves to stdout with total speaking duration (never persists)",
    )
    p_assemble.add_argument("--vault")
    p_assemble.add_argument("--leaf", action="append", required=True, dest="leaves")
    p_assemble.add_argument("--format", choices=("markdown", "json"), default="markdown", dest="output_format")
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

    p_add_leaf = fsub.add_parser("add-leaf", help="Append a ##..###### leaf to an existing `type: branch` note")
    p_add_leaf.add_argument("tree")
    p_add_leaf.add_argument("branch")
    p_add_leaf.add_argument("--vault")
    p_add_leaf.add_argument("--heading", required=True)
    p_add_leaf.add_argument("--level", type=int, default=2, choices=(2, 3, 4, 5, 6))
    p_add_leaf.add_argument("--body", required=True, help="Inline text, @file path, or - for stdin")
    _add_rate_args(p_add_leaf)
    p_add_leaf.add_argument("--preview", action="store_true")
    p_add_leaf.add_argument("--idempotency-key")
    p_add_leaf.add_argument("--json", action="store_true")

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


def run_forest_command(
    args: argparse.Namespace,
    registry: VaultRegistry,
    config: VaultConfig,
    emit: Callable[..., Any],
) -> int:
    cmd = args.forest_command
    if cmd == "trees":
        res = list_trees(registry, config, cjk_cpm=args.cjk_cpm, en_wpm=args.en_wpm)
        lines = [
            f"{t['tree']} ({t['branch_count']} branches, {t['unmigrated_note_count']} unmigrated, "
            f"{t['leaf_count']} leaves, ~{t['total_duration_sec']}s)"
            for t in res["trees"]
        ]
        emit(res, json_output=args.json, message="\n".join(lines) or "(no Forest trees found)")
        return 0

    if cmd == "branches":
        res = list_branches(
            registry, config, tree=args.tree, cjk_cpm=args.cjk_cpm, en_wpm=args.en_wpm
        )
        lines = [
            f"{b['tree']}/{b['branch']}.md ({b['leaf_count']} leaves, ~{b['total_duration_sec']}s)"
            for b in res["branches"]
        ]
        emit(res, json_output=args.json, message="\n".join(lines) or "(no branches found)")
        return 0

    if cmd == "leaves":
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
        lines = [
            f"[{item['score']}] [{item['size_band']}:{item['duration_sec']}s] {item['leaf_id']}"
            for item in res["results"]
        ]
        emit(res, json_output=args.json, message="\n".join(lines) or "(no matching leaves)")
        return 0

    if cmd == "check":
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

    if cmd == "assemble":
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
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            header = (
                f"<!-- Ephemeral assembly: {res['leaf_count']} leaves, "
                f"~{res['total_duration_sec']}s ({res['speaking_rate_basis']}) -->"
            )
            print(f"{header}\n\n{res['rendered_markdown']}".rstrip())
        return 0

    if cmd == "init-tree":
        res = init_tree(registry, config, args.name, preview=args.preview)
        emit(res, json_output=args.json, message=res.get("message"))
        return 0

    if cmd == "add-branch":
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
        body = _load_text_arg(args.body)
        res = add_leaf(
            registry,
            config,
            args.tree,
            args.branch,
            heading=args.heading,
            body=body,
            level=args.level,
            preview=args.preview,
            idempotency_key=args.idempotency_key,
            cjk_cpm=args.cjk_cpm,
            en_wpm=args.en_wpm,
        )
        emit(res, json_output=args.json, message=res.get("message"))
        return 2 if res.get("status") == "applied_pending_index" else 0

    if cmd == "replace-leaf":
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

    raise ValueError(f"Unknown forest command: {cmd}")
