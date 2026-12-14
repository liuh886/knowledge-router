"""Explicit, dependency-free estimates for bounded evidence output."""

from __future__ import annotations

import json
from typing import Any


def estimate_tokens(text: str) -> int:
    """CJK characters count as one, other characters as 1/4; this is not a tokenizer."""
    cjk = sum(1 for char in text if "\u3400" <= char <= "\u9fff" or "\u3000" <= char <= "\u303f")
    return cjk + (len(text) - cjk + 3) // 4


def budget_brief(brief: dict[str, Any], budget_tokens: int) -> dict[str, Any]:
    """Account for the complete formatted JSON, including citations and Markdown."""
    if budget_tokens < 128:
        raise ValueError("Brief budget must be at least 128 estimated tokens")
    sources = brief["sources"]
    result = {key: value for key, value in brief.items() if key not in {"sources", "markdown"}}
    result.update(
        sources=[],
        markdown="",
        budget_tokens=budget_tokens,
        estimated_tokens=0,
        sources_omitted_by_budget=len(sources),
        budget_basis="complete JSON estimate: CJK=1, other characters=1/4; not a tokenizer",
    )

    def measure() -> int:
        # Include the accounting fields themselves in their own serialization cost.
        for _ in range(4):
            cost = estimate_tokens(json.dumps(result, ensure_ascii=False, indent=2))
            if cost == result["estimated_tokens"]:
                return cost
            result["estimated_tokens"] = cost
        return estimate_tokens(json.dumps(result, ensure_ascii=False, indent=2))

    if measure() > budget_tokens:
        raise ValueError("Budget cannot fit the brief metadata; increase --budget-tokens")
    for source in sources:
        prior_markdown = result["markdown"]
        candidate = dict(source)
        citation = f"{candidate.get('project_id', '')}/{candidate['path']}".lstrip("/")
        if candidate.get("source_kind") == "live_task":
            citation = candidate["path"]

        def _format_entry(entry: dict[str, Any]) -> str:
            return (
                f"### {entry.get('title', citation)}\n{entry['excerpt']}\n\n"
                f"Source: {citation}:{entry['line_start']}-{entry['line_end']} "
                f"sha256 {entry.get('source_sha256', entry.get('content_hash', ''))}"
                + (" [STALE]" if entry.get("stale") else "")
                + "\n\n"
            )

        result["sources"].append(candidate)
        result["sources_omitted_by_budget"] -= 1
        result["markdown"] = prior_markdown + _format_entry(candidate)
        if measure() > budget_tokens:
            # Try trimming long high-priority excerpts by lines instead of letting later short hits jump ahead
            lines = str(candidate.get("excerpt", "")).splitlines()
            fitted = False
            if len(lines) > 6:
                for keep in (len(lines) // 2, 16, 10, 6):
                    if keep >= len(lines):
                        continue
                    trimmed = dict(candidate)
                    trimmed["excerpt"] = "\n".join(lines[:keep]) + "\n[...]"
                    trimmed["line_end"] = int(candidate.get("line_start", 1)) + keep - 1
                    result["sources"][-1] = trimmed
                    result["markdown"] = prior_markdown + _format_entry(trimmed)
                    if measure() <= budget_tokens:
                        fitted = True
                        break
            if not fitted:
                result["sources"].pop()
                result["sources_omitted_by_budget"] += 1
                result["markdown"] = prior_markdown
    if not result["sources"]:
        result["markdown"] = (
            "No source excerpt fits this budget."
            if sources
            else "Evidence gap: no relevant source found."
        )
    if measure() > budget_tokens:
        raise ValueError("Budget cannot fit the brief metadata; increase --budget-tokens")
    return result
