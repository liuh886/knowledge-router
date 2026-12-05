"""End-to-end CLI integration tests for Forest W2-D upgrades via `knowledge_router.main()`."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import knowledge_router  # noqa: E402
from registry import VaultRegistry  # noqa: E402
import vault_service  # noqa: E402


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


@pytest.fixture
def forest_cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Create an isolated Vault + external state root strictly under tmp_path."""
    state_root = tmp_path / "state"
    monkeypatch.setenv("KNOWLEDGE_ROUTER_STATE_ROOT", str(state_root))

    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    area = vault / "200_Area"
    area.mkdir()

    # Protected domain (must remain strictly off-limits)
    (area / "Biography").mkdir()
    (area / "Biography" / "biography.2026.md").write_text(
        "---\ntype: branch\n---\n\n## Bio\n\nProtected bio content.\n",
        encoding="utf-8",
    )

    # Tree 1: ML_Systems (with 1 migrated branch + 1 unmigrated legacy note)
    ml = area / "ML_Systems"
    ml.mkdir()
    (ml / "legacy_draft.md").write_text(
        "---\ntitle: \"Legacy Draft\"\n---\n\n## Old\n\nNot migrated yet.\n",
        encoding="utf-8",
    )
    (ml / "Transformer_Inference.md").write_text(
        "---\n"
        "type: branch\n"
        'title: "Transformer 推理与 KV Cache"\n'
        'tags: ["llm", "inference", "kv-cache"]\n'
        "---\n\n"
        "# Transformer 推理与 KV Cache\n\n"
        "## 第一章：显存机制\n\n"
        "### KV Cache 显存占用\n\n"
        "自回归解码阶段缓存历史 Key 与 Value 张量，避免重复计算注意力投影。\n\n"
        "## PagedAttention 分页管理\n\n"
        "借鉴操作系统虚拟内存分页，将 KV Cache 切分为固定大小的块以消除外部碎片。\n",
        encoding="utf-8",
    )

    # Tree 2: Communication
    comm = area / "Communication"
    comm.mkdir()
    (comm / "Storytelling.md").write_text(
        "---\n"
        "type: branch\n"
        'title: "结构化表达"\n'
        'tags: ["speaking", "storytelling"]\n'
        "---\n\n"
        "# 结构化表达\n\n"
        "## 结论先行\n\n"
        "开场三十秒直接抛出核心结论，再用三条论据支撑。\n",
        encoding="utf-8",
    )

    registry = VaultRegistry(state_root)
    config = registry.attach(vault, name="notes", write_policy="append-create")
    return registry, config, vault, state_root


