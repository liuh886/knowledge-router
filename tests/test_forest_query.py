"""Shared query (`--forest` / `--tree`), RRF fusion, and evidence expansion tests."""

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
from forest_service import add_branch, add_leaf, init_tree  # noqa: E402
from query_service import query_evidence  # noqa: E402
from registry import VaultRegistry  # noqa: E402
import research_sources as sources  # noqa: E402


@pytest.fixture
def forest_query_corpus(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_ROUTER_STATE_ROOT", str(tmp_path / "state"))
    vault = tmp_path / "vault"
    (vault / "200_Area").mkdir(parents=True)
    (vault / "200_Area" / "224_Lifebook").mkdir()
    (vault / "200_Area" / "224_Lifebook" / "legacy.md").write_text(
        "# Legacy\n\nSINGLE_RESPONSIBILITY in unmigrated legacy note.\n", encoding="utf-8"
    )

    registry = VaultRegistry()
    config = registry.attach(vault, name="notes", write_policy="append-create")
    add_branch(registry, config, "224_Lifebook", "SRP")
    add_leaf(
        registry,
        config,
        "224_Lifebook",
        "SRP",
        heading="认知增量原则",
        body="SINGLE_RESPONSIBILITY means one leaf delivers one cognitive increment in 30 seconds.",
    )
    init_tree(registry, config, "Other_Tree")
    add_branch(registry, config, "Other_Tree", "Notes")
    add_leaf(
        registry,
        config,
        "Other_Tree",
        "Notes",
        heading="Other Topic",
        body="SINGLE_RESPONSIBILITY appears in another tree too.",
    )

    ext_dir = tmp_path / "external_papers"
    ext_dir.mkdir()
    (ext_dir / "paper.md").write_text(
        "# Rhetoric Paper\n\nSINGLE_RESPONSIBILITY improves audience recall.\n", encoding="utf-8"
    )
    mirror = tmp_path / "mirror"
    registry.attach_research(mirror, name="papers", sources=[ext_dir])
    sources.mirror_documents([ext_dir], mirror)
    return registry, config, vault


def test_query_evidence_forest_and_tree_scopes(forest_query_corpus):
    registry, config, _ = forest_query_corpus

    with pytest.raises(ValueError, match="explicit --vault or --library"):
        query_evidence(registry, "SINGLE_RESPONSIBILITY", forest=True)
    with pytest.raises(ValueError, match="explicit Vault"):
        query_evidence(registry, "SINGLE_RESPONSIBILITY", forest=True, libraries=["papers"])
    with pytest.raises(ValueError, match="either --context or --forest"):
        query_evidence(
            registry, "SINGLE_RESPONSIBILITY", vault=config.id, context="ctx:1", forest=True
        )

    all_forest = query_evidence(registry, "SINGLE_RESPONSIBILITY", vault=config.id, forest=True)
    assert all_forest["status"] == "ok"
    assert all_forest["scopes"][0]["kind"] == "forest"
    assert all_forest["scopes"][0]["read_basis"] == "live_forest_scan"
    paths = [row["origins"][0]["native_path"] for row in all_forest["results"]]
    assert "200_Area/224_Lifebook/legacy.md" not in paths
    assert len(paths) == 2

    single_tree = query_evidence(
        registry,
        "SINGLE_RESPONSIBILITY",
        vault=config.id,
        tree="224_Lifebook",
        libraries=["papers"],
        budget_tokens=8000,
    )
    assert single_tree["status"] == "ok"
    kinds = {scope["kind"] for scope in single_tree["scopes"]}
    assert kinds == {"forest", "research"}
    forest_rows = [
        row for row in single_tree["results"] if row["origins"][0]["kind"] == "vault"
    ]
    assert len(forest_rows) == 1
    assert forest_rows[0]["origins"][0]["native_id"] == "224_Lifebook/SRP#认知增量原则"

    expanded = expand_record(registry, forest_rows[0], before=1, after=1)
    assert expanded["source_status"] == "current"
    assert "one cognitive increment" in expanded["anchor"]["quote"]["text"]


def test_cli_query_forest_flag(forest_query_corpus):
    _, config, vault = forest_query_corpus
    cli = str(SCRIPTS / "knowledge_router.py")
    env = {**os.environ, "KNOWLEDGE_ROUTER_STATE_ROOT": str(vault.parent / "state")}
    res = subprocess.run(
        [
            sys.executable,
            cli,
            "query",
            "SINGLE_RESPONSIBILITY",
            "--vault",
            config.id,
            "--forest",
            "--tree",
            "224_Lifebook",
            "--json",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert res.returncode == 0
    payload = json.loads(res.stdout)
    assert payload["returned_count"] == 1
    assert payload["results"][0]["origins"][0]["native_id"] == "224_Lifebook/SRP#认知增量原则"
