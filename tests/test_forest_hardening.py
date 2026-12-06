"""Security, correctness, and performance regression tests for Forest Round 2B hardening."""

from __future__ import annotations

import os
import random
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import forest_intake  # noqa: E402
import forest_parser  # noqa: E402
import forest_service  # noqa: E402
import vault_service  # noqa: E402
from forest_audit import (  # noqa: E402
    MAX_REDUNDANCY_PAIRS,
    MIN_LEAF_SPOKEN_CHARS,
    _detect_redundant_leaves,
    _detect_reportese_findings,
    _leaf_token_set,
    audit_forest_data,
)
from forest_intake import _extract_markdown_outline_and_units, _resolve_local_entry  # noqa: E402
from forest_parser import (  # noqa: E402
    is_forest_branch,
    iter_vault_branches,
    parse_branch,
    parse_frontmatter,
    render_new_branch,
    strip_markdown_for_speech,
    validate_branch_name,
    validate_tree_name,
)
from forest_scan import _resolve_scan_root, format_scan_report  # noqa: E402
from forest_service import (  # noqa: E402
    add_branch,
    add_leaf,
    assemble_leaves,
    init_tree,
    search_leaves,
    sync_moc,
)
from registry import VaultRegistry  # noqa: E402
from secure_io import (  # noqa: E402
    IO_REPARSE_TAG_MOUNT_POINT,
    IO_REPARSE_TAG_SYMLINK,
    SecureParent,
)


def _fake_stat_from(
    real_info: os.stat_result,
    *,
    st_file_attributes: int | None = None,
    st_reparse_tag: int | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        st_mode=real_info.st_mode,
        st_size=real_info.st_size,
        st_mtime=real_info.st_mtime,
        st_file_attributes=(
            getattr(real_info, "st_file_attributes", 0)
            if st_file_attributes is None
            else st_file_attributes
        ),
        st_reparse_tag=(
            getattr(real_info, "st_reparse_tag", 0)
            if st_reparse_tag is None
            else st_reparse_tag
        ),
    )


def _naive_reference_redundant_leaves(
    branches: list[forest_parser.ParsedBranch],
    *,
    min_similarity: float,
) -> list[dict[str, Any]]:
    """Independent naive O(N^2) reference implementation for Dice similarity exactness checks."""
    eligible: list[dict[str, Any]] = []
    doc_freq: dict[str, int] = {}
    for branch in branches:
        for leaf in branch.leaves:
            if leaf.size_band == "empty":
                continue
            if len(strip_markdown_for_speech(leaf.body)) < MIN_LEAF_SPOKEN_CHARS:
                continue
            tokens = _leaf_token_set(leaf)
            if not tokens:
                continue
            eligible.append(
                {
                    "leaf_id": leaf.leaf_id,
                    "tree": leaf.tree,
                    "branch": leaf.branch,
                    "tokens": tokens,
                }
            )
            for tok in tokens:
                doc_freq[tok] = doc_freq.get(tok, 0) + 1

    pairs: list[dict[str, Any]] = []
    for i in range(len(eligible)):
        rec_a = eligible[i]
        tok_a = rec_a["tokens"]
        for j in range(i + 1, len(eligible)):
            rec_b = eligible[j]
            tok_b = rec_b["tokens"]
            shared = tok_a & tok_b
            if not shared:
                continue
            sim = (2.0 * len(shared)) / (len(tok_a) + len(tok_b))
            if sim < min_similarity:
                continue
            if rec_a["tree"] == rec_b["tree"] and rec_a["branch"] == rec_b["branch"]:
                scope = "same_branch"
            elif rec_a["tree"] == rec_b["tree"]:
                scope = "cross_branch"
            else:
                scope = "cross_tree"
            ranked_shared = sorted(shared, key=lambda t: (doc_freq[t], t))[:6]
            pairs.append(
                {
                    "leaf_a": rec_a["leaf_id"],
                    "leaf_b": rec_b["leaf_id"],
                    "tree_a": rec_a["tree"],
                    "branch_a": rec_a["branch"],
                    "tree_b": rec_b["tree"],
                    "branch_b": rec_b["branch"],
                    "similarity": round(sim, 4),
                    "scope": scope,
                    "shared_terms": ranked_shared,
                }
            )
    pairs.sort(key=lambda item: (-item["similarity"], item["leaf_a"], item["leaf_b"]))
    return pairs


