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


def test_build_insert_leaf_under_heading_after_leaf_and_prose_guard():
    from forest_parser import (
        build_append_leaf,
        build_insert_leaf,
        parse_branch,
    )
    from text_document import TextDocument

    raw = (
        "\ufeff---\r\ntype: branch\r\n---\r\n\r\n"
        "# 章节结构\r\n\r\n"
        "## 第一章\r\n\r\n"
        "### 子叶一\r\n\r\n"
        "子叶一内容。\r\n\r\n"
        "## 空父节\r\n\r\n"
        "## 已有正文的叶\r\n\r\n"
        "这段正文不能被新子标题孤立。\r\n\r\n"
        "## 尾叶\r\n\r\n"
        "尾叶内容。\r\n"
    ).encode("utf-8")
    doc = TextDocument(raw)

    # Default (no target) delegates to build_append_leaf
    appended = build_insert_leaf(doc, heading="末尾新叶", body="末尾正文。")
    assert appended == build_append_leaf(doc, "末尾新叶", "末尾正文。", level=2)

    # under_heading inserts at end of parent subtree before next <= level heading
    under_ch1 = build_insert_leaf(
        doc,
        heading="子叶二",
        body="插在第一章末尾。",
        under_heading="第一章",
    )
    assert under_ch1.startswith(b"\xef\xbb\xbf")
    assert b"\r\n### \xe5\xad\x90\xe5\x8f\xb6\xe4\xba\x8c\r\n\r\n" in under_ch1
    parsed_ch1 = parse_branch("T", "B", "200_Area/T/B.md", under_ch1)
    assert [leaf.heading for leaf in parsed_ch1.leaves] == [
        "子叶一",
        "子叶二",
        "空父节",
        "已有正文的叶",
        "尾叶",
    ]
    assert parsed_ch1.leaves[1].heading_level == 3
    assert parsed_ch1.leaves[1].section_path == ("第一章",)

    # Empty parent without prose allows inserting first child
    under_empty = build_insert_leaf(
        doc,
        heading="空父节子叶",
        body="首个子叶。",
        under_heading="空父节",
        level=3,
    )
    parsed_empty = parse_branch("T", "B", "200_Area/T/B.md", under_empty)
    assert any(
        leaf.heading == "空父节子叶" and leaf.section_path == ("空父节",)
        for leaf in parsed_empty.leaves
    )

    # Critical safety guard: parent with NO children and non-empty prose refuses child insertion
    with pytest.raises(ValueError, match="orphaned|split-leaf"):
        build_insert_leaf(
            doc,
            heading="非法子叶",
            body="不应孤立父级正文。",
            under_heading="已有正文的叶",
        )

    # Explicit level <= parent_level is refused
    with pytest.raises(ValueError, match="greater than parent"):
        build_insert_leaf(
            doc,
            heading="错误层级",
            body="级别不对。",
            level=2,
            under_heading="第一章",
        )

    # Missing or mutually exclusive args raise ValueError
    with pytest.raises(ValueError, match="not found"):
        build_insert_leaf(doc, heading="X", body="Y", under_heading="不存在的父标题")
    with pytest.raises(ValueError, match="at most one"):
        build_insert_leaf(
            doc, heading="X", body="Y", under_heading="第一章", after_leaf_id="T/B#子叶一"
        )

    # after_leaf_id inserts immediately after target leaf preserving prefix/suffix bytes and CRLF
    after_mid = build_insert_leaf(
        doc,
        heading="中插叶",
        body="紧跟在已有正文的叶之后。",
        after_leaf_id="T/B#已有正文的叶",
        tree_name="T",
        branch_stem="B",
        relative_path="200_Area/T/B.md",
    )
    assert after_mid.startswith(b"\xef\xbb\xbf")
    parsed_mid = parse_branch("T", "B", "200_Area/T/B.md", after_mid)
    assert [leaf.heading for leaf in parsed_mid.leaves] == [
        "子叶一",
        "空父节",
        "已有正文的叶",
        "中插叶",
        "尾叶",
    ]
    assert parsed_mid.leaves[3].heading_level == 2

    # after_leaf_id on the last leaf appends cleanly at EOF
    after_last = build_insert_leaf(
        doc,
        heading="最后之后",
        body="追加到文件末尾。",
        after_leaf_id="T/B#尾叶",
    )
    assert after_last.startswith(doc.raw)
    assert parse_branch("T", "B", "200_Area/T/B.md", after_last).leaves[-1].heading == "最后之后"


