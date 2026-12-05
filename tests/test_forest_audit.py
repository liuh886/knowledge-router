"""Unit and CLI tests for Phase 3 multi-source batch ingest and Forest refurbishment audit engine."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import forest_audit  # noqa: E402
import forest_intake  # noqa: E402
import knowledge_router  # noqa: E402
from forest_audit import audit_forest_data  # noqa: E402
from forest_intake import ingest_materials  # noqa: E402
from forest_parser import parse_branch  # noqa: E402
from forest_service import audit_forest, ingest_materials_for_vault  # noqa: E402
from registry import VaultRegistry  # noqa: E402


def _run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> tuple[int, str, str]:
    monkeypatch.setattr(sys, "argv", ["knowledge_router.py", *argv])
    rc = knowledge_router.main()
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def _run_cli_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> tuple[int, dict[str, Any], str]:
    rc, out, err = _run_cli(monkeypatch, capsys, [*argv, "--json"])
    payload = json.loads(out) if out.strip() else {}
    return rc, payload, err


def _make_branch(tree: str, branch: str, markdown: str):
    rel = f"200_Area/{tree}/{branch}.md"
    return parse_branch(tree, branch, rel, markdown.encode("utf-8"))


# ---------------------------------------------------------------------------
# 1. Multi-Source Batch Ingest (`ingest_materials` & CLI `forest ingest`)
# ---------------------------------------------------------------------------


def test_ingest_materials_directory_clustering_shared_terms_and_partial_errors(
    tmp_path: Path,
):
    batch_dir = tmp_path / "materials"
    sub_a = batch_dir / "topic_llm"
    sub_b = batch_dir / "topic_cooking"
    hidden_dir = batch_dir / ".hidden_cache"
    sub_a.mkdir(parents=True)
    sub_b.mkdir(parents=True)
    hidden_dir.mkdir(parents=True)

    # Cluster A: two closely related LLM inference docs
    doc_kv_1 = sub_a / "01_kv_cache.md"
    doc_kv_1.write_text(
        "# KV Cache 显存分页机制\n\n"
        "Transformer 自回归解码需要缓存注意力 Key 和 Value 张量。"
        "PagedAttention 通过虚拟内存分页机制消除 KV Cache 显存碎片，大幅提升吞吐量。\n",
        encoding="utf-8",
    )
    doc_kv_2 = sub_a / "02_paged_attention.txt"
    doc_kv_2.write_text(
        "PagedAttention 与 KV Cache 显存优化实战。\n\n"
        "自回归解码阶段缓存 Key 和 Value 张量时，分页机制能显著消除显存碎片并提高吞吐量。\n",
        encoding="utf-8",
    )

    # Cluster B: completely unrelated cooking doc
    doc_cook = sub_b / "03_sourdough_bread.md"
    doc_cook.write_text(
        "# 天然酵母酸面包发酵控制\n\n"
        "酸面包风味来自野生乳酸菌与酵母菌协同发酵，面团水合度控制在百分之七十五左右，"
        "低温冷藏慢发酵十二小时可以形成饱满气孔与酥脆焦糖外壳。\n",
        encoding="utf-8",
    )

    # Hidden files/dirs & unsupported extensions must be skipped automatically
    (hidden_dir / "secret.md").write_text("# Hidden\n\nShould be ignored.\n", encoding="utf-8")
    (batch_dir / ".dotfile.md").write_text("# Dotfile\n\nShould be ignored.\n", encoding="utf-8")
    (batch_dir / "ignore_me.bin").write_bytes(b"\x00\x01\x02")

    # Explicit duplicate file + missing file + unsupported explicit file
    missing_file = tmp_path / "missing_doc.md"
    bad_ext = tmp_path / "archive.zip"
    bad_ext.write_bytes(b"PK\x03\x04")

    res = ingest_materials(
        [batch_dir, doc_kv_1, missing_file, bad_ext, str(tmp_path / ".." / "escape.md")]
    )

    assert res["mode"] == "multi"
    assert res["truncated_by_max_files"] is False
    assert res["skipped_overflow_count"] == 0

    # Deduplicated: doc_kv_1 appears only once despite being passed both via dir and directly
    source_names = [s["source_name"] for s in res["sources"]]
    assert source_names == ["03_sourdough_bread.md", "01_kv_cache.md", "02_paged_attention.txt"]
    assert len(res["failed_sources"]) == 3
    assert any("missing_doc.md" in item["source_path"] for item in res["failed_sources"])
    assert any("archive.zip" in item["source_path"] for item in res["failed_sources"])
    assert any("Path traversal" in item["error"] for item in res["failed_sources"])

    # Aggregate stats
    agg = res["aggregate_stats"]
    assert agg["succeeded_count"] == 3
    assert agg["failed_count"] == 3
    assert agg["total_sources"] == 6
    assert agg["total_chars"] > 0
    assert agg["total_spoken_duration_sec"] > 0
    assert agg["total_chunks"] == 3
    assert agg["mineru_recommended_sources"] == []

    # Shared terms across >= 2 sources must capture KV Cache / PagedAttention terms
    shared_term_map = {item["term"]: item["source_count"] for item in res["shared_terms"]}
    assert "pagedattention" in shared_term_map
    assert shared_term_map["pagedattention"] == 2
    assert "显存" in shared_term_map

    # Topic clustering: the two LLM docs cluster together; sourdough is separate
    clusters = res["source_clusters"]
    assert len(clusters) == 2
    cluster_name_sets = [set(c["source_names"]) for c in clusters]
    assert {"01_kv_cache.md", "02_paged_attention.txt"} in cluster_name_sets
    assert {"03_sourdough_bread.md"} in cluster_name_sets
    llm_cluster = next(c for c in clusters if len(c["sources"]) == 2)
    assert llm_cluster["shared_terms"]
    assert "multi_source_synthesis_sop.md" in res["synthesis_guidance"]


def test_ingest_materials_respects_max_files_and_mineru_list(tmp_path: Path, monkeypatch):
    folder = tmp_path / "docs"
    folder.mkdir()
    for idx in range(1, 5):
        (folder / f"doc_{idx:02d}.md").write_text(f"# Doc {idx}\n\nBody {idx}.\n", encoding="utf-8")
    pdf_file = folder / "doc_00_scan.pdf"
    pdf_file.write_bytes(b"%PDF-1.4 fake bytes")

    # Force fitz unavailable so PDF triggers recommended_parser='mineru'
    monkeypatch.setattr(forest_intake, "_import_fitz", lambda: None)

    res = ingest_materials([folder], max_files=3)
    assert res["truncated_by_max_files"] is True
    assert res["skipped_overflow_count"] == 2
    assert res["aggregate_stats"]["succeeded_count"] == 3
    assert [s["source_name"] for s in res["sources"]] == [
        "doc_00_scan.pdf",
        "doc_01.md",
        "doc_02.md",
    ]
    assert res["aggregate_stats"]["mineru_recommended_sources"] == [str(pdf_file.resolve())]


def test_ingest_service_single_vs_multi_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    state_root = tmp_path / "state"
    monkeypatch.setenv("KNOWLEDGE_ROUTER_STATE_ROOT", str(state_root))

    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / "200_Area" / "Engineering").mkdir(parents=True)

    registry = VaultRegistry(state_root)
    config = registry.attach(vault, name="demo", write_policy="append-create")

    src_dir = tmp_path / "drop"
    src_dir.mkdir()
    f1 = src_dir / "a_raft.md"
    f1.write_text(
        "# Raft 共识算法\n\nRaft 通过领导者选举与日志复制保证分布式状态机强一致性。\n",
        encoding="utf-8",
    )
    f2 = src_dir / "b_raft_log.md"
    f2.write_text(
        "# Raft 日志复制细节\n\n领导者选举完成后，日志复制通过心跳与多数派提交达成强一致性。\n",
        encoding="utf-8",
    )

    # 1. Single regular file preserves exact single-file dict (no mode='multi')
    single = ingest_materials_for_vault(registry, [f1], vault_ref=config)
    assert "mode" not in single
    assert single["source_name"] == "a_raft.md"
    assert single["dedup_status"] == "new"

    # 2. Record f1 in ledger, then run CLI multi-file ingest -> f1 duplicate, f2 new
    rc, _, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "ledger",
            "record",
            "--tree",
            "Engineering",
            "--branch",
            "Distributed_Consensus",
            "--source",
            str(f1),
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err

    rc, multi_files, err = _run_cli_json(
        monkeypatch,
        capsys,
        ["forest", "ingest", str(f1), str(f2), "--vault", config.name],
    )
    assert rc == 0, err
    assert multi_files["mode"] == "multi"
    assert multi_files["vault"] == config.id
    dedup_by_name = {s["source_name"]: s["dedup_status"] for s in multi_files["sources"]}
    assert dedup_by_name == {"a_raft.md": "duplicate", "b_raft_log.md": "new"}
    assert len(multi_files["source_clusters"]) == 1

    # 3. CLI directory ingest (human-readable text mode + --max-files)
    rc, text_out, err = _run_cli(
        monkeypatch,
        capsys,
        ["forest", "ingest", str(src_dir), "--vault", config.name, "--max-files", "10"],
    )
    assert rc == 0, err
    assert "Batch ingested 2/2 sources" in text_out
    assert "Topic clusters:" in text_out
    assert "dedup=duplicate" in text_out
    assert "dedup=new" in text_out


# ---------------------------------------------------------------------------
# 2. Full-Forest Quality, Redundancy & Refurbishment Audit Engine
# ---------------------------------------------------------------------------


def test_audit_grading_all_signals_and_zero_false_positives():
    # Grade A: clean 3-leaf column-voice branch (also includes a code block with reportese that must be ignored)
    grade_a = _make_branch(
        "Systems",
        "Clean_Column",
        "---\ntype: branch\ntitle: \"干净专栏章节\"\n---\n\n# 干净专栏章节\n\n"
        "## 为什么内存带宽先于算力触顶\n\n"
        "解码阶段每次只生成一个 token，却要把整份模型权重从显存搬进计算单元一次。算力单元大部分时间其实在干等数据。\n\n"
        "## 批处理如何摊薄搬运成本\n\n"
        "把十六条请求凑成一个批次后，权重只需搬运一次就能服务十六条序列，算术强度立刻放大十六倍。\n\n"
        "## 量化把显存流量直接减半\n\n"
        "从 FP16 降到 INT8 后，同样一块显卡每秒能吞吐接近两倍的 token，延迟曲线明显压低。\n\n"
        "```text\n本文旨在深度剖析底层机理，仅供参考。\n```\n",
    )

    # Grade B: 3 leaves, 1 reportese_hint (-4) + 1 moc_drift (-6) => score 90? Wait:
    # Let's add wall_of_text (-8) + reportese_hint (-4) + moc_drift (-6) => 100 - 18 = 82 (Grade B)
    wall_para = (
        "在实际生产环境中排查延迟抖动时，工程师往往只盯着平均响应时间而忽略长尾分位，"
        "其实只要某个上游依赖出现短暂的垃圾回收停顿，队列就会在几百毫秒内迅速积压，"
        "随后触发重试风暴并把下游连接池彻底打满，最终让看似健康的服务在高峰期雪崩式超时，"
        "而通过合理的熔断阈值、退避抖动和并发限流，就能把局部故障稳稳隔离在单一分区内部，"
        "避免连锁扩散到核心交易链路，同时让监控告警在第一时间定位到真正出问题的那台宿主机。"
        "如果再把全链路追踪的采样率与慢请求日志结合起来观察，就会发现绝大多数跨机房超时都源于"
        "缺乏清晰的上游预算传递机制，导致下游仍在辛苦执行早已被调用方放弃的过期查询，白白消耗"
        "宝贵的数据库连接与计算线程，最终把原本轻微的抖动放大成全站级别的雪崩故障。"
    )
    grade_b = _make_branch(
        "Systems",
        "Voice_And_Moc_Drift",
        "---\ntype: branch\ntitle: \"声线与目录漂移\"\n---\n\n# 声线与目录漂移\n\n"
        "## 长尾延迟的放大链条\n\n"
        f"{wall_para}\n\n"
        "## 限流与背压\n\n"
        "本文旨在说明限流器如何通过令牌桶平滑突发流量，并结合底层机理控制队列长度。\n\n"
        "## 隔离舱设计\n\n"
        "把核心支付流量与离线导出任务拆到不同线程池，彼此互不抢占连接配额。\n",
    )

    # Grade C: orphaned_parent_prose (-20) + skipped_heading_level (-20? no, keep H2->H3) + thin_branch (-5)
    # Wait: 2 leaves -> thin_branch (-5) + orphaned_parent_prose (-20) + reportese_hint (-4) => 71 (Grade C)
    grade_c = _make_branch(
        "Systems",
        "Orphan_And_Thin",
        "---\ntype: branch\ntitle: \"父正文与薄枝\"\n---\n\n# 父正文与薄枝\n\n"
        "## 父章节标题\n\n"
        "这段正文直接写在非末端父标题下面，会被识别为孤立父正文。\n\n"
        "### 子叶一\n\n"
        "综上所述，做好容量规划能提前避开大促期间的突发扩容手忙脚乱。\n\n"
        "### 子叶二\n\n"
        "压测流量需要按真实读写比例回放，否则缓存命中率会严重失真。\n",
    )

    # Grade D: skipped_heading_level (-20) + duplicate_heading (-20) + empty_leaf (-20) => 40 (Grade D)
    grade_d = _make_branch(
        "Systems",
        "Broken_Structure",
        "---\ntype: branch\ntitle: \"结构破损章节\"\n---\n\n# 结构破损章节\n\n"
        "## 章节容器\n\n"
        "#### 跳级标题\n\n"
        "从 H2 直接跳到 H4，中间缺少 H3 层级。\n\n"
        "## 重复小节\n\n"
        "第一次出现同名小节正文。\n\n"
        "## 重复小节\n\n"
        "同名重复标题会导致叶定位歧义。\n\n"
        "## 空小节\n\n",
    )

    report = audit_forest_data(
        [grade_a, grade_b, grade_c, grade_d],
        moc_drift_by_tree={"Systems": ["Voice_And_Moc_Drift"]},
        min_similarity=0.38,
        top_refurbish=15,
    )

    by_branch = {b["branch"]: b for b in report["branches"]}

    assert by_branch["Clean_Column"]["score"] == 100
    assert by_branch["Clean_Column"]["grade"] == "A"
    assert by_branch["Clean_Column"]["issues"] == {}

    assert by_branch["Voice_And_Moc_Drift"]["score"] == 82
    assert by_branch["Voice_And_Moc_Drift"]["grade"] == "B"
    assert by_branch["Voice_And_Moc_Drift"]["issues"] == {
        "wall_of_text": 1,
        "reportese_hint": 1,
        "moc_drift": 1,
    }
    rep_finding = next(
        f for f in by_branch["Voice_And_Moc_Drift"]["findings"] if f["code"] == "reportese_hint"
    )
    assert set(rep_finding["matched_phrases"]) == {"本文旨在", "底层机理"}
    assert rep_finding["leaf_id"] == "Systems/Voice_And_Moc_Drift#限流与背压"
    assert rep_finding["leaf_ids"] == ["Systems/Voice_And_Moc_Drift#限流与背压"]

    assert by_branch["Orphan_And_Thin"]["score"] == 71
    assert by_branch["Orphan_And_Thin"]["grade"] == "C"
    assert by_branch["Orphan_And_Thin"]["issues"] == {
        "orphaned_parent_prose": 1,
        "thin_branch": 1,
        "reportese_hint": 1,
    }

    assert by_branch["Broken_Structure"]["score"] == 40
    assert by_branch["Broken_Structure"]["grade"] == "D"
    assert by_branch["Broken_Structure"]["issues"] == {
        "skipped_heading_level": 1,
        "duplicate_heading": 1,
        "empty_leaf": 1,
    }

    # Summary checks
    summary = report["summary"]
    assert summary["tree_count"] == 1
    assert summary["branch_count"] == 4
    assert summary["grade_distribution"] == {"A": 1, "B": 1, "C": 1, "D": 1}
    assert summary["average_branch_score"] == 73.2
    assert summary["refurbishment_count"] == 3

    # Refurbishment queue sorted ascending by score (Clean_Column omitted)
    queue = report["refurbishment_queue"]
    assert [q["branch"] for q in queue] == [
        "Broken_Structure",
        "Orphan_And_Thin",
        "Voice_And_Moc_Drift",
    ]
    assert "split_or_fix_structure" in queue[0]["recommended_actions"]
    assert "rewrite_voice" in queue[2]["recommended_actions"]
    assert "sync_moc" in queue[2]["recommended_actions"]


def test_audit_redundancy_same_branch_cross_branch_and_cross_tree():
    shared_text_1 = (
        "自回归解码阶段缓存历史 Key 与 Value 注意力张量，可以避免重复投影计算。"
        "通过虚拟内存分页机制把显存切分成固定块，能彻底消除外部显存碎片并显著提升并发吞吐量。"
    )
    shared_text_2 = (
        "自回归解码阶段缓存历史 Key 与 Value 注意力张量，避免重复投影计算。"
        "借助虚拟内存分页机制将显存切成固定大小的块，能消除外部显存碎片并提升并发吞吐量。"
    )

    branch_a = _make_branch(
        "ML_Systems",
        "Inference_A",
        "---\ntype: branch\n---\n\n"
        "## KV Cache 分页原理\n\n"
        f"{shared_text_1}\n\n"
        "## KV Cache 显存块复用\n\n"
        f"{shared_text_2}\n\n"
        "## 完全独立的量化说明\n\n"
        "采用对称逐通道缩放因子把浮点权重压缩到四比特整数，显著降低磁盘体积和冷启动加载时间。\n",
    )
    branch_b = _make_branch(
        "ML_Systems",
        "Inference_B",
        "---\ntype: branch\n---\n\n"
        "## 推理显存分页优化\n\n"
        f"{shared_text_2}\n\n"
        "## 投机解码草稿校验\n\n"
        "先让小模型连续猜测五个词元，再交由大模型一次前向并行验收，平均加速接近两倍。\n\n"
        "## 连续批处理调度\n\n"
        "只要序列生成结束符就立刻释放槽位并插入新请求，避免长尾请求拖慢整批计算。\n",
    )
    branch_other_tree = _make_branch(
        "Architecture",
        "Memory_Notes",
        "---\ntype: branch\n---\n\n"
        "## 跨树重复的显存分页叶\n\n"
        f"{shared_text_1}\n\n"
        "## 零拷贝网络传输\n\n"
        "使用 sendfile 系统调用跳过用户态缓冲区拷贝，直接把页缓存数据推向网卡队列。\n\n"
        "## 环形缓冲无锁队列\n\n"
        "单生产者单消费者场景下利用内存屏障维护头尾指针，无需互斥锁即可安全交换消息。\n",
    )

    report = audit_forest_data(
        [branch_a, branch_b, branch_other_tree],
        moc_drift_by_tree={},
        min_similarity=0.38,
        top_refurbish=10,
    )

    scopes = {pair["scope"] for pair in report["redundancy_pairs"]}
    assert scopes == {"same_branch", "cross_branch", "cross_tree"}
    for pair in report["redundancy_pairs"]:
        assert pair["similarity"] >= 0.38
        assert len(pair["shared_terms"]) <= 6
        assert pair["shared_terms"]

    # Even though all three branches have score 100, they MUST appear in refurbishment_queue
    # with 'merge_redundant_leaves' action because they participate in redundancy pairs!
    assert len(report["refurbishment_queue"]) == 3
    for item in report["refurbishment_queue"]:
        assert item["score"] == 100
        assert "merge_redundant_leaves" in item["recommended_actions"]
        assert item["issues"]["redundant_leaf_pair"] >= 1


def test_audit_cli_tree_filter_json_text_and_readonly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    state_root = tmp_path / "state"
    monkeypatch.setenv("KNOWLEDGE_ROUTER_STATE_ROOT", str(state_root))

    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    area = vault / "200_Area"

    t1 = area / "TreeAlpha"
    t1.mkdir(parents=True)
    # _MOC.md links only BranchGood, leaving BranchNeedsWork in moc_drift
    (t1 / "_MOC.md").write_text("# TreeAlpha MOC\n\n- [[BranchGood]]\n", encoding="utf-8")
    (t1 / "BranchGood.md").write_text(
        "---\ntype: branch\ntitle: \"好章节\"\n---\n\n"
        "## 第一叶\n\n把复杂任务拆成三步可验证的小目标，每步只验证一个假设。\n\n"
        "## 第二叶\n\n用对照实验记录基线耗时，改动前后只保留单一变量，结论才站得住脚。\n\n"
        "## 第三叶\n\n上线前在影子流量里跑满一小时，确认错误率和延迟都在安全线以内。\n",
        encoding="utf-8",
    )
    (t1 / "BranchNeedsWork.md").write_text(
        "---\ntype: branch\ntitle: \"待翻新章节\"\n---\n\n"
        "## 汇报体示例\n\n"
        "本文旨在通过顶层设计视角与核心抓手全方位赋能团队交付效率。\n",
        encoding="utf-8",
    )

    t2 = area / "TreeBeta"
    t2.mkdir(parents=True)
    (t2 / "BetaBranch.md").write_text(
        "---\ntype: branch\ntitle: \"Beta\"\n---\n\n"
        "## 单叶一\n\n"
        "通过影子流量验证新路由策略，上线前跑满一小时确认错误率和延迟在安全线以内。\n\n"
        "## 单叶二\n\n"
        "通过影子流量验证新路由策略，上线前跑满一小时确认错误率和延迟在安全线以内。\n\n"
        "## 单叶三\n\n"
        "保持小步发布与灰度回滚机制，把故障半径控制在百分之一请求以内。\n",
        encoding="utf-8",
    )

    registry = VaultRegistry(state_root)
    config = registry.attach(vault, name="auditvault", write_policy="off")

    before_snapshot = {
        p.relative_to(vault).as_posix(): p.read_bytes()
        for p in sorted(vault.rglob("*.md"))
    }

    # 1. Full vault JSON audit
    rc, full_json, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "audit", "--vault", config.name]
    )
    assert rc == 0, err
    assert full_json["vault"] == config.id
    assert full_json["summary"]["tree_count"] == 2
    assert full_json["summary"]["branch_count"] == 3
    assert full_json["summary"]["redundancy_pair_count"] >= 1
    assert any(q["branch"] == "BranchNeedsWork" for q in full_json["refurbishment_queue"])

    # 2. Filtered --tree audit
    rc, tree_json, err = _run_cli_json(
        monkeypatch,
        capsys,
        ["forest", "audit", "--vault", config.name, "--tree", "TreeAlpha", "--top", "5"],
    )
    assert rc == 0, err
    assert tree_json["tree"] == "TreeAlpha"
    assert tree_json["summary"]["tree_count"] == 1
    assert tree_json["summary"]["branch_count"] == 2
    needs_work = next(b for b in tree_json["branches"] if b["branch"] == "BranchNeedsWork")
    assert set(needs_work["issues"]) == {"thin_branch", "reportese_hint", "moc_drift"}
    assert needs_work["score"] == 100 - 5 - 4 - 6  # 85 -> Grade B
    assert needs_work["grade"] == "B"

    # 3. Human-readable text output
    rc, text_out, err = _run_cli(
        monkeypatch, capsys, ["forest", "audit", "--vault", config.name]
    )
    assert rc == 0, err
    assert "Forest audit:" in text_out
    assert "Refurbishment queue:" in text_out
    assert "TreeAlpha/BranchNeedsWork" in text_out
    assert "Top redundant leaf pairs:" in text_out

    # 4. Direct service call & strict read-only verification
    svc = audit_forest(registry, config, min_similarity=0.4, top_refurbish=2)
    assert len(svc["refurbishment_queue"]) <= 2

    after_snapshot = {
        p.relative_to(vault).as_posix(): p.read_bytes()
        for p in sorted(vault.rglob("*.md"))
    }
    assert after_snapshot == before_snapshot


def test_audit_large_leaf_candidate_pruning_fast(monkeypatch: pytest.MonkeyPatch):
    # Lower the threshold to verify the >CANDIDATE_PRUNE_LEAF_THRESHOLD branch works cleanly
    monkeypatch.setattr(forest_audit, "CANDIDATE_PRUNE_LEAF_THRESHOLD", 4)
    dup_body = (
        "分布式日志复制协议要求多数派节点落盘后再推进提交索引，确保主节点故障切换不丢数据。"
    )
    branches = [
        _make_branch(
            "Scale",
            f"Branch_{i}",
            "---\ntype: branch\n---\n\n"
            f"## 核心机制 {i}\n\n{dup_body}\n\n"
            f"## 独立主题 {i}\n\n这里是第 {i} 号完全独立的专题讨论，编号 token{i}alpha token{i}beta。\n\n"
            f"## 补充案例 {i}\n\n记录第 {i} 号工程复盘案例，编号 case{i}gamma case{i}delta。\n",
        )
        for i in range(3)
    ]
    report = audit_forest_data(branches, moc_drift_by_tree={}, min_similarity=0.4)
    assert report["summary"]["leaf_count"] == 9
    assert report["summary"]["redundancy_pair_count"] >= 1