# ---------------------------------------------------------------------------
# 1. YAML Frontmatter Injection & Parsing Hardening
# ---------------------------------------------------------------------------


def test_yaml_frontmatter_injection_blocked_in_render_new_branch():
    payload = render_new_branch(
        "Safe_Branch",
        title='Title "Quoted"\ninjected_key: boom',
        tags=('foo", evil: bar\nkey: val', "clean_tag"),
    )
    text = payload.decode("utf-8")
    meta, body_idx = parse_frontmatter(text)
    assert body_idx > 0
    assert meta["type"] == "branch"
    assert meta["title"] == 'Title "Quoted" injected_key: boom'
    assert meta["tags"] == ['foo", evil: bar key: val', "clean_tag"]
    assert "evil" not in meta
    assert "key" not in meta
    assert "injected_key" not in meta

    parsed = parse_branch("TreeA", "Safe_Branch", "200_Area/TreeA/Safe_Branch.md", payload)
    assert parsed.frontmatter["tags"] == ['foo", evil: bar key: val', "clean_tag"]


def test_parse_frontmatter_inline_comments_and_quoted_commas():
    raw = (
        "---\n"
        "type: branch # inline comment\n"
        'title: "Alpha # kept" # trailing comment\n'
        'tags: ["a, b", "c"] # comment after list\n'
        "single_tags: ['x, y', 'it''s ok']\n"
        "block_list:\n"
        "  - first item # strip comment\n"
        '  - "second # keep" # strip trailing\n'
        "---\n\n"
        "## Leaf One\n\nBody text.\n"
    )
    meta, body_idx = parse_frontmatter(raw)
    assert body_idx > 0
    assert meta["type"] == "branch"
    assert meta["title"] == "Alpha # kept"
    assert meta["tags"] == ["a, b", "c"]
    assert meta["single_tags"] == ["x, y", "it's ok"]
    assert meta["block_list"] == ["first item", "second # keep"]
    assert is_forest_branch(raw.encode("utf-8")) is True


# ---------------------------------------------------------------------------
# 2. Nested 4-Backtick Code Fences (CommonMark §4.5)
# ---------------------------------------------------------------------------


def test_nested_four_backtick_fence_does_not_split_leaves_or_trigger_reportese():
    raw_text = (
        "---\ntype: branch\n---\n\n"
        "## Real Leaf One\n\n"
        "Intro before nested markdown example.\n\n"
        "````markdown\n"
        "```python\n"
        "## Fake Heading Inside Nested Fence\n"
        'print("本文旨在深度剖析底层机理")\n'
        "```\n"
        "### Another Fake Heading\n"
        "````\n\n"
        "~~~~text\n"
        "~~~\n"
        "## Fake Tilde Heading\n"
        "综上所述，全方位赋能。\n"
        "~~~~\n\n"
        "## Real Leaf Two\n\n"
        "Clean explanation outside any fence.\n"
    )
    parsed = parse_branch("T", "FenceTest", "200_Area/T/FenceTest.md", raw_text.encode("utf-8"))
    assert [leaf.heading for leaf in parsed.leaves] == ["Real Leaf One", "Real Leaf Two"]

    _, body_start_idx = parse_frontmatter(raw_text)
    outline, _ = _extract_markdown_outline_and_units(raw_text, body_start_idx)
    assert [item["heading"] for item in outline] == ["Real Leaf One", "Real Leaf Two"]

    # Neither 4-backtick nor 4-tilde fenced reportese clichés should trigger findings
    assert _detect_reportese_findings(parsed) == []


