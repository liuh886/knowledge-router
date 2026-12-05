"""Read-only Full-Forest quality grading, redundancy detection, and refurbishment audit engine.

Stdlib-only (Python 3.11+). Operates strictly on pre-scanned Forest data from `forest_service`
so there is zero duplicated Vault scanning logic and zero filesystem mutation.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from typing import Any

from forest_parser import ParsedBranch, ParsedLeaf, lint_branch, strip_markdown_for_speech

DEFAULT_MIN_SIMILARITY = 0.38
DEFAULT_TOP_REFURBISH = 15
MAX_REDUNDANCY_PAIRS = 20
THIN_BRANCH_MIN_LEAVES = 3
MIN_LEAF_SPOKEN_CHARS = 30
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
_FENCE_BLOCK_RE = re.compile(r"(?ms)^[ \t]{0,3}(`{3,}|~{3,})[^\n]*\n.*?^[ \t]{0,3}\1[ \t]*$")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]+")
_ASCII_WORD_RE = re.compile(r"[a-z0-9]+")

_EN_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "were",
        "not",
        "but",
        "you",
        "your",
        "have",
        "has",
        "had",
        "can",
        "will",
        "into",
        "onto",
        "about",
        "what",
        "when",
        "how",
        "why",
        "who",
        "all",
        "any",
        "its",
        "our",
        "their",
        "they",
        "them",
        "there",
        "these",
        "those",
        "also",
        "than",
        "then",
        "such",
        "more",
        "most",
        "some",
        "only",
        "very",
        "just",
        "over",
        "under",
        "between",
        "through",
        "being",
        "been",
        "each",
        "other",
        "should",
        "would",
        "could",
        "which",
        "where",
        "while",
        "after",
        "before",
        "because",
        "using",
    }
)

_CJK_STOP_BIGRAMS = frozenset(
    {
        "我们",
        "你们",
        "他们",
        "它们",
        "这个",
        "那个",
        "这些",
        "那些",
        "一个",
        "一种",
        "可以",
        "可能",
        "应该",
        "需要",
        "已经",
        "还是",
        "就是",
        "不是",
        "没有",
        "因为",
        "所以",
        "如果",
        "但是",
        "而且",
        "或者",
        "以及",
        "通过",
        "对于",
        "关于",
        "作为",
        "其中",
        "这样",
        "那样",
        "非常",
        "比较",
        "什么",
        "如何",
        "自己",
        "这里",
        "那里",
        "时候",
        "因此",
        "此外",
        "同时",
        "比如",
        "例如",
    }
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
    return _FENCE_BLOCK_RE.sub(" ", text)


def _grade_for_score(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    return "D"


def _leaf_token_set(leaf: ParsedLeaf) -> set[str]:
    """Build CJK bigrams + ASCII words (>=3 chars, minus trivial stopwords) for a leaf."""
    spoken = strip_markdown_for_speech(f"{leaf.heading}\n{leaf.body}").casefold()
    if not spoken:
        return set()
    tokens: set[str] = set()
    for run in _CJK_RUN_RE.findall(spoken):
        if len(run) >= 2:
            for idx in range(len(run) - 1):
                bigram = run[idx : idx + 2]
                if bigram not in _CJK_STOP_BIGRAMS:
                    tokens.add(bigram)
    without_cjk = _CJK_RUN_RE.sub(" ", spoken)
    for word in _ASCII_WORD_RE.findall(without_cjk):
        if len(word) < 3 or word in _EN_STOPWORDS or word.isdigit():
            continue
        tokens.add(word)
    return tokens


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
        cleaned = _strip_fenced_blocks(f"{leaf.heading}\n{leaf.body}")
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


def _detect_redundant_leaves(
    branches: list[ParsedBranch],
    *,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    max_pairs: int = MAX_REDUNDANCY_PAIRS,
) -> list[dict[str, Any]]:
    """Find cross-leaf near-duplicates via Dice overlap with inverted-index candidate pruning."""
    eligible: list[dict[str, Any]] = []
    postings: dict[str, list[int]] = {}

    for branch in branches:
        for leaf in branch.leaves:
            if leaf.size_band == "empty":
                continue
            spoken_body = strip_markdown_for_speech(leaf.body)
            if len(spoken_body) < MIN_LEAF_SPOKEN_CHARS:
                continue
            tokens = _leaf_token_set(leaf)
            if not tokens:
                continue
            idx = len(eligible)
            eligible.append(
                {
                    "leaf_id": leaf.leaf_id,
                    "tree": leaf.tree,
                    "branch": leaf.branch,
                    "tokens": tokens,
                }
            )
            for tok in tokens:
                postings.setdefault(tok, []).append(idx)

    n_leaves = len(eligible)
    if n_leaves < 2:
        return []

    doc_freq = {tok: len(idxs) for tok, idxs in postings.items()}
    prune_large = n_leaves > CANDIDATE_PRUNE_LEAF_THRESHOLD
    max_df = max(50, int(n_leaves * 0.15)) if prune_large else n_leaves + 1

    pair_overlap: Counter[tuple[int, int]] = Counter()
    for _tok, idxs in postings.items():
        if len(idxs) < 2 or len(idxs) > max_df:
            continue
        for pos_a in range(len(idxs) - 1):
            a = idxs[pos_a]
            for pos_b in range(pos_a + 1, len(idxs)):
                b = idxs[pos_b]
                pair_overlap[(a, b)] += 1

    pairs: list[dict[str, Any]] = []
    for (idx_a, idx_b), overlap_hint in pair_overlap.items():
        if prune_large and overlap_hint < 2:
            continue
        rec_a = eligible[idx_a]
        rec_b = eligible[idx_b]
        tokens_a: set[str] = rec_a["tokens"]
        tokens_b: set[str] = rec_b["tokens"]
        shared = tokens_a & tokens_b
        if not shared:
            continue
        similarity = (2.0 * len(shared)) / (len(tokens_a) + len(tokens_b))
        if similarity < min_similarity:
            continue

        if rec_a["tree"] == rec_b["tree"] and rec_a["branch"] == rec_b["branch"]:
            scope = "same_branch"
        elif rec_a["tree"] == rec_b["tree"]:
            scope = "cross_branch"
        else:
            scope = "cross_tree"

        ranked_shared = sorted(shared, key=lambda t: (doc_freq.get(t, 0), t))[:6]
        pairs.append(
            {
                "leaf_a": rec_a["leaf_id"],
                "leaf_b": rec_b["leaf_id"],
                "tree_a": rec_a["tree"],
                "branch_a": rec_a["branch"],
                "tree_b": rec_b["tree"],
                "branch_b": rec_b["branch"],
                "similarity": round(similarity, 4),
                "scope": scope,
                "shared_terms": ranked_shared,
            }
        )

    pairs.sort(key=lambda item: (-item["similarity"], item["leaf_a"], item["leaf_b"]))
    return pairs[:max_pairs]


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

    redundancy_pairs = _detect_redundant_leaves(
        branches,
        min_similarity=float(min_similarity),
        max_pairs=MAX_REDUNDANCY_PAIRS,
    )
    redundancy_by_branch: Counter[tuple[str, str]] = Counter()
    for pair in redundancy_pairs:
        key_a = (pair["tree_a"], pair["branch_a"])
        key_b = (pair["tree_b"], pair["branch_b"])
        redundancy_by_branch[key_a] += 1
        if key_b != key_a:
            redundancy_by_branch[key_b] += 1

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
        "redundancy_pair_count": len(redundancy_pairs),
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
