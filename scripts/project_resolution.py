#!/usr/bin/env python3
"""Read-only project identity resolution and bounded live task discovery."""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from taxonomy_scanner import TaxonomyProfile

_HISTORICAL_RE = re.compile(
    r"(以前|历史|最初|早先|归档|旧版|legacy|archive|archived|history|historical|originally|previously)",
    re.IGNORECASE,
)
_TASK_ID_RE = re.compile(r"\b([A-Z]{2,6}-[A-Z0-9]{1,8}(?:-\d+)?)\b")
_YAML_KEY_RE = re.compile(r"^([A-Za-z0-9_]+)\s*:\s*(.*)$")


@dataclass(frozen=True)
class ProjectIdentity:
    project_id: str
    kind: str  # "prd" or "directory"
    source_path: str  # vault-relative POSIX path
    title: str
    status: str = ""
    aliases: tuple[str, ...] = ()
    repo_path: str = ""
    external_path: str = ""
    north_star: str = ""


def _strip_quotes(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1].strip()
    return text


def _parse_frontmatter_and_header(text: str) -> dict[str, Any]:
    """Safe, dependency-free parser for finite YAML frontmatter + top metadata lines."""
    lines = text.splitlines()
    data: dict[str, Any] = {"aliases": [], "title": ""}
    idx = 0
    if lines and lines[0].strip() == "---":
        idx = 1
        current_list_key: str | None = None
        while idx < len(lines) and idx < 80:
            line = lines[idx]
            idx += 1
            if line.strip() == "---":
                break
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if current_list_key and stripped.startswith("- "):
                item = _strip_quotes(stripped[2:])
                if item:
                    data.setdefault(current_list_key, []).append(item)
                continue
            current_list_key = None
            match = _YAML_KEY_RE.match(stripped)
            if not match:
                continue
            key, raw_val = match.group(1).lower(), match.group(2).strip()
            if key in {"alias", "aliases"}:
                if not raw_val:
                    current_list_key = "aliases"
                elif raw_val.startswith("[") and raw_val.endswith("]"):
                    items = [_strip_quotes(part) for part in raw_val[1:-1].split(",")]
                    data["aliases"].extend([i for i in items if i])
                else:
                    val = _strip_quotes(raw_val)
                    if val:
                        data["aliases"].append(val)
            elif key in {"project_id", "status", "repo_path", "external_path", "north_star", "title"}:
                data[key] = _strip_quotes(raw_val)

    # Scan top body lines for title and legacy inline project_id (e.g. ReadyGap.PRD.md)
    for line in lines[idx : idx + 25]:
        stripped = line.strip()
        if not data["title"] and stripped.startswith("# "):
            data["title"] = stripped[2:].strip()
        if not data.get("project_id"):
            m = re.search(r"project_id\s*[:：]\s*`?([A-Za-z0-9_-]+)`?", stripped, re.IGNORECASE)
            if m:
                data["project_id"] = m.group(1).strip()
    return data


def discover_project_identities(
    vault_root: Path,
    profile: TaxonomyProfile,
) -> list[ProjectIdentity]:
    """Discover both flat *.PRD.md charters and legacy directory-based projects."""
    root = vault_root.resolve()
    identities: list[ProjectIdentity] = []
    if not profile.project_dir:
        return identities
    project_base = root / profile.project_dir
    if not project_base.is_dir():
        return identities

    # 1. Flat *.PRD.md files directly under 100_Project
    for prd_path in sorted(project_base.glob("*.PRD.md")):
        if not prd_path.is_file():
            continue
        try:
            text = prd_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        meta = _parse_frontmatter_and_header(text)
        stem_name = prd_path.name[: -len(".PRD.md")]
        pid = meta.get("project_id") or stem_name
        alias_set: list[str] = []
        for candidate in [stem_name, pid, re.sub(r"^\d{4}_", "", pid), *meta.get("aliases", [])]:
            clean = candidate.strip()
            if clean and clean.casefold() not in {a.casefold() for a in alias_set}:
                alias_set.append(clean)
        identities.append(
            ProjectIdentity(
                project_id=pid,
                kind="prd",
                source_path=prd_path.relative_to(root).as_posix(),
                title=meta.get("title") or stem_name,
                status=meta.get("status", ""),
                aliases=tuple(alias_set),
                repo_path=meta.get("repo_path", ""),
                external_path=meta.get("external_path", ""),
                north_star=meta.get("north_star", ""),
            )
        )

    # 2. Directory-style projects from TaxonomyProfile.active_projects
    existing_ids = {i.project_id.casefold() for i in identities}
    for dir_name in profile.active_projects:
        if dir_name.casefold() in existing_ids:
            continue
        simplified = re.sub(r"^\d{4}_", "", dir_name)
        aliases = [dir_name]
        if simplified and simplified.casefold() != dir_name.casefold():
            aliases.append(simplified)
        identities.append(
            ProjectIdentity(
                project_id=dir_name,
                kind="directory",
                source_path=f"{profile.project_dir}/{dir_name}",
                title=dir_name,
                status="active",
                aliases=tuple(aliases),
            )
        )
    return identities