# ---------------------------------------------------------------------------
# 3. Windows Reserved Device Names & Trailing Dots
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_name",
    [
        "CON",
        "con",
        "PRN",
        "aux",
        "NUL",
        "COM1",
        "com9",
        "LPT1",
        "lpt9",
        "CON.notes",
        "foo.",
        "trailing..",
    ],
)
def test_validate_tree_and_branch_reject_windows_reserved_and_trailing_dots(bad_name: str):
    with pytest.raises(ValueError, match="Unsafe or reserved tree name"):
        validate_tree_name(bad_name)
    with pytest.raises(ValueError, match="Unsafe or reserved branch name"):
        validate_branch_name(bad_name)


def test_validate_branch_rejects_trailing_dot_before_md_extension():
    with pytest.raises(ValueError, match="Unsafe or reserved branch name"):
        validate_branch_name("foo..md")
    with pytest.raises(ValueError, match="Unsafe or reserved branch name"):
        validate_branch_name("nul.md")
    # Valid non-reserved stems remain accepted
    assert validate_tree_name("Content") == "Content"
    assert validate_branch_name("Auxiliary.md") == "Auxiliary"
    assert validate_branch_name("LPT10") == "LPT10"


# ---------------------------------------------------------------------------
# 4. Relative 1-Char NTFS ADS Rejection & Cloud Reparse Alignment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_ads", ["a:secret.txt", "1:stream", "C:relative.md", "z:foo\\bar"])
def test_relative_ads_paths_rejected_by_intake_and_scan(bad_ads: str):
    with pytest.raises(ValueError, match="Alternate data streams"):
        _resolve_local_entry(bad_ads, _file_only=True)
    with pytest.raises(ValueError, match="Alternate data streams"):
        _resolve_scan_root(bad_ads)


def test_intake_resolve_allows_cloud_reparse_ancestor_and_refuses_unsafe_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cloud_root = tmp_path / "OneDrive"
    sub = cloud_root / "Docs"
    sub.mkdir(parents=True)
    note = sub / "paper.md"
    note.write_text("# Paper\n\nBody.\n", encoding="utf-8")

    real_lstat = os.lstat
    cloud_norm = os.path.normcase(str(cloud_root.resolve()))

    def _cloud_lstat(path: str | os.PathLike[str]) -> object:
        info = real_lstat(path)
        if os.path.normcase(os.path.abspath(os.fspath(path))) == cloud_norm:
            return _fake_stat_from(info, st_file_attributes=0x400, st_reparse_tag=0x9000001A)
        return info

    monkeypatch.setattr(forest_intake.os, "lstat", _cloud_lstat)
    resolved = _resolve_local_entry(note, _file_only=True)
    assert resolved == note.resolve()

    # Mount points, symlinks, and unknown reparse tags MUST remain strictly refused
    for bad_tag in (IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK, 0):

        def _unsafe_lstat(path: str | os.PathLike[str], tag: int = bad_tag) -> object:
            info = real_lstat(path)
            if os.path.normcase(os.path.abspath(os.fspath(path))) == cloud_norm:
                return _fake_stat_from(info, st_file_attributes=0x400, st_reparse_tag=tag)
            return info

        monkeypatch.setattr(forest_intake.os, "lstat", _unsafe_lstat)
        with pytest.raises(ValueError, match="Linked or reparse"):
            _resolve_local_entry(note, _file_only=True)


# ---------------------------------------------------------------------------
# 5. Forest Audit: Exact AllPairs Equivalence & Inline-Code Reportese Guard
# ---------------------------------------------------------------------------


