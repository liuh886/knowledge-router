"""Tests for CLI ergonomics: --version, --compact JSON, lazy imports, forest UX, and _bounded binary search."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import forest_commands  # noqa: E402
import knowledge_router  # noqa: E402
import query_service  # noqa: E402
from registry import VaultRegistry  # noqa: E402
from text_budget import estimate_tokens  # noqa: E402


def _run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> tuple[int, str, str]:
    monkeypatch.setattr(sys, "argv", ["knowledge_router.py", *argv])
    rc = knowledge_router.main()
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


@pytest.fixture
def sample_forest_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    state_root = tmp_path / "state"
    monkeypatch.setenv("KNOWLEDGE_ROUTER_STATE_ROOT", str(state_root))

    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    area = vault / "200_Area"
    ml = area / "ML_Systems"
    ml.mkdir(parents=True)
    long_body = (
        "PagedAttention借鉴操作系统虚拟内存分页机制，将自回归解码阶段的 KV Cache "
        "切分为固定大小的物理块，彻底消除连续显存预分配导致的内部与外部碎片问题，"
        "显著提升高并发推理吞吐量与显存利用率，并在多请求共享前缀场景下通过写时复制大幅降低重复显存开销与带宽压力。"
    )
    (ml / "KV_Cache.md").write_text(
        "---\n"
        "type: branch\n"
        'title: "KV Cache 与分页管理"\n'
        'tags: ["llm", "kv-cache"]\n'
        "---\n\n"
        "# KV Cache 与分页管理\n\n"
        f"## PagedAttention 显存分页\n\n{long_body}\n\n"
        "## Prefill 与 Decode 瓶颈\n\n"
        "Prefill 阶段计算密集，Decode 阶段受显存带宽限制。\n",
        encoding="utf-8",
    )
    (ml / "Flash_Attention.md").write_text(
        "---\n"
        "type: branch\n"
        'title: "FlashAttention 分块计算"\n'
        'tags: ["llm", "attention"]\n'
        "---\n\n"
        "# FlashAttention 分块计算\n\n"
        "## IO 感知分块\n\n"
        "在片上 SRAM 中完成注意力 softmax 累加，减少 HBM 读写次数并优化 KV Cache 访存。\n",
        encoding="utf-8",
    )

    comm = area / "Communication"
    comm.mkdir(parents=True)
    (comm / "Speaking.md").write_text(
        "---\n"
        "type: branch\n"
        'title: "清晰表达"\n'
        "---\n\n"
        "## 结论先行\n\n"
        "先说结论，再给三条支撑论据。\n",
        encoding="utf-8",
    )

    registry = VaultRegistry(state_root)
    config = registry.attach(vault, name="demo", write_policy="append-create")
    return registry, config, vault, state_root


@pytest.mark.parametrize("flag", ["-V", "--version"])
def test_cli_version_flag(flag: str):
    cli = SCRIPTS / "knowledge_router.py"
    proc = subprocess.run(
        [sys.executable, str(cli), flag],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert knowledge_router.__version__ in proc.stdout
    assert proc.stdout.strip().endswith(knowledge_router.__version__)


def test_cli_compact_json_output(sample_forest_vault, monkeypatch, capsys):
    _, config, _, _ = sample_forest_vault

    # Default (pretty indent=2)
    rc, pretty_out, err = _run_cli(
        monkeypatch, capsys, ["forest", "trees", "--vault", config.name, "--json"]
    )
    assert rc == 0, err
    assert len(pretty_out.strip().splitlines()) > 1
    pretty_data = json.loads(pretty_out)

    # --compact before subcommand
    rc, compact_before, err = _run_cli(
        monkeypatch, capsys, ["--compact", "forest", "trees", "--vault", config.name, "--json"]
    )
    assert rc == 0, err
    assert len(compact_before.strip().splitlines()) == 1
    assert json.loads(compact_before) == pretty_data
    assert len(compact_before) < len(pretty_out)

    # --compact after subcommand
    rc, compact_after, err = _run_cli(
        monkeypatch, capsys, ["forest", "trees", "--vault", config.name, "--json", "--compact"]
    )
    assert rc == 0, err
    assert compact_after == compact_before

    # --compact with `list --json`
    rc, pretty_list, err = _run_cli(monkeypatch, capsys, ["list", "--json"])
    assert rc == 0, err
    rc, compact_list, err = _run_cli(monkeypatch, capsys, ["--compact", "list", "--json"])
    assert rc == 0, err
    assert len(compact_list.strip().splitlines()) == 1
    assert json.loads(compact_list) == json.loads(pretty_list)
    assert len(compact_list) < len(pretty_list)

    # --compact with `forest assemble --json`
    leaf_id = "ML_Systems/KV_Cache#PagedAttention 显存分页"
    rc, pretty_asm, err = _run_cli(
        monkeypatch,
        capsys,
        ["forest", "assemble", "--vault", config.name, "--leaf", leaf_id, "--json"],
    )
    assert rc == 0, err
    rc, compact_asm, err = _run_cli(
        monkeypatch,
        capsys,
        ["--compact", "forest", "assemble", "--vault", config.name, "--leaf", leaf_id, "--json"],
    )
    assert rc == 0, err
    assert len(compact_asm.strip().splitlines()) == 1
    assert json.loads(compact_asm)["rendered_markdown"] == json.loads(pretty_asm)["rendered_markdown"]
    assert json.loads(compact_asm)["leaf_count"] == json.loads(pretty_asm)["leaf_count"]
    assert len(compact_asm) < len(pretty_asm)

    # --compact with `query --forest --json`
    rc, pretty_q, err = _run_cli(
        monkeypatch,
        capsys,
        ["query", "PagedAttention", "--vault", config.name, "--forest", "--json"],
    )
    assert rc == 0, err
    rc, compact_q, err = _run_cli(
        monkeypatch,
        capsys,
        ["--compact", "query", "PagedAttention", "--vault", config.name, "--forest", "--json"],
    )
    assert rc == 0, err
    assert len(compact_q.strip().splitlines()) == 1
    assert json.loads(compact_q)["returned_count"] == json.loads(pretty_q)["returned_count"]
    assert len(compact_q) < len(pretty_q)


def test_lazy_imports_on_startup():
    code = (
        "import json, sys\n"
        f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
        "import knowledge_router\n"
        "after_import = sorted(sys.modules.keys())\n"
        "knowledge_router._parser()\n"
        "after_parser = sorted(sys.modules.keys())\n"
        "print(json.dumps({'after_import': after_import, 'after_parser': after_parser}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    data = json.loads(proc.stdout)
    after_import = set(data["after_import"])
    after_parser = set(data["after_parser"])

    forbidden = {
        "forest_intake",
        "forest_service",
        "forest_audit",
        "forest_scan",
        "forest_parser",
        "research_sources",
        "research_tools",
        "research_retrieval",
        "query_service",
        "vault_service",
        "vault_doctor",
        "context_compile",
        "quality_analyzer",
        "runtime_backup",
        "runtime_launcher",
        "zipfile",
        "sqlite3",
        "tomllib",
        "subprocess",
        "tempfile",
        "hashlib",
    }
    assert forbidden.isdisjoint(after_import), f"Eagerly imported on module load: {forbidden & after_import}"
    assert forbidden.isdisjoint(after_parser), f"Eagerly imported on _parser(): {forbidden & after_parser}"


def test_format_duration_helper():
    fmt = forest_commands._format_duration
    assert fmt(0) == "~0.0s"
    assert fmt(45.2) == "~45.2s"
    assert fmt(119.9) == "~119.9s"
    assert fmt(120.0) == "~2.0m (120s)"
    assert fmt(185.4) == "~3.1m (185s)"
    assert fmt(3599.0) == "~60.0m (3599s)"
    assert fmt(3600.0) == "~1h00m (3600s)"
    assert fmt(5430.0) == "~1h30m (5430s)"


def test_forest_human_output_ergonomics(sample_forest_vault, monkeypatch, capsys):
    _, config, _, _ = sample_forest_vault

    # forest trees: duration formatting + totals summary line
    rc, trees_out, err = _run_cli(
        monkeypatch, capsys, ["forest", "trees", "--vault", config.name]
    )
    assert rc == 0, err
    assert "ML_Systems" in trees_out
    assert "Communication" in trees_out
    assert "Total: 2 trees, 3 branches, 4 leaves" in trees_out

    # forest branches: clean duration formatting
    rc, branches_out, err = _run_cli(
        monkeypatch, capsys, ["forest", "branches", "--vault", config.name]
    )
    assert rc == 0, err
    assert "ML_Systems/KV_Cache.md" in branches_out
    assert "~" in branches_out and "s)" in branches_out

    # forest search: header + concise <=120 char 1-line snippet preview
    rc, search_out, err = _run_cli(
        monkeypatch,
        capsys,
        ["forest", "search", "KV Cache", "--vault", config.name, "--limit", "1"],
    )
    assert rc == 0, err
    search_lines = search_out.strip().splitlines()
    assert search_lines[0] == "Matches: showing 1 of 2"
    assert any("ML_Systems/" in line for line in search_lines)
    preview_lines = [line for line in search_lines if line.startswith("  ")]
    assert preview_lines, "Expected indented 1-line snippet preview"
    for line in preview_lines:
        assert len(line.lstrip()) <= 120

    # Also check snippet truncation on long body (>120 chars)
    rc, paged_out, err = _run_cli(
        monkeypatch,
        capsys,
        ["forest", "search", "PagedAttention", "--vault", config.name],
    )
    assert rc == 0, err
    paged_lines = paged_out.strip().splitlines()
    assert paged_lines[0] == "Matches: showing 1 of 1"
    assert any("ML_Systems/KV_Cache#PagedAttention 显存分页" in line for line in paged_lines)
    paged_previews = [line.lstrip() for line in paged_lines if line.startswith("  ")]
    assert len(paged_previews) == 1
    assert len(paged_previews[0]) <= 120
    assert paged_previews[0].endswith("...")

    # forest suggest: 1-decimal scores + 1 branch per indented line
    rc, suggest_out, err = _run_cli(
        monkeypatch, capsys, ["forest", "suggest", "KV Cache 显存分页", "--vault", config.name]
    )
    assert rc == 0, err
    suggest_lines = suggest_out.strip().splitlines()
    assert "Branches:" in suggest_lines
    branch_idx = suggest_lines.index("Branches:")
    branch_lines = []
    for line in suggest_lines[branch_idx + 1 :]:
        if line.startswith("  - "):
            branch_lines.append(line)
        else:
            break
    assert len(branch_lines) >= 2
    assert all("(" in line and ")" in line for line in branch_lines)
    # Verify scores are formatted with exactly one decimal digit (e.g. "(18.0)")
    for line in branch_lines:
        score_str = line.rsplit("(", 1)[1].rstrip(")")
        assert len(score_str.split(".")[1]) == 1


def _reference_linear_bounded(result: dict[str, Any], budget: int) -> dict[str, Any]:
    out = copy.deepcopy(result)
    out.update(
        {
            "budget_tokens": budget,
            "estimated_tokens": 0,
            "results_omitted_by_budget": 0,
            "budget_basis": "complete JSON including newline; CJK=1, others=1/4; not a tokenizer",
        }
    )
    while True:
        out["returned_count"] = len(out["results"])
        for _ in range(8):
            cost = estimate_tokens(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
            if cost == out["estimated_tokens"]:
                break
            out["estimated_tokens"] = cost
        if cost <= budget:
            return out
        if not out["results"]:
            raise ValueError("Budget cannot fit query metadata; increase --budget-tokens")
        out["results"].pop()
        out["results_omitted_by_budget"] += 1


def test_query_service_bounded_binary_search_exact_boundary(monkeypatch):
    def make_payload(n: int) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "query": "latency budget",
            "status": "ok",
            "returned_count": n,
            "results": [
                {
                    "evidence_id": f"ev_{i:03d}",
                    "title": f"Document {i}",
                    "excerpt": f"Evidence paragraph {i} " + ("alpha beta gamma " * 8),
                }
                for i in range(n)
            ],
        }

    # Budget None returns unmodified
    raw = make_payload(3)
    assert query_service._bounded(raw, None) is raw

    # Budget < 128 rejected
    with pytest.raises(ValueError, match="at least 128"):
        query_service._bounded(make_payload(2), 127)

    # Budget too small for metadata rejected
    with pytest.raises(ValueError, match="cannot fit query metadata"):
        query_service._bounded(
            {"query": "x" * 2000, "returned_count": 1, "results": [{"id": 1}]},
            128,
        )

    # Exact match against linear reference across all k boundaries (0..12)
    base = make_payload(12)
    # Compute exact token cost for every k in 0..12
    costs_by_k = {}
    for k in range(13):
        probe = make_payload(k)
        probe["results_omitted_by_budget"] = 12 - k
        probe["budget_tokens"] = 99999
        probe["estimated_tokens"] = 0
        probe["budget_basis"] = "complete JSON including newline; CJK=1, others=1/4; not a tokenizer"
        for _ in range(8):
            c = estimate_tokens(json.dumps(probe, ensure_ascii=False, indent=2) + "\n")
            if c == probe["estimated_tokens"]:
                break
            probe["estimated_tokens"] = c
        costs_by_k[k] = c

    for k, exact_cost in costs_by_k.items():
        for budget in (max(128, exact_cost - 1), max(128, exact_cost), max(128, exact_cost + 1)):
            try:
                expected = _reference_linear_bounded(base, budget)
            except ValueError:
                with pytest.raises(ValueError, match="cannot fit query metadata"):
                    query_service._bounded(copy.deepcopy(base), budget)
                continue
            actual = query_service._bounded(copy.deepcopy(base), budget)
            assert actual == expected, f"Mismatch at budget={budget} (k={k})"

    # Verify O(log N) serializations on N=50 when only ~3 results fit
    big = make_payload(50)
    calls = 0
    real_estimate = query_service.estimate_tokens

    def counting_estimate(text: str) -> int:
        nonlocal calls
        calls += 1
        return real_estimate(text)

    monkeypatch.setattr(query_service, "estimate_tokens", counting_estimate)
    bounded = query_service._bounded(big, 320)
    assert bounded["returned_count"] < 10
    assert bounded["results_omitted_by_budget"] == 50 - bounded["returned_count"]
    assert bounded["estimated_tokens"] <= 320
    # Linear pop would take >80 calls; binary search takes ~20-25 calls
    assert calls < 40, f"Expected O(log N) calls, got {calls}"
