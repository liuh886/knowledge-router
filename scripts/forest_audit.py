"""Read-only Full-Forest quality grading, redundancy detection, and refurbishment audit engine.

Stdlib-only (Python 3.11+). Operates strictly on pre-scanned Forest data from `forest_service`
so there is zero duplicated Vault scanning logic and zero filesystem mutation.
"""

from __future__ import annotations

import bisect
import heapq
import math
import re
from collections import Counter
from collections.abc import Sequence
from typing import Any

from forest_parser import (
    CJK_RUN_RE,
    CJK_STOP_BIGRAMS,
    EN_STOPWORDS,
    ParsedBranch,
    ParsedLeaf,
    iter_cjk_bigrams,
    lint_branch,
    strip_markdown_for_speech,
    update_fence_state,
)

DEFAULT_MIN_SIMILARITY = 0.38
DEFAULT_TOP_REFURBISH = 15
MAX_REDUNDANCY_PAIRS = 20
THIN_BRANCH_MIN_LEAVES = 3
MIN_LEAF_SPOKEN_CHARS = 30
# Kept for backward compatibility; AllPairs prefix-filtering is exact at all corpus sizes.
CANDIDATE_PRUNE_LEAF_THRESHOLD = 1500

REPORTESE_PHRASES: tuple[str, ...] = (
    "本文旨在",
    "底层机理",
    "综上所述",
    "深度剖析",
    "全方位赋能",
    "核心抓手",
    "范式跃迁",
    "顶层设计视角",
)

_REPORTESE_RE = re.compile("|".join(re.escape(p) for p in REPORTESE_PHRASES))
_INLINE_CODE_RE = re.compile(r"``[^\n]+?``|`[^`\n]+`")
_ASCII_WORD_RE = re.compile(r"[a-z0-9]+")

_EN_STOPWORDS = EN_STOPWORDS | frozenset(
    {"after", "because", "before", "using", "where", "which", "while"}
)

_STRUCTURAL_WARNING_CODES = frozenset(
    {
        "oversized_leaf",
        "empty_leaf",
        "orphaned_parent_prose",
        "skipped_heading_level",
        "duplicate_heading",
    }
)


def _strip_fenced_blocks(text: str) -> str:
    """Strip CommonMark §4.5 fenced code blocks (including nested 4-backtick fences)."""
    kept_lines: list[str] = []
    fence_state: tuple[str, int] | None = None
    for line in text.splitlines():
        fence_state, is_fence = update_fence_state(line, fence_state)
        if is_fence or fence_state is not None:
            continue
        kept_lines.append(line)
    return "\n".join(kept_lines)