def test_audit_allpairs_exact_match_with_naive_reference_on_120_leaf_corpus():
    rng = random.Random(20261206)
    en_vocab = [f"tok{i:03d}" for i in range(90)]
    cjk_phrases = [
        "内存带宽瓶颈",
        "显存分页调度",
        "批处理算术强度",
        "异步日志复制",
        "一致性哈希环",
        "分布式事务隔离",
        "编译优化内联",
        "零拷贝内核通道",
        "缓存失效风暴",
        "退避重试熔断",
    ]

    # Generate 120 leaves across 4 trees x 3 branches x 10 leaves with mixed clusters & noise
    branches: list[forest_parser.ParsedBranch] = []
    cluster_seeds = [
        " ".join(rng.sample(en_vocab, 14)) + " " + " ".join(rng.sample(cjk_phrases, 3))
        for _ in range(12)
    ]

    leaf_counter = 0
    for t_idx in range(4):
        for b_idx in range(3):
            sections = ["---", "type: branch", "---", ""]
            for l_idx in range(10):
                leaf_counter += 1
                if l_idx < 4:
                    # Drawn from a shared cluster with controlled perturbation + unique noise
                    base = cluster_seeds[(t_idx * 3 + b_idx + l_idx) % len(cluster_seeds)].split()
                    kept = rng.sample(base, k=rng.randint(8, len(base)))
                    extra = rng.sample(en_vocab, k=rng.randint(2, 10))
                    uniq = [f"uniqleaf{leaf_counter}x{k}" for k in range(rng.randint(0, 6))]
                    body = " ".join(kept + extra + uniq)
                elif l_idx == 4:
                    # Exact duplicate pair target
                    body = cluster_seeds[t_idx % 4] + " deterministic exact copy payload"
                else:
                    words = rng.sample(en_vocab, k=rng.randint(12, 35))
                    cjk = rng.sample(cjk_phrases, k=rng.randint(1, 4))
                    uniq = [f"solo{leaf_counter}t{k}" for k in range(rng.randint(1, 5))]
                    body = " ".join(words + cjk + uniq)
                sections.append(f"## Leaf_{t_idx}_{b_idx}_{l_idx}\n\n{body}\n")
            raw = "\n".join(sections).encode("utf-8")
            branches.append(
                parse_branch(
                    f"Tree_{t_idx}",
                    f"Branch_{b_idx}",
                    f"200_Area/Tree_{t_idx}/Branch_{b_idx}.md",
                    raw,
                )
            )

    assert sum(len(b.leaves) for b in branches) == 120

    for threshold in (0.3, 0.38, 0.5, 0.6, 0.8, 1.0):
        expected = _naive_reference_redundant_leaves(branches, min_similarity=threshold)
        actual = _detect_redundant_leaves(branches, min_similarity=threshold, max_pairs=None)
        assert actual == expected, f"Mismatch at threshold={threshold}"

    # Verify redundancy_by_branch counts ALL pairs before MAX_REDUNDANCY_PAIRS truncation
    all_pairs_03 = _detect_redundant_leaves(branches, min_similarity=0.3, max_pairs=None)
    assert len(all_pairs_03) > MAX_REDUNDANCY_PAIRS
    report = audit_forest_data(branches, moc_drift_by_tree={}, min_similarity=0.3)
    assert len(report["redundancy_pairs"]) == MAX_REDUNDANCY_PAIRS
    assert report["summary"]["redundancy_pair_count"] == len(all_pairs_03)

    expected_branch_hits: dict[tuple[str, str], int] = {}
    for pair in all_pairs_03:
        ka = (pair["tree_a"], pair["branch_a"])
        kb = (pair["tree_b"], pair["branch_b"])
        expected_branch_hits[ka] = expected_branch_hits.get(ka, 0) + 1
        if kb != ka:
            expected_branch_hits[kb] = expected_branch_hits.get(kb, 0) + 1
    actual_branch_hits = {
        (b["tree"], b["branch"]): b["redundancy_pair_count"]
        for b in report["branches"]
        if b["redundancy_pair_count"] > 0
    }
    assert actual_branch_hits == expected_branch_hits


