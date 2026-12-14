"""Tests for read-only flat PRD project resolution, archive isolation, and live task discovery."""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from context_assembler import assemble_decision_context
from fts_indexer import build_or_sync_index
from project_resolution import discover_project_identities, resolve_authorized_repo, resolve_project
from taxonomy_scanner import scan_taxonomy
from text_budget import budget_brief


def _make_fixture_vault(tmp_path: Path) -> tuple[Path, Path, Path]:
    vault = tmp_path / "vault"
    projects_root = tmp_path / "repos"
    (vault / "100_Project").mkdir(parents=True)
    (vault / "400_Archives" / "Legacy_System_Cards").mkdir(parents=True)
    (vault / "100_Project" / "2603_Legacy_Dir").mkdir(parents=True)

    (vault / "100_Project" / "OceanHub.PRD.md").write_text(
        "---\n"
        "project_id: 2601_OceanHub\n"
        "status: active\n"
        "aliases: [OceanHub, oceanhub]\n"
        "repo_path: OceanHub\n"
        "north_star: Trust proxy for offshore equipment.\n"
        "---\n\n"
        "# OceanHub PRD\n\n"
        "## Acceptance\n"
        "Internal team completes opportunity map trial.\n",
        encoding="utf-8",
    )
    (vault / "100_Project" / "ITT.PRD.md").write_text(
        "---\n"
        "project_id: 2512_ITTer\n"
        "status: active\n"
        "aliases: [ITT, ITTer]\n"
        "repo_path: ITTer\n"
        "external_path: D:/2025_New_Business/004_ITT\n"
        "---\n\n"
        "# ITTer PRD\n\n"
        "Structured bidding workflow.\n",
        encoding="utf-8",
    )
    (vault / "100_Project" / "ReadyGap.PRD.md").write_text(
        "# ReadyGap PRD\n\nproject_id: 2611_ReadyGap\n\nEnterprise AI readiness.\n",
        encoding="utf-8",
    )
    (vault / "100_Project" / "2603_Legacy_Dir" / "TASKS.md").write_text(
        "# Legacy Dir Tasks\n- [ ] Keep legacy dir compatible\n",
        encoding="utf-8",
    )
    (vault / "400_Archives" / "Legacy_System_Cards" / "OceanHub_TODO_legacy.md").write_text(
        "# OceanHub Legacy TODO\n\nMake bilingual PPT ASAP for OceanHub.\n",
        encoding="utf-8",
    )

    # Authorized repos
    (projects_root / "OceanHub" / "tasks").mkdir(parents=True)
    (projects_root / "OceanHub" / "tasks" / "opportunity-map-todo.md").write_text(
        "# OceanHub Opportunity Map\n"
        "- [x] 01 Schema ready\n"
        "- [ ] 06 Joint trial run with ITTer (depends on ITT-OH-03)\n",
        encoding="utf-8",
    )
    (projects_root / "ITTer" / "tasks").mkdir(parents=True)
    (projects_root / "ITTer" / "tasks" / "todo.md").write_text(
        "# ITTer Tasks\n"
        "- [x] ITT-OH-01 Synthetic test passed\n"
        "- [ ] ITT-OH-03 Confirm real lot merge and extension letter\n",
        encoding="utf-8",
    )

    index_path = tmp_path / "index.db"
    build_or_sync_index(vault, index_path)
    return vault, index_path, projects_root


