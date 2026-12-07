"""Application service for the 200_Area Forest content container (frontmatter `type: branch`)."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from capture_broker import (
    FOREST_MOC_OPERATION,
    commit_capture_plan,
    create_document_plan,
)
from evidence_contract import EvidenceEnvelope, NativeLocator, SourceRef
from forest_audit import (
    DEFAULT_MIN_SIMILARITY,
    DEFAULT_TOP_REFURBISH,
    audit_forest_data,
)
from forest_intake import (
    DEFAULT_MAX_BATCH_FILES,
    DEFAULT_MAX_CHUNK_CHARS,
    _resolve_local_source,
    attach_companion_asset,
    find_ledger_matches,
    ingest_material,
    ingest_materials,
    list_ledger_records,
    record_ingestion,
    suggest_forest_placement,
)
from forest_parser import (
    CJK_RUN_RE,
    DEFAULT_CJK_CPM,
    DEFAULT_EN_WPM,
    FOREST_ROOT_DIR,
    NON_CJK_TOKEN_RE,
    VALID_SIZE_BANDS,
    ParsedBranch,
    ParsedLeaf,
    build_append_leaf,
    build_batch_append_leaves,
    build_insert_leaf,
    build_replace_leaf,
    build_split_leaf,
    count_size_bands,
    estimate_spoken_duration,
    is_forest_branch,
    iter_cjk_bigrams,
    iter_vault_branches,
    lint_branch,
    parse_branch,
    parse_leaf_selector,
    render_new_branch,
    select_leaf,
    speaking_rate_basis,
    validate_branch_name,
    validate_tree_name,
)
from forest_scan import (
    DEFAULT_RESEARCH_OFFICE_MIN_BYTES,
    DEFAULT_SCAN_MAX_FILES,
    scan_sources,
)
from memory_service import DocumentProposal, _execute, plan_summary
from registry import VaultConfig, VaultRegistry
from secure_io import (
    ensure_directory_tree,
    is_link_or_reparse,
    is_reparse,
    secure_read_bytes,
    secure_read_source_bytes,
    utc_now_iso,
)
from text_document import TextDocument
import vault_service

_WIKILINK_RE = re.compile(r"\[\[([^\[\]\r\n]+)\]\]")
_SLIDE_VISUAL_ASSET_RE = re.compile(
    r"!\[\[[^\[\]\r\n]+\]\]"
    r"|\[\[[^\[\]\r\n]*_资料/[^\[\]\r\n]+\]\]"
    r"|!\[[^\]\r\n]*\]\([^)\r\n]+\)"
)
_SLIDE_EMBED_ONLY_RE = re.compile(
    r"!\[\[[^\[\]\r\n]+\]\]|!\[[^\]\r\n]*\]\([^)\r\n]+\)"
)
_SLIDE_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*+]|(?:\d+[.)]))\s+")
_SLIDE_QUOTE_PREFIX_RE = re.compile(r"^\s*>\s*")
_SLIDE_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?])\s*|(?<=\.)\s+")
_WHITESPACE_RE = re.compile(r"\s+")
_SEARCH_EXCERPT_MAX_CHARS = 280
_MOC_SYNC_START = "<!-- kr:moc-sync:start -->"
_MOC_SYNC_END = "<!-- kr:moc-sync:end -->"
_TREE_MOC_AUTO_HEADING = "## 新增待整理枝干"
_FOREST_MOC_AUTO_HEADING = "## 新增待整理主题树"


def _resolve_config(
    registry: VaultRegistry,
    vault_ref: VaultConfig | str | None = None,
) -> VaultConfig:
    if isinstance(vault_ref, VaultConfig):
        return vault_ref
    return registry.resolve(vault_ref)


def _extract_wikilink_targets(text: str) -> tuple[set[str], set[str]]:
    """Return (folded_basenames, folded_path_segments) referenced by wikilinks in `text`."""
    basenames: set[str] = set()
    segments: set[str] = set()
    for match in _WIKILINK_RE.finditer(text):
        inner = match.group(1)
        target = inner.split("|", 1)[0].split("#", 1)[0].strip()
        if not target:
            continue
        normalized = target.replace("\\", "/").strip("/")
        if not normalized:
            continue
        if normalized.casefold().endswith(".md"):
            normalized = normalized[:-3]
        parts = [part.strip() for part in normalized.split("/") if part.strip()]
        if not parts:
            continue
        basenames.add(parts[-1].casefold())
        for part in parts:
            segments.add(part.casefold())
    return basenames, segments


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
    branch: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
    include_heading: bool = True,
    include_lint: bool = False,
) -> dict[str, Any]:
    checked_at = utc_now_iso()
    unmigrated_counts: dict[str, int] = {}
    branches: list[ParsedBranch] = []
    branches_by_tree: dict[str, list[ParsedBranch]] = {}
    structural_findings: list[dict[str, Any]] = []

    for parsed in iter_vault_branches(
        config.root_path,
        tree=tree,
        branch=branch,
        cjk_cpm=cjk_cpm,
        en_wpm=en_wpm,
        include_heading=include_heading,
        unmigrated_counts=unmigrated_counts,
    ):
        branches.append(parsed)
        branches_by_tree.setdefault(parsed.tree, []).append(parsed)
        if include_lint:
            structural_findings.extend(lint_branch(parsed))

    trees: list[dict[str, Any]] = []
    for tree_name, tree_branches in branches_by_tree.items():
        tree_leaves = [leaf for b in tree_branches for leaf in b.leaves]
        trees.append(
            {
                "tree": tree_name,
                "relative_path": f"{FOREST_ROOT_DIR}/{tree_name}",
                "branch_count": len(tree_branches),
                "unmigrated_note_count": unmigrated_counts.get(tree_name, 0),
                "leaf_count": len(tree_leaves),
                "band_counts": count_size_bands(tree_leaves),
                "total_duration_sec": round(sum(leaf.duration_sec for leaf in tree_leaves), 1),
            }
        )

    return {
        "checked_at": checked_at,
        "trees": trees,
        "branches": branches,
        "findings": structural_findings,
    }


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
                "band_counts": count_size_bands(branch.leaves),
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
    if size_band is not None and size_band not in VALID_SIZE_BANDS:
        raise ValueError(f"Unknown size_band: {size_band!r}")
    branch_filter = validate_branch_name(branch) if branch is not None else None
    scan = _scan_forest(config, tree=tree, branch=branch_filter, cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    checked_at = scan["checked_at"]
    items: list[dict[str, Any]] = []
    for parsed_branch in scan["branches"]:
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
    terms = list(iter_cjk_bigrams(lowered))
    terms.extend(NON_CJK_TOKEN_RE.findall(CJK_RUN_RE.sub(" ", lowered)))
    return list(dict.fromkeys(terms))


def _build_search_excerpt(
    raw_text: str,
    phrase: str,
    terms: Sequence[str],
    *,
    max_chars: int = _SEARCH_EXCERPT_MAX_CHARS,
) -> str:
    """Return a concise <= max_chars snippet centered around the first matched term."""
    compact = _WHITESPACE_RE.sub(" ", raw_text).strip()
    if len(compact) <= max_chars:
        return compact

    lowered = compact.casefold()
    hit_pos = -1
    hit_len = 0
    if phrase:
        pos = lowered.find(phrase)
        if pos != -1:
            hit_pos = pos
            hit_len = len(phrase)
    if hit_pos == -1:
        for term in terms:
            pos = lowered.find(term)
            if pos != -1:
                hit_pos = pos
                hit_len = len(term)
                break

    if hit_pos == -1:
        return compact[: max(1, max_chars - 1)].rstrip() + "…"

    lead_before = min(60, max(0, (max_chars - hit_len) // 3))
    start = max(0, hit_pos - lead_before)
    end = min(len(compact), start + max_chars)

    has_prefix = start > 0
    has_suffix = end < len(compact)
    ellipsis_cost = (1 if has_prefix else 0) + (1 if has_suffix else 0)
    if ellipsis_cost:
        inner_budget = max(1, max_chars - ellipsis_cost)
        start = max(0, min(start, hit_pos))
        end = min(len(compact), start + inner_budget)
        if end < hit_pos + hit_len and hit_len <= inner_budget:
            end = min(len(compact), hit_pos + hit_len)
            start = max(0, end - inner_budget)
        has_prefix = start > 0
        has_suffix = end < len(compact)

    snippet = compact[start:end].strip()
    result = f"{'…' if has_prefix else ''}{snippet}{'…' if has_suffix else ''}"
    if len(result) > max_chars:
        result = result[: max(1, max_chars - 1)].rstrip() + "…"
    return result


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
    if size_band is not None and size_band not in VALID_SIZE_BANDS:
        raise ValueError(f"Unknown size_band: {size_band!r}")
    branch_filter = validate_branch_name(branch) if branch is not None else None

    scan = _scan_forest(config, tree=tree, branch=branch_filter, cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    checked_at = scan["checked_at"]
    phrase = query.strip().casefold()
    terms = _query_terms(query)
    scored_hits: list[tuple[float, str, ParsedBranch, ParsedLeaf]] = []

    for parsed_branch in scan["branches"]:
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
            scored_hits.append((round(score, 4), leaf.leaf_id, parsed_branch, leaf))

    scored_hits.sort(key=lambda row: (-row[0], row[1]))
    results: list[dict[str, Any]] = []
    for score_val, _leaf_id, parsed_branch, leaf in scored_hits[:limit]:
        item = leaf.to_dict()
        item["file_sha256"] = parsed_branch.file_sha256
        item["score"] = score_val
        path_parts = [*leaf.section_path, leaf.heading]
        item["title"] = f"{leaf.tree}/{leaf.branch} > {' / '.join(path_parts)}"
        item["excerpt"] = _build_search_excerpt(leaf.raw_text, phrase, terms)
        item["evidence"] = leaf_evidence_envelope(
            config, leaf, parsed_branch.file_sha256, checked_at=checked_at
        )
        results.append(item)

    return {
        "schema_version": 1,
        "vault": config.id,
        "query": query,
        "tree": tree,
        "branch": branch_filter,
        "size_band": size_band,
        "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
        "total_matches": len(scored_hits),
        "returned_count": len(results),
        "results": results,
    }


def _detect_moc_drift_findings(
    config: VaultConfig,
    trees: list[dict[str, Any]],
    branches: list[ParsedBranch],
) -> list[dict[str, Any]]:
    """Detect branches not yet linked in existing `200_Area/<Tree>/_MOC.md` files."""
    branches_by_tree: dict[str, list[ParsedBranch]] = {}
    for branch in branches:
        branches_by_tree.setdefault(branch.tree, []).append(branch)

    drift_findings: list[dict[str, Any]] = []
    for tree_row in trees:
        tree_name = tree_row["tree"]
        moc_rel = f"{FOREST_ROOT_DIR}/{tree_name}/_MOC.md"
        moc_path = config.root_path / moc_rel
        try:
            info = moc_path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode) or is_reparse(info):
            continue
        raw_moc = secure_read_source_bytes(config.root_path, moc_rel)
        moc_text = TextDocument(raw_moc).text
        linked_basenames, _ = _extract_wikilink_targets(moc_text)
        tree_branches = branches_by_tree.get(tree_name, [])
        missing = [
            b.branch for b in tree_branches if b.branch.casefold() not in linked_basenames
        ]
        if missing:
            drift_findings.append(
                {
                    "tree": tree_name,
                    "branch": None,
                    "relative_path": moc_rel,
                    "leaf_id": None,
                    "heading": None,
                    "line_start": 1,
                    "line_end": 1,
                    "duration_sec": None,
                    "size_band": None,
                    "missing_branches": missing,
                    "code": "moc_drift",
                    "severity": "info",
                    "message": (
                        f"{moc_rel} 缺少 {len(missing)} 篇枝干链接"
                        f"（{', '.join(missing)}）；建议运行 "
                        f"`kr forest moc sync --tree {tree_name}` 同步。"
                    ),
                }
            )
    return drift_findings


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
    scan = _scan_forest(config, tree=tree, cjk_cpm=cjk_cpm, en_wpm=en_wpm, include_lint=True)
    all_leaves = [leaf for branch in scan["branches"] for leaf in branch.leaves]
    findings = [
        *scan["findings"],
        *_detect_moc_drift_findings(config, scan["trees"], scan["branches"]),
    ]
    unmigrated_note_count = sum(
        int(tree_row.get("unmigrated_note_count", 0)) for tree_row in scan["trees"]
    )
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
        "unmigrated_note_count": unmigrated_note_count,
        "leaf_count": len(all_leaves),
        "band_counts": count_size_bands(all_leaves),
        "warning_count": warning_count,
        "info_count": info_count,
        "finding_count": len(findings),
        "findings": findings,
    }


def audit_forest(
    registry: VaultRegistry,
    config: VaultConfig,
    *,
    tree: str | None = None,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    top_refurbish: int = DEFAULT_TOP_REFURBISH,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Run read-only quality grading, cross-leaf redundancy, and refurbishment queue audit."""
    del registry
    scan = _scan_forest(config, tree=tree, cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    drift_findings = _detect_moc_drift_findings(config, scan["trees"], scan["branches"])
    moc_drift_by_tree: dict[str, list[str]] = {
        str(item["tree"]): list(item.get("missing_branches", [])) for item in drift_findings
    }
    report = audit_forest_data(
        scan,
        moc_drift_by_tree=moc_drift_by_tree,
        min_similarity=min_similarity,
        top_refurbish=top_refurbish,
    )
    return {
        "schema_version": 1,
        "vault": config.id,
        "tree": tree,
        "checked_at": scan["checked_at"],
        "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
        **report,
    }


def _format_slide_duration(seconds: float) -> str:
    """Format speaking duration for slide blueprint headers (without leading `~`)."""
    s = max(0.0, float(seconds))
    if s < 120.0:
        return f"{s:.1f}s"
    if s < 3600.0:
        return f"{s / 60.0:.1f}m ({s:.0f}s)"
    hours, rem = divmod(int(s), 3600)
    minutes = rem // 60
    return f"{hours}h{minutes:02d}m ({s:.0f}s)"


def _extract_slide_visual_assets(body: str) -> list[str]:
    """Extract unique visual/asset refs (`![[...]]`, `[[..._资料/...]]`, `![alt](url)`)."""
    assets: list[str] = []
    seen: set[str] = set()
    for match in _SLIDE_VISUAL_ASSET_RE.finditer(body):
        ref = match.group(0).strip()
        if ref and ref not in seen:
            seen.add(ref)
            assets.append(ref)
    return assets


def _truncate_slide_cue(text: str, max_chars: int = 90) -> str:
    collapsed = _WHITESPACE_RE.sub(" ", text).strip()
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max_chars - 3].rstrip() + "..."