def test_cli_forest_ingest_utf8_gb18030_chunking_and_dedup(
    forest_cli_env, tmp_path: Path, monkeypatch, capsys
):
    _, config, _, _ = forest_cli_env

    # 1. UTF-8 Markdown ingest with vault dedup enrichment
    md_src = tmp_path / "kv_cache_notes.md"
    md_src.write_text(
        "---\ntitle: \"KV Cache 深入解析\"\n---\n\n"
        "# KV Cache 深入解析\n\n"
        "## 核心原理\n\n"
        "通过缓存注意力键值张量，推理吞吐量显著提升。\n",
        encoding="utf-8",
    )
    rc, data, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "ingest", str(md_src), "--vault", config.name]
    )
    assert rc == 0, err
    assert data["parser"] == "markdown"
    assert data["detected_encoding"] == "utf-8"
    assert data["title_hint"] == "KV Cache 深入解析"
    assert data["vault"] == config.id
    assert data["dedup_status"] == "new"
    assert data["ledger_matches"]["exact_hash_matches"] == []

    # 2. GB18030 plain text ingest
    gb_src = tmp_path / "legacy_gb18030.txt"
    gb_text = "第一段：中文编码兼容测试。\n\n第二段：系统应自动识别 GB18030 并无损解码。"
    gb_src.write_bytes(gb_text.encode("gb18030"))
    rc, gb_data, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "ingest", str(gb_src), "--vault", config.name]
    )
    assert rc == 0, err
    assert gb_data["detected_encoding"] == "gb18030"
    assert gb_data["parser"] == "text"
    assert "自动识别 GB18030" in gb_data["chunks"][0]["text"]

    # 3. Long document chunking
    long_src = tmp_path / "long_article.txt"
    paras = [f"第{i}段：" + ("深入分析系统架构与信息密度优化策略。" * 10) for i in range(1, 12)]
    long_src.write_text("\n\n".join(paras), encoding="utf-8")
    rc, long_data, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "ingest",
            str(long_src),
            "--vault",
            config.name,
            "--max-chunk-chars",
            "400",
        ],
    )
    assert rc == 0, err
    assert long_data["is_long_document"] is True
    assert long_data["stats"]["chunk_count"] >= 3
    assert all(chunk["char_count"] <= 400 for chunk in long_data["chunks"])

    # 4. After recording into ledger, re-ingesting same file reports duplicate
    rc, rec_data, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "ledger",
            "record",
            "--tree",
            "ML_Systems",
            "--branch",
            "Transformer_Inference",
            "--source",
            str(md_src),
            "--leaf-id",
            "ML_Systems/Transformer_Inference#KV Cache 显存占用",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert rec_data["record"]["source_sha256"] == data["source_sha256"]

    rc, dup_data, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "ingest", str(md_src), "--vault", config.name]
    )
    assert rc == 0, err
    assert dup_data["dedup_status"] == "duplicate"
    assert len(dup_data["ledger_matches"]["exact_hash_matches"]) == 1

    # Human-readable ingest output smoke check
    rc, text_out, err = _run_cli(
        monkeypatch, capsys, ["forest", "ingest", str(md_src), "--vault", config.name]
    )
    assert rc == 0, err
    assert "kv_cache_notes.md" in text_out
    assert "dedup=duplicate" in text_out


def test_cli_forest_suggest_query_file_and_v2_detection(
    forest_cli_env, tmp_path: Path, monkeypatch, capsys
):
    _, config, _, _ = forest_cli_env

    # 1. Suggest by query
    rc, by_query, err = _run_cli_json(
        monkeypatch,
        capsys,
        ["forest", "suggest", "KV Cache 显存分页", "--vault", config.name],
    )
    assert rc == 0, err
    assert by_query["dedup_status"] == "new"
    assert by_query["candidate_trees"][0]["tree"] == "ML_Systems"
    assert by_query["candidate_branches"][0]["branch"] == "Transformer_Inference"
    assert by_query["overlapping_leaves"]

    # 2. Missing both query and --file fails cleanly
    rc, _, err = _run_cli(monkeypatch, capsys, ["forest", "suggest", "--vault", config.name])
    assert rc != 0
    assert "query" in err.lower() or "--file" in err.lower()

    # 3. Suggest by --file -> record -> duplicate -> modify content -> updated_version (v2)
    src = tmp_path / "paged_attention.md"
    src.write_text(
        "# PagedAttention 笔记\n\n讨论 KV Cache 分页与显存碎片优化。\n",
        encoding="utf-8",
    )
    rc, s1, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "suggest", "--file", str(src), "--vault", config.name]
    )
    assert rc == 0, err
    assert s1["dedup_status"] == "new"
    assert s1["candidate_trees"][0]["tree"] == "ML_Systems"

    rc, _, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "ledger",
            "record",
            "--tree",
            "ML_Systems",
            "--branch",
            "Transformer_Inference",
            "--source",
            str(src),
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err

    rc, s2, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "suggest", "--file", str(src), "--vault", config.name]
    )
    assert rc == 0, err
    assert s2["dedup_status"] == "duplicate"
    assert s2["action_hint"] == "revise_existing"

    # Update file bytes while keeping same filename -> v2 updated_version
    src.write_text(
        "# PagedAttention 笔记 v2\n\n新增 FlashAttention 与前缀缓存对比。\n",
        encoding="utf-8",
    )
    rc, s3, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "suggest", "--file", str(src), "--vault", config.name]
    )
    assert rc == 0, err
    assert s3["dedup_status"] == "updated_version"
    assert s3["action_hint"] == "revise_existing"


