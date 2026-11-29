"""Controlled mutations and broker-enforced `type: branch` Forest write boundaries."""

from __future__ import annotations

import base64
import hashlib
import os
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from capture_broker import commit_capture_plan, create_document_plan, load_capture_plan  # noqa: E402
from forest_parser import is_forest_branch  # noqa: E402
from forest_service import (  # noqa: E402
    add_branch,
    add_leaf,
    init_tree,
    list_leaves,
    replace_leaf,
    split_leaf,
)
from registry import VaultRegistry  # noqa: E402


def _setup_vault(tmp_path, monkeypatch, *, write_policy: str = "append-create"):
    monkeypatch.setenv("KNOWLEDGE_ROUTER_STATE_ROOT", str(tmp_path / "state"))
    vault = tmp_path / "vault"
    area = vault / "200_Area"
    area.mkdir(parents=True)
    (vault / "000_Inbox").mkdir()
    (vault / "000_Inbox" / "idea.2026.md").write_text(
        "---\ntype: branch\n---\n\n## 2026-11\n\nIdea\n", encoding="utf-8"
    )
    (area / "Biography").mkdir()
    (area / "Biography" / "bio_branch.md").write_text(
        "---\ntype: branch\n---\n\n## 2026-11\n\nBio\n", encoding="utf-8"
    )
    (area / "Investment").mkdir()
    (area / "Investment" / "inv_branch.md").write_text(
        "---\ntype: branch\n---\n\n## 2026-11\n\nInv\n", encoding="utf-8"
    )
    (area / "224_Lifebook").mkdir()
    (area / "224_Lifebook" / "old.md").write_text(
        "---\ntitle: Old\n---\n\n## Old\n\nLegacy unmigrated content\n", encoding="utf-8"
    )

    registry = VaultRegistry()
    config = registry.attach(vault, name="notes", write_policy=write_policy)
    return registry, config, vault


def test_init_tree_branch_and_leaf_lifecycle(tmp_path, monkeypatch):
    registry, config, vault = _setup_vault(tmp_path, monkeypatch)

    # Preview does not create directory
    preview_tree = init_tree(registry, config, "Communication_Wiki", preview=True)
    assert preview_tree["status"] == "preview"
    assert not (vault / "200_Area" / "Communication_Wiki").exists()

    # Commit init-tree creates clean empty folder (no _tree.md)
    created_tree = init_tree(registry, config, "Communication_Wiki")
    assert created_tree["status"] == "success"
    assert (vault / "200_Area" / "Communication_Wiki").is_dir()
    assert not (vault / "200_Area" / "Communication_Wiki" / "_tree.md").exists()

    # Refuses existing legacy or protected directories
    with pytest.raises(FileExistsError):
        init_tree(registry, config, "224_Lifebook")
    with pytest.raises(ValueError, match="Unsafe or reserved"):
        init_tree(registry, config, "Biography")

    # Add branch directly inside an existing legacy folder (gradual migration!)
    br_prev = add_branch(
        registry,
        config,
        "224_Lifebook",
        "人际沟通章节",
        intro="从心理学与社会学整理人际沟通知识点。",
        preview=True,
        idempotency_key="br-1",
    )
    assert br_prev["status"] == "preview"
    assert not (vault / "200_Area" / "224_Lifebook" / "人际沟通章节.md").exists()

    br_commit = add_branch(
        registry,
        config,
        "224_Lifebook",
        "人际沟通章节",
        intro="从心理学与社会学整理人际沟通知识点。",
        idempotency_key="br-1",
    )
    assert br_commit["status"] == "success"
    branch_file = vault / "200_Area" / "224_Lifebook" / "人际沟通章节.md"
    assert branch_file.is_file()
    assert is_forest_branch(branch_file.read_bytes())

    # Unmigrated old.md in the same folder refuses add-leaf
    with pytest.raises(ValueError, match="missing `type: branch`"):
        add_leaf(
            registry,
            config,
            "224_Lifebook",
            "old",
            heading="Should Fail",
            body="Unmigrated legacy note cannot be mutated via forest.",
        )

    # Add leaf to the migrated branch
    leaf1 = add_leaf(
        registry,
        config,
        "224_Lifebook",
        "人际沟通章节",
        heading="认知钩子",
        body="前五秒先抛出反常识冲突，让听众立刻建立注意力缺口。",
        idempotency_key="leaf-1",
    )
    assert leaf1["size_band"] == "short"
    assert leaf1["srp_hint"] is None

    # Idempotent replay does not duplicate
    replay = add_leaf(
        registry,
        config,
        "224_Lifebook",
        "人际沟通章节",
        heading="认知钩子",
        body="前五秒先抛出反常识冲突，让听众立刻建立注意力缺口。",
        idempotency_key="leaf-1",
    )
    assert replay["mutation"]["status"] == "idempotent_replay"

    # Deep leaf is allowed (non-blocking) and surfaces srp_hint
    deep = add_leaf(
        registry,
        config,
        "224_Lifebook",
        "人际沟通章节",
        heading="深度机制推导",
        body="完整展开一个数学或系统推演模块。" * 50,
        idempotency_key="leaf-deep",
    )
    assert deep["size_band"] == "deep"
    assert deep["srp_hint"] is not None

    # Oversized leaf (>300s) is allowed (non-blocking) and surfaces srp_hint
    oversized = add_leaf(
        registry,
        config,
        "224_Lifebook",
        "人际沟通章节",
        heading="待拆解长知识点",
        body="这是一个混杂了多个观点的超长段落。" * 95,
        idempotency_key="leaf-2",
    )
    assert oversized["size_band"] == "oversized"
    assert oversized["srp_hint"] is not None
    assert len(list_leaves(registry, config, tree="224_Lifebook")["leaves"]) == 3