def _extract_slide_key_points(body: str, *, max_points: int = 4, max_chars: int = 90) -> list[str]:
    """Extract up to `max_points` concise 1-sentence cues from non-empty prose paragraphs."""
    paragraphs: list[str] = []
    current_lines: list[str] = []
    in_code_fence = False

    for raw_line in body.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith(("```", "~~~")):
            in_code_fence = not in_code_fence
            if current_lines:
                paragraphs.append(" ".join(current_lines))
                current_lines = []
            continue
        if in_code_fence:
            continue
        if not stripped:
            if current_lines:
                paragraphs.append(" ".join(current_lines))
                current_lines = []
            continue
        # Skip horizontal rules and markdown table rows
        if stripped in {"---", "***", "___"} or stripped.startswith("|"):
            if current_lines:
                paragraphs.append(" ".join(current_lines))
                current_lines = []
            continue
        cleaned_line = _SLIDE_VISUAL_ASSET_RE.sub("", raw_line)
        cleaned_line = _SLIDE_QUOTE_PREFIX_RE.sub("", cleaned_line)
        cleaned_line = _SLIDE_LIST_PREFIX_RE.sub("", cleaned_line).strip()
        if not cleaned_line:
            continue
        current_lines.append(cleaned_line)
    if current_lines:
        paragraphs.append(" ".join(current_lines))

    cues: list[str] = []
    if len(paragraphs) == 1:
        sentences = [
            seg.strip()
            for seg in _SLIDE_SENTENCE_SPLIT_RE.split(paragraphs[0])
            if seg.strip()
        ]
        for sentence in sentences[:max_points]:
            cues.append(_truncate_slide_cue(sentence, max_chars=max_chars))
    else:
        for para in paragraphs:
            if len(cues) >= max_points:
                break
            sentences = [
                seg.strip()
                for seg in _SLIDE_SENTENCE_SPLIT_RE.split(para)
                if seg.strip()
            ]
            first = sentences[0] if sentences else para
            cue = _truncate_slide_cue(first, max_chars=max_chars)
            if cue:
                cues.append(cue)
    return cues