def test_build_batch_append_leaves_validates_and_preserves_prefix():
    from forest_parser import build_batch_append_leaves, parse_branch
    from text_document import TextDocument

    raw = b"\xef\xbb\xbf---\r\ntype: branch\r\n---\r\n\r\n# Batch\r\n\r\n## \xe7\xac\xac\xe4\xb8\x80\xe7\xab\xa0\r\n"
    doc = TextDocument(raw)
    updated = build_batch_append_leaves(
        doc,
        [
            {"heading": "子叶一", "body": "第一段正文。", "level": 3},
            {"heading": "子叶二", "body": "第二段正文。", "level": 3},
            {"heading": "独立二级叶", "body": "第三段正文。"},
        ],
    )
    assert updated.startswith(raw)
    assert updated.count(b"\r\n") == updated.count(b"\n")
    parsed = parse_branch("T", "Batch", "200_Area/T/Batch.md", updated)
    assert [(leaf.heading, leaf.heading_level) for leaf in parsed.leaves] == [
        ("子叶一", 3),
        ("子叶二", 3),
        ("独立二级叶", 2),
    ]
    assert parsed.leaves[0].section_path == ("第一章",)
    assert parsed.leaves[1].section_path == ("第一章",)
    assert parsed.leaves[2].section_path == ()

    with pytest.raises(ValueError, match="at least one"):
        build_batch_append_leaves(doc, [])
    with pytest.raises(ValueError, match="between 2 and 6"):
        build_batch_append_leaves(doc, [{"heading": "Bad", "body": "Body", "level": 1}])
    with pytest.raises(ValueError, match="cannot be empty"):
        build_batch_append_leaves(doc, [{"heading": "Empty", "body": "   "}])


