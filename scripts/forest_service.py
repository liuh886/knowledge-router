"""Application service for the 200_Area Forest content container (frontmatter `type: branch`)."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evidence_contract import EvidenceEnvelope, NativeLocator, SourceRef
from forest_parser import (
    DEFAULT_CJK_CPM,
    DEFAULT_EN_WPM,
    EXCLUDED_TREE_DIRS,
    FOREST_ROOT_DIR,
    ParsedBranch,
    ParsedLeaf,
    build_append_leaf,
    build_replace_leaf,
    build_split_leaf,
    estimate_spoken_duration,
    is_forest_branch,
    lint_branch,
    parse_branch,
    parse_leaf_selector,
    render_new_branch,
    speaking_rate_basis,
    validate_branch_name,
    validate_tree_name,
)
from memory_service import DocumentProposal, _execute
from registry import VaultConfig, VaultRegistry
from secure_io import (
    ensure_directory_tree,
    is_reparse,
    secure_read_bytes,
    secure_read_source_bytes,
)
from text_document import TextDocument

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]+")
_NON_CJK_TOKEN_RE = re.compile(r"[a-z0-9]+(?:['’-][a-z0-9]+)*")


def _is_link_or_reparse(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or is_reparse(info)


def leaf_evidence_envelope(
    config: VaultConfig,
    leaf: ParsedLeaf,
    file_sha256: str,
    *,
    checked_at: str,
) -> dict[str, Any]:
    """Build a canonical EvidenceEnvelope compatible with `evidence_expand` and `query_evidence`."""
    abs_path = str(config.root_path / leaf.relative_path)
    origin = {
        "kind": "vault",
        "collection_id": config.id,
        "native_path": leaf.relative_path,
        "native_id": leaf.leaf_id,
    }
    return EvidenceEnvelope(
        source=SourceRef(abs_path, file_sha256),
        locator=NativeLocator("source_lines", "source", leaf.line_start, leaf.line_end),
        text=leaf.raw_text,
        source_status="current",
        origins=(origin,),
        parser="forest-leaf",
        projection_version="forest-leaf/v1",
        generation=config.index_generation,
        extraction_complete=True,
        quote_truncated=False,
        checked_at=checked_at,
    ).to_dict()


def _scan_forest(
    config: VaultConfig,
    *,
    tree: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
    include_heading: bool = True,
) -> dict[str, Any]:
    root = config.root_path
    forest_dir = root / FOREST_ROOT_DIR
    checked_at = datetime.now(UTC).isoformat()
    trees: list[dict[str, Any]] = []
    branches: list[ParsedBranch] = []
    structural_findings: list[dict[str, Any]] = []

    if tree is not None:
        tree = validate_tree_name(tree)

    if not forest_dir.exists():
        if tree is not None:
            raise FileNotFoundError(f"Forest tree not found: {tree}")
        return {
            "checked_at": checked_at,
            "trees": trees,
            "branches": branches,
            "findings": structural_findings,
        }

    if not forest_dir.is_dir() or _is_link_or_reparse(forest_dir):
        raise ValueError(f"Forest root must be a regular directory: {FOREST_ROOT_DIR}")

    for entry in sorted(os.scandir(forest_dir), key=lambda item: item.name.casefold()):
        if entry.name.startswith((".", "_")) or entry.name in EXCLUDED_TREE_DIRS:
            continue
        entry_path = forest_dir / entry.name
        if _is_link_or_reparse(entry_path) or not entry_path.is_dir():
            continue
        if tree is not None and entry.name != tree:
            continue

        tree_branches: list[ParsedBranch] = []
        unmigrated_count = 0
        for child in sorted(os.scandir(entry_path), key=lambda item: item.name.casefold()):
            if child.name.startswith((".", "_")):
                continue
            child_path = entry_path / child.name
            if _is_link_or_reparse(child_path) or child_path.is_dir():
                continue
            if not child.name.casefold().endswith(".md"):
                continue

            rel = f"{FOREST_ROOT_DIR}/{entry.name}/{child.name}"
            raw_note = secure_read_source_bytes(root, rel)
            if not is_forest_branch(raw_note):
                unmigrated_count += 1
                continue

            stem = Path(child.name).stem
            parsed = parse_branch(
                entry.name,
                stem,
                rel,
                raw_note,
                cjk_cpm=cjk_cpm,
                en_wpm=en_wpm,
                include_heading=include_heading,
            )
            tree_branches.append(parsed)
            branches.append(parsed)
            structural_findings.extend(lint_branch(parsed))

        if not tree_branches:
            continue

        tree_leaves = [leaf for b in tree_branches for leaf in b.leaves]
        trees.append(
            {
                "tree": entry.name,
                "relative_path": f"{FOREST_ROOT_DIR}/{entry.name}",
                "branch_count": len(tree_branches),
                "unmigrated_note_count": unmigrated_count,
                "leaf_count": len(tree_leaves),
                "band_counts": _count_bands(tree_leaves),
                "total_duration_sec": round(sum(leaf.duration_sec for leaf in tree_leaves), 1),
            }
        )

    if tree is not None and not trees:
        raise FileNotFoundError(f"Forest tree not found (no `type: branch` notes): {tree}")

    return {
        "checked_at": checked_at,
        "trees": trees,
        "branches": branches,
        "findings": structural_findings,
    }


def _count_bands(leaves: list[ParsedLeaf] | tuple[ParsedLeaf, ...]) -> dict[str, int]:
    counts = {"optimal": 0, "acceptable": 0, "oversized": 0, "empty": 0}
    for leaf in leaves:
        counts[leaf.size_band] = counts.get(leaf.size_band, 0) + 1
    return counts


def list_trees(
    registry: VaultRegistry,
    config: VaultConfig,
    *,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """List Forest topic trees under `200_Area` (folders with >=1 `type: branch` note)."""
    del registry
    scan = _scan_forest(config, cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    return {
        "schema_version": 1,
        "vault": config.id,
        "forest_root": FOREST_ROOT_DIR,
        "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
        "tree_count": len(scan["trees"]),
        "trees": scan["trees"],
    }


def list_branches(
    registry: VaultRegistry,
    config: VaultConfig,
    *,
    tree: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """List `type: branch` notes in the Forest or within one topic tree."""
    del registry
    scan = _scan_forest(config, tree=tree, cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    items = []
    for branch in scan["branches"]:
        items.append(
            {
                "tree": branch.tree,
                "branch": branch.branch,
                "relative_path": branch.relative_path,
                "file_sha256": branch.file_sha256,
                "title": str(branch.frontmatter.get("title", branch.branch)),
                "leaf_count": len(branch.leaves),
                "band_counts": _count_bands(branch.leaves),
                "total_duration_sec": round(
                    sum(leaf.duration_sec for leaf in branch.leaves), 1
                ),
            }
        )
    return {
        "schema_version": 1,
        "vault": config.id,
        "tree": tree,
        "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
        "branch_count": len(items),
        "branches": items,
    }


def list_leaves(
    registry: VaultRegistry,
    config: VaultConfig,
    *,
    tree: str | None = None,
    branch: str | None = None,
    size_band: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """List leaves filtered by tree, branch, or size_band, with EvidenceEnvelopes."""
    del registry
    if size_band is not None and size_band not in {"optimal", "acceptable", "oversized", "empty"}:
        raise ValueError(f"Unknown size_band: {size_band!r}")
    branch_filter = validate_branch_name(branch) if branch is not None else None
    scan = _scan_forest(config, tree=tree, cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    checked_at = scan["checked_at"]
    items: list[dict[str, Any]] = []
    for parsed_branch in scan["branches"]:
        if branch_filter is not None and parsed_branch.branch != branch_filter:
            continue
        for leaf in parsed_branch.leaves:
            if size_band is not None and leaf.size_band != size_band:
                continue
            item = leaf.to_dict()
            item["file_sha256"] = parsed_branch.file_sha256
            item["evidence"] = leaf_evidence_envelope(
                config, leaf, parsed_branch.file_sha256, checked_at=checked_at
            )
            items.append(item)
    return {
        "schema_version": 1,
        "vault": config.id,
        "tree": tree,
        "branch": branch_filter,
        "size_band": size_band,
        "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
        "leaf_count": len(items),
        "leaves": items,
    }


def _query_terms(query: str) -> list[str]:
    lowered = query.strip().casefold()
    terms: list[str] = []
    for run in _CJK_RUN_RE.findall(lowered):
        if len(run) == 1:
            terms.append(run)
        else:
            terms.extend(run[i : i + 2] for i in range(len(run) - 1))
    terms.extend(_NON_CJK_TOKEN_RE.findall(_CJK_RUN_RE.sub(" ", lowered)))
    deduped: list[str] = []
    for term in terms:
        if term not in deduped:
            deduped.append(term)
    return deduped


def search_leaves(
    registry: VaultRegistry,
    config: VaultConfig,
    query: str,
    *,
    tree: str | None = None,
    branch: str | None = None,
    size_band: str | None = None,
    limit: int = 20,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Search leaves at section granularity and return evidence-bound results."""
    del registry
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Search query cannot be empty")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Search limit must be 1..100")
    if size_band is not None and size_band not in {"optimal", "acceptable", "oversized", "empty"}:
        raise ValueError(f"Unknown size_band: {size_band!r}")
    branch_filter = validate_branch_name(branch) if branch is not None else None

    scan = _scan_forest(config, tree=tree, cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    checked_at = scan["checked_at"]
    phrase = query.strip().casefold()
    terms = _query_terms(query)
    scored: list[dict[str, Any]] = []

    for parsed_branch in scan["branches"]:
        if branch_filter is not None and parsed_branch.branch != branch_filter:
            continue
        for leaf in parsed_branch.leaves:
            if size_band is not None and leaf.size_band != size_band:
                continue
            head_lower = leaf.heading.casefold()
            body_lower = leaf.body.casefold()
            score = 0.0
            if phrase in head_lower:
                score += 10.0
            if phrase in body_lower:
                score += 5.0
            matched_terms = 0
            for term in terms:
                hit_head = term in head_lower
                hit_body = term in body_lower
                if hit_head or hit_body:
                    matched_terms += 1
                    score += (2.0 if hit_head else 0.0) + (1.0 if hit_body else 0.0)
            if score <= 0.0:
                continue
            if terms:
                score += 3.0 * (matched_terms / len(terms))
            item = leaf.to_dict()
            item["file_sha256"] = parsed_branch.file_sha256
            item["score"] = round(score, 4)
            path_parts = [*leaf.section_path, leaf.heading]
            item["title"] = f"{leaf.tree}/{leaf.branch} > {' / '.join(path_parts)}"
            item["excerpt"] = leaf.raw_text
            item["evidence"] = leaf_evidence_envelope(
                config, leaf, parsed_branch.file_sha256, checked_at=checked_at
            )
            scored.append(item)

    scored.sort(key=lambda row: (-row["score"], row["leaf_id"]))
    return {
        "schema_version": 1,
        "vault": config.id,
        "query": query,
        "tree": tree,
        "branch": branch_filter,
        "size_band": size_band,
        "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
        "total_matches": len(scored),
        "returned_count": min(limit, len(scored)),
        "results": scored[:limit],
    }


def check_forest(
    registry: VaultRegistry,
    config: VaultConfig,
    *,
    tree: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Run non-blocking SRP size-band and structural health checks across the Forest."""
    del registry
    scan = _scan_forest(config, tree=tree, cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    all_leaves = [leaf for branch in scan["branches"] for leaf in branch.leaves]
    findings = scan["findings"]
    warning_count = sum(1 for item in findings if item["severity"] == "warning")
    info_count = sum(1 for item in findings if item["severity"] == "info")
    return {
        "schema_version": 1,
        "vault": config.id,
        "tree": tree,
        "checked_at": scan["checked_at"],
        "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
        "tree_count": len(scan["trees"]),
        "branch_count": len(scan["branches"]),
        "leaf_count": len(all_leaves),
        "band_counts": _count_bands(all_leaves),
        "warning_count": warning_count,
        "info_count": info_count,
        "finding_count": len(findings),
        "findings": findings,
    }


def _resolve_leaf_for_read(
    parsed_branch: ParsedBranch, heading: str, occurrence: int | None
) -> ParsedLeaf:
    matches = [leaf for leaf in parsed_branch.leaves if leaf.heading == heading]
    if not matches:
        raise ValueError(f"Leaf not found: {parsed_branch.tree}/{parsed_branch.branch}#{heading}")
    if occurrence is None:
        if len(matches) > 1:
            raise ValueError(
                f"Ambiguous duplicate leaf heading '{heading}' in "
                f"{parsed_branch.tree}/{parsed_branch.branch}; specify ~occurrence"
            )
        return matches[0]
    for leaf in matches:
        if leaf.occurrence == occurrence:
            return leaf
    raise ValueError(
        f"Leaf occurrence #{occurrence} not found: "
        f"{parsed_branch.tree}/{parsed_branch.branch}#{heading}"
    )


def assemble_leaves(
    registry: VaultRegistry,
    config: VaultConfig,
    leaf_ids: list[str],
    *,
    output_format: str = "markdown",
    include_headings: bool = True,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Ephemerally assemble selected leaves into an ordered expression bundle (stdout only)."""
    del registry
    if not leaf_ids:
        raise ValueError("Select at least one --leaf to assemble")
    if output_format not in {"markdown", "json"}:
        raise ValueError("output_format must be 'markdown' or 'json'")

    scan = _scan_forest(config, cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    checked_at = scan["checked_at"]
    by_branch: dict[tuple[str, str], ParsedBranch] = {
        (branch.tree, branch.branch): branch for branch in scan["branches"]
    }

    selected: list[dict[str, Any]] = []
    md_blocks: list[str] = []
    total_cjk = 0
    total_en = 0
    total_sec = 0.0

    for selector in leaf_ids:
        tree_name, branch_stem, heading, occurrence = parse_leaf_selector(selector)
        parsed_branch = by_branch.get((tree_name, branch_stem))
        if parsed_branch is None:
            raise ValueError(f"Forest branch not found for leaf {selector!r}")
        leaf = _resolve_leaf_for_read(parsed_branch, heading, occurrence)
        envelope = leaf_evidence_envelope(
            config, leaf, parsed_branch.file_sha256, checked_at=checked_at
        )
        total_cjk += leaf.cjk_chars
        total_en += leaf.en_words
        total_sec += leaf.duration_sec
        rendered_piece = leaf.raw_text if include_headings else leaf.body
        if rendered_piece:
            md_blocks.append(rendered_piece)
        selected.append(
            {
                "leaf_id": leaf.leaf_id,
                "tree": leaf.tree,
                "branch": leaf.branch,
                "relative_path": leaf.relative_path,
                "heading": leaf.heading,
                "heading_level": leaf.heading_level,
                "section_path": list(leaf.section_path),
                "line_start": leaf.line_start,
                "line_end": leaf.line_end,
                "file_sha256": parsed_branch.file_sha256,
                "leaf_sha256": leaf.leaf_sha256,
                "duration_sec": leaf.duration_sec,
                "size_band": leaf.size_band,
                "cjk_chars": leaf.cjk_chars,
                "en_words": leaf.en_words,
                "text": leaf.raw_text,
                "body": leaf.body,
                "evidence": envelope,
            }
        )

    total_sec = round(total_sec, 1)
    basis = speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    rendered_markdown = "\n\n".join(md_blocks)
    if rendered_markdown:
        rendered_markdown += "\n"

    return {
        "schema_version": 1,
        "vault": config.id,
        "ephemeral": True,
        "persisted": False,
        "output_format": output_format,
        "include_headings": include_headings,
        "speaking_rate_basis": basis,
        "leaf_count": len(selected),
        "total_duration_sec": total_sec,
        "total_cjk_chars": total_cjk,
        "total_en_words": total_en,
        "leaves": selected,
        "rendered_markdown": rendered_markdown,
    }


def _require_tree_dir(config: VaultConfig, tree_name: str) -> str:
    clean_tree = validate_tree_name(tree_name)
    forest_root = config.root_path / FOREST_ROOT_DIR
    tree_dir = forest_root / clean_tree
    try:
        info = tree_dir.lstat()
    except FileNotFoundError:
        raise FileNotFoundError(
            f"Forest tree folder does not exist: {FOREST_ROOT_DIR}/{clean_tree}"
        ) from None
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or is_reparse(info):
        raise ValueError(f"Forest tree must be a regular directory: {FOREST_ROOT_DIR}/{clean_tree}")
    return clean_tree


def _require_branch_doc(config: VaultConfig, rel_path: str) -> TextDocument:
    raw = secure_read_bytes(config.root_path, rel_path)
    if not is_forest_branch(raw):
        raise ValueError(
            f"Target note is not a Forest branch (missing `type: branch` frontmatter): {rel_path}"
        )
    return TextDocument(raw)


def init_tree(
    registry: VaultRegistry,
    config: VaultConfig,
    tree_name: str,
    *,
    preview: bool = False,
) -> dict[str, Any]:
    """Explicitly provision a new empty topic-tree folder under `200_Area/`."""
    clean_tree = validate_tree_name(tree_name)
    current = registry.resolve(config.id)
    if current.root_path != config.root_path:
        raise ValueError("Forest Vault binding changed")
    if not preview and current.write_policy not in {"append-create", "reviewed-edit"}:
        raise PermissionError("Vault is read-only; enable an explicit write policy first")

    forest_root = current.root_path / FOREST_ROOT_DIR
    try:
        forest_info = forest_root.lstat()
    except FileNotFoundError:
        raise FileNotFoundError(f"Forest root directory does not exist: {FOREST_ROOT_DIR}") from None
    if not stat.S_ISDIR(forest_info.st_mode) or _is_link_or_reparse(forest_root):
        raise ValueError(f"Forest root must be a regular directory: {FOREST_ROOT_DIR}")

    tree_dir = forest_root / clean_tree
    try:
        tree_dir.lstat()
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError(f"Forest tree target already exists: {FOREST_ROOT_DIR}/{clean_tree}")

    rel_dir = f"{FOREST_ROOT_DIR}/{clean_tree}"
    if preview:
        return {
            "status": "preview",
            "committed": False,
            "tree": clean_tree,
            "relative_path": rel_dir,
            "message": f"Preview: init-tree -> {rel_dir}",
        }

    ensure_directory_tree(forest_root, tree_dir)
    return {
        "status": "success",
        "committed": True,
        "tree": clean_tree,
        "relative_path": rel_dir,
        "message": f"Initialized topic folder '{clean_tree}' at {rel_dir}",
    }


def add_branch(
    registry: VaultRegistry,
    config: VaultConfig,
    tree_name: str,
    branch_name: str,
    *,
    title: str | None = None,
    intro: str = "",
    body: str = "",
    tags: tuple[str, ...] = (),
    preview: bool = False,
    idempotency_key: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Create a new `type: branch` Markdown file (optionally with batch sections) in one transaction."""
    clean_tree = _require_tree_dir(config, tree_name)
    clean_branch = validate_branch_name(branch_name)
    rel_path = f"{FOREST_ROOT_DIR}/{clean_tree}/{clean_branch}.md"

    def prepare() -> DocumentProposal:
        try:
            secure_read_bytes(config.root_path, rel_path)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(f"Forest branch already exists: {rel_path}")
        payload = render_new_branch(clean_branch, title=title, intro=intro, body=body, tags=tags)
        parsed = parse_branch(
            clean_tree, clean_branch, rel_path, payload, cjk_cpm=cjk_cpm, en_wpm=en_wpm
        )
        findings = lint_branch(parsed)
        band_counts = _count_bands(parsed.leaves)
        total_sec = round(sum(leaf.duration_sec for leaf in parsed.leaves), 1)
        warning_count = sum(1 for item in findings if item["severity"] == "warning")
        info_count = sum(1 for item in findings if item["severity"] == "info")
        summary_suffix = (
            f" ({len(parsed.leaves)} leaves, ~{total_sec}s)" if parsed.leaves else ""
        )
        return DocumentProposal(
            path=rel_path,
            content=payload,
            expected_sha256=None,
            metadata={
                "operation": "forest_add_branch",
                "tree": clean_tree,
                "branch": clean_branch,
                "relative_path": rel_path,
                "leaf_count": len(parsed.leaves),
                "band_counts": band_counts,
                "total_duration_sec": total_sec,
                "warning_count": warning_count,
                "info_count": info_count,
                "findings": findings,
                "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
                "message": f"Created branch {rel_path}{summary_suffix}",
            },
        )

    return _execute(
        registry,
        config,
        {
            "operation": "forest_add_branch",
            "tree": clean_tree,
            "branch": clean_branch,
            "title": title,
            "intro": intro,
            "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "tags": list(tags),
        },
        prepare,
        preview=preview,
        idempotency_key=idempotency_key,
    )


def add_leaf(
    registry: VaultRegistry,
    config: VaultConfig,
    tree_name: str,
    branch_name: str,
    *,
    heading: str,
    body: str,
    level: int = 2,
    preview: bool = False,
    idempotency_key: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Append a heading leaf (`##`..`######`) to an existing `type: branch` note."""
    if type(level) is not int or not 2 <= level <= 6:
        raise ValueError("Leaf heading level must be between 2 and 6")
    clean_tree = _require_tree_dir(config, tree_name)
    clean_branch = validate_branch_name(branch_name)
    rel_path = f"{FOREST_ROOT_DIR}/{clean_tree}/{clean_branch}.md"
    estimate_spoken_duration(heading, body, cjk_cpm=cjk_cpm, en_wpm=en_wpm)

    def prepare() -> DocumentProposal:
        doc = _require_branch_doc(config, rel_path)
        updated = build_append_leaf(doc, heading, body, level=level)
        parsed_after = parse_branch(
            clean_tree, clean_branch, rel_path, updated, cjk_cpm=cjk_cpm, en_wpm=en_wpm
        )
        new_leaf = parsed_after.leaves[-1]
        return DocumentProposal(
            path=rel_path,
            content=updated,
            expected_sha256=doc.checksum,
            metadata={
                "operation": "forest_add_leaf",
                "tree": clean_tree,
                "branch": clean_branch,
                "relative_path": rel_path,
                "leaf_id": new_leaf.leaf_id,
                "heading_level": new_leaf.heading_level,
                "section_path": list(new_leaf.section_path),
                "duration_sec": new_leaf.duration_sec,
                "size_band": new_leaf.size_band,
                "speaking_rate_basis": new_leaf.speaking_rate_basis,
                "srp_hint": _srp_hint(new_leaf.size_band, new_leaf.duration_sec),
                "message": (
                    f"Appended leaf '{new_leaf.leaf_id}' "
                    f"({new_leaf.duration_sec}s, {new_leaf.size_band})"
                ),
            },
        )

    return _execute(
        registry,
        config,
        {
            "operation": "forest_add_leaf",
            "tree": clean_tree,
            "branch": clean_branch,
            "heading": heading.strip(),
            "level": level,
            "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        },
        prepare,
        preview=preview,
        idempotency_key=idempotency_key,
    )


def replace_leaf(
    registry: VaultRegistry,
    config: VaultConfig,
    leaf_id: str,
    *,
    new_heading: str | None = None,
    body: str,
    expected_sha256: str | None = None,
    preview: bool = False,
    idempotency_key: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Replace one leaf section inside a verified `type: branch` note."""
    tree_name, branch_stem, heading, occurrence = parse_leaf_selector(leaf_id)
    _require_tree_dir(config, tree_name)
    rel_path = f"{FOREST_ROOT_DIR}/{tree_name}/{branch_stem}.md"

    def prepare() -> DocumentProposal:
        doc = _require_branch_doc(config, rel_path)
        if expected_sha256 is not None and doc.checksum != expected_sha256:
            raise RuntimeError(
                f"Compare-and-swap failed for {rel_path}: "
                f"expected {expected_sha256}, found {doc.checksum}"
            )
        updated, old_leaf = build_replace_leaf(
            doc,
            tree_name,
            branch_stem,
            rel_path,
            heading,
            new_heading=new_heading,
            new_body=body,
            occurrence=occurrence,
        )
        final_heading = new_heading.strip() if new_heading is not None else old_leaf.heading
        metrics = estimate_spoken_duration(
            final_heading, body, cjk_cpm=cjk_cpm, en_wpm=en_wpm
        )
        return DocumentProposal(
            path=rel_path,
            content=updated,
            expected_sha256=doc.checksum,
            metadata={
                "operation": "forest_replace_leaf",
                "tree": tree_name,
                "branch": branch_stem,
                "relative_path": rel_path,
                "replaced_leaf_id": old_leaf.leaf_id,
                "heading": final_heading,
                "duration_sec": metrics["duration_sec"],
                "size_band": metrics["size_band"],
                "speaking_rate_basis": metrics["speaking_rate_basis"],
                "srp_hint": _srp_hint(metrics["size_band"], metrics["duration_sec"]),
                "message": (
                    f"Replaced leaf '{old_leaf.leaf_id}' -> '{final_heading}' "
                    f"({metrics['duration_sec']}s, {metrics['size_band']})"
                ),
            },
        )

    return _execute(
        registry,
        config,
        {
            "operation": "forest_replace_leaf",
            "leaf_id": leaf_id,
            "new_heading": new_heading.strip() if new_heading is not None else None,
            "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "expected_sha256": expected_sha256,
        },
        prepare,
        preview=preview,
        idempotency_key=idempotency_key,
    )


def split_leaf(
    registry: VaultRegistry,
    config: VaultConfig,
    leaf_id: str,
    *,
    parts: list[tuple[str, str]],
    expected_sha256: str | None = None,
    preview: bool = False,
    idempotency_key: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Split one leaf into two or more ordered `##` leaves inside a `type: branch` note."""
    if len(parts) < 2:
        raise ValueError("split-leaf requires at least 2 parts")
    tree_name, branch_stem, heading, occurrence = parse_leaf_selector(leaf_id)
    _require_tree_dir(config, tree_name)
    rel_path = f"{FOREST_ROOT_DIR}/{tree_name}/{branch_stem}.md"

    def prepare() -> DocumentProposal:
        doc = _require_branch_doc(config, rel_path)
        if expected_sha256 is not None and doc.checksum != expected_sha256:
            raise RuntimeError(
                f"Compare-and-swap failed for {rel_path}: "
                f"expected {expected_sha256}, found {doc.checksum}"
            )
        updated, old_leaf = build_split_leaf(
            doc,
            tree_name,
            branch_stem,
            rel_path,
            heading,
            parts,
            occurrence=occurrence,
        )
        part_summaries = []
        for part_heading, part_body in parts:
            metrics = estimate_spoken_duration(
                part_heading, part_body, cjk_cpm=cjk_cpm, en_wpm=en_wpm
            )
            part_summaries.append(
                {
                    "heading": part_heading.strip(),
                    "duration_sec": metrics["duration_sec"],
                    "size_band": metrics["size_band"],
                    "srp_hint": _srp_hint(metrics["size_band"], metrics["duration_sec"]),
                }
            )
        return DocumentProposal(
            path=rel_path,
            content=updated,
            expected_sha256=doc.checksum,
            metadata={
                "operation": "forest_split_leaf",
                "tree": tree_name,
                "branch": branch_stem,
                "relative_path": rel_path,
                "source_leaf_id": old_leaf.leaf_id,
                "parts": part_summaries,
                "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
                "message": f"Split '{old_leaf.leaf_id}' into {len(part_summaries)} leaves",
            },
        )

    return _execute(
        registry,
        config,
        {
            "operation": "forest_split_leaf",
            "leaf_id": leaf_id,
            "parts": [
                {"heading": h.strip(), "body_sha256": hashlib.sha256(b.encode("utf-8")).hexdigest()}
                for h, b in parts
            ],
            "expected_sha256": expected_sha256,
        },
        prepare,
        preview=preview,
        idempotency_key=idempotency_key,
    )


def _srp_hint(size_band: str, duration_sec: float) -> str | None:
    if size_band == "oversized":
        return (
            f"预计 {duration_sec}s（超过 60s），建议按单一职责原则拆分为多片 30s 内原子知识点。"
        )
    if size_band == "acceptable":
        return (
            f"预计 {duration_sec}s（30-60s 区间），可检查是否混入多个认知增量并进一步拆小。"
        )
    return None