def _clean_slide_speaker_notes(body: str) -> str:
    """Clean leaf body prose for verbatim spoken delivery, stripping raw image embeds."""
    cleaned_lines: list[str] = []
    for raw_line in body.splitlines():
        if not raw_line.strip():
            cleaned_lines.append("")
            continue
        without_embed = _SLIDE_EMBED_ONLY_RE.sub("", raw_line)
        if not without_embed.strip():
            continue
        cleaned_lines.append(without_embed.rstrip())
    text = "\n".join(cleaned_lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text or body.strip()


def _render_slides_blueprint(slides: list[dict[str, Any]], total_duration_sec: float) -> str:
    """Render an ephemeral Markdown Slide Deck Blueprint from structured slide dicts."""
    header = (
        f"# Slide Deck Blueprint ({len(slides)} slides · "
        f"~{_format_slide_duration(total_duration_sec)})"
    )
    sections: list[str] = [header]
    for slide in slides:
        block_lines: list[str] = [
            f"## Slide {slide['slide_no']}: {slide['action_title']}",
            (
                f"> 章节：{slide['section']} · 估时：{slide['duration_sec']}s "
                f"({slide['size_band']}) · 来源：{slide['leaf_id']}"
            ),
            "",
            "**页内要点参考**",
        ]
        points = slide["key_points_hint"]
        if points:
            for point in points:
                block_lines.append(f"- {point}")
        else:
            block_lines.append("- （见下方逐字稿）")
        if slide["visual_assets"]:
            block_lines.extend(["", "**视觉素材（_资料/图链）**"])
            for asset in slide["visual_assets"]:
                block_lines.append(f"- {asset}")
        block_lines.extend(
            [
                "",
                "**Speaker Notes（演讲逐字稿）**",
                "",
                slide["speaker_notes"],
            ]
        )
        sections.append("\n".join(block_lines).rstrip())
    return "\n\n---\n\n".join(sections) + "\n"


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
    if output_format not in {"markdown", "json", "slides"}:
        raise ValueError("output_format must be 'markdown', 'json', or 'slides'")

    checked_at = utc_now_iso()
    branch_cache: dict[tuple[str, str], ParsedBranch | None] = {}
    case_insensitive_fs = os.name == "nt"

    selected: list[dict[str, Any]] = []
    md_blocks: list[str] = []
    slides_blueprint: list[dict[str, Any]] = []
    total_cjk = 0
    total_en = 0
    total_sec = 0.0

    for idx, selector in enumerate(leaf_ids, start=1):
        tree_name, branch_stem, heading, occurrence = parse_leaf_selector(selector)
        cache_key = (
            (tree_name.casefold(), branch_stem.casefold())
            if case_insensitive_fs
            else (tree_name, branch_stem)
        )
        if cache_key not in branch_cache:
            try:
                found_branch = next(
                    iter_vault_branches(
                        config.root_path,
                        tree=tree_name,
                        branch=branch_stem,
                        cjk_cpm=cjk_cpm,
                        en_wpm=en_wpm,
                    ),
                    None,
                )
            except FileNotFoundError:
                found_branch = None
            branch_cache[cache_key] = found_branch
        parsed_branch = branch_cache[cache_key]
        if parsed_branch is None:
            raise ValueError(f"Forest branch not found for leaf {selector!r}")
        leaf = select_leaf(parsed_branch, heading, occurrence)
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
        if output_format == "slides":
            slides_blueprint.append(
                {
                    "slide_no": idx,
                    "action_title": leaf.heading,
                    "section": leaf.section_path[0] if leaf.section_path else leaf.branch,
                    "leaf_id": leaf.leaf_id,
                    "duration_sec": leaf.duration_sec,
                    "size_band": leaf.size_band,
                    "visual_assets": _extract_slide_visual_assets(leaf.body),
                    "key_points_hint": _extract_slide_key_points(leaf.body),
                    "speaker_notes": _clean_slide_speaker_notes(leaf.body),
                }
            )

    total_sec = round(total_sec, 1)
    basis = speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    rendered_markdown = "\n\n".join(md_blocks)
    if rendered_markdown:
        rendered_markdown += "\n"

    payload: dict[str, Any] = {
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
    if output_format == "slides":
        payload["slides"] = slides_blueprint
        payload["rendered_slides_markdown"] = _render_slides_blueprint(
            slides_blueprint, total_sec
        )
    return payload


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


def _require_branch_doc(
    config: VaultConfig,
    rel_path: str,
    *,
    expected_sha256: str | None = None,
) -> TextDocument:
    raw = secure_read_bytes(config.root_path, rel_path)
    if not is_forest_branch(raw):
        raise ValueError(
            f"Target note is not a Forest branch (missing `type: branch` frontmatter): {rel_path}"
        )
    doc = TextDocument(raw)
    if expected_sha256 is not None and doc.checksum != expected_sha256:
        raise RuntimeError(
            f"Compare-and-swap failed for {rel_path}: "
            f"expected {expected_sha256}, found {doc.checksum}"
        )
    return doc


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
    if not stat.S_ISDIR(forest_info.st_mode) or is_link_or_reparse(forest_root):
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
        band_counts = count_size_bands(parsed.leaves)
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


def _locate_inserted_leaf(
    parsed_before: ParsedBranch,
    parsed_after: ParsedBranch,
) -> ParsedLeaf:
    """Identify the newly inserted leaf by comparing pre/post terminal leaf sequences."""
    for idx, leaf in enumerate(parsed_after.leaves):
        if idx >= len(parsed_before.leaves):
            return leaf
        prev = parsed_before.leaves[idx]
        if (
            leaf.heading != prev.heading
            or leaf.heading_level != prev.heading_level
            or leaf.body != prev.body
        ):
            return leaf
    return parsed_after.leaves[-1]


def add_leaf(
    registry: VaultRegistry,
    config: VaultConfig,
    tree_name: str,
    branch_name: str,
    *,
    heading: str,
    body: str,
    level: int | None = None,
    under_heading: str | None = None,
    after_leaf_id: str | None = None,
    expected_sha256: str | None = None,
    preview: bool = False,
    idempotency_key: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Append or insert a heading leaf (`##`..`######`) into an existing `type: branch` note."""
    targeted = under_heading is not None or after_leaf_id is not None
    if not targeted:
        effective_level = 2 if level is None else level
        if type(effective_level) is not int or not 2 <= effective_level <= 6:
            raise ValueError("Leaf heading level must be between 2 and 6")
    elif level is not None and (type(level) is not int or not 2 <= level <= 6):
        raise ValueError("Leaf heading level must be between 2 and 6")

    clean_tree = _require_tree_dir(config, tree_name)
    clean_branch = validate_branch_name(branch_name)
    rel_path = f"{FOREST_ROOT_DIR}/{clean_tree}/{clean_branch}.md"
    estimate_spoken_duration(heading, body, cjk_cpm=cjk_cpm, en_wpm=en_wpm)

    def prepare() -> DocumentProposal:
        doc = _require_branch_doc(config, rel_path, expected_sha256=expected_sha256)
        if targeted:
            parsed_before = parse_branch(
                clean_tree, clean_branch, rel_path, doc.raw, cjk_cpm=cjk_cpm, en_wpm=en_wpm
            )
            updated = build_insert_leaf(
                doc,
                heading=heading,
                body=body,
                level=level,
                under_heading=under_heading,
                after_leaf_id=after_leaf_id,
                tree_name=clean_tree,
                branch_stem=clean_branch,
                relative_path=rel_path,
            )
            parsed_after = parse_branch(
                clean_tree, clean_branch, rel_path, updated, cjk_cpm=cjk_cpm, en_wpm=en_wpm
            )
            new_leaf = _locate_inserted_leaf(parsed_before, parsed_after)
            verb = "Inserted"
        else:
            effective = 2 if level is None else level
            updated = build_append_leaf(doc, heading, body, level=effective)
            parsed_after = parse_branch(
                clean_tree, clean_branch, rel_path, updated, cjk_cpm=cjk_cpm, en_wpm=en_wpm
            )
            new_leaf = parsed_after.leaves[-1]
            verb = "Appended"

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
                    f"{verb} leaf '{new_leaf.leaf_id}' "
                    f"({new_leaf.duration_sec}s, {new_leaf.size_band})"
                ),
            },
        )

    request_payload: dict[str, Any] = {
        "operation": "forest_add_leaf",
        "tree": clean_tree,
        "branch": clean_branch,
        "heading": heading.strip(),
        "level": level if targeted else (2 if level is None else level),
        "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
    }
    if targeted:
        request_payload["under_heading"] = under_heading
        request_payload["after_leaf_id"] = after_leaf_id
    if expected_sha256 is not None:
        request_payload["expected_sha256"] = expected_sha256

    return _execute(
        registry,
        config,
        request_payload,
        prepare,
        preview=preview,
        idempotency_key=idempotency_key,
    )


def add_leaves(
    registry: VaultRegistry,
    tree: str,
    branch: str,
    leaves: Sequence[dict[str, Any]],
    *,
    vault_ref: VaultConfig | str | None = None,
    preview: bool = False,
    expected_sha256: str | None = None,
    idempotency_key: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Batch-append multiple leaves to an existing `type: branch` note in one transaction."""
    config = _resolve_config(registry, vault_ref)
    if not isinstance(leaves, Sequence) or isinstance(leaves, (str, bytes)) or not leaves:
        raise ValueError("Batch append requires a non-empty sequence of leaf dicts")
    normalized_leaves = [dict(item) if isinstance(item, dict) else item for item in leaves]
    clean_tree = _require_tree_dir(config, tree)
    clean_branch = validate_branch_name(branch)
    rel_path = f"{FOREST_ROOT_DIR}/{clean_tree}/{clean_branch}.md"
    estimate_spoken_duration("", "", cjk_cpm=cjk_cpm, en_wpm=en_wpm)

    def prepare() -> DocumentProposal:
        doc = _require_branch_doc(config, rel_path, expected_sha256=expected_sha256)
        pre_append_line_count = len(doc.text.splitlines())
        updated = build_batch_append_leaves(doc, normalized_leaves)
        parsed_after = parse_branch(
            clean_tree, clean_branch, rel_path, updated, cjk_cpm=cjk_cpm, en_wpm=en_wpm
        )
        findings = lint_branch(parsed_after)
        band_counts = count_size_bands(parsed_after.leaves)
        total_sec = round(sum(leaf.duration_sec for leaf in parsed_after.leaves), 1)
        added_leaves = [
            leaf for leaf in parsed_after.leaves if leaf.line_start > pre_append_line_count
        ]
        warning_count = sum(1 for item in findings if item["severity"] == "warning")
        info_count = sum(1 for item in findings if item["severity"] == "info")
        return DocumentProposal(
            path=rel_path,
            content=updated,
            expected_sha256=doc.checksum,
            metadata={
                "operation": "forest_add_leaves",
                "tree": clean_tree,
                "branch": clean_branch,
                "relative_path": rel_path,
                "added_count": len(added_leaves),
                "added_leaf_ids": [leaf.leaf_id for leaf in added_leaves],
                "leaf_count": len(parsed_after.leaves),
                "band_counts": band_counts,
                "total_duration_sec": total_sec,
                "warning_count": warning_count,
                "info_count": info_count,
                "findings": findings,
                "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
                "message": (
                    f"Appended {len(added_leaves)} leaves to {rel_path} "
                    f"({len(parsed_after.leaves)} leaves, ~{total_sec}s)"
                ),
            },
        )

    digest_items = [
        {
            "heading": str(item.get("heading", "")).strip() if isinstance(item, dict) else "",
            "level": item.get("level", 2) if isinstance(item, dict) else 2,
            "body_sha256": hashlib.sha256(
                str(item.get("body", "")).encode("utf-8")
            ).hexdigest()
            if isinstance(item, dict)
            else "",
        }
        for item in normalized_leaves
    ]
    return _execute(
        registry,
        config,
        {
            "operation": "forest_add_leaves",
            "tree": clean_tree,
            "branch": clean_branch,
            "leaves": digest_items,
            "expected_sha256": expected_sha256,
        },
        prepare,
        preview=preview,
        idempotency_key=idempotency_key,
    )


def _commit_branch_mutation(
    registry: VaultRegistry,
    config: VaultConfig,
    leaf_id: str,
    *,
    operation: str,
    request_extra: dict[str, Any],
    mutate: Callable[[TextDocument, str, str, str, str, int | None], tuple[bytes, dict[str, Any]]],
    expected_sha256: str | None = None,
    preview: bool = False,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Validate leaf selector, enforce branch CAS, build DocumentProposal, and run broker."""
    tree_name, branch_stem, heading, occurrence = parse_leaf_selector(leaf_id)
    _require_tree_dir(config, tree_name)
    rel_path = f"{FOREST_ROOT_DIR}/{tree_name}/{branch_stem}.md"

    def prepare() -> DocumentProposal:
        doc = _require_branch_doc(config, rel_path, expected_sha256=expected_sha256)
        updated, extra_metadata = mutate(doc, tree_name, branch_stem, rel_path, heading, occurrence)
        return DocumentProposal(
            path=rel_path,
            content=updated,
            expected_sha256=doc.checksum,
            metadata={
                "operation": operation,
                "tree": tree_name,
                "branch": branch_stem,
                "relative_path": rel_path,
                **extra_metadata,
            },
        )

    return _execute(
        registry,
        config,
        {
            "operation": operation,
            "leaf_id": leaf_id,
            **request_extra,
            "expected_sha256": expected_sha256,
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

    def _mutate(
        doc: TextDocument,
        tree_name: str,
        branch_stem: str,
        rel_path: str,
        heading: str,
        occurrence: int | None,
    ) -> tuple[bytes, dict[str, Any]]:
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
        return updated, {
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
        }

    return _commit_branch_mutation(
        registry,
        config,
        leaf_id,
        operation="forest_replace_leaf",
        request_extra={
            "new_heading": new_heading.strip() if new_heading is not None else None,
            "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        },
        mutate=_mutate,
        expected_sha256=expected_sha256,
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

    def _mutate(
        doc: TextDocument,
        tree_name: str,
        branch_stem: str,
        rel_path: str,
        heading: str,
        occurrence: int | None,
    ) -> tuple[bytes, dict[str, Any]]:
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
        return updated, {
            "source_leaf_id": old_leaf.leaf_id,
            "parts": part_summaries,
            "speaking_rate_basis": speaking_rate_basis(cjk_cpm=cjk_cpm, en_wpm=en_wpm),
            "message": f"Split '{old_leaf.leaf_id}' into {len(part_summaries)} leaves",
        }

    return _commit_branch_mutation(
        registry,
        config,
        leaf_id,
        operation="forest_split_leaf",
        request_extra={
            "parts": [
                {"heading": h.strip(), "body_sha256": hashlib.sha256(b.encode("utf-8")).hexdigest()}
                for h, b in parts
            ],
        },
        mutate=_mutate,
        expected_sha256=expected_sha256,
        preview=preview,
        idempotency_key=idempotency_key,
    )


def _srp_hint(size_band: str, duration_sec: float) -> str | None:
    if size_band == "oversized":
        return (
            f"预计 {duration_sec}s（超过 300s 深度上限），建议按单一职责原则拆分为多片独立知识点。"
        )
    if size_band == "deep":
        return (
            f"预计 {duration_sec}s（deep 120-300s 深度档），确认是否适合作为完整专题模块或继续细拆。"
        )
    return None


def _compute_moc_update(
    existing_raw: bytes | None,
    *,
    rel_path: str,
    initial_header: str,
    auto_heading: str,
    entries: list[tuple[str, str]],
    is_linked: Any,
) -> tuple[bytes | None, list[str]]:
    """Compute non-destructive MOC content bytes, or None when already up to date."""
    if existing_raw is None:
        if not entries:
            return None, []
        lines = [
            initial_header,
            "",
            _MOC_SYNC_START,
            *[line for _, line in entries],
            _MOC_SYNC_END,
            "",
        ]
        return "\n".join(lines).encode("utf-8"), [key for key, _ in entries]

    doc = TextDocument(existing_raw)
    text, nl = doc.text, doc.newline
    start_idx = text.find(_MOC_SYNC_START)
    end_idx = text.find(_MOC_SYNC_END)
    if (start_idx == -1) != (end_idx == -1) or (start_idx != -1 and end_idx < start_idx):
        raise ValueError(f"Malformed kr:moc-sync markers in {rel_path}")

    if start_idx != -1:
        outside_text = text[:start_idx] + text[end_idx + len(_MOC_SYNC_END) :]
        basenames, segments = _extract_wikilink_targets(outside_text)
        missing = [(k, line) for k, line in entries if not is_linked(k, basenames, segments)]
        missing_keys = [k for k, _ in missing]
        if missing:
            block = nl.join([_MOC_SYNC_START, *[line for _, line in missing], _MOC_SYNC_END])
            updated_text = text[:start_idx] + block + text[end_idx + len(_MOC_SYNC_END) :]
            new_bytes = doc.encode(updated_text)
            if new_bytes == doc.raw:
                return None, missing_keys
            return new_bytes, missing_keys

        prefix = text[:start_idx]
        suffix = text[end_idx + len(_MOC_SYNC_END) :]
        stripped_prefix = prefix.rstrip(" \t\r\n")
        if stripped_prefix.endswith(auto_heading):
            cut = stripped_prefix[: -len(auto_heading)]
            if not cut or cut.endswith(("\n", "\r")):
                prefix = cut
        clean_prefix = prefix.rstrip(" \t\r\n")
        clean_suffix = suffix.lstrip(" \t\r\n")
        if clean_prefix and clean_suffix:
            updated_text = clean_prefix + nl + nl + clean_suffix
        elif clean_prefix:
            updated_text = clean_prefix + nl
        elif clean_suffix:
            updated_text = clean_suffix
        else:
            updated_text = ""
        if updated_text and not updated_text.endswith(("\n", "\r")):
            updated_text += nl
        new_bytes = doc.encode(updated_text)
        if new_bytes == doc.raw:
            return None, []
        return new_bytes, []

    basenames, segments = _extract_wikilink_targets(text)
    missing = [(k, line) for k, line in entries if not is_linked(k, basenames, segments)]
    missing_keys = [k for k, _ in missing]
    if not missing:
        return None, []

    leading = ""
    if text:
        if not text.endswith(("\r", "\n")):
            leading = nl * 2
        elif not text.endswith(nl * 2):
            leading = nl
    block = nl.join([_MOC_SYNC_START, *[line for _, line in missing], _MOC_SYNC_END])
    appendix = f"{leading}{auto_heading}{nl}{block}{nl}"
    return doc.raw + appendix.encode("utf-8"), missing_keys


def sync_moc(
    registry: VaultRegistry,
    vault_ref: VaultConfig | str | None = None,
    *,
    tree: str | None = None,
    preview: bool = False,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
) -> dict[str, Any]:
    """Deterministically and non-destructively sync per-tree `_MOC.md` and `_Forest_MOC.md`."""
    config = _resolve_config(registry, vault_ref)
    current = registry.resolve(config.id)
    if current.root_path != config.root_path:
        raise ValueError("Forest Vault binding changed")
    if not preview and current.write_policy not in {"append-create", "reviewed-edit"}:
        raise PermissionError("Vault is read-only; enable an explicit write policy first")

    clean_tree = validate_tree_name(tree) if tree is not None else None
    scan = _scan_forest(config, tree=clean_tree, cjk_cpm=cjk_cpm, en_wpm=en_wpm)
    state_dir = registry.vault_state_dir(config)

    branches_by_tree: dict[str, list[ParsedBranch]] = {}
    for parsed_branch in scan["branches"]:
        branches_by_tree.setdefault(parsed_branch.tree, []).append(parsed_branch)

    targets: list[dict[str, Any]] = []
    for tree_row in scan["trees"]:
        t_name = tree_row["tree"]
        t_branches = branches_by_tree.get(t_name, [])
        entries = [
            (
                b.branch,
                f"- [[{b.branch}]] — {len(b.leaves)} 叶 / "
                f"{round(sum(leaf.duration_sec for leaf in b.leaves), 1)}s",
            )
            for b in t_branches
        ]
        targets.append(
            {
                "scope": "tree",
                "tree": t_name,
                "relative_path": f"{FOREST_ROOT_DIR}/{t_name}/_MOC.md",
                "initial_header": (
                    f"# {t_name} — 目录导览\n\n"
                    "本目录由 KnowledgeRouter Forest 维护，仅自动更新标记区块；"
                    "区块外的人工整理内容将原样保留。"
                ),
                "auto_heading": _TREE_MOC_AUTO_HEADING,
                "entries": entries,
                "is_linked": lambda stem, basenames, _segments: stem.casefold() in basenames,
            }
        )

    if clean_tree is None and scan["trees"]:
        forest_entries = [
            (
                t_row["tree"],
                f"- [[{FOREST_ROOT_DIR}/{t_row['tree']}/_MOC|{t_row['tree']}]] — "
                f"{t_row['branch_count']} 枝 / {t_row['leaf_count']} 叶 / "
                f"{t_row['total_duration_sec']}s",
            )
            for t_row in scan["trees"]
        ]
        targets.append(
            {
                "scope": "forest",
                "tree": None,
                "relative_path": f"{FOREST_ROOT_DIR}/_Forest_MOC.md",
                "initial_header": (
                    "# Forest — 知识森林总览\n\n"
                    "本总览由 KnowledgeRouter Forest 维护，仅自动更新标记区块；"
                    "区块外的人工整理内容将原样保留。"
                ),
                "auto_heading": _FOREST_MOC_AUTO_HEADING,
                "entries": forest_entries,
                "is_linked": lambda t_name, _basenames, segments: t_name.casefold() in segments,
            }
        )

    # Phase 1: compute and validate all MOC updates before creating plans or committing anything.
    staged: list[dict[str, Any]] = []
    for target in targets:
        rel_path = target["relative_path"]
        try:
            existing_raw: bytes | None = secure_read_bytes(config.root_path, rel_path)
        except FileNotFoundError:
            existing_raw = None
        expected_sha256 = (
            hashlib.sha256(existing_raw).hexdigest() if existing_raw is not None else None
        )
        new_bytes, missing_items = _compute_moc_update(
            existing_raw,
            rel_path=rel_path,
            initial_header=target["initial_header"],
            auto_heading=target["auto_heading"],
            entries=target["entries"],
            is_linked=target["is_linked"],
        )
        staged.append(
            {
                "target": target,
                "rel_path": rel_path,
                "expected_sha256": expected_sha256,
                "new_bytes": new_bytes,
                "missing_items": missing_items,
            }
        )

    # Phase 2: prepare all document plans before committing any write to disk.
    planned_items: list[dict[str, Any]] = []
    for item in staged:
        new_bytes = item["new_bytes"]
        plan = (
            create_document_plan(
                config.root_path,
                state_dir,
                item["rel_path"],
                new_bytes,
                expected_sha256=item["expected_sha256"],
                operation=FOREST_MOC_OPERATION,
            )
            if new_bytes is not None
            else None
        )
        planned_items.append({**item, "plan": plan})

    results: list[dict[str, Any]] = []
    committed_any = False
    changed_count = 0
    up_to_date_count = 0
    sync_result: dict[str, Any] | None = None
    index_error: str | None = None

    try:
        for item in planned_items:
            target = item["target"]
            rel_path = item["rel_path"]
            missing_items = item["missing_items"]
            plan = item["plan"]
            if plan is None:
                up_to_date_count += 1
                results.append(
                    {
                        "scope": target["scope"],
                        "tree": target["tree"],
                        "relative_path": rel_path,
                        "status": "up_to_date",
                        "action": None,
                        "committed": False,
                        "missing_items": missing_items,
                    }
                )
                continue

            changed_count += 1
            if preview:
                results.append(
                    {
                        "scope": target["scope"],
                        "tree": target["tree"],
                        "relative_path": rel_path,
                        "status": "preview",
                        "action": plan.action,
                        "committed": False,
                        "missing_items": missing_items,
                        "plan_id": plan.plan_id,
                        "plan": plan_summary(plan),
                    }
                )
            else:
                mutation = commit_capture_plan(config.root_path, state_dir, plan)
                committed_any = True
                results.append(
                    {
                        "scope": target["scope"],
                        "tree": target["tree"],
                        "relative_path": rel_path,
                        "status": mutation.status,
                        "action": mutation.action,
                        "committed": True,
                        "missing_items": missing_items,
                        "plan_id": plan.plan_id,
                        "mutation": mutation.to_dict(),
                    }
                )
    finally:
        if not preview and committed_any:
            try:
                sync_result = vault_service.sync_vault(registry, registry.resolve(config.id))
            except (OSError, ValueError, RuntimeError) as exc:
                index_error = str(exc)

    if preview:
        overall_status = "preview" if changed_count else "up_to_date"
    elif committed_any:
        overall_status = "applied_pending_index" if index_error is not None else "success"
    else:
        overall_status = "up_to_date"

    summary_lines = [
        f"[{row['status']}] {row['relative_path']}"
        + (f" ({row['action']})" if row.get("action") else "")
        for row in results
    ]
    payload: dict[str, Any] = {
        "schema_version": 1,
        "vault": config.id,
        "tree": clean_tree,
        "preview": preview,
        "status": overall_status,
        "changed_count": changed_count,
        "up_to_date_count": up_to_date_count,
        "results": results,
        "sync": sync_result,
        "message": "\n".join(summary_lines) or "(no Forest trees to sync)",
    }
    if index_error is not None:
        payload["index_error"] = index_error
    return payload


def _dedup_status_from_matches(matches: dict[str, Any]) -> str:
    if matches.get("exact_hash_matches"):
        return "duplicate"
    if matches.get("same_name_other_hash_matches"):
        return "updated_version"
    return "new"


def _resolve_optional_config(
    registry: VaultRegistry | None,
    vault_ref: VaultConfig | str | None,
) -> VaultConfig | None:
    if vault_ref is not None:
        if registry is None and isinstance(vault_ref, VaultConfig):
            return vault_ref
        if registry is not None:
            return _resolve_config(registry, vault_ref)
    elif registry is not None:
        try:
            return registry.resolve(None)
        except KeyError:
            return None
    return None


def _enrich_bundle_with_ledger(
    bundle: dict[str, Any],
    *,
    registry: VaultRegistry | None,
    config: VaultConfig | None,
) -> dict[str, Any]:
    if config is None:
        return {
            **bundle,
            "vault": None,
            "dedup_status": None,
            "ledger_matches": None,
        }
    state_root = registry.state_root if registry is not None else None
    matches = find_ledger_matches(
        config.id,
        source_sha256=bundle["source_sha256"],
        source_name=bundle["source_name"],
        state_root=state_root,
        vault_root=config.root_path,
    )
    return {
        **bundle,
        "vault": config.id,
        "dedup_status": _dedup_status_from_matches(matches),
        "ledger_matches": matches,
    }


def ingest_material_for_vault(
    registry: VaultRegistry | None,
    source_path: str | Path,
    *,
    vault_ref: VaultConfig | str | None = None,
    max_chunk_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    ocr: bool = False,
    xberg: bool | str | None = None,
    officecli: bool | str | None = None,
) -> dict[str, Any]:
    """Ingest external material and enrich with ledger dedup status when a vault is resolved."""
    bundle = ingest_material(
        source_path,
        max_chunk_chars=max_chunk_chars,
        ocr=ocr,
        xberg=xberg,
        officecli=officecli,
    )
    config = _resolve_optional_config(registry, vault_ref)
    return _enrich_bundle_with_ledger(bundle, registry=registry, config=config)


def _is_existing_regular_dir(raw_path: str | Path) -> bool:
    raw = str(raw_path).strip()
    if not raw or ".." in Path(raw).parts:
        return False
    candidate = Path(raw).expanduser().absolute()
    try:
        info = candidate.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode) and not is_reparse(info)


def ingest_materials_for_vault(
    registry: VaultRegistry | None,
    source_paths: Sequence[str | Path] | str | Path,
    *,
    vault_ref: VaultConfig | str | None = None,
    max_chunk_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    max_files: int = DEFAULT_MAX_BATCH_FILES,
    ocr: bool = False,
    xberg: bool | str | None = None,
    officecli: bool | str | None = None,
) -> dict[str, Any]:
    """Ingest 1 regular file (single-file bundle) or >=2 paths / a directory (multi-source bundle)."""
    if isinstance(source_paths, (str, Path)):
        paths_list: list[str | Path] = [source_paths]
    elif isinstance(source_paths, Sequence) and not isinstance(source_paths, bytes):
        paths_list = list(source_paths)
    else:
        raise ValueError("source_paths must be a path or non-empty sequence of paths")

    if not paths_list:
        raise ValueError("Provide at least one local file or directory path to ingest")

    if len(paths_list) == 1 and not _is_existing_regular_dir(paths_list[0]):
        return ingest_material_for_vault(
            registry,
            paths_list[0],
            vault_ref=vault_ref,
            max_chunk_chars=max_chunk_chars,
            ocr=ocr,
            xberg=xberg,
            officecli=officecli,
        )

    batch = ingest_materials(
        paths_list,
        max_chunk_chars=max_chunk_chars,
        max_files=max_files,
        ocr=ocr,
        xberg=xberg,
        officecli=officecli,
    )
    config = _resolve_optional_config(registry, vault_ref)
    enriched_sources = [
        _enrich_bundle_with_ledger(src, registry=registry, config=config)
        for src in batch["sources"]
    ]
    return {
        **batch,
        "vault": config.id if config is not None else None,
        "sources": enriched_sources,
    }


def scan_sources_for_vault(
    registry: VaultRegistry | None,
    paths: Sequence[str | Path],
    *,
    vault_ref: VaultConfig | str | None = None,
    exclude_dirs: Sequence[str] = (),
    max_files: int = DEFAULT_SCAN_MAX_FILES,
    max_depth: int | None = None,
    hash_local: bool = False,
    include_skipped: bool = False,
    research_office_min_bytes: int = DEFAULT_RESEARCH_OFFICE_MIN_BYTES,
) -> dict[str, Any]:
    """Zero-read local source scanner with optional vault ledger cross-referencing."""
    config = _resolve_optional_config(registry, vault_ref)
    state_root = registry.state_root if registry is not None else None
    result = scan_sources(
        paths,
        vault_id=config.id if config is not None else None,
        exclude_dirs=exclude_dirs,
        max_files=max_files,
        max_depth=max_depth,
        hash_local=hash_local,
        include_skipped=include_skipped,
        research_office_min_bytes=research_office_min_bytes,
        state_root=state_root,
        vault_root=config.root_path if config is not None else None,
    )
    result["vault"] = config.id if config is not None else None
    return result


def suggest_placement(
    registry: VaultRegistry,
    *,
    query: str | None = None,
    source_path: str | Path | None = None,
    vault_ref: VaultConfig | str | None = None,
    top_trees: int = 3,
    top_branches: int = 5,
    top_leaves: int = 8,
) -> dict[str, Any]:
    """Resolve vault and suggest target Forest tree, branch, overlapping leaves, and dedup status."""
    config = _resolve_config(registry, vault_ref)
    return suggest_forest_placement(
        config.root_path,
        config.id,
        query=query,
        source_path=source_path,
        top_trees=top_trees,
        top_branches=top_branches,
        top_leaves=top_leaves,
        state_root=registry.state_root,
    )


def attach_asset(
    registry: VaultRegistry,
    source_path: str | Path,
    *,
    tree: str,
    target_name: str | None = None,
    subdir: str | None = None,
    preview: bool = False,
    vault_ref: VaultConfig | str | None = None,
) -> dict[str, Any]:
    """Safely copy an external companion asset into `200_Area/<Tree>/_资料/`."""
    config = _resolve_config(registry, vault_ref)
    current = registry.resolve(config.id)
    if current.root_path != config.root_path:
        raise ValueError("Forest Vault binding changed")
    if not preview and current.write_policy not in {"append-create", "reviewed-edit"}:
        raise PermissionError("Vault is read-only; enable an explicit write policy first")
    res = attach_companion_asset(
        config.root_path,
        source_path,
        tree=tree,
        target_name=target_name,
        subdir=subdir,
        preview=preview,
    )
    return {**res, "vault": config.id}


def extract_pptx_media_for_vault(
    registry: VaultRegistry,
    vault_ref: VaultConfig | str | None,
    source_path: str | Path,
    tree: str,
    *,
    slides: Sequence[int] = (),
    subdir: str = "",
    min_bytes: int = 4096,
    preview: bool = False,
) -> dict[str, Any]:
    """Extract embedded images from selected `.pptx` slides into `200_Area/<Tree>/_资料/`."""
    config = _resolve_config(registry, vault_ref)
    current = registry.resolve(config.id)
    if current.root_path != config.root_path:
        raise ValueError("Forest Vault binding changed")
    if not preview and current.write_policy not in {"append-create", "reviewed-edit"}:
        raise PermissionError("Vault is read-only; enable an explicit write policy first")
    clean_tree = _require_tree_dir(config, tree)

    from forest_pptx import extract_pptx_slide_media

    result = extract_pptx_slide_media(
        source_path,
        config.root_path,
        clean_tree,
        slides=slides,
        subdir=subdir,
        min_bytes=min_bytes,
        preview=preview,
    )
    if not preview and result["counts"]["extracted"] > 0:
        vault_service.sync_vault(registry, registry.resolve(config.id))

    counts = result["counts"]
    dest_rel = f"{FOREST_ROOT_DIR}/{clean_tree}/_资料"
    if result["subdir"]:
        dest_rel = f"{dest_rel}/{result['subdir']}"
    if preview:
        message = (
            f"[preview] {result['source_name']} -> {dest_rel}: "
            f"{counts['preview']} to extract, {counts['dedup_existing']} dedup, "
            f"{counts['skipped']} skipped"
        )
    else:
        message = (
            f"Extracted media from {result['source_name']} -> {dest_rel}: "
            f"{counts['extracted']} extracted, {counts['dedup_existing']} dedup, "
            f"{counts['skipped']} skipped"
        )
    return {
        **result,
        "schema_version": 1,
        "vault": config.id,
        "message": message,
    }


def ledger_list(
    registry: VaultRegistry,
    *,
    vault_ref: VaultConfig | str | None = None,
    tree: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """List recent provenance records from the external Forest ingest ledger."""
    config = _resolve_config(registry, vault_ref)
    clean_tree = validate_tree_name(tree) if tree is not None else None
    records = list_ledger_records(
        config.id,
        tree=clean_tree,
        limit=limit,
        state_root=registry.state_root,
        vault_root=config.root_path,
    )
    return {
        "schema_version": 1,
        "vault": config.id,
        "tree": clean_tree,
        "limit": limit,
        "record_count": len(records),
        "records": records,
    }


def ledger_find(
    registry: VaultRegistry,
    *,
    vault_ref: VaultConfig | str | None = None,
    source_path: str | Path | None = None,
    source_sha256: str | None = None,
    source_name: str | None = None,
    tree: str | None = None,
) -> dict[str, Any]:
    """Find matching provenance records by local source file, SHA-256, or filename."""
    config = _resolve_config(registry, vault_ref)
    clean_tree = validate_tree_name(tree) if tree is not None else None
    if source_path is not None:
        resolved = _resolve_local_source(source_path)
        if source_sha256 is None:
            raw = secure_read_source_bytes(resolved.parent, resolved.name)
            source_sha256 = hashlib.sha256(raw).hexdigest()
        if source_name is None:
            source_name = resolved.name
    if not source_sha256 and not source_name:
        raise ValueError("Provide at least one of source_path, source_sha256, or source_name")
    matches = find_ledger_matches(
        config.id,
        source_sha256=source_sha256,
        source_name=source_name,
        tree=clean_tree,
        state_root=registry.state_root,
        vault_root=config.root_path,
    )
    return {
        **matches,
        "schema_version": 1,
        "vault": config.id,
        "dedup_status": _dedup_status_from_matches(matches),
    }


def ledger_record(
    registry: VaultRegistry,
    *,
    vault_ref: VaultConfig | str | None = None,
    source_path: str | Path | None = None,
    source_sha256: str | None = None,
    source_name: str | None = None,
    archive_path: str = "",
    tree: str,
    branch: str,
    leaf_ids: Sequence[str] = (),
    locators: Sequence[str] = (),
    status: str = "ingested",
    notes: str = "",
) -> dict[str, Any]:
    """Record or update one Forest ingestion provenance entry in the external SQLite ledger."""
    config = _resolve_config(registry, vault_ref)
    clean_tree = validate_tree_name(tree)
    clean_branch = validate_branch_name(branch)
    final_source_path = ""
    if source_path is not None:
        resolved = _resolve_local_source(source_path)
        final_source_path = str(resolved)
        if source_sha256 is None:
            raw = secure_read_source_bytes(resolved.parent, resolved.name)
            source_sha256 = hashlib.sha256(raw).hexdigest()
        if source_name is None:
            source_name = resolved.name
    if not source_sha256:
        raise ValueError("Provide source_path or source_sha256 to record a ledger entry")
    if not source_name:
        raise ValueError("Provide source_path or source_name to record a ledger entry")
    record = record_ingestion(
        config.id,
        source_sha256=source_sha256,
        source_name=source_name,
        source_path=final_source_path,
        vault_archive_path=archive_path,
        tree=clean_tree,
        branch=clean_branch,
        leaf_ids=tuple(leaf_ids),
        locators=tuple(locators),
        status=status,
        notes=notes,
        state_root=registry.state_root,
        vault_root=config.root_path,
    )
    return {
        "schema_version": 1,
        "vault": config.id,
        "record": record,
        "message": (
            f"Recorded ledger entry for {record['source_name']} -> {clean_tree}/{clean_branch}"
        ),
    }
