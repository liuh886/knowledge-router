"""Read, parsing, SRP speaking-duration linting, and ephemeral assembly tests for 200_Area Forest."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from evidence_expand import expand_record  # noqa: E402
from forest_parser import estimate_spoken_duration, lint_branch, parse_branch, strip_markdown_for_speech  # noqa: E402
from forest_service import (  # noqa: E402
    assemble_leaves,
    check_forest,
    list_branches,
    list_leaves,
    list_trees,
    search_leaves,
)
from registry import VaultRegistry  # noqa: E402


@pytest.fixture
def forest_vault(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_ROUTER_STATE_ROOT", str(tmp_path / "state"))
    vault = tmp_path / "vault"
    area = vault / "200_Area"
    area.mkdir(parents=True)

    # Protected domains excluded even if a note declares type: branch
    (area / "Biography").mkdir()
    (area / "Biography" / "biography.2026.md").write_text(
        "---\ntype: branch\n---\n\n## Bio\n\nProtected bio entry.\n", encoding="utf-8"
    )
    (area / "Investment").mkdir()
    (area / "Investment" / "investment.2026.md").write_text(
        "---\ntype: branch\n---\n\n## Inv\n\nProtected inv entry.\n", encoding="utf-8"
    )
    (area / "Personal_System.md").write_text(
        "---\ntype: branch\n---\n\n## System\n\nTop-level doc.\n", encoding="utf-8"
    )

    # Directory with only unmigrated notes -> NOT a Forest tree
    unmigrated_dir = area / "210_Academic"
    unmigrated_dir.mkdir()
    (unmigrated_dir / "paper_notes.md").write_text(
        "---\ntitle: \"Paper\"\n---\n\n## Section\n\nOld format note.\n", encoding="utf-8"
    )

    # Tree 1 (gradual migration inside existing 224_Lifebook): mixed migrated + unmigrated notes
    lifebook = area / "224_Lifebook"
    lifebook.mkdir()
    (lifebook / "legacy_unmigrated.md").write_text(
        "---\ntitle: \"Old Note\"\n---\n\n## Legacy\n\nShould not be scanned as a branch.\n",
        encoding="utf-8",
    )
    (lifebook / "_scratch.md").write_text(
        "---\ntype: branch\n---\n\n## Scratch\n\nIgnored underscore note.\n", encoding="utf-8"
    )
    (lifebook / "sub_folder").mkdir()
    (lifebook / "sub_folder" / "deep.md").write_text(
        "---\ntype: branch\n---\n\n## Deep\n\nIgnored nested note.\n", encoding="utf-8"
    )
    (lifebook / "_archived").mkdir()
    (lifebook / "_archived" / "old_archived.md").write_text(
        "---\ntitle: \"Archived\"\n---\n\n## Archived\n\nIgnored staged note.\n",
        encoding="utf-8",
    )

    cjk_short = "每次传播只传递一个认知增量，让听众在三十秒内记住核心观点。"
    cjk_medium = "当我们做表达训练时，" + ("把核心观点拆小并讲透一个具体例子。" * 24)
    cjk_deep = "深入推导一个复杂机制时，" + ("先给出物理模型约束，再展开完整反例比较。" * 42)
    cjk_oversized = "长篇大论的问题在于信息过载，" + ("如果一句话里混杂了三个概念就会让人记不住。" * 80)

    (lifebook / "人际沟通与不确定性.md").write_text(
        "---\ntype: branch\ntitle: \"人际沟通与不确定性\"\n---\n\n"
        "# 人际沟通与不确定性\n\n章节导语不计入树叶。\n\n"
        "```markdown\n## 代码块里的标题不算树叶\n```\n\n"
        "## 第一章：基础模型\n\n章导语不作为树叶。\n\n"
        f"### 单一认知增量\n\n{cjk_short}\n\n"
        "### 深度拆解\n\n#### 细节分支叶\n\n四级末端小节也是合法树叶。\n\n"
        f"## 适中节奏案例\n\n{cjk_medium}\n\n"
        "## 混合重复\n\n正文一。\n\n"
        "## 混合重复\n\n正文二。\n",
        encoding="utf-8",
    )
    (lifebook / "心智模型隐喻.md").write_text(
        "---\ntype: branch\n---\n\n# 心智模型隐喻\n\n"
        f"## 深度专题推演\n\n{cjk_deep}\n\n"
        f"## 森林与树叶隐喻\n\n{cjk_oversized}\n\n"
        "## 空壳树叶\n\n",
        encoding="utf-8",
    )

    # Tree 2: Energy_Transition
    energy = area / "Energy_Transition"
    energy.mkdir()
    (energy / "Economics.md").write_text(
        "---\ntype: branch\ntitle: \"Economics\"\n---\n\n"
        "## Marginal Cost Curve\n\n"
        "Solar and storage scale through [[learning curves|Wright's Law]] "
        "and [public benchmarks](https://example.com) rather than fuel extraction.\n",
        encoding="utf-8",
    )

    registry = VaultRegistry()
    config = registry.attach(vault, name="notes")
    return registry, config, vault


def test_speaking_duration_and_markdown_stripping():
    raw = (
        "<!-- comment -->\n"
        "See [[200_Area/224_Lifebook/note|the core model]] and "
        "[benchmark](https://example.com/a/b).\n"
        "![img](pic.png) ![[embed.png]]\n"
    )
    stripped = strip_markdown_for_speech(raw)
    assert "comment" not in stripped
    assert "https://example.com" not in stripped
    assert "pic.png" not in stripped
    assert "embed.png" not in stripped
    assert "the core model" in stripped
    assert "benchmark" in stripped

    short = estimate_spoken_duration("短标题", "这是一句二十来字的清晰观点。" * 2)
    assert short["size_band"] == "short"
    assert short["duration_sec"] <= 60.0
    assert "cjk=300_cpm" in short["speaking_rate_basis"]

    medium = estimate_spoken_duration("中标题", "这是一句二十来字的清晰观点。" * 25)
    assert medium["size_band"] == "medium"
    assert 60.0 < medium["duration_sec"] <= 120.0

    deep = estimate_spoken_duration("深标题", "这是一句需要深入推导的观点。" * 55)
    assert deep["size_band"] == "deep"
    assert 120.0 < deep["duration_sec"] <= 300.0

    over = estimate_spoken_duration("长标题", "这是一句需要拆分的观点。" * 150)
    assert over["size_band"] == "oversized"
    assert over["duration_sec"] > 300.0

    empty = estimate_spoken_duration("只有标题", "")
    assert empty["size_band"] == "empty"


def test_forest_isolation_and_gradual_migration_lint(forest_vault):
    registry, config, _ = forest_vault
    trees = list_trees(registry, config)
    names = [item["tree"] for item in trees["trees"]]
    assert names == ["224_Lifebook", "Energy_Transition"]
    assert trees["trees"][0]["branch_count"] == 2
    assert trees["trees"][0]["unmigrated_note_count"] == 1

    branches = list_branches(registry, config)
    branch_paths = [item["relative_path"] for item in branches["branches"]]
    assert branch_paths == [
        "200_Area/224_Lifebook/人际沟通与不确定性.md",
        "200_Area/224_Lifebook/心智模型隐喻.md",
        "200_Area/Energy_Transition/Economics.md",
    ]

    report = check_forest(registry, config)
    codes = {item["code"] for item in report["findings"]}
    assert {
        "oversized_leaf",
        "empty_leaf",
        "duplicate_heading",
    }.issubset(codes)
    assert "acceptable_leaf" not in codes
    assert "nested_heading" not in codes
    assert "deep_heavy_branch" not in codes

    assert list_leaves(registry, config, tree="224_Lifebook", size_band="medium")["leaf_count"] == 1
    assert list_leaves(registry, config, tree="224_Lifebook", size_band="deep")["leaf_count"] == 1

    comm_leaves = list_leaves(registry, config, tree="224_Lifebook")
    by_id = {leaf["leaf_id"]: leaf for leaf in comm_leaves["leaves"]}
    assert "224_Lifebook/人际沟通与不确定性#代码块里的标题不算树叶" not in by_id
    assert "224_Lifebook/人际沟通与不确定性#第一章：基础模型" not in by_id
    assert "224_Lifebook/人际沟通与不确定性#深度拆解" not in by_id
    assert by_id["224_Lifebook/人际沟通与不确定性#单一认知增量"]["heading_level"] == 3
    assert by_id["224_Lifebook/人际沟通与不确定性#单一认知增量"]["section_path"] == [
        "第一章：基础模型"
    ]
    assert by_id["224_Lifebook/人际沟通与不确定性#细节分支叶"]["heading_level"] == 4
    assert by_id["224_Lifebook/人际沟通与不确定性#细节分支叶"]["section_path"] == [
        "第一章：基础模型",
        "深度拆解",
    ]
    assert "224_Lifebook/人际沟通与不确定性#混合重复" in by_id
    assert "224_Lifebook/人际沟通与不确定性#混合重复~2" in by_id


def test_search_and_evidence_expand_roundtrip(forest_vault):
    registry, config, _ = forest_vault
    found = search_leaves(registry, config, "认知增量", tree="224_Lifebook")
    assert found["returned_count"] >= 1
    top = found["results"][0]
    assert top["leaf_id"] == "224_Lifebook/人际沟通与不确定性#单一认知增量"
    assert top["evidence"]["locator"]["kind"] == "source_lines"
    assert top["evidence"]["locator"]["value"] == "source"

    expanded = expand_record(registry, top["evidence"], before=1, after=1)
    assert expanded["source_status"] == "current"
    assert "单一认知增量" in expanded["anchor"]["quote"]["text"]

    en_found = search_leaves(registry, config, "learning curves")
    assert en_found["results"][0]["leaf_id"] == "Energy_Transition/Economics#Marginal Cost Curve"


def test_ephemeral_assemble_is_read_only_and_checks_ambiguity(forest_vault):
    registry, config, vault = forest_vault
    before_files = sorted(p.relative_to(vault).as_posix() for p in vault.rglob("*") if p.is_file())

    bundle = assemble_leaves(
        registry,
        config,
        [
            "224_Lifebook/人际沟通与不确定性#单一认知增量",
            "Energy_Transition/Economics#Marginal Cost Curve",
        ],
    )
    assert bundle["ephemeral"] is True
    assert bundle["persisted"] is False
    assert bundle["leaf_count"] == 2
    assert bundle["total_duration_sec"] > 0.0
    assert "## 单一认知增量" in bundle["rendered_markdown"]
    assert "## Marginal Cost Curve" in bundle["rendered_markdown"]

    after_files = sorted(p.relative_to(vault).as_posix() for p in vault.rglob("*") if p.is_file())
    assert before_files == after_files

    with pytest.raises(ValueError, match="Ambiguous"):
        assemble_leaves(registry, config, ["224_Lifebook/人际沟通与不确定性#混合重复"])

    exact_dup = assemble_leaves(
        registry, config, ["224_Lifebook/人际沟通与不确定性#混合重复~2"]
    )
    assert exact_dup["leaves"][0]["body"] == "正文二。"

    with pytest.raises(ValueError, match="not found"):
        assemble_leaves(registry, config, ["224_Lifebook/人际沟通与不确定性#不存在的树叶"])


def test_cli_forest_read_and_assemble_smoke(forest_vault):
    _, config, vault = forest_vault
    cli = str(SCRIPTS / "knowledge_router.py")
    env = {**os.environ, "KNOWLEDGE_ROUTER_STATE_ROOT": str(vault.parent / "state")}

    trees_run = subprocess.run(
        [sys.executable, cli, "forest", "trees", "--vault", config.id, "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert trees_run.returncode == 0
    assert json.loads(trees_run.stdout)["tree_count"] == 2

    check_run = subprocess.run(
        [sys.executable, cli, "forest", "check", "--vault", config.id, "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert check_run.returncode == 1
    assert json.loads(check_run.stdout)["warning_count"] > 0

    asm_run = subprocess.run(
        [
            sys.executable,
            cli,
            "forest",
            "assemble",
            "--vault",
            config.id,
            "--leaf",
            "224_Lifebook/人际沟通与不确定性#单一认知增量",
            "--format",
            "markdown",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert asm_run.returncode == 0
    assert "Ephemeral assembly: 1 leaves" in asm_run.stdout
    assert "## 单一认知增量" in asm_run.stdout

    raw_crlf = "\ufeff---\ntype: branch\n---\r\n\r\n# Intro\r\n\r\n## 叶一\r\n\r\n内容。\r\n".encode("utf-8")
    parsed = parse_branch("T", "B", "200_Area/T/B.md", raw_crlf)
    assert parsed.newline == "\r\n"
    assert parsed.leaves[0].body == "内容。"


def test_deep_heavy_branch_guardrail():
    deep_body = "完整展开一个数学或系统推演模块。" * 50
    short_body = "一句紧凑清晰的原子结论，三十秒内直接讲清楚。"

    deep_heavy_raw = (
        f"---\ntype: branch\n---\n\n## 深度一\n\n{deep_body}\n\n## 深度二\n\n{deep_body}\n\n## 短叶\n\n{short_body}\n"
    ).encode("utf-8")
    findings = lint_branch(parse_branch("T", "Heavy", "200_Area/T/Heavy.md", deep_heavy_raw))
    codes = [f["code"] for f in findings]
    assert "deep_heavy_branch" in codes
    assert next(f for f in findings if f["code"] == "deep_heavy_branch")["severity"] == "info"

    balanced_raw = (
        f"---\ntype: branch\n---\n\n## 深度一\n\n{deep_body}\n\n## 短叶\n\n{short_body}\n"
    ).encode("utf-8")
    balanced_findings = lint_branch(parse_branch("T", "Balanced", "200_Area/T/Balanced.md", balanced_raw))
    assert "deep_heavy_branch" not in [f["code"] for f in balanced_findings]