def test_cli_forest_attach_preview_copy_dedup_and_guards(
    forest_cli_env, tmp_path: Path, monkeypatch, capsys
):
    registry, config, vault, _ = forest_cli_env

    asset_src = tmp_path / "benchmark_table.csv"
    original_bytes = b"model,tps\nllama,128.5\n"
    asset_src.write_bytes(original_bytes)

    # 1. Preview mode does not create file
    rc, prev, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "attach",
            str(asset_src),
            "--tree",
            "ML_Systems",
            "--subdir",
            "benchmarks",
            "--preview",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert prev["status"] == "preview"
    assert prev["relative_path"] == "200_Area/ML_Systems/_资料/benchmarks/benchmark_table.csv"
    assert not (vault / prev["relative_path"]).exists()

    # 2. Commit copy -> attached, source untouched
    rc, attached, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "attach",
            str(asset_src),
            "--tree",
            "ML_Systems",
            "--subdir",
            "benchmarks",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert attached["status"] == "attached"
    assert attached["source_untouched"] is True
    assert (vault / attached["relative_path"]).read_bytes() == original_bytes
    assert asset_src.read_bytes() == original_bytes

    # 3. SHA-256 deduplication even under a different --name
    rc, dedup, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "attach",
            str(asset_src),
            "--tree",
            "ML_Systems",
            "--name",
            "duplicate_copy.csv",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert dedup["status"] == "deduplicated"
    assert dedup["relative_path"] == attached["relative_path"]
    assert not (vault / "200_Area/ML_Systems/_资料/duplicate_copy.csv").exists()

    # 4. Protected Biography tree is strictly refused
    rc, _, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "attach",
            str(asset_src),
            "--tree",
            "Biography",
            "--vault",
            config.name,
        ],
    )
    assert rc != 0
    assert "Unsafe or reserved" in err

    # 5. Read-only vault refuses non-preview attach
    ro_cfg = registry.attach(vault, name="ro_notes", write_policy="off")
    rc, _, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "attach",
            str(asset_src),
            "--tree",
            "Communication",
            "--vault",
            ro_cfg.name,
        ],
    )
    assert rc != 0
    assert "read-only" in err.lower()


def test_cli_forest_add_leaf_targeted_and_prose_guard(
    forest_cli_env, monkeypatch, capsys
):
    _, config, vault, _ = forest_cli_env
    branch_file = vault / "200_Area" / "ML_Systems" / "Transformer_Inference.md"

    # 1. --under inserts child at parent_level + 1 (H2 -> H3) at end of parent subtree
    rc, under_res, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "add-leaf",
            "ML_Systems",
            "Transformer_Inference",
            "--under",
            "第一章：显存机制",
            "--heading",
            "GQA 分组查询注意力",
            "--body",
            "多组查询共享同一份 Key 与 Value，成倍压缩 KV Cache 显存占用。",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert under_res["heading_level"] == 3
    assert under_res["section_path"] == ["第一章：显存机制"]
    assert under_res["leaf_id"] == "ML_Systems/Transformer_Inference#GQA 分组查询注意力"

    # 2. --after inserts immediately after target leaf at matching level
    rc, after_res, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "add-leaf",
            "ML_Systems",
            "Transformer_Inference",
            "--after",
            "ML_Systems/Transformer_Inference#KV Cache 显存占用",
            "--heading",
            "FlashAttention 分块融合",
            "--body",
            "通过片上 SRAM 分块在线计算 Softmax，显著减少 HBM 往返读写。",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert after_res["heading_level"] == 3
    assert after_res["section_path"] == ["第一章：显存机制"]

    rc, listed, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "leaves",
            "--tree",
            "ML_Systems",
            "--branch",
            "Transformer_Inference",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert [leaf["heading"] for leaf in listed["leaves"]] == [
        "KV Cache 显存占用",
        "FlashAttention 分块融合",
        "GQA 分组查询注意力",
        "PagedAttention 分页管理",
    ]

    # 3. Prose-orphaning refusal: --under on a leaf that already has prose and no children
    before_bytes = branch_file.read_bytes()
    rc, _, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "add-leaf",
            "ML_Systems",
            "Transformer_Inference",
            "--under",
            "PagedAttention 分页管理",
            "--heading",
            "不应孤立父正文",
            "--body",
            "此操作必须被拒绝。",
            "--vault",
            config.name,
        ],
    )
    assert rc != 0
    assert "orphaned" in err.lower() or "split-leaf" in err.lower()
    assert branch_file.read_bytes() == before_bytes

    # 4. CAS mismatch refused cleanly
    rc, _, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "add-leaf",
            "ML_Systems",
            "Transformer_Inference",
            "--heading",
            "CAS 冲突",
            "--body",
            "不会写入。",
            "--expected-sha256",
            "0" * 64,
            "--vault",
            config.name,
        ],
    )
    assert rc != 0
    assert "Compare-and-swap" in err