def test_audit_reportese_ignores_inline_code_backticks_only():
    raw = (
        "---\ntype: branch\n---\n\n"
        "## 仅在行内代码提及套语\n\n"
        "审查规则会过滤 `本文旨在` 和 ``底层机理`` 这类汇报体词条，正文自身不包含套语。\n\n"
        "## 正文真实出现套语\n\n"
        "本文旨在介绍一套流程，同时避开 `综上所述` 这种行内代码示例。\n"
    ).encode("utf-8")
    parsed = parse_branch("T", "InlineCode", "200_Area/T/InlineCode.md", raw)
    findings = _detect_reportese_findings(parsed)
    assert len(findings) == 1
    assert findings[0]["leaf_id"] == "T/InlineCode#正文真实出现套语"
    assert findings[0]["matched_phrases"] == ["本文旨在"]


# ---------------------------------------------------------------------------
# 6. Fast Scanner, Bounded Excerpt, Direct Assemble, sync_moc & Lazy Imports
# ---------------------------------------------------------------------------


def test_tree_pinned_header_peek_and_long_frontmatter_zero_false_negatives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    vault = tmp_path / "vault"
    tree_dir = vault / "200_Area" / "Engineering"
    tree_dir.mkdir(parents=True)

    # Large unmigrated note (> 32 KiB) — peek should reject in 2 KiB without reading full body
    unmigrated = tree_dir / "legacy_big.md"
    unmigrated.write_text("# Legacy Note\n\n" + ("legacy body text " * 2500), encoding="utf-8")

    # Valid branch with > 2 KiB frontmatter BEFORE `type: branch` — must NOT be missed!
    long_desc = "x" * 2400
    long_fm_branch = tree_dir / "LongFM.md"
    long_fm_branch.write_text(
        f'---\ndescription: "{long_desc}"\ntype: branch\n---\n\n## Deep Leaf\n\nValid content.\n',
        encoding="utf-8",
    )

    # Normal branch
    normal_branch = tree_dir / "Normal.md"
    normal_branch.write_text(
        "---\ntype: branch\n---\n\n## Quick Leaf\n\nShort content.\n",
        encoding="utf-8",
    )

    # Track total bytes read for legacy_big.md via SecureParent.peek_and_read_sibling
    read_calls: list[str] = []
    real_peek = SecureParent.peek_and_read_sibling

    def _spy_peek(self: SecureParent, name: str, **kwargs: Any) -> bytes | None:
        read_calls.append(name)
        return real_peek(self, name, **kwargs)

    monkeypatch.setattr(SecureParent, "peek_and_read_sibling", _spy_peek)

    unmigrated_counts: dict[str, int] = {}
    found = list(iter_vault_branches(vault, unmigrated_counts=unmigrated_counts))
    assert [b.branch for b in found] == ["LongFM", "Normal"]
    assert unmigrated_counts == {"Engineering": 1}
    assert set(read_calls) == {"legacy_big.md", "LongFM.md", "Normal.md"}

    # Single-branch filter ONLY opens the target branch file
    read_calls.clear()
    single = list(iter_vault_branches(vault, tree="Engineering", branch="Normal"))
    assert [b.branch for b in single] == ["Normal"]
    assert read_calls == ["Normal.md"]

    # Windows case-insensitive --tree matching returns canonical on-disk directory name
    if os.name == "nt":
        ci_found = list(iter_vault_branches(vault, tree="engineering", branch="Normal"))
        assert len(ci_found) == 1
        assert ci_found[0].tree == "Engineering"