def test_replace_and_split_leaf_under_append_create(tmp_path, monkeypatch):
    registry, config, vault = _setup_vault(tmp_path, monkeypatch)
    init_tree(registry, config, "Psychology_Wiki")
    add_branch(registry, config, "Psychology_Wiki", "节奏", intro="导语保持不变。")
    add_leaf(
        registry,
        config,
        "Psychology_Wiki",
        "节奏",
        heading="第一叶",
        body="第一叶原始内容。",
    )
    add_leaf(
        registry,
        config,
        "Psychology_Wiki",
        "节奏",
        heading="待拆长叶",
        body="观点 A 和观点 B 挤在一起。",
    )
    add_leaf(
        registry,
        config,
        "Psychology_Wiki",
        "节奏",
        heading="第三叶",
        body="第三叶原始内容。",
    )

    branch_path = vault / "200_Area" / "Psychology_Wiki" / "节奏.md"
    before_bytes = branch_path.read_bytes()

    rep = replace_leaf(
        registry,
        config,
        "Psychology_Wiki/节奏#第一叶",
        new_heading="第一叶精修",
        body="第一叶精修后的三十秒单念头。",
    )
    assert rep["mutation"]["action"] == "replace_existing"
    plan = load_capture_plan(registry.vault_state_dir(config), rep["plan_id"])
    assert base64.b64decode(plan.original_base64) == before_bytes

    after_replace = branch_path.read_text(encoding="utf-8")
    assert "type: branch" in after_replace
    assert "导语保持不变。" in after_replace
    assert "## 第一叶精修" in after_replace
    assert "## 第一叶\n" not in after_replace
    assert "## 第三叶\n\n第三叶原始内容。" in after_replace

    spl = split_leaf(
        registry,
        config,
        "Psychology_Wiki/节奏#待拆长叶",
        parts=[
            ("观点 A", "只讲清观点 A 的一个认知增量。"),
            ("观点 B", "只讲清观点 B 的一个认知增量。"),
        ],
    )
    assert len(spl["parts"]) == 2
    final_leaves = list_leaves(registry, config, tree="Psychology_Wiki", branch="节奏")["leaves"]
    assert [leaf["heading"] for leaf in final_leaves] == ["第一叶精修", "观点 A", "观点 B", "第三叶"]

    with pytest.raises(RuntimeError, match="Compare-and-swap"):
        replace_leaf(
            registry,
            config,
            "Psychology_Wiki/节奏#观点 A",
            body="冲突更新",
            expected_sha256="0" * 64,
        )


def test_hierarchical_branch_append_replace_and_split_preserve_heading_level(tmp_path, monkeypatch):
    registry, config, vault = _setup_vault(tmp_path, monkeypatch)
    branch_file = vault / "200_Area" / "224_Lifebook" / "章节结构测试.md"
    branch_file.write_text(
        "---\ntype: branch\n---\n\n# 章节结构测试\n\n## 第一章\n\n章节概述。\n\n"
        "### 原三级叶\n\n旧的三级叶内容。\n",
        encoding="utf-8",
    )

    add_leaf(
        registry,
        config,
        "224_Lifebook",
        "章节结构测试",
        heading="新增三级叶",
        body="追加的三级叶内容。",
        level=3,
    )
    leaves = list_leaves(registry, config, tree="224_Lifebook", branch="章节结构测试")["leaves"]
    assert [leaf["heading"] for leaf in leaves] == ["原三级叶", "新增三级叶"]
    assert all(leaf["heading_level"] == 3 for leaf in leaves)
    assert all(leaf["section_path"] == ["第一章"] for leaf in leaves)

    replace_leaf(
        registry,
        config,
        "224_Lifebook/章节结构测试#原三级叶",
        new_heading="精修三级叶",
        body="精修后的三级叶内容。",
    )
    split_leaf(
        registry,
        config,
        "224_Lifebook/章节结构测试#新增三级叶",
        parts=[("拆分叶一", "第一段。"), ("拆分叶二", "第二段。")],
    )
    final_leaves = list_leaves(registry, config, tree="224_Lifebook", branch="章节结构测试")["leaves"]
    assert [leaf["heading"] for leaf in final_leaves] == ["精修三级叶", "拆分叶一", "拆分叶二"]
    assert all(leaf["heading_level"] == 3 for leaf in final_leaves)
    assert all(leaf["section_path"] == ["第一章"] for leaf in final_leaves)
    text = branch_file.read_text(encoding="utf-8")
    assert "## 第一章\n\n章节概述。" in text
    assert "### 精修三级叶" in text
    assert "### 拆分叶一" in text
    assert "### 拆分叶二" in text