def test_cli_forest_add_leaves_batch_single_commit_and_sync(
    forest_cli_env, tmp_path: Path, monkeypatch, capsys
):
    _, config, vault, _ = forest_cli_env

    spec_file = tmp_path / "batch_leaves.json"
    spec_file.write_text(
        json.dumps(
            [
                {
                    "heading": "SCQA 开场模型",
                    "body": "用背景、冲突、疑问和答案四步迅速拉齐听众注意力。",
                    "level": 2,
                },
                {
                    "heading": "金字塔结构",
                    "body": "先给中心论点，再按 MECE 原则展开三层支撑逻辑。",
                },
                {
                    "heading": "反常识钩子",
                    "body": "前五秒抛出一个打破预期的具体案例，制造认知缺口。",
                    "level": 2,
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    sync_calls = 0
    orig_sync = vault_service.sync_vault

    def _counting_sync(*args, **kwargs):
        nonlocal sync_calls
        sync_calls += 1
        return orig_sync(*args, **kwargs)

    monkeypatch.setattr(vault_service, "sync_vault", _counting_sync)

    # Preview mode writes nothing and performs 0 vault syncs
    rc, prev, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "add-leaves",
            "Communication",
            "Storytelling",
            "--from-json",
            f"@{spec_file}",
            "--preview",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert prev["status"] == "preview"
    assert prev["added_count"] == 3
    assert sync_calls == 0

    # Commit via --spec @file performs exactly 1 broker commit + 1 vault sync
    rc, committed, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "add-leaves",
            "Communication",
            "Storytelling",
            "--spec",
            f"@{spec_file}",
            "--idempotency-key",
            "batch-story-1",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert committed["status"] == "success"
    assert committed["added_count"] == 3
    assert committed["leaf_count"] == 4
    assert committed["warning_count"] == 0
    assert committed["total_duration_sec"] > 0
    assert committed["mutation"]["status"] == "committed"
    assert sync_calls == 1

    text = (vault / "200_Area" / "Communication" / "Storytelling.md").read_text(encoding="utf-8")
    assert "## SCQA 开场模型" in text
    assert "## 金字塔结构" in text
    assert "## 反常识钩子" in text


def test_cli_forest_moc_sync_non_destructive_and_check_drift(
    forest_cli_env, monkeypatch, capsys
):
    _, config, vault, _ = forest_cli_env

    ml_moc = vault / "200_Area" / "ML_Systems" / "_MOC.md"
    comm_moc = vault / "200_Area" / "Communication" / "_MOC.md"
    forest_moc = vault / "200_Area" / "_Forest_MOC.md"

    # 1. Check before any _MOC.md exists: no moc_drift, unmigrated_note_count exposed
    rc, chk0, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "check", "--vault", config.name]
    )
    assert rc == 0, err
    assert chk0["unmigrated_note_count"] == 1
    assert "moc_drift" not in {f["code"] for f in chk0["findings"]}

    # 2. Preview MOC sync creates nothing
    rc, prev, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "moc", "sync", "--preview", "--vault", config.name]
    )
    assert rc == 0, err
    assert prev["status"] == "preview"
    assert prev["changed_count"] == 3
    assert not ml_moc.exists()
    assert not comm_moc.exists()
    assert not forest_moc.exists()

    # 3. Commit full MOC sync -> creates per-tree _MOC.md + _Forest_MOC.md with 1 sync_vault call
    sync_calls = 0
    orig_sync = vault_service.sync_vault

    def _counting_sync(*args, **kwargs):
        nonlocal sync_calls
        sync_calls += 1
        return orig_sync(*args, **kwargs)

    monkeypatch.setattr(vault_service, "sync_vault", _counting_sync)

    rc, synced, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "moc", "sync", "--vault", config.name]
    )
    assert rc == 0, err
    assert synced["status"] == "success"
    assert synced["changed_count"] == 3
    assert sync_calls == 1
    assert "[[Transformer_Inference]]" in ml_moc.read_text(encoding="utf-8")
    assert "[[Storytelling]]" in comm_moc.read_text(encoding="utf-8")
    forest_moc_text = forest_moc.read_text(encoding="utf-8")
    assert "200_Area/ML_Systems/_MOC|ML_Systems" in forest_moc_text
    assert "200_Area/Communication/_MOC|Communication" in forest_moc_text

    # 4. Second run is idempotent `up_to_date` with zero writes & zero vault syncs
    before_ml = ml_moc.read_bytes()
    before_forest = forest_moc.read_bytes()
    rc, second, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "moc", "sync", "--vault", config.name]
    )
    assert rc == 0, err
    assert second["status"] == "up_to_date"
    assert second["changed_count"] == 0
    assert second["up_to_date_count"] == 3
    assert sync_calls == 1
    assert ml_moc.read_bytes() == before_ml
    assert forest_moc.read_bytes() == before_forest

    # 5. Replace ML_Systems/_MOC.md with a user-authored curated MOC (no markers)
    curated_user_text = (
        "# 我的 ML 系统知识地图\n\n"
        "这是我亲自整理的导航说明，绝对不能被覆盖。\n\n"
        "## 推理优化\n"
        "- [[Transformer_Inference|推理与显存笔记]]\n"
    )
    ml_moc.write_text(curated_user_text, encoding="utf-8")

    # No missing branches -> up_to_date, user file untouched byte-for-byte
    rc, curated_sync, err = _run_cli_json(
        monkeypatch,
        capsys,
        ["forest", "moc", "sync", "--tree", "ML_Systems", "--vault", config.name],
    )
    assert rc == 0, err
    assert curated_sync["status"] == "up_to_date"
    assert ml_moc.read_text(encoding="utf-8") == curated_user_text

    # 6. Add a new branch -> `forest check` detects `moc_drift`!
    rc, _, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "add-branch",
            "ML_Systems",
            "Quantization",
            "--body",
            "## INT4 量化\n\n通过权重量化降低显存带宽需求。",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err

    rc, chk_drift, err = _run_cli_json(
        monkeypatch,
        capsys,
        ["forest", "check", "--tree", "ML_Systems", "--vault", config.name],
    )
    assert rc == 0, err
    drift_findings = [f for f in chk_drift["findings"] if f["code"] == "moc_drift"]
    assert len(drift_findings) == 1
    assert drift_findings[0]["severity"] == "info"
    assert drift_findings[0]["missing_branches"] == ["Quantization"]
    assert "kr forest moc sync --tree ML_Systems" in drift_findings[0]["message"]

    # 7. Sync ML_Systems MOC -> preserves 100% of curated_user_text and appends managed block ONLY for Quantization
    rc, appended_sync, err = _run_cli_json(
        monkeypatch,
        capsys,
        ["forest", "moc", "sync", "--tree", "ML_Systems", "--vault", config.name],
    )
    assert rc == 0, err
    assert appended_sync["status"] == "success"
    updated_ml_moc = ml_moc.read_text(encoding="utf-8")
    assert updated_ml_moc.startswith(curated_user_text)
    assert "## 新增待整理枝干" in updated_ml_moc
    assert "<!-- kr:moc-sync:start -->" in updated_ml_moc
    assert "[[Quantization]]" in updated_ml_moc
    assert "[[Transformer_Inference]]" not in updated_ml_moc.split("<!-- kr:moc-sync:start -->")[1]

    # 8. `forest check` now shows zero `moc_drift`!
    rc, chk_clean, err = _run_cli_json(
        monkeypatch,
        capsys,
        ["forest", "check", "--tree", "ML_Systems", "--vault", config.name],
    )
    assert rc == 0, err
    assert "moc_drift" not in {f["code"] for f in chk_clean["findings"]}

    # 9. When user manually curates [[Quantization]] into their own section, next sync removes managed block!
    reorganized = updated_ml_moc.replace(
        "- [[Transformer_Inference|推理与显存笔记]]\n",
        "- [[Transformer_Inference|推理与显存笔记]]\n- [[Quantization|量化专题]]\n",
    )
    ml_moc.write_text(reorganized, encoding="utf-8")
    rc, cleaned_sync, err = _run_cli_json(
        monkeypatch,
        capsys,
        ["forest", "moc", "sync", "--tree", "ML_Systems", "--vault", config.name],
    )
    assert rc == 0, err
    assert cleaned_sync["status"] == "success"
    final_ml_moc = ml_moc.read_text(encoding="utf-8")
    assert "<!-- kr:moc-sync:start -->" not in final_ml_moc
    assert "## 新增待整理枝干" not in final_ml_moc
    assert "这是我亲自整理的导航说明，绝对不能被覆盖。" in final_ml_moc
    assert "[[Quantization|量化专题]]" in final_ml_moc