def test_broker_scoped_forest_moc_allowlist_and_rejections(tmp_path, monkeypatch):
    import json

    registry, config, vault = _setup_vault(tmp_path, monkeypatch, write_policy="append-create")
    (vault / "200_Area" / "224_Handbook").mkdir()
    state_dir = registry.vault_state_dir(config)

    # 1. Scoped MOC create_new + replace_existing WITH operation="forest_moc_sync" SUCCEED
    for moc_rel in ("200_Area/_Forest_MOC.md", "200_Area/224_Handbook/_MOC.md"):
        create_plan = create_document_plan(
            vault,
            state_dir,
            moc_rel,
            b"# Forest MOC v1\n",
            expected_sha256=None,
            operation="forest_moc_sync",
        )
        assert create_plan.action == "create_new"
        assert commit_capture_plan(vault, state_dir, create_plan).status == "committed"

        v1 = (vault / moc_rel).read_bytes()
        replace_plan = create_document_plan(
            vault,
            state_dir,
            moc_rel,
            b"# Forest MOC v2\n",
            expected_sha256=hashlib.sha256(v1).hexdigest(),
            operation="forest_moc_sync",
        )
        assert replace_plan.action == "replace_existing"
        assert commit_capture_plan(vault, state_dir, replace_plan).status == "committed"
        assert (vault / moc_rel).read_bytes() == b"# Forest MOC v2\n"

        # Without operation="forest_moc_sync", replace_existing on MOC is STILL blocked!
        v2 = (vault / moc_rel).read_bytes()
        untagged_plan = create_document_plan(
            vault,
            state_dir,
            moc_rel,
            b"# Unauthorized overwrite\n",
            expected_sha256=hashlib.sha256(v2).hexdigest(),
        )
        with pytest.raises(PermissionError):
            commit_capture_plan(vault, state_dir, untagged_plan)
        assert (vault / moc_rel).read_bytes() == v2

        # Tampering plan JSON to add operation="forest_moc_sync" fails integrity check!
        plan_file = state_dir / f"plan.{untagged_plan.plan_id}.json"
        raw_plan = json.loads(plan_file.read_text(encoding="utf-8"))
        raw_plan["operation"] = "forest_moc_sync"
        plan_file.write_text(json.dumps(raw_plan), encoding="utf-8")
        with pytest.raises(RuntimeError, match="modified after preview"):
            load_capture_plan(state_dir, untagged_plan.plan_id)

    # 2. Arbitrary underscore files and protected domains remain strictly BLOCKED even with forest_moc_sync
    (vault / "200_Area" / "_时间银行.md").write_text("# Time\n", encoding="utf-8")
    (vault / "200_Area" / "_写作选题池.md").write_text("# Topics\n", encoding="utf-8")
    (vault / "200_Area" / "_资料").mkdir()
    (vault / "200_Area" / "_资料" / "ref.md").write_text("# Ref\n", encoding="utf-8")
    (vault / "200_Area" / "_资料" / "_MOC.md").write_text("# Bad Tree MOC\n", encoding="utf-8")
    (vault / "200_Area" / "224_Handbook" / "_draft.md").write_text("# Draft\n", encoding="utf-8")
    (vault / "200_Area" / "224_Handbook" / "sub").mkdir()
    (vault / "200_Area" / "224_Handbook" / "sub" / "_MOC.md").write_text("# Nested\n", encoding="utf-8")
    (vault / "200_Area" / "Biography" / "_MOC.md").write_text("# Bio MOC\n", encoding="utf-8")
    (vault / "200_Area" / "Investment" / "_MOC.md").write_text("# Inv MOC\n", encoding="utf-8")

    blocked_moc_targets = [
        "200_Area/_时间银行.md",
        "200_Area/_写作选题池.md",
        "200_Area/_资料/ref.md",
        "200_Area/_资料/_MOC.md",
        "200_Area/224_Handbook/_draft.md",
        "200_Area/224_Handbook/sub/_MOC.md",
        "200_Area/Biography/_MOC.md",
        "200_Area/Investment/_MOC.md",
    ]
    for rel in blocked_moc_targets:
        orig = (vault / rel).read_bytes()
        bad_plan = create_document_plan(
            vault,
            state_dir,
            rel,
            b"# Hijacked MOC\n",
            expected_sha256=hashlib.sha256(orig).hexdigest(),
            operation="forest_moc_sync",
        )
        assert bad_plan.action == "replace_existing"
        with pytest.raises(PermissionError):
            commit_capture_plan(vault, state_dir, bad_plan)
        assert (vault / rel).read_bytes() == orig

    # 3. Read-only policy refuses forest_moc_sync completely
    ro_registry = VaultRegistry()
    ro_config = ro_registry.attach(vault, name="ro_moc", write_policy="off")
    ro_state = ro_registry.vault_state_dir(ro_config)
    v2 = (vault / "200_Area" / "_Forest_MOC.md").read_bytes()
    ro_plan = create_document_plan(
        vault,
        ro_state,
        "200_Area/_Forest_MOC.md",
        b"# Blocked RO\n",
        expected_sha256=hashlib.sha256(v2).hexdigest(),
        operation="forest_moc_sync",
    )
    with pytest.raises(PermissionError):
        commit_capture_plan(vault, ro_state, ro_plan)


def test_case_insensitive_excluded_trees_rejected_everywhere(tmp_path, monkeypatch):
    from forest_intake import attach_companion_asset
    from forest_parser import validate_tree_name

    registry, config, vault = _setup_vault(tmp_path, monkeypatch, write_policy="append-create")
    sample_asset = tmp_path / "ref.txt"
    sample_asset.write_text("reference payload\n", encoding="utf-8")

    for bad_tree in ("biography", "BIOGRAPHY", "BiOgRaPhY", "investment", "INVESTMENT"):
        with pytest.raises(ValueError, match="Unsafe or reserved tree name"):
            validate_tree_name(bad_tree)
        with pytest.raises(ValueError, match="Unsafe or reserved tree name"):
            attach_companion_asset(vault, sample_asset, tree=bad_tree)
        with pytest.raises(ValueError, match="Unsafe or reserved tree name"):
            add_branch(registry, config, bad_tree, "ShouldFail")