def _token_matches_topic(token: str, topic: str) -> bool:
    """Boundary-aware match supporting English tokens inside Chinese sentences."""
    if not token or len(token) < 2:
        return False
    escaped = re.escape(token)
    if re.search(r"[A-Za-z0-9]", token):
        pattern = rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])"
        return bool(re.search(pattern, topic, re.IGNORECASE))
    return token.casefold() in topic.casefold()


def is_historical_query(topic: str) -> bool:
    return bool(_HISTORICAL_RE.search(topic))


def is_archive_path(rel_path: str) -> bool:
    normalized = rel_path.replace("\\", "/").casefold()
    return (
        normalized.startswith("400_archives/")
        or "/legacy_" in normalized
        or "_legacy." in normalized
    )


def _is_within_root(candidate: Path, authorized_root: Path) -> bool:
    try:
        resolved_candidate = candidate.resolve(strict=True)
        resolved_root = authorized_root.resolve(strict=True)
        return os.path.commonpath([str(resolved_root), str(resolved_candidate)]) == str(resolved_root)
    except (OSError, ValueError):
        return False


def resolve_authorized_repo(
    identity: ProjectIdentity,
    project_root: Path | None,
) -> Path | None:
    """Resolve an authorized repository directory strictly inside project_root."""
    if project_root is None or not project_root.is_dir():
        return None
    root = project_root.resolve()
    candidates: list[Path] = []
    for raw in (identity.repo_path, identity.external_path):
        if not raw or raw.startswith(("http://", "https://", "git@")):
            continue
        p = Path(raw)
        if p.is_absolute():
            candidates.append(p)
        else:
            candidates.append(root / p)

    # Fallback: match alias or simplified project_id as direct child of project_root
    for alias in identity.aliases:
        if "/" in alias or "\\" in alias or ".." in alias:
            continue
        candidates.append(root / alias)

    for cand in candidates:
        if cand.is_dir() and _is_within_root(cand, root):
            return cand.resolve()

    # Case-insensitive direct child lookup inside authorized project_root
    alias_folded = {a.casefold() for a in identity.aliases}
    try:
        for child in root.iterdir():
            if child.is_dir() and child.name.casefold() in alias_folded:
                if _is_within_root(child, root):
                    return child.resolve()
    except OSError:
        pass
    return None