def test_add_branch_with_hierarchical_body_single_transaction(tmp_path, monkeypatch):
    registry, config, vault = _setup_vault(tmp_path, monkeypatch)
    batch_body = (
        "## 第一章：基础原理\n\n"
        "### 1.1 物理机制\n\n"
        "这段正文讲透一个核心物理机制。\n\n"
        "### 1.2 边界条件\n\n"
        "这段正文补充关键边界条件。\n"
    )
    res = add_branch(
        registry,
        config,
        "224_Lifebook",
        "批量章节",
        intro="单事务批量创建整章。",
        body=batch_body,
        tags=("wiki",),
        idempotency_key="batch-1",
    )
    assert res["status"] == "success"
    assert res["mutation"]["action"] == "create_new"
    assert res["leaf_count"] == 2
    assert res["warning_count"] == 0
    leaves = list_leaves(registry, config, tree="224_Lifebook", branch="批量章节")["leaves"]
    assert [leaf["heading"] for leaf in leaves] == ["1.1 物理机制", "1.2 边界条件"]
    assert all(leaf["heading_level"] == 3 for leaf in leaves)
    assert all(leaf["section_path"] == ["第一章：基础原理"] for leaf in leaves)

    with pytest.raises(ValueError, match="without YAML frontmatter"):
        add_branch(
            registry,
            config,
            "224_Lifebook",
            "非法前导",
            body="---\ntype: note\n---\n\n## Section\n\nBody\n",
        )


def test_broker_blocks_replace_existing_outside_verified_type_branch(tmp_path, monkeypatch):
    registry, config, vault = _setup_vault(tmp_path, monkeypatch, write_policy="append-create")
    add_branch(registry, config, "224_Lifebook", "valid_branch")
    add_leaf(registry, config, "224_Lifebook", "valid_branch", heading="H1", body="Original")

    # Add control & nested files inside 224_Lifebook that declare type: branch
    (vault / "200_Area" / "224_Lifebook" / "_draft.md").write_text(
        "---\ntype: branch\n---\n\n## Draft\n\nText\n", encoding="utf-8"
    )
    (vault / "200_Area" / "224_Lifebook" / "sub").mkdir()
    (vault / "200_Area" / "224_Lifebook" / "sub" / "nested.md").write_text(
        "---\ntype: branch\n---\n\n## Nested\n\nText\n", encoding="utf-8"
    )

    state_dir = registry.vault_state_dir(config)
    blocked_targets = [
        "200_Area/224_Lifebook/old.md",
        "200_Area/Biography/bio_branch.md",
        "200_Area/Investment/inv_branch.md",
        "200_Area/224_Lifebook/_draft.md",
        "200_Area/224_Lifebook/sub/nested.md",
        "000_Inbox/idea.2026.md",
    ]
    for rel in blocked_targets:
        original = (vault / rel).read_bytes()
        plan = create_document_plan(
            vault,
            state_dir,
            rel,
            b"---\ntype: branch\n---\n\n## Hijacked\n\nReplaced\n",
            expected_sha256=hashlib.sha256(original).hexdigest(),
        )
        assert plan.action == "replace_existing"
        with pytest.raises(PermissionError):
            commit_capture_plan(vault, state_dir, plan)
        assert (vault / rel).read_bytes() == original

    # Even on a valid `type: branch` note, stripping `type: branch` via replace_existing is refused
    valid_path = vault / "200_Area" / "224_Lifebook" / "valid_branch.md"
    valid_original = valid_path.read_bytes()
    strip_plan = create_document_plan(
        vault,
        state_dir,
        "200_Area/224_Lifebook/valid_branch.md",
        b"---\ntitle: Stripped\n---\n\n## H1\n\nNo type branch\n",
        expected_sha256=hashlib.sha256(valid_original).hexdigest(),
    )
    with pytest.raises(PermissionError):
        commit_capture_plan(vault, state_dir, strip_plan)
    assert valid_path.read_bytes() == valid_original

    if os.name != "nt":
        link_path = vault / "200_Area" / "224_Lifebook" / "linked.md"
        link_path.symlink_to(vault / "000_Inbox" / "idea.2026.md")
        with pytest.raises((PermissionError, ValueError, OSError)):
            replace_leaf(registry, config, "224_Lifebook/valid_branch#H1", body="ok")

    ro_registry = VaultRegistry()
    ro_config = ro_registry.attach(vault, name="ro_notes", write_policy="off")
    with pytest.raises(PermissionError):
        replace_leaf(ro_registry, ro_config, "224_Lifebook/valid_branch#H1", body="Should fail")