def test_cli_forest_ledger_list_record_and_find(
    forest_cli_env, tmp_path: Path, monkeypatch, capsys
):
    _, config, vault, state_root = forest_cli_env

    # 1. Initially empty
    rc, empty_list, err = _run_cli_json(
        monkeypatch, capsys, ["forest", "ledger", "list", "--vault", config.name]
    )
    assert rc == 0, err
    assert empty_list["record_count"] == 0
    assert empty_list["records"] == []

    # 2. Record from local source file (auto-hash & auto-filename)
    doc = tmp_path / "external_paper.md"
    raw = b"# Paper\n\nKey synthesis insight.\n"
    doc.write_bytes(raw)
    expected_sha = hashlib.sha256(raw).hexdigest()

    rc, recorded, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "ledger",
            "record",
            "--tree",
            "ML_Systems",
            "--branch",
            "Transformer_Inference",
            "--source",
            str(doc),
            "--archive-path",
            "200_Area/ML_Systems/_资料/external_paper.md",
            "--leaf-id",
            "ML_Systems/Transformer_Inference#KV Cache 显存占用",
            "--locator",
            "line:1-3",
            "--notes",
            "distilled in session 1",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    rec = recorded["record"]
    assert rec["source_sha256"] == expected_sha
    assert rec["source_name"] == "external_paper.md"
    assert rec["vault_archive_path"] == "200_Area/ML_Systems/_资料/external_paper.md"
    assert rec["leaf_ids"] == ["ML_Systems/Transformer_Inference#KV Cache 显存占用"]
    assert rec["locators"] == ["line:1-3"]
    assert rec["notes"] == "distilled in session 1"

    # Ledger DB lives strictly in external state root, never inside Vault
    assert (state_root / "forest_ingest_ledger.sqlite3").is_file()
    assert not list(vault.rglob("*.sqlite3"))

    # 3. List filtered by tree
    rc, listed, err = _run_cli_json(
        monkeypatch,
        capsys,
        ["forest", "ledger", "list", "--tree", "ML_Systems", "--vault", config.name],
    )
    assert rc == 0, err
    assert listed["record_count"] == 1
    assert listed["records"][0]["source_name"] == "external_paper.md"

    # 4. Find by --source -> duplicate
    rc, found_exact, err = _run_cli_json(
        monkeypatch,
        capsys,
        ["forest", "ledger", "find", "--source", str(doc), "--vault", config.name],
    )
    assert rc == 0, err
    assert found_exact["dedup_status"] == "duplicate"
    assert len(found_exact["exact_hash_matches"]) == 1

    # 5. Find by --name + different --sha256 -> updated_version
    rc, found_v2, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "ledger",
            "find",
            "--name",
            "external_paper.md",
            "--sha256",
            "f" * 64,
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert found_v2["dedup_status"] == "updated_version"
    assert len(found_v2["same_name_other_hash_matches"]) == 1

    # Human-readable ledger list smoke check
    rc, list_text, err = _run_cli(
        monkeypatch, capsys, ["forest", "ledger", "list", "--vault", config.name]
    )
    assert rc == 0, err
    assert "external_paper.md" in list_text
    assert "ML_Systems/Transformer_Inference" in list_text