def test_direct_assemble_and_bounded_search_excerpt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    state_root = tmp_path / "state"
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / "200_Area" / "TreeOne").mkdir(parents=True)
    (vault / "200_Area" / "TreeTwo").mkdir(parents=True)

    registry = VaultRegistry(state_root)
    config = registry.attach(vault, name="demo", write_policy="append-create")

    add_branch(registry, config, "TreeOne", "Alpha")
    long_prefix = "背景铺垫说明文字。" * 40
    long_suffix = "后续延展讨论内容。" * 40
    add_leaf(
        registry,
        config,
        "TreeOne",
        "Alpha",
        heading="长叶检索测试",
        body=f"{long_prefix}核心关键词QUANTUM_NEEDLE出现在中间位置。{long_suffix}",
    )
    add_leaf(
        registry,
        config,
        "TreeOne",
        "Alpha",
        heading="第二叶",
        body="同一枝干的另一片树叶。",
    )
    add_branch(registry, config, "TreeTwo", "Beta")
    add_leaf(
        registry,
        config,
        "TreeTwo",
        "Beta",
        heading="无关枝干",
        body="不应在仅组装 TreeOne 时被读取。",
    )

    # Search excerpt must be <= 280 chars and centered around matched term
    found = search_leaves(registry, config, "QUANTUM_NEEDLE", tree="TreeOne", branch="Alpha")
    assert found["returned_count"] == 1
    hit = found["results"][0]
    assert len(hit["excerpt"]) <= 280
    assert "QUANTUM_NEEDLE" in hit["excerpt"]
    assert hit["evidence"]["quote"]["text"] == hit["raw_text"]

    # Direct assemble of 2 leaves from TreeOne/Alpha opens Alpha.md ONCE and never touches Beta.md
    opened_files: list[str] = []
    real_peek = SecureParent.peek_and_read_sibling

    def _spy_peek(self: SecureParent, name: str, **kwargs: Any) -> bytes | None:
        opened_files.append(name)
        return real_peek(self, name, **kwargs)

    monkeypatch.setattr(SecureParent, "peek_and_read_sibling", _spy_peek)
    bundle = assemble_leaves(
        registry,
        config,
        ["TreeOne/Alpha#长叶检索测试", "TreeOne/Alpha#第二叶"],
    )
    assert bundle["leaf_count"] == 2
    assert opened_files == ["Alpha.md"]


def test_sync_moc_runs_sync_vault_in_finally_after_partial_commit_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    state_root = tmp_path / "state"
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / "200_Area").mkdir(parents=True)

    registry = VaultRegistry(state_root)
    config = registry.attach(vault, name="mocdemo", write_policy="append-create")
    init_tree(registry, config, "TreeA")
    init_tree(registry, config, "TreeB")
    add_branch(registry, config, "TreeA", "BranchA")
    add_branch(registry, config, "TreeB", "BranchB")

    real_commit = forest_service.commit_capture_plan
    commit_calls = 0

    def _fail_on_second_commit(*args: Any, **kwargs: Any) -> Any:
        nonlocal commit_calls
        commit_calls += 1
        if commit_calls == 2:
            raise RuntimeError("Simulated commit failure on tree #2")
        return real_commit(*args, **kwargs)

    sync_calls: list[str] = []
    real_sync = vault_service.sync_vault

    def _spy_sync(reg: VaultRegistry, cfg: Any) -> dict[str, Any]:
        sync_calls.append(cfg.id)
        return real_sync(reg, cfg)

    monkeypatch.setattr(forest_service, "commit_capture_plan", _fail_on_second_commit)
    monkeypatch.setattr(vault_service, "sync_vault", _spy_sync)

    with pytest.raises(RuntimeError, match="Simulated commit failure"):
        sync_moc(registry, config)

    # TreeA committed before TreeB failed, so sync_vault MUST still have run in finally!
    assert sync_calls == [config.id]