def test_backslash_paths_rejected_by_secure_io_and_capture_broker(tmp_path, monkeypatch):
    from capture_broker import _is_verified_forest_branch, _is_verified_forest_moc
    from secure_io import validate_relative_path

    registry, config, vault = _setup_vault(tmp_path, monkeypatch, write_policy="append-create")
    state_dir = registry.vault_state_dir(config)
    (vault / "200_Area" / "AnyDir").mkdir()

    bad_paths = [
        r"200_Area/AnyDir\..\Biography/_MOC.md",
        r"200_Area\224_Handbook\_MOC.md",
        r"200_Area/AnyDir\Branch.md",
        r"foo\bar.md",
    ]
    for bad in bad_paths:
        with pytest.raises(ValueError, match="Backslashes are not allowed"):
            validate_relative_path(bad)
        assert _is_verified_forest_branch(vault, bad) is False
        assert _is_verified_forest_moc(vault, bad) is False
        with pytest.raises(ValueError, match="Backslashes are not allowed"):
            create_document_plan(vault, state_dir, bad, b"# Nope\n", expected_sha256=None)


def test_after_leaf_and_batch_append_prose_orphaning_guards_and_exact_added_leaves(
    tmp_path, monkeypatch
):
    from forest_parser import build_batch_append_leaves, build_insert_leaf
    from forest_service import add_leaves
    from text_document import TextDocument

    raw = (
        "---\ntype: branch\n---\n\n"
        "# Branch\n\n"
        "## Prose Leaf\n\n"
        "This H2 leaf carries spoken prose that must never be orphaned.\n"
    ).encode("utf-8")
    doc = TextDocument(raw)

    # build_insert_leaf(after_leaf_id=..., level=3) after a prose-bearing H2 leaf raises ValueError
    with pytest.raises(ValueError, match="orphan"):
        build_insert_leaf(
            doc,
            heading="Illegal Child",
            body="Cannot become a child of prose-bearing H2.",
            level=3,
            after_leaf_id="T/B#Prose Leaf",
            tree_name="T",
            branch_stem="B",
            relative_path="200_Area/T/B.md",
        )

    # Equal level after prose-bearing H2 leaf succeeds cleanly
    sibling = build_insert_leaf(
        doc,
        heading="Valid Sibling",
        body="Equal H2 level is safe.",
        level=2,
        after_leaf_id="T/B#Prose Leaf",
        tree_name="T",
        branch_stem="B",
        relative_path="200_Area/T/B.md",
    )
    assert b"## Valid Sibling" in sibling

    # build_batch_append_leaves rejects [H2 prose, H3 child] within the batch
    empty_doc = TextDocument(b"---\ntype: branch\n---\n\n# Empty\n")
    with pytest.raises(ValueError, match="orphan"):
        build_batch_append_leaves(
            empty_doc,
            [
                {"heading": "Parent With Prose", "body": "Parent spoken prose.", "level": 2},
                {"heading": "Orphaning Child", "body": "Child prose.", "level": 3},
            ],
        )

    # build_batch_append_leaves rejects appending H3 after an existing prose-bearing H2 leaf
    with pytest.raises(ValueError, match="orphan"):
        build_batch_append_leaves(
            doc,
            [{"heading": "Child Of Existing Prose", "body": "Child prose.", "level": 3}],
        )

    # add_leaves accurately reports added_leaf_ids when appending H3 leaves under an empty H2 parent
    registry, config, vault = _setup_vault(tmp_path, monkeypatch, write_policy="append-create")
    (vault / "200_Area" / "224_Handbook").mkdir()
    branch_path = vault / "200_Area" / "224_Handbook" / "EmptyParent.md"
    branch_path.write_text(
        "---\ntype: branch\n---\n\n# EmptyParent\n\n## Intro Leaf\n\nIntro prose.\n\n## Empty Section\n",
        encoding="utf-8",
    )
    res = add_leaves(
        registry,
        "224_Handbook",
        "EmptyParent",
        [
            {"heading": "Child One", "body": "First child prose.", "level": 3},
            {"heading": "Child Two", "body": "Second child prose.", "level": 3},
        ],
        vault_ref=config,
    )
    assert res["status"] == "success"
    assert res["added_count"] == 2
    assert res["added_leaf_ids"] == [
        "224_Handbook/EmptyParent#Child One",
        "224_Handbook/EmptyParent#Child Two",
    ]
    assert res["leaf_count"] == 3
