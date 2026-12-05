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


def test_orphaned_parent_prose_detection_and_lint(forest_vault):
    raw = (
        "---\ntype: branch\n---\n\n"
        "# 章节标题\n\n"
        "## 有孤立正文的父节\n\n"
        "这段父标题下方的正文在子标题之前，不会被解析成独立树叶。\n\n"
        "### 子叶一\n\n"
        "子叶一内容。\n\n"
        "## 干净父节\n\n"
        "### 子叶二\n\n"
        "子叶二内容。\n\n"
        "## 仅注释父节\n\n"
        "<!-- 仅注释不应报警 -->\n\n"
        "### 子叶三\n\n"
        "子叶三内容。\n"
    ).encode("utf-8")
    parsed = parse_branch("T", "Orphan", "200_Area/T/Orphan.md", raw)
    assert len(parsed.orphaned_parent_prose) == 1
    orphan = parsed.orphaned_parent_prose[0]
    assert orphan["heading"] == "有孤立正文的父节"
    assert orphan["level"] == 2
    assert orphan["section_path"] == []
    assert orphan["line_start"] < orphan["line_end"]
    assert orphan["spoken_chars"] > 0
    assert "不会" in orphan["excerpt"]
    assert len(parsed.to_dict()["orphaned_parent_prose"]) == 1

    findings = lint_branch(parsed)
    orphan_findings = [f for f in findings if f["code"] == "orphaned_parent_prose"]
    assert len(orphan_findings) == 1
    assert orphan_findings[0]["severity"] == "warning"
    assert orphan_findings[0]["heading"] == "有孤立正文的父节"

    # Existing fixture branch with parent intro prose also surfaces orphaned_parent_prose
    registry, config, _ = forest_vault
    report = check_forest(registry, config)
    assert any(
        f["code"] == "orphaned_parent_prose" and f["heading"] == "第一章：基础模型"
        for f in report["findings"]
    )


def test_skipped_heading_level_lint():
    skipped_raw = (
        "---\ntype: branch\n---\n\n"
        "# 标题\n\n"
        "## 二级父节\n\n"
        "#### 直接跳到四级\n\n"
        "跳级正文。\n\n"
        "## 正常二级\n\n"
        "### 正常三级\n\n"
        "正常正文。\n"
    ).encode("utf-8")
    findings = lint_branch(parse_branch("T", "Skip", "200_Area/T/Skip.md", skipped_raw))
    skip_findings = [f for f in findings if f["code"] == "skipped_heading_level"]
    assert len(skip_findings) == 1
    assert skip_findings[0]["severity"] == "warning"
    assert skip_findings[0]["from_level"] == 2
    assert skip_findings[0]["to_level"] == 4
    assert skip_findings[0]["heading"] == "直接跳到四级"

    # Starting directly at H3 without H2 also flags skipped level (1 -> 3)
    h3_start_raw = b"---\ntype: branch\n---\n\n### First H3\n\nBody text.\n"
    h3_findings = lint_branch(parse_branch("T", "StartH3", "200_Area/T/StartH3.md", h3_start_raw))
    assert any(
        f["code"] == "skipped_heading_level" and f["from_level"] == 1 and f["to_level"] == 3
        for f in h3_findings
    )

    # Normal progression (## -> ### -> #### -> ##) has zero skipped_heading_level findings
    clean_raw = (
        "---\ntype: branch\n---\n\n"
        "## A\n\n### B\n\n#### C\n\n内容一。\n\n## D\n\n内容二。\n"
    ).encode("utf-8")
    clean_findings = lint_branch(parse_branch("T", "Clean", "200_Area/T/Clean.md", clean_raw))
    assert "skipped_heading_level" not in [f["code"] for f in clean_findings]


