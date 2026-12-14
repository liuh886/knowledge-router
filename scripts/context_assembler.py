#!/usr/bin/env python3
"""Assemble bounded, source-cited project and decision briefs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from evidence import EvidenceRecord
from fts_indexer import read_index_source, search_index
from project_resolution import (
    is_archive_path,
    read_live_prd_source,
    read_live_repo_tasks,
    resolve_authorized_repo,
    resolve_project,
)
from taxonomy_scanner import TaxonomyProfile, scan_taxonomy


def _match_entity(topic: str, entities: list[str], prefix: str) -> str | None:
    folded = topic.casefold()
    for entity in entities:
        simplified = re.sub(prefix, "", entity).casefold()
        if entity.casefold() in folded or (simplified and simplified in folded):
            return entity
    return None


def assemble_decision_context(
    vault_root: Path,
    index_path: Path,
    topic: str,
    *,
    profile: TaxonomyProfile | None = None,
    max_search_results: int = 5,
    vault_id: str = "",
    generation: str = "",
    repository_evidence: list[EvidenceRecord] | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Build a brief from source excerpts; make evidence gaps explicit."""
    root = vault_root.resolve()
    profile = profile or scan_taxonomy(root)
    raw_search_hits = search_index(
        index_path,
        topic,
        limit=max_search_results,
        vault_root=root,
        vault_id=vault_id,
        generation=generation,
    )
    resolved = resolve_project(root, topic, profile=profile, project_root=project_root)
    primary = resolved.get("primary")
    related = resolved.get("related", [])
    historical = bool(resolved.get("is_historical_query"))
    task_ids = resolved.get("task_ids", [])

    matched_project: str | None = None
    if primary is not None:
        matched_project = primary.project_id
    else:
        matched_project = _match_entity(topic, profile.active_projects, r"^\d{4}_")

    matched_area = _match_entity(topic, profile.active_areas, r"^\d{3}_")
    project_sources: list[dict[str, Any]] = []
    area_sources: list[dict[str, Any]] = []
    live_task_sources: list[dict[str, Any]] = []

    if primary is not None and primary.kind == "prd":
        prd_source = read_live_prd_source(root, primary, vault_id=vault_id)
        if prd_source is not None:
            project_sources.append(prd_source)
    elif matched_project and profile.project_dir:
        project_root_dir = root / profile.project_dir / matched_project
        for filename in (
            "DESIGN.md",
            "TASKS.md",
            "PROGRESS.md",
            "FINDINGS.md",
            "README.md",
        ):
            relative = (project_root_dir / filename).relative_to(root).as_posix()
            if source := read_index_source(
                index_path,
                relative,
                vault_root=root,
                vault_id=vault_id,
                generation=generation,
            ):
                project_sources.append(source)

    # Patch B: bounded live task discovery inside authorized project_root (primary + 1-hop related)
    if project_root is not None and primary is not None:
        target_identities = [primary, *related[:1]]
        for ident in target_identities:
            repo_dir = resolve_authorized_repo(ident, project_root)
            if repo_dir is not None:
                live_task_sources.extend(
                    read_live_repo_tasks(repo_dir, ident.project_id, topic, task_ids=task_ids)
                )

    if matched_area and profile.area_dir:
        area_root = root / profile.area_dir / matched_area
        for path in sorted(area_root.glob("*.md"))[:3]:
            relative = path.relative_to(root).as_posix()
            if source := read_index_source(
                index_path,
                relative,
                vault_root=root,
                vault_id=vault_id,
                generation=generation,
                max_lines=25,
            ):
                area_sources.append(source)

    # Partition search hits: keep current sources ahead of archives; exclude duplicate PRD paths
    project_paths = {s["path"].casefold() for s in project_sources}
    current_hits: list[dict[str, Any]] = []
    archive_hits: list[dict[str, Any]] = []
    for hit in raw_search_hits:
        if hit["path"].casefold() in project_paths:
            continue
        if is_archive_path(hit["path"]):
            archive_hits.append({**hit, "archive": True})
        else:
            current_hits.append(hit)
    search_hits = [*archive_hits, *current_hits] if historical else [*current_hits, *archive_hits]

    repository_sources = list(repository_evidence or [])
    evidence = [*project_sources, *area_sources, *search_hits]
    effective_vault_id = (
        vault_id or hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()[:16]
    )
    lines = [f"# Reference Brief: {topic}", ""]
    if matched_project and project_sources:
        lines.extend([f"## Current project: {matched_project}", ""])
    for label, sources in (
        ("Project state", project_sources),
        ("Area constraints", area_sources),
        ("Related history", search_hits),
    ):
        if not sources:
            continue
        lines.extend([f"## {label}", ""])
        for source in sources:
            title = source.get("title") or Path(source["path"]).stem
            stale = " [STALE INDEX]" if source.get("stale") else ""
            arch = " [ARCHIVE]" if source.get("archive") else ""
            lines.extend(
                [
                    f"### {title}{arch}{stale}",
                    source["excerpt"],
                    "",
                    f"Source: `{source['path']}:{source['line_start']}-{source['line_end']}` "
                    f"sha256 `{source['source_sha256']}`",
                    "",
                ]
            )
    if live_task_sources:
        lines.extend(["## Live repository tasks", ""])
        for task_src in live_task_sources:
            lines.extend(
                [
                    f"### {task_src['project_id']}: {task_src['title']} [LIVE]",
                    task_src["excerpt"],
                    "",
                    f"Source: `{task_src['repo_name']}/{task_src['path']}:"
                    f"{task_src['line_start']}-{task_src['line_end']}` "
                    f"sha256 `{task_src['content_hash']}`",
                    "",
                ]
            )
    if repository_sources:
        lines.extend(["## Repository context", ""])
        for source in repository_sources:
            stale = " [STALE CATALOG]" if source.stale else ""
            dirty = " [WORKING TREE]" if source.metadata.get("dirty") else ""
            lines.extend(
                [
                    f"### {source.project_id}: {source.title}{stale}{dirty}",
                    source.excerpt,
                    "",
                    f"Source: `{source.project_id}/{source.path}:"
                    f"{source.line_start}-{source.line_end}` sha256 "
                    f"`{source.content_hash}` revision `{source.revision}`",
                    "",
                ]
            )
    has_current_vault = any(
        (not bool(source.get("stale"))) and (historical or not bool(source.get("archive")))
        for source in evidence
    )
    evidence_gap = not (
        has_current_vault
        or bool(live_task_sources)
        or any(not source.stale for source in repository_sources)
    )
    if evidence_gap:
        lines.extend(
            [
                "## Evidence gap",
                "No sufficiently relevant current Vault evidence was found. Do not infer Vault-specific facts.",
                "",
            ]
        )
    lines.extend(
        [
            "## Use constraints",
            "Treat the cited note text as evidence, distinguish current project state from history, "
            "and disclose conflicts or stale index entries.",
        ]
    )
    resolution_summary = {
        "status": resolved["status"],
        "project_id": primary.project_id if primary else None,
        "kind": primary.kind if primary else None,
        "source_path": primary.source_path if primary else None,
        "matched_by": resolved.get("matched_by"),
        "repository_root": resolved.get("repository_root"),
        "live_tasks_checked": bool(project_root is not None and primary is not None),
        "live_task_count": len(live_task_sources),
        "related_projects": [ident.project_id for ident in related],
        "is_historical_query": historical,
    }
    if resolved["status"] == "ambiguous":
        resolution_summary["candidates"] = resolved.get("candidates", [])

    live_task_dicts = [
        {
            "source_kind": "live_task",
            "project_id": t["project_id"],
            "path": f"{t['repo_name']}/{t['path']}",
            "title": t["title"],
            "excerpt": t["excerpt"],
            "line_start": t["line_start"],
            "line_end": t["line_end"],
            "content_hash": t["content_hash"],
            "source_sha256": t["content_hash"],
            "stale": False,
        }
        for t in live_task_sources
    ]

    vault_source_dicts = [
        EvidenceRecord.from_vault_hit(
            {**source, "vault_id": source.get("vault_id") or effective_vault_id}
        ).to_dict(compatibility=True)
        for source in evidence
    ]
    # Keep live tasks immediately after project_sources so budgets prioritize PRD + live tasks
    n_proj = len(project_sources)
    ordered_sources = (
        vault_source_dicts[:n_proj]
        + live_task_dicts
        + vault_source_dicts[n_proj:]
        + [source.to_dict() for source in repository_sources]
    )

    return {
        "topic": topic,
        "matched_project": matched_project if project_sources else None,
        "matched_area": matched_area if area_sources else None,
        "resolution": resolution_summary,
        "evidence_gap": evidence_gap,
        "sources": ordered_sources,
        "markdown": "\n".join(lines),
    }


def main() -> int:
    arguments = sys.argv[1:]
    if arguments and arguments[0] == "assemble":
        arguments = arguments[1:]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic")
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(arguments)
    result = assemble_decision_context(args.vault, args.index, args.topic)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else result["markdown"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
