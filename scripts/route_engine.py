#!/usr/bin/env python3
"""Vault-aware routing plans and an append/create-only mutation broker."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from capture_broker import (
    MutationResult,
    create_capture_plan,
)
from forest_parser import EXCLUDED_TREE_DIRS_FOLDED, FOREST_ROOT_DIR, is_forest_branch
from secure_io import is_reparse, secure_read_source_bytes
from taxonomy_scanner import TaxonomyProfile, scan_taxonomy

_EXCLUDED_STREAM_AREAS = EXCLUDED_TREE_DIRS_FOLDED


@dataclass(slots=True)
class RoutingResult:
    intent: str
    action: str
    target_directory: str
    target_filename: str
    relative_target_path: str
    confidence: float
    reasoning: str
    suggested_tags: list[str] = field(default_factory=list)
    suggested_wikilinks: list[str] = field(default_factory=list)
    suggested_frontmatter: dict[str, Any] = field(default_factory=dict)
    forest_tree: str | None = None
    recommended_command: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _now() -> datetime:
    return datetime.now().astimezone()


def _slugify(text: str, max_len: int = 42) -> str:
    cleaned = re.sub(r"[^\w\u3400-\u9fff\- ]+", "", text).strip()
    cleaned = re.sub(r"[\s_]+", "-", cleaned)
    return (cleaned or "note")[:max_len].strip("-") or "note"


def _stable_capture_id(text: str) -> str:
    stamp = _now().strftime("%Y%m%d%H%M%S%f")
    digest = hashlib.sha256(f"{stamp}:{text}".encode()).hexdigest()[:12]
    return f"kr-{stamp}-{digest}"


def _existing_directory(vault_root: Path, relative: str | None) -> str | None:
    if not relative:
        return None
    candidate = (vault_root / Path(relative)).resolve()
    try:
        candidate.relative_to(vault_root.resolve())
    except ValueError:
        return None
    return PurePosixPath(relative).as_posix() if candidate.is_dir() else None


def _capture_directory(vault_root: Path, profile: TaxonomyProfile) -> str:
    return _existing_directory(vault_root, profile.inbox_dir) or "."


def _log_directory(vault_root: Path, profile: TaxonomyProfile, period: str) -> str:
    base = _existing_directory(vault_root, profile.log_dir)
    if not base:
        return _capture_directory(vault_root, profile)
    child = _existing_directory(vault_root, f"{base}/{period}")
    return child or base


def _action_for(vault_root: Path, relative_path: str, preferred: str) -> str:
    return preferred if (vault_root / Path(relative_path)).is_file() else "create_new"


def _is_forest_tree_dir(vault_root: Path, area_path: str) -> bool:
    """Return True if `200_Area/<Tree>` contains at least one direct `type: branch` note."""
    parts = PurePosixPath(area_path).parts
    if len(parts) != 2 or parts[0] != FOREST_ROOT_DIR:
        return False
    tree_name = parts[1]
    if tree_name.startswith((".", "_")) or tree_name.casefold() in _EXCLUDED_STREAM_AREAS:
        return False
    directory = vault_root / FOREST_ROOT_DIR / tree_name
    try:
        dir_info = directory.lstat()
    except OSError:
        return False
    if (
        not stat.S_ISDIR(dir_info.st_mode)
        or stat.S_ISLNK(dir_info.st_mode)
        or is_reparse(dir_info)
    ):
        return False
    try:
        entries = sorted(os.scandir(directory), key=lambda item: item.name.casefold())
    except OSError:
        return False
    for child in entries:
        if child.name.startswith((".", "_")) or not child.name.casefold().endswith(".md"):
            continue
        child_path = directory / child.name
        try:
            info = child_path.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or stat.S_ISLNK(info.st_mode)
                or is_reparse(info)
            ):
                continue
            raw = secure_read_source_bytes(vault_root, f"{area_path}/{child.name}")
        except (OSError, ValueError, PermissionError):
            continue
        if is_forest_branch(raw):
            return True
    return False


def resolve_route(
    text: str, profile: TaxonomyProfile, *, vault_root: Path | None = None
) -> RoutingResult:
    """Return a plan that reuses only directories already present in the Vault."""
    root = (vault_root or Path(profile.vault_root)).resolve()
    folded = text.casefold()
    now = _now()
    today = now.strftime("%Y-%m-%d")

    matched_project: str | None = None
    for project in profile.active_projects:
        simplified = re.sub(r"^\d{4}_", "", project).casefold()
        if project.casefold() in folded or (simplified and simplified in folded):
            matched_project = project
            break
    matched_area: str | None = None
    matched_excluded_stream: str | None = None
    if not matched_project:
        for area in profile.active_areas:
            simplified = re.sub(r"^\d{3}_", "", area).casefold()
            if area.casefold() in folded or (simplified and simplified in folded):
                if (
                    profile.area_dir == FOREST_ROOT_DIR
                    and area.casefold() in _EXCLUDED_STREAM_AREAS
                ):
                    if matched_excluded_stream is None:
                        matched_excluded_stream = area
                    continue
                matched_area = area
                break

    log_words = (
        "今日",
        "今天",
        "本周",
        "本月",
        "日志",
        "日记",
        "周报",
        "月报",
        "汇报",
        "会议纪要",
        "daily",
        "journal",
        "meeting",
        "weekly",
        "report",
        "review",
    )
    progress_words = (
        "进展",
        "完成了",
        "进行中",
        "里程碑",
        "blocker",
        "progress",
        "milestone",
    )
    task_words = ("todo", "task", "待办", "任务", "bug", "issue")
    reference_words = (
        "文献",
        "论文",
        "参考",
        "模板",
        "摘录",
        "paper",
        "reference",
        "template",
        "citation",
        "cheatsheet",
    )
    idea_words = (
        "点子",
        "灵感",
        "闪念",
        "想法",
        "思路",
        "脑暴",
        "idea",
        "thought",
        "insight",
        "brainstorm",
    )
    is_log = any(word in folded for word in log_words)
    is_progress = any(word in folded for word in progress_words)
    is_task = any(word in folded for word in task_words)
    is_reference = any(word in folded for word in reference_words)
    is_idea = any(word in folded for word in idea_words)

    forest_tree: str | None = None
    recommended_command: str | None = None

    if matched_project:
        project_base = _existing_directory(root, profile.project_dir)
        project_dir = (
            _existing_directory(root, f"{project_base}/{matched_project}") if project_base else None
        )
        target_dir = project_dir or _capture_directory(root, profile)
        if is_progress:
            filename = "PROGRESS.md"
            intent = "project_progress"
            preferred = "append_existing"
        elif is_task:
            filename = "TASKS.md"
            intent = "project_task_update"
            preferred = "append_existing"
        else:
            filename = f"{today}-{_slugify(text)}.md"
            intent = "project_knowledge"
            preferred = "create_new"
        relative = PurePosixPath(target_dir, filename).as_posix()
        action = _action_for(root, relative, preferred)
        reasoning = f"匹配现有项目目录 {matched_project}"
        confidence = 0.95 if project_dir else 0.78
        tags = ["project", re.sub(r"^\d{4}_", "", matched_project).casefold()]
        links = [f"[[{matched_project}]]"]
    elif is_log and not is_idea:
        weekly = any(word in folded for word in ("周报", "本周", "weekly", "周总结"))
        target_dir = _log_directory(root, profile, "weekly" if weekly else "daily")
        filename = f"{now.strftime('%G-W%V') if weekly else today}.md"
        relative = PurePosixPath(target_dir, filename).as_posix()
        action = _action_for(root, relative, "append_existing")
        intent = "weekly_report" if weekly else "daily_log"
        reasoning = "匹配现有日志目录；不存在的 daily/weekly 子目录不会自动创建"
        confidence = 0.90
        tags = ["log", "weekly" if weekly else "daily"]
        links = []
    elif matched_area:
        area_base = _existing_directory(root, profile.area_dir)
        area_path = _existing_directory(root, f"{area_base}/{matched_area}") if area_base else None
        if area_path and _is_forest_tree_dir(root, area_path):
            forest_tree = matched_area
            target_dir = _capture_directory(root, profile)
            filename = f"{today}-{_slugify(text)}.md"
            relative = PurePosixPath(target_dir, filename).as_posix()
            action = "create_new"
            intent = "forest_tree_capture"
            recommended_command = (
                f'kr forest suggest "{matched_area}" '
                f"(or: kr forest add-branch {matched_area} <Branch> / kr forest add-leaf {matched_area} <Branch> ...)"
            )
            reasoning = (
                f"目录 {area_path} 是 Forest 知识树（包含 type: branch 枝干），"
                f"通用 capture 不直接创建裸笔记；建议使用 {recommended_command}，"
                f"默认回退到 {target_dir}"
            )
            confidence = 0.88
            tags = ["forest", re.sub(r"^\d{3}_", "", matched_area).casefold()]
            links = [f"[[{matched_area}]]"]
        else:
            target_dir = area_path or _capture_directory(root, profile)
            filename = f"{_slugify(text)}.md"
            relative = PurePosixPath(target_dir, filename).as_posix()
            action = "create_new"
            intent = "area_knowledge"
            reasoning = f"匹配现有长期领域目录 {matched_area}"
            confidence = 0.88 if area_path else 0.76
            tags = ["area", re.sub(r"^\d{3}_", "", matched_area).casefold()]
            links = [f"[[{matched_area}]]"]
    elif is_reference:
        target_dir = _existing_directory(root, profile.resource_dir) or _capture_directory(
            root, profile
        )
        filename = f"{_slugify(text)}.md"
        relative = PurePosixPath(target_dir, filename).as_posix()
        action = "create_new"
        intent = "reference_asset"
        reasoning = "匹配现有资料目录；未检测到时回退到现有收件箱或仓库根目录"
        confidence = 0.85
        tags = ["resource", "reference"]
        links = []
    else:
        target_dir = _capture_directory(root, profile)
        filename = f"{today}-{_slugify(text)}.md"
        relative = PurePosixPath(target_dir, filename).as_posix()
        action = "create_new"
        if matched_excluded_stream is not None:
            stream_name = matched_excluded_stream.lower()
            intent = "stream_capture_redirect"
            recommended_command = f"kr streams append {stream_name} ..."
            reasoning = (
                f"200_Area/{matched_excluded_stream} 属于专用记录流（streams），"
                f"通用 capture 不直接写入该目录；请使用 {recommended_command}，"
                f"默认回退到 {target_dir}"
            )
            confidence = 0.82 if profile.inbox_dir else 0.68
            tags = ["inbox", stream_name]
        else:
            intent = "fleeting_idea" if is_idea else "unclassified_capture"
            reasoning = "未可靠匹配项目或领域，回退到现有收件箱或仓库根目录"
            confidence = 0.80 if profile.inbox_dir else 0.65
            tags = ["inbox", "idea"] if is_idea else ["inbox"]
        links = []

    frontmatter = {
        "id": _stable_capture_id(text),
        "date": today,
        "tags": tags,
        "intent": intent,
    }
    return RoutingResult(
        intent=intent,
        action=action,
        target_directory=target_dir,
        target_filename=filename,
        relative_target_path=relative,
        confidence=confidence,
        reasoning=reasoning,
        suggested_tags=tags,
        suggested_wikilinks=links,
        suggested_frontmatter=frontmatter,
        forest_tree=forest_tree,
        recommended_command=recommended_command,
    )


def execute_capture(
    vault_root: Path,
    state_dir: Path,
    content: str,
    routing: RoutingResult,
    *,
    title: str | None = None,
    expected_sha256: str | None = None,
    idempotency_key: str | None = None,
) -> MutationResult:
    """Compatibility API using the same commit/index boundary as the CLI."""
    from mutation_service import commit_and_refresh
    from registry import VaultRegistry

    plan = create_capture_plan(
        vault_root,
        state_dir,
        content,
        routing,
        title=title,
        expected_sha256=expected_sha256,
        idempotency_key=idempotency_key,
    )
    registry = VaultRegistry(state_dir.expanduser().resolve().parent)
    config = registry.resolve(state_dir.name)
    result = commit_and_refresh(registry, config, plan)
    if result["status"] == "applied_pending_index":
        raise RuntimeError(f"{result['message']}: {result['index_error']}")
    return MutationResult(**result["mutation"])


def main() -> int:
    arguments = sys.argv[1:]
    if arguments and arguments[0] == "resolve":
        arguments = arguments[1:]
    elif arguments and arguments[0] == "capture":
        print(
            "Direct capture is disabled; use knowledge_router.py capture so saved policy applies.",
            file=sys.stderr,
        )
        return 2
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text")
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(arguments)
    profile = scan_taxonomy(args.vault)
    routing = resolve_route(args.text, profile, vault_root=args.vault)
    if args.json:
        print(json.dumps(routing.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"Target: {routing.relative_target_path}")
        print(f"Action: {routing.action}; confidence: {routing.confidence:.2f}")
        print(routing.reasoning)
        if routing.recommended_command:
            print(f"Recommended: {routing.recommended_command}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