def test_readability_lints_wall_of_text_and_bullet_dump():
    long_cjk_para = "这是一个用于检验超长连续段落的中文测试句子没有分段。" * 14  # > 260 CJK chars
    long_en_para = " ".join(["signal"] * 135)  # 135 * 2 = 270 > 260
    short_para = "这是一段节奏清晰、控制在六十字以内的独立段落。"
    excluded_blocks = (
        "```python\n" + ("# " + "longcodeword " * 160 + "\n") + "```\n\n"
        "| ColA | ColB |\n| --- | --- |\n| " + ("表格里的文字不计入纯正文段落 " * 30) + " | ok |\n\n"
        "> " + ("引用块里的长段文字不计入墙文检测。" * 25) + "\n\n"
        "![diagram](https://example.com/a/very/long/path/diagram.png)\n\n"
        "https://example.com/some/very/long/link/only/line\n\n"
        "简短收尾句。"
    )
    bullet_dump_body = (
        "简短开场。\n"
        "- **第一点**：解释一。\n"
        "- **第二点**：解释二。\n"
        "- **第三点**：解释三。\n"
        "- **第四点**：解释四。\n"
        "- 第五点：普通列表项。\n"
    )
    clean_bullets_body = (
        "第一段完整叙述观点。\n\n"
        "第二段展开逻辑因果。\n\n"
        "第三段补充案例。\n\n"
        "- **要点一**：简述。\n"
        "- **要点二**：简述。\n"
        "- **要点三**：简述。\n"
        "- 要点四：简述。\n"
        "- 要点五：简述。\n"
    )
    raw = (
        "---\ntype: branch\n---\n\n"
        f"## 中文墙文\n\n{long_cjk_para}\n\n"
        f"## 英文墙文\n\n{long_en_para}\n\n"
        f"## 良好分段\n\n{short_para}\n\n{short_para}\n\n{short_para}\n\n"
        f"## 代码表格引用豁免\n\n{excluded_blocks}\n\n"
        f"## 加粗列表堆砌\n\n{bullet_dump_body}\n\n"
        f"## 列表比例正常\n\n{clean_bullets_body}\n"
    ).encode("utf-8")

    parsed = parse_branch("T", "Voice", "200_Area/T/Voice.md", raw)
    findings = lint_branch(parsed)

    wall_findings = [f for f in findings if f["code"] == "wall_of_text"]
    assert {f["leaf_id"] for f in wall_findings} == {"T/Voice#中文墙文", "T/Voice#英文墙文"}
    assert all(f["severity"] == "info" and f["max_paragraph_units"] > 260 for f in wall_findings)

    bullet_findings = [f for f in findings if f["code"] == "bullet_dump"]
    assert [f["leaf_id"] for f in bullet_findings] == ["T/Voice#加粗列表堆砌"]
    assert bullet_findings[0]["severity"] == "info"


def test_route_engine_forest_awareness_and_stream_guards(tmp_path):
    from route_engine import resolve_route
    from taxonomy_scanner import scan_taxonomy

    vault = tmp_path / "vault"
    (vault / "000_Inbox").mkdir(parents=True)
    (vault / "200_Area" / "Biography").mkdir(parents=True)
    (vault / "200_Area" / "Biography" / "biography.2026.md").write_text(
        "# Bio\n", encoding="utf-8"
    )
    (vault / "200_Area" / "Investment").mkdir(parents=True)
    (vault / "200_Area" / "Investment" / "investment.2026.md").write_text(
        "# Inv\n", encoding="utf-8"
    )
    (vault / "200_Area" / "224_Handbook").mkdir(parents=True)
    (vault / "200_Area" / "224_Handbook" / "Communication.md").write_text(
        "---\ntype: branch\n---\n\n## Hook\n\nOne concept.\n", encoding="utf-8"
    )
    (vault / "200_Area" / "234_Legacy").mkdir(parents=True)
    (vault / "200_Area" / "234_Legacy" / "Plain.md").write_text(
        "# Legacy plain note\n", encoding="utf-8"
    )

    profile = scan_taxonomy(vault)

    bio = resolve_route("Biography reflection on career move", profile, vault_root=vault)
    assert not bio.relative_target_path.startswith("200_Area/Biography")
    assert bio.relative_target_path.startswith("000_Inbox/")
    assert bio.recommended_command and "kr streams append biography" in bio.recommended_command

    inv = resolve_route("Investment thesis on energy storage", profile, vault_root=vault)
    assert not inv.relative_target_path.startswith("200_Area/Investment")
    assert inv.relative_target_path.startswith("000_Inbox/")
    assert inv.recommended_command and "kr streams append investment" in inv.recommended_command

    forest = resolve_route("Handbook note about storytelling", profile, vault_root=vault)
    assert not forest.relative_target_path.startswith("200_Area/224_Handbook")
    assert forest.relative_target_path.startswith("000_Inbox/")
    assert forest.forest_tree == "224_Handbook"
    assert (
        forest.recommended_command
        and 'kr forest suggest "224_Handbook"' in forest.recommended_command
        and "kr forest add-branch 224_Handbook <Branch>" in forest.recommended_command
        and "--tree" not in forest.recommended_command
    )

    legacy = resolve_route("Legacy engineering checklist", profile, vault_root=vault)
    assert legacy.relative_target_path.startswith("200_Area/234_Legacy/")
    assert legacy.intent == "area_knowledge"
    assert legacy.forest_tree is None