def test_format_scan_report_human_readable_sizes_and_lazy_imports():
    payload = {
        "scan_mode": "metadata_zero_read",
        "roots": ["/tmp/inbox"],
        "vault": None,
        "truncated": False,
        "skipped_symlinks": 0,
        "excluded_dirs_hit": 0,
        "summary": {
            "total_files": 2,
            "total_bytes": 13_684_554,
            "bucket_counts": {
                "forest_ready": 1,
                "research_candidate": 1,
                "needs_export": 0,
                "skip_non_knowledge": 0,
            },
            "ledger_counts": {
                "new": 2,
                "digested": 0,
                "changed_since_digest": 0,
                "possible_name_match": 0,
            },
            "cloud_placeholder_count": 0,
            "duplicate_copy_hint_count": 1,
        },
        "folders": [],
        "duplicate_copy_hints": [
            {
                "copy_relative_path": "report (1).pdf",
                "original_relative_path": "report.pdf",
                "size_bytes": 1_048_576,
                "bucket": "research_candidate",
            }
        ],
    }
    report = format_scan_report(payload)
    assert "13.1 MiB / 13,684,554 bytes" in report
    assert "1.0 MiB / 1,048,576 bytes" in report

    # Verify importing forest_intake does NOT eagerly load html.parser or research_sources
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); "
                "import forest_intake; "
                "assert 'html.parser' not in sys.modules, 'html.parser eagerly imported'; "
                "assert 'research_sources' not in sys.modules, 'research_sources eagerly imported'"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr



def test_round3_frontmatter_mid_token_apostrophe_and_header_peek_split():
    """M1 + M2: mid-token apostrophes in YAML & 2 KiB peek splitting a `----` line."""
    fm = (
        "---\n"
        "type: branch\n"
        "title: Don't panic # trailing comment\n"
        'tags: [O\'Reilly, AI, "a, b"]\n'
        "---\n"
        "## H\n"
        "Body\n"
    )
    meta, _ = forest_parser.parse_frontmatter(fm)
    assert meta["title"] == "Don't panic"
    assert meta["tags"] == ["O'Reilly", "AI", "a, b"]

    prefix = '---\nsummary: "'
    suffix = '"\n----\ntype: branch\n---\n## H\nBody\n'
    pad_len = 2048 - len(prefix) - len('"\n---')
    doc = (prefix + ("a" * pad_len) + suffix).encode("utf-8")
    assert forest_parser.is_forest_branch(doc) is True
    assert forest_parser._header_peek_may_be_branch(doc[:2048]) is True


def test_round3_whitespace_title_fallback_and_secure_parent_unguarded_fail_closed(tmp_path: Path):
    """P2 + P3: whitespace-only title falls back to stem; SecureParent refuses unentered open/create."""
    raw = forest_parser.render_new_branch("MyBranch", title="   \t\n  ")
    meta, _ = forest_parser.parse_frontmatter(raw.decode("utf-8"))
    assert meta["title"] == "MyBranch"
    assert "# MyBranch" in raw.decode("utf-8")

    (tmp_path / "note.md").write_text("hi", encoding="utf-8")
    guard = SecureParent(tmp_path, "note.md")
    with pytest.raises(RuntimeError, match="must be entered"):
        guard.open_existing(writable=False)
    with pytest.raises(RuntimeError, match="must be entered"):
        guard.create_new(name="other.md")


def test_round3_cli_forest_search_displays_hit_centered_excerpt(tmp_path: Path, capsys):
    """P1: CLI human output prefers hit-centered excerpt over raw body prefix."""
    import knowledge_router

    state_root = tmp_path / "state"
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / "200_Area").mkdir(parents=True)

    registry = VaultRegistry(state_root)
    config = registry.attach(vault, name="cliexcerpt", write_policy="append-create")
    init_tree(registry, config, "Tech")
    add_branch(registry, config, "Tech", "DeepNote")
    long_body = ("前面的通用背景介绍内容不断延伸。" * 25) + " 这里出现 FAR_OFF_NEEDLE_99 关键结论。"
    add_leaf(registry, config, "Tech", "DeepNote", heading="长叶", body=long_body)

    rc = knowledge_router.main(
        [
            "--state-root",
            str(state_root),
            "forest",
            "search",
            "FAR_OFF_NEEDLE_99",
            "--vault",
            "cliexcerpt",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "FAR_OFF_NEEDLE_99" in out