def resolve_project(
    vault_root: Path,
    topic: str,
    *,
    profile: TaxonomyProfile,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Resolve primary and related project identities from a natural-language topic."""
    identities = discover_project_identities(vault_root, profile)
    scored: list[tuple[int, int, str, ProjectIdentity]] = []
    task_ids = _TASK_ID_RE.findall(topic)

    for identity in identities:
        best_rank = 0
        matched_by = ""
        best_pos = 10**9
        # 1. Exact project_id
        if _token_matches_topic(identity.project_id, topic):
            best_rank = 3
            matched_by = "project_id"
            m = re.search(re.escape(identity.project_id), topic, re.IGNORECASE)
            best_pos = m.start() if m else 0
        # 2. Aliases (including PRD stem)
        for alias in identity.aliases:
            if _token_matches_topic(alias, topic):
                rank = 2 if alias.casefold() != identity.project_id.casefold() else 3
                m = re.search(re.escape(alias), topic, re.IGNORECASE)
                pos = m.start() if m else 0
                if rank > best_rank or (rank == best_rank and pos < best_pos):
                    best_rank = rank
                    matched_by = "alias" if rank == 2 else "project_id"
                    best_pos = pos
        # 3. Task ID prefix heuristic (e.g. ITT-OH-03 -> ITT/ITTer)
        if best_rank == 0 and task_ids:
            for tid in task_ids:
                prefix = tid.split("-")[0].casefold()
                if any(a.casefold() == prefix for a in identity.aliases):
                    best_rank = 1
                    matched_by = f"task_id:{tid}"
                    best_pos = topic.find(tid)
                    break

        if best_rank > 0:
            scored.append((best_rank, best_pos, matched_by, identity))

    if not scored:
        return {
            "status": "unresolved",
            "primary": None,
            "related": [],
            "matched_by": None,
            "repository_root": None,
            "task_ids": task_ids,
            "is_historical_query": is_historical_query(topic),
        }

    # Sort by: earliest mention in topic first when same match strength, or strongest match
    scored.sort(key=lambda item: (-item[0], item[1], item[3].project_id))
    primary_rank, primary_pos, primary_by, primary = scored[0]

    # Detect true ambiguity (identical alias matching two distinct identities at same position)
    same_span = [
        item for item in scored[1:]
        if item[0] == primary_rank and item[1] == primary_pos and item[3].project_id != primary.project_id
    ]
    if same_span:
        return {
            "status": "ambiguous",
            "primary": None,
            "candidates": [primary.project_id, *[item[3].project_id for item in same_span]],
            "related": [],
            "matched_by": primary_by,
            "repository_root": None,
            "task_ids": task_ids,
            "is_historical_query": is_historical_query(topic),
        }

    related = [item[3] for item in scored[1:] if item[3].project_id != primary.project_id]
    repo_dir = resolve_authorized_repo(primary, project_root)
    return {
        "status": "resolved",
        "primary": primary,
        "related": related,
        "matched_by": primary_by,
        "repository_root": str(repo_dir) if repo_dir else None,
        "task_ids": task_ids,
        "is_historical_query": is_historical_query(topic),
    }


def read_live_prd_source(
    vault_root: Path,
    identity: ProjectIdentity,
    *,
    vault_id: str = "",
    max_lines: int = 80,
) -> dict[str, Any] | None:
    """Read a live flat PRD file directly from the authorized vault with exact line numbers."""
    root = vault_root.resolve()
    prd_path = (root / identity.source_path).resolve()
    if not prd_path.is_file() or not _is_within_root(prd_path, root):
        return None
    raw_bytes = prd_path.read_bytes()
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
    selected = lines[:max_lines]
    return {
        "path": identity.source_path,
        "title": identity.title or identity.project_id,
        "excerpt": "\n".join(selected),
        "line_start": 1,
        "line_end": max(1, len(selected)),
        "source_sha256": sha256,
        "stale": False,
        "vault_id": vault_id,
        "kind": "prd",
    }


def read_live_repo_tasks(
    repo_root: Path,
    project_id: str,
    topic: str,
    *,
    task_ids: list[str] | None = None,
    max_lines_per_file: int = 35,
) -> list[dict[str, Any]]:
    """Read live task files (TASKS.md, tasks/todo.md, tasks/*-todo.md) from one authorized repo."""
    candidates: list[Path] = []
    for rel in ("TASKS.md", "tasks/todo.md"):
        p = repo_root / rel
        if p.is_file():
            candidates.append(p)
    tasks_dir = repo_root / "tasks"
    if tasks_dir.is_dir():
        for p in sorted(tasks_dir.glob("*-todo.md")):
            if p.is_file():
                candidates.append(p)

    seen_real: set[str] = set()
    results: list[dict[str, Any]] = []
    search_terms = [t.casefold() for t in (task_ids or [])]

    for path in candidates:
        try:
            real = str(path.resolve(strict=True))
        except OSError:
            continue
        if real in seen_real or not _is_within_root(path, repo_root):
            continue
        seen_real.add(real)
        raw_bytes = path.read_bytes()
        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
        if not lines:
            continue

        # Locate best contiguous window: prioritize explicit task_id matches, else first unchecked tasks
        hit_line: int | None = None
        if search_terms:
            for idx, line in enumerate(lines):
                low = line.casefold()
                if any(term in low for term in search_terms):
                    hit_line = idx
                    break
        if hit_line is None:
            for idx, line in enumerate(lines):
                if "- [ ]" in line:
                    hit_line = idx
                    break

        if hit_line is not None:
            start = max(0, hit_line - 3)
            end = min(len(lines), start + max_lines_per_file)
        else:
            start = 0
            end = min(len(lines), max_lines_per_file)

        rel_posix = path.relative_to(repo_root).as_posix()
        results.append(
            {
                "project_id": project_id,
                "repo_name": repo_root.name,
                "path": rel_posix,
                "title": f"{repo_root.name}/{rel_posix} (live tasks)",
                "excerpt": "\n".join(lines[start:end]),
                "line_start": start + 1,
                "line_end": end,
                "content_hash": sha256,
                "source_sha256": sha256,
                "stale": False,
                "live": True,
            }
        )
    return results