def test_flat_prd_outranks_archive_and_resolves_live_tasks(tmp_path: Path) -> None:
    vault, index_path, repos = _make_fixture_vault(tmp_path)
    brief = assemble_decision_context(
        vault,
        index_path,
        "继续 OceanHub，确认 ITT-OH-03 上次卡在哪里",
        project_root=repos,
    )
    assert brief["matched_project"] == "2601_OceanHub"
    assert brief["resolution"]["status"] == "resolved"
    assert brief["resolution"]["project_id"] == "2601_OceanHub"
    assert brief["resolution"]["live_tasks_checked"] is True
    assert brief["evidence_gap"] is False

    # First source MUST be current PRD, not legacy archive card
    assert brief["sources"][0]["path"] == "100_Project/OceanHub.PRD.md"
    live_paths = [s["path"] for s in brief["sources"] if s.get("source_kind") == "live_task"]
    assert "OceanHub/tasks/opportunity-map-todo.md" in live_paths
    assert "ITTer/tasks/todo.md" in live_paths

    # Ensure archive card is still present in sources only AFTER current PRD & live tasks
    paths = [s["path"] for s in brief["sources"]]
    if "400_Archives/Legacy_System_Cards/OceanHub_TODO_legacy.md" in paths:
        assert paths.index("100_Project/OceanHub.PRD.md") < paths.index(
            "400_Archives/Legacy_System_Cards/OceanHub_TODO_legacy.md"
        )


def test_historical_query_allows_archive_visibility(tmp_path: Path) -> None:
    vault, index_path, _ = _make_fixture_vault(tmp_path)
    brief = assemble_decision_context(vault, index_path, "OceanHub 以前最先想做什么？")
    assert brief["resolution"]["is_historical_query"] is True
    assert any("OceanHub_TODO_legacy.md" in s["path"] for s in brief["sources"])


def test_readygap_inline_id_and_legacy_dir_coexist(tmp_path: Path) -> None:
    vault, index_path, _ = _make_fixture_vault(tmp_path)
    profile = scan_taxonomy(vault)
    # Write-side active_projects remains directory-only (no mutation of write routing)
    assert "2603_Legacy_Dir" in profile.active_projects
    assert "OceanHub.PRD.md" not in profile.active_projects

    rg = resolve_project(vault, "推进 ReadyGap", profile=profile)
    assert rg["status"] == "resolved"
    assert rg["primary"].project_id == "2611_ReadyGap"

    legacy = assemble_decision_context(vault, index_path, "继续 Legacy_Dir")
    assert legacy["matched_project"] == "2603_Legacy_Dir"


def test_boundary_and_ambiguity_and_path_escape(tmp_path: Path) -> None:
    vault, _, repos = _make_fixture_vault(tmp_path)
    profile = scan_taxonomy(vault)

    # ITTer resolves to 2512_ITTer and refuses external D:/2025_New_Business
    res = resolve_project(vault, "检查 ITTer 状态", profile=profile, project_root=repos)
    assert res["status"] == "resolved"
    assert res["primary"].project_id == "2512_ITTer"
    repo = resolve_authorized_repo(res["primary"], repos)
    assert repo is not None and repo.name == "ITTer"

    # Ambiguity when two PRDs share an identical alias
    (vault / "100_Project" / "Dup.PRD.md").write_text(
        "---\nproject_id: 2699_Dup\naliases: [OceanHub]\n---\n# Dup\n",
        encoding="utf-8",
    )
    amb = resolve_project(vault, "OceanHub", profile=profile)
    assert amb["status"] == "ambiguous"
    assert set(amb["candidates"]) == {"2601_OceanHub", "2699_Dup"}


def test_budget_preserves_prd_over_short_archive(tmp_path: Path) -> None:
    vault, index_path, repos = _make_fixture_vault(tmp_path)
    # Make OceanHub PRD long so naive skipping would drop it
    long_body = "\n".join(f"Line {i}: OceanHub specification detail." for i in range(1, 60))
    (vault / "100_Project" / "OceanHub.PRD.md").write_text(
        "---\nproject_id: 2601_OceanHub\naliases: [OceanHub]\n---\n# OceanHub PRD\n" + long_body,
        encoding="utf-8",
    )
    brief = assemble_decision_context(vault, index_path, "OceanHub", project_root=repos)
    bounded = budget_brief(brief, 1100)
    assert bounded["sources"]
    assert bounded["sources"][0]["path"] == "100_Project/OceanHub.PRD.md"
    assert bounded["estimated_tokens"] <= 1100