def test_cli_forest_ingest_officecli_and_xberg_take_path_values(
    forest_cli_env, tmp_path: Path, monkeypatch, capsys
):
    import forest_intake

    _, config, _, _ = forest_cli_env
    docx_file = tmp_path / "deck.docx"
    docx_file.write_bytes(b"PK\x03\x04fake-docx")
    pdf_file = tmp_path / "scan.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%fake\n")

    captured: list[dict[str, Any]] = []

    def _fake_parse_doc(path: Path, **kwargs: Any) -> dict[str, Any]:
        captured.append({"path": Path(path), **kwargs})
        return {
            "title": "Parsed Doc",
            "parser": "officecli" if kwargs.get("officecli") else "pymupdf",
            "units": [{"locator": "unit:1", "text": "Extracted content exceeding forty chars cleanly."}],
            "warnings": [],
        }

    monkeypatch.setattr(forest_intake, "_research_parse_document", _fake_parse_doc)
    monkeypatch.setattr(forest_intake, "_import_fitz", lambda: object())

    # --officecli /path/to/bin must be parsed as option value, NOT as a positional input file!
    rc, office_data, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "ingest",
            "--officecli",
            "/path/to/officecli-bin",
            str(docx_file),
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert office_data.get("mode") != "multi"
    assert office_data["source_name"] == "deck.docx"
    assert captured[-1]["officecli"] == "/path/to/officecli-bin"

    # --ocr --xberg /path/to/xberg must forward the binary path cleanly
    rc, pdf_data, err = _run_cli_json(
        monkeypatch,
        capsys,
        [
            "forest",
            "ingest",
            "--ocr",
            "--xberg",
            "/path/to/xberg-bin",
            str(pdf_file),
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert pdf_data["parser"] == "pymupdf+ocr"
    assert captured[-1]["ocr"] is True
    assert captured[-1]["xberg"] == "/path/to/xberg-bin"


def test_cli_forest_moc_sync_aborts_atomically_on_malformed_second_tree_moc(
    forest_cli_env, monkeypatch, capsys
):
    _, config, vault, _ = forest_cli_env

    # Trees are scanned in casefolded alphabetical order: Communication (1st), ML_Systems (2nd).
    comm_moc = vault / "200_Area" / "Communication" / "_MOC.md"
    ml_moc = vault / "200_Area" / "ML_Systems" / "_MOC.md"
    forest_moc = vault / "200_Area" / "_Forest_MOC.md"

    malformed_content = "# ML Systems MOC\n\n<!-- kr:moc-sync:start -->\n- [[Transformer_Inference]]\n"
    ml_moc.write_text(malformed_content, encoding="utf-8")

    rc, _, err = _run_cli(
        monkeypatch, capsys, ["forest", "moc", "sync", "--vault", config.name]
    )
    assert rc != 0
    assert "Malformed kr:moc-sync markers" in err
    # Zero files written: first tree MOC and forest MOC must NOT have been created, and second MOC untouched
    assert not comm_moc.exists()
    assert not forest_moc.exists()
    assert ml_moc.read_text(encoding="utf-8") == malformed_content