def _grade_for_score(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    return "D"


def _tokens_from_spoken(spoken_folded: str) -> set[str]:
    """Extract CJK bigrams + ASCII words (>=3 chars, minus stopwords) from casefolded text."""
    if not spoken_folded:
        return set()
    tokens = {
        bigram
        for bigram in iter_cjk_bigrams(spoken_folded, include_single=False)
        if bigram not in CJK_STOP_BIGRAMS
    }
    without_cjk = CJK_RUN_RE.sub(" ", spoken_folded)
    for word in _ASCII_WORD_RE.findall(without_cjk):
        if len(word) < 3 or word in _EN_STOPWORDS or word.isdigit():
            continue
        tokens.add(word)
    return tokens


def _leaf_token_set(leaf: ParsedLeaf) -> set[str]:
    """Build CJK bigrams + ASCII words (>=3 chars, minus trivial stopwords) for a leaf."""
    spoken = strip_markdown_for_speech(f"{leaf.heading}\n{leaf.body}").casefold()
    return _tokens_from_spoken(spoken)


def _normalize_branches(
    trees_data: dict[str, Any] | Sequence[dict[str, Any]] | Sequence[ParsedBranch],
) -> tuple[list[str], list[ParsedBranch]]:
    """Extract ordered tree names and ParsedBranch objects from scanned Forest data."""
    tree_names: list[str] = []
    branches: list[ParsedBranch] = []

    if isinstance(trees_data, dict):
        for tree_row in trees_data.get("trees", []):
            if isinstance(tree_row, dict) and tree_row.get("tree"):
                t_name = str(tree_row["tree"])
                if t_name not in tree_names:
                    tree_names.append(t_name)
        for item in trees_data.get("branches", []):
            if isinstance(item, ParsedBranch):
                branches.append(item)
                if item.tree not in tree_names:
                    tree_names.append(item.tree)
        return tree_names, branches

    for entry in trees_data:
        if isinstance(entry, ParsedBranch):
            branches.append(entry)
            if entry.tree not in tree_names:
                tree_names.append(entry.tree)
        elif isinstance(entry, dict):
            t_name = str(entry.get("tree") or "").strip()
            if t_name and t_name not in tree_names:
                tree_names.append(t_name)
            for item in entry.get("branches", []):
                if isinstance(item, ParsedBranch):
                    branches.append(item)
                    if item.tree not in tree_names:
                        tree_names.append(item.tree)

    return tree_names, branches


def _detect_reportese_findings(parsed: ParsedBranch) -> list[dict[str, Any]]:
    """High-precision scan for bureaucratic/reportese clichés across branch leaves."""
    findings: list[dict[str, Any]] = []
    for leaf in parsed.leaves:
        cleaned = _INLINE_CODE_RE.sub(" ", _strip_fenced_blocks(f"{leaf.heading}\n{leaf.body}"))
        matched = list(dict.fromkeys(_REPORTESE_RE.findall(cleaned)))
        if not matched:
            continue
        findings.append(
            {
                "tree": parsed.tree,
                "branch": parsed.branch,
                "relative_path": parsed.relative_path,
                "leaf_id": leaf.leaf_id,
                "leaf_ids": [leaf.leaf_id],
                "heading": leaf.heading,
                "line_start": leaf.line_start,
                "line_end": leaf.line_end,
                "matched_phrases": matched,
                "code": "reportese_hint",
                "severity": "info",
                "message": (
                    f"树叶包含汇报体/官话套语（{', '.join(matched)}），"
                    "建议改写为自然流畅的专栏事实与机制叙述。"
                ),
            }
        )
    return findings


def _deduct_branch_score(findings: list[dict[str, Any]]) -> tuple[int, dict[str, int]]:
    """Compute transparent 0..100 score and per-code deduction breakdown."""
    deductions: dict[str, int] = {}
    total_deducted = 0

    for item in findings:
        code = str(item.get("code", ""))
        severity = str(item.get("severity", ""))
        if severity == "warning" or code in _STRUCTURAL_WARNING_CODES:
            penalty = 20
        elif code in {"wall_of_text", "bullet_dump"}:
            penalty = 8
        elif code in {"deep_heavy_branch", "moc_drift"}:
            penalty = 6
        elif code == "thin_branch":
            penalty = 5
        elif code == "reportese_hint":
            penalty = 4
        else:
            penalty = 0

        if penalty > 0:
            total_deducted += penalty
            deductions[code] = deductions.get(code, 0) + penalty

    score = max(0, min(100, 100 - total_deducted))
    return score, deductions


class _TopPairEntry:
    """Min-heap wrapper keeping exact top-K by (-sim, leaf_a, leaf_b)."""

    __slots__ = ("sim", "leaf_a", "leaf_b", "a_idx", "b_idx")

    def __init__(self, sim: float, leaf_a: str, leaf_b: str, a_idx: int, b_idx: int) -> None:
        self.sim = sim
        self.leaf_a = leaf_a
        self.leaf_b = leaf_b
        self.a_idx = a_idx
        self.b_idx = b_idx

    def __lt__(self, other: _TopPairEntry) -> bool:
        if self.sim != other.sim:
            return self.sim < other.sim
        return (self.leaf_a, self.leaf_b) > (other.leaf_a, other.leaf_b)


def _detect_redundant_leaves_with_stats(
    branches: Sequence[ParsedBranch],
    *,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    max_pairs: int | None = MAX_REDUNDANCY_PAIRS,
) -> tuple[list[dict[str, Any]], Counter[tuple[str, str]], int]:
    """Find cross-leaf near-duplicates via exact AllPairs prefix-filtering for Dice similarity.

    Deferring ``sorted(shared)`` and dict allocation to only the top ``max_pairs``
    results avoids memory/sort blowups on dense corpora while preserving exact
    ``branch_hits`` and ``total_pairs`` across every matching pair.
    """
    eligible: list[dict[str, Any]] = []
    doc_freq: Counter[str] = Counter()

    for branch in branches:
        for leaf in branch.leaves:
            if leaf.size_band == "empty":
                continue
            spoken_body = strip_markdown_for_speech(leaf.body)
            if len(spoken_body) < MIN_LEAF_SPOKEN_CHARS:
                continue
            spoken_heading = strip_markdown_for_speech(leaf.heading)
            spoken_full = (
                f"{spoken_heading} {spoken_body}".casefold()
                if spoken_heading
                else spoken_body.casefold()
            )
            tokens = _tokens_from_spoken(spoken_full)
            if not tokens:
                continue
            eligible.append(
                {
                    "orig_idx": len(eligible),
                    "leaf_id": leaf.leaf_id,
                    "tree": leaf.tree,
                    "branch": leaf.branch,
                    "branch_key": (leaf.tree, leaf.branch),
                    "tokens": tokens,
                    "length": len(tokens),
                }
            )
            for tok in tokens:
                doc_freq[tok] += 1

    n_leaves = len(eligible)
    if n_leaves < 2:
        return [], Counter(), 0

    # Sort eligible leaves by token count ascending for monotonic length filtering.
    eligible.sort(key=lambda rec: (rec["length"], rec["orig_idx"]))
    lengths = [rec["length"] for rec in eligible]
    token_sets = [rec["tokens"] for rec in eligible]
    orig_indices = [rec["orig_idx"] for rec in eligible]
    leaf_ids = [rec["leaf_id"] for rec in eligible]
    branch_keys = [rec["branch_key"] for rec in eligible]

    threshold = float(min_similarity)
    ratio = threshold / (2.0 - threshold)
    postings: dict[str, list[int]] = {}
    posting_lengths: dict[str, list[int]] = {}
    branch_hits: Counter[tuple[str, str]] = Counter()
    total_pairs = 0
    top_heap: list[_TopPairEntry] = []
    raw_pairs: list[_TopPairEntry] = []

    for j in range(n_leaves):
        tokens_j = token_sets[j]
        len_j = lengths[j]

        # Skip df == 1 tokens completely; sort remaining tokens by global df ascending.
        shared_tokens = [tok for tok in tokens_j if doc_freq[tok] >= 2]
        if not shared_tokens:
            continue
        shared_tokens.sort(key=lambda t: (doc_freq[t], t))

        min_len = max(1, math.ceil(ratio * len_j - 1e-12))
        probe_prefix_len = len(shared_tokens) - min_len + 1
        if probe_prefix_len > 0:
            candidates: set[int] = set()
            for tok in shared_tokens[:probe_prefix_len]:
                posting = postings.get(tok)
                if not posting:
                    continue
                p_lens = posting_lengths[tok]
                if p_lens[0] >= min_len:
                    candidates.update(posting)
                elif p_lens[-1] >= min_len:
                    start = bisect.bisect_left(p_lens, min_len)
                    candidates.update(posting[start:])
                if len(candidates) >= j:
                    break

            bkey_j = branch_keys[j]
            orig_j = orig_indices[j]
            for i in candidates:
                overlap = len(token_sets[i] & tokens_j)
                if not overlap:
                    continue
                similarity = (2.0 * overlap) / (lengths[i] + len_j)
                if similarity < threshold:
                    continue

                total_pairs += 1
                bkey_i = branch_keys[i]
                branch_hits[bkey_i] += 1
                if bkey_j != bkey_i:
                    branch_hits[bkey_j] += 1

                if orig_indices[i] < orig_j:
                    a_idx, b_idx = i, j
                else:
                    a_idx, b_idx = j, i

                sim_rounded = round(similarity, 4)
                if max_pairs is None:
                    raw_pairs.append(
                        _TopPairEntry(sim_rounded, leaf_ids[a_idx], leaf_ids[b_idx], a_idx, b_idx)
                    )
                elif max_pairs > 0:
                    if len(top_heap) < max_pairs:
                        heapq.heappush(
                            top_heap,
                            _TopPairEntry(
                                sim_rounded, leaf_ids[a_idx], leaf_ids[b_idx], a_idx, b_idx
                            ),
                        )
                    else:
                        worst = top_heap[0]
                        if sim_rounded > worst.sim or (
                            sim_rounded == worst.sim
                            and (leaf_ids[a_idx], leaf_ids[b_idx])
                            < (worst.leaf_a, worst.leaf_b)
                        ):
                            heapq.heapreplace(
                                top_heap,
                                _TopPairEntry(
                                    sim_rounded, leaf_ids[a_idx], leaf_ids[b_idx], a_idx, b_idx
                                ),
                            )

        index_min_overlap = max(1, math.ceil(threshold * len_j - 1e-12))
        index_prefix_len = len(shared_tokens) - index_min_overlap + 1
        if index_prefix_len > 0:
            for tok in shared_tokens[:index_prefix_len]:
                postings.setdefault(tok, []).append(j)
                posting_lengths.setdefault(tok, []).append(len_j)

    selected = raw_pairs if max_pairs is None else top_heap
    selected.sort(key=lambda item: (-item.sim, item.leaf_a, item.leaf_b))
    if max_pairs is not None:
        selected = selected[:max_pairs]

    pairs: list[dict[str, Any]] = []
    for item in selected:
        rec_a = eligible[item.a_idx]
        rec_b = eligible[item.b_idx]
        shared = rec_a["tokens"] & rec_b["tokens"]
        if rec_a["tree"] == rec_b["tree"] and rec_a["branch"] == rec_b["branch"]:
            scope = "same_branch"
        elif rec_a["tree"] == rec_b["tree"]:
            scope = "cross_branch"
        else:
            scope = "cross_tree"
        ranked_shared = sorted(shared, key=lambda t: (doc_freq[t], t))[:6]
        pairs.append(
            {
                "leaf_a": rec_a["leaf_id"],
                "leaf_b": rec_b["leaf_id"],
                "tree_a": rec_a["tree"],
                "branch_a": rec_a["branch"],
                "tree_b": rec_b["tree"],
                "branch_b": rec_b["branch"],
                "similarity": item.sim,
                "scope": scope,
                "shared_terms": ranked_shared,
            }
        )
    return pairs, branch_hits, total_pairs


def _detect_redundant_leaves(
    branches: list[ParsedBranch],
    *,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    max_pairs: int | None = MAX_REDUNDANCY_PAIRS,
) -> list[dict[str, Any]]:
    """Find cross-leaf near-duplicates via exact AllPairs prefix-filtering for Dice similarity."""
    pairs, _, _ = _detect_redundant_leaves_with_stats(
        branches,
        min_similarity=min_similarity,
        max_pairs=max_pairs,
    )
    return pairs


def _recommended_actions(issue_counts: dict[str, int], redundancy_hits: int) -> list[str]:
    actions: list[str] = []
    if any(code in issue_counts for code in _STRUCTURAL_WARNING_CODES) or (
        "deep_heavy_branch" in issue_counts
    ):
        actions.append("split_or_fix_structure")
    if any(code in issue_counts for code in ("wall_of_text", "bullet_dump", "reportese_hint")):
        actions.append("rewrite_voice")
    if redundancy_hits > 0:
        actions.append("merge_redundant_leaves")
    if "moc_drift" in issue_counts:
        actions.append("sync_moc")
    if "thin_branch" in issue_counts:
        actions.append("expand_or_merge_thin_branch")
    return actions


def audit_forest_data(
    trees_data: dict[str, Any] | Sequence[dict[str, Any]] | Sequence[ParsedBranch],
    *,
    moc_drift_by_tree: dict[str, list[str]],
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    top_refurbish: int = DEFAULT_TOP_REFURBISH,
) -> dict[str, Any]:
    """Run deterministic quality grading, redundancy detection, and refurbishment queueing."""
    if not isinstance(min_similarity, (int, float)) or isinstance(min_similarity, bool):
        raise ValueError("min_similarity must be a number in (0, 1]")
    if not (0.0 < float(min_similarity) <= 1.0):
        raise ValueError("min_similarity must be in (0, 1]")
    if type(top_refurbish) is not int or top_refurbish < 1:
        raise ValueError("top_refurbish must be a positive integer")

    tree_names, branches = _normalize_branches(trees_data)
    drift_lookup: dict[str, set[str]] = {
        tree_name: {stem.casefold() for stem in stems}
        for tree_name, stems in (moc_drift_by_tree or {}).items()
    }

    redundancy_pairs, redundancy_by_branch, total_redundancy_pairs = (
        _detect_redundant_leaves_with_stats(
            branches,
            min_similarity=float(min_similarity),
            max_pairs=MAX_REDUNDANCY_PAIRS,
        )
    )

    branch_reports: list[dict[str, Any]] = []
    grade_distribution = {"A": 0, "B": 0, "C": 0, "D": 0}
    total_leaves = 0
    total_warnings = 0
    total_infos = 0

    for parsed in branches:
        findings = list(lint_branch(parsed))
        if len(parsed.leaves) < THIN_BRANCH_MIN_LEAVES:
            findings.append(
                {
                    "tree": parsed.tree,
                    "branch": parsed.branch,
                    "relative_path": parsed.relative_path,
                    "leaf_id": None,
                    "heading": None,
                    "line_start": 1,
                    "line_end": 1,
                    "leaf_count": len(parsed.leaves),
                    "code": "thin_branch",
                    "severity": "info",
                    "message": (
                        f"枝干仅包含 {len(parsed.leaves)} 片树叶（低于 ≥{THIN_BRANCH_MIN_LEAVES} 叶开枝门槛），"
                        "建议充实内容或合并至相近成熟枝干。"
                    ),
                }
            )

        findings.extend(_detect_reportese_findings(parsed))

        if parsed.branch.casefold() in drift_lookup.get(parsed.tree, set()):
            findings.append(
                {
                    "tree": parsed.tree,
                    "branch": parsed.branch,
                    "relative_path": parsed.relative_path,
                    "leaf_id": None,
                    "heading": None,
                    "line_start": 1,
                    "line_end": 1,
                    "code": "moc_drift",
                    "severity": "info",
                    "message": (
                        f"枝干尚未链接至 200_Area/{parsed.tree}/_MOC.md；"
                        f"建议运行 `kr forest moc sync --tree {parsed.tree}` 同步。"
                    ),
                }
            )

        score, deductions = _deduct_branch_score(findings)
        grade = _grade_for_score(score)
        grade_distribution[grade] += 1

        warning_count = sum(1 for item in findings if item.get("severity") == "warning")
        info_count = sum(1 for item in findings if item.get("severity") == "info")
        total_warnings += warning_count
        total_infos += info_count
        total_leaves += len(parsed.leaves)

        issue_counts: dict[str, int] = {}
        for item in findings:
            code = str(item.get("code", ""))
            if code:
                issue_counts[code] = issue_counts.get(code, 0) + 1

        redundancy_hits = redundancy_by_branch.get((parsed.tree, parsed.branch), 0)
        actions = _recommended_actions(issue_counts, redundancy_hits)

        branch_reports.append(
            {
                "tree": parsed.tree,
                "branch": parsed.branch,
                "relative_path": parsed.relative_path,
                "title": str(parsed.frontmatter.get("title", parsed.branch)),
                "leaf_count": len(parsed.leaves),
                "total_duration_sec": round(
                    sum(leaf.duration_sec for leaf in parsed.leaves), 1
                ),
                "score": score,
                "grade": grade,
                "warning_count": warning_count,
                "info_count": info_count,
                "redundancy_pair_count": redundancy_hits,
                "deductions": deductions,
                "issues": issue_counts,
                "recommended_actions": actions,
                "findings": findings,
            }
        )

    refurbish_candidates: list[dict[str, Any]] = []
    for report in branch_reports:
        if report["score"] < 100 or report["redundancy_pair_count"] > 0:
            issues_with_redundancy = dict(report["issues"])
            if report["redundancy_pair_count"] > 0:
                issues_with_redundancy["redundant_leaf_pair"] = report["redundancy_pair_count"]
            refurbish_candidates.append(
                {
                    "tree": report["tree"],
                    "branch": report["branch"],
                    "relative_path": report["relative_path"],
                    "score": report["score"],
                    "grade": report["grade"],
                    "leaf_count": report["leaf_count"],
                    "issues": issues_with_redundancy,
                    "recommended_actions": list(report["recommended_actions"]),
                    "_sort_warnings": report["warning_count"],
                    "_sort_redundancy": report["redundancy_pair_count"],
                }
            )

    refurbish_candidates.sort(
        key=lambda item: (
            item["score"],
            -item["_sort_warnings"],
            -item["_sort_redundancy"],
            item["tree"].casefold(),
            item["branch"].casefold(),
        )
    )
    refurbishment_queue = [
        {k: v for k, v in item.items() if not k.startswith("_sort_")}
        for item in refurbish_candidates[:top_refurbish]
    ]

    avg_score = (
        round(sum(b["score"] for b in branch_reports) / len(branch_reports), 1)
        if branch_reports
        else 0.0
    )

    summary = {
        "tree_count": len(tree_names),
        "branch_count": len(branch_reports),
        "leaf_count": total_leaves,
        "average_branch_score": avg_score,
        "grade_distribution": grade_distribution,
        "warning_count": total_warnings,
        "info_count": total_infos,
        "redundancy_pair_count": total_redundancy_pairs,
        "refurbishment_count": len(refurbishment_queue),
    }

    return {
        "schema_version": 1,
        "min_similarity": float(min_similarity),
        "top_refurbish": top_refurbish,
        "summary": summary,
        "branches": branch_reports,
        "redundancy_pairs": redundancy_pairs,
        "refurbishment_queue": refurbishment_queue,
    }
