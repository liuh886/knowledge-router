"""Unit tests for Forest intake engine, routing suggester, provenance ledger, and asset attacher."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import forest_intake  # noqa: E402
from forest_intake import (  # noqa: E402
    ForestIngestLedger,
    attach_companion_asset,
    find_ledger_matches,
    ingest_material,
    list_ledger_records,
    record_ingestion,
    suggest_forest_placement,
)


class _FakePDFPage:
    def __init__(self, text: str) -> None:
        self._text = text

    def get_text(self, mode: str = "text") -> str:
        assert mode == "text"
        return self._text


class _FakePDFDoc:
    def __init__(
        self,
        pages: list[str],
        *,
        title: str = "",
        toc: list[list[object]] | None = None,
    ) -> None:
        self._pages = [_FakePDFPage(p) for p in pages]
        self.metadata = {"title": title} if title else {}
        self._toc = toc or []

    def get_toc(self) -> list[list[object]]:
        return list(self._toc)

    def __iter__(self):
        return iter(self._pages)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _make_fake_fitz(
    pages: list[str], *, title: str = "", toc: list[list[object]] | None = None
) -> SimpleNamespace:
    def _open(*, stream: bytes, filetype: str) -> _FakePDFDoc:
        assert isinstance(stream, bytes) and len(stream) > 0
        assert filetype == "pdf"
        return _FakePDFDoc(pages, title=title, toc=toc)

    return SimpleNamespace(open=_open)


@pytest.fixture
def sample_vault(tmp_path: Path) -> Path:
    """Create a multi-tree Forest vault strictly inside tmp_path."""
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    area = vault / "200_Area"
    area.mkdir()

    # Excluded protected domains (must be ignored by placement scanner)
    for excluded in ("Biography", "Investment"):
        d = area / excluded
        d.mkdir()
        (d / f"{excluded.lower()}.md").write_text(
            "---\ntype: branch\ntitle: \"Transformer KV Cache\"\n---\n\n"
            "## Transformer Attention\n\nShould never be matched from protected domain.\n",
            encoding="utf-8",
        )

    # Tree 1: ML_Systems
    ml = area / "ML_Systems"
    ml.mkdir()
    (ml / "Transformer_Inference.md").write_text(
        "---\n"
        "type: branch\n"
        'title: "Transformer 推理与 KV Cache 优化"\n'
        'tags: ["llm", "inference", "kv-cache", "attention"]\n'
        "---\n\n"
        "# Transformer 推理与 KV Cache 优化\n\n"
        "聚焦大模型推理阶段显存瓶颈与注意力加速机制。\n\n"
        "## KV Cache 显存占用机制\n\n"
        "自回归解码阶段缓存历史 Key 和 Value 张量，避免重复计算注意力投影，显存随上下文长度线性增长。\n\n"
        "## PagedAttention 显存分页\n\n"
        "借鉴操作系统虚拟内存分页思想，将 KV Cache 切分为固定大小块，消除外部碎片并提升批处理吞吐量。\n\n"
        "## FlashAttention 分块融合\n\n"
        "通过 SRAM 分块计算与在线 Softmax 归一化，减少 HBM 读写次数，显著降低注意力算子的显存带宽瓶颈。\n",
        encoding="utf-8",
    )
    (ml / "Distributed_Training.md").write_text(
        "---\n"
        "type: branch\n"
        'title: "分布式训练并行策略"\n'
        'tags: ["distributed", "training", "megatron"]\n'
        "---\n\n"
        "## Tensor Parallelism 张量并行\n\n"
        "把单层矩阵乘法按行或列切分到多张 GPU 上，通过 AllReduce 同步激活值。\n\n"
        "## Pipeline Parallelism 流水线并行\n\n"
        "按网络层切分阶段并使用微批次调度降低气泡开销。\n",
        encoding="utf-8",
    )
    # Underscore-prefixed file & unmigrated note must be skipped
    (ml / "_scratch.md").write_text(
        "---\ntype: branch\n---\n\n## Scratch KV Cache\n\nIgnored scratch file.\n",
        encoding="utf-8",
    )
    (ml / "legacy_note.md").write_text(
        "---\ntitle: \"Legacy\"\n---\n\n## KV Cache\n\nNo type: branch frontmatter.\n",
        encoding="utf-8",
    )

    # Tree 2: Communication
    comm = area / "Communication"
    comm.mkdir()
    (comm / "Structured_Speaking.md").write_text(
        "---\n"
        "type: branch\n"
        'title: "结构化表达与金字塔原理"\n'
        'tags: ["speaking", "pyramid", "storytelling"]\n'
        "---\n\n"
        "## 结论先行与电梯演讲\n\n"
        "先抛核心结论再给三条论据，让听众在三十秒内抓住主旨并记住关键行动。\n\n"
        "## SCQA 开场框架\n\n"
        "通过背景、冲突、疑问与答案四步快速建立听众共鸣并切入核心提案。\n",
        encoding="utf-8",
    )

    return vault


# ---------------------------------------------------------------------------
# 1. ingest_material: safety, encoding, markdown, chunking, HTML, office, PDF
# ---------------------------------------------------------------------------


def test_ingest_rejects_urls_missing_traversal_and_oversized(tmp_path: Path, monkeypatch):
    with pytest.raises(ValueError, match="local file paths only"):
        ingest_material("https://example.com/paper.pdf")

    with pytest.raises(ValueError, match="local file paths only"):
        ingest_material("\\\\server\\share\\doc.md")

    with pytest.raises(FileNotFoundError):
        ingest_material(tmp_path / "does_not_exist.md")

    with pytest.raises(ValueError, match="Path traversal"):
        ingest_material(str(tmp_path / ".." / "secret.md"))

    unsupported = tmp_path / "binary.exe"
    unsupported.write_bytes(b"MZ1234")
    with pytest.raises(ValueError, match="Unsupported intake material extension"):
        ingest_material(unsupported)

    big_file = tmp_path / "big.txt"
    big_file.write_bytes(b"A" * 2048)
    monkeypatch.setattr(forest_intake, "MAX_INTAKE_BYTES", 1024)
    with pytest.raises(ValueError, match="intake guard"):
        ingest_material(big_file)


def test_ingest_txt_utf8_bom_and_gb18030(tmp_path: Path):
    # UTF-8 without BOM
    utf8_file = tmp_path / "notes_utf8.txt"
    utf8_content = "第一段：知识管理的核心是可复用表达。\n\n第二段：按主题切分为独立树叶。"
    utf8_file.write_text(utf8_content, encoding="utf-8")
    before_bytes = utf8_file.read_bytes()

    bundle_utf8 = ingest_material(utf8_file)
    assert bundle_utf8["detected_encoding"] == "utf-8"
    assert bundle_utf8["parser"] == "text"
    assert bundle_utf8["source_sha256"] == hashlib.sha256(before_bytes).hexdigest()
    assert bundle_utf8["size_bytes"] == len(before_bytes)
    assert bundle_utf8["is_long_document"] is False
    assert bundle_utf8["stats"]["chunk_count"] == 1
    assert bundle_utf8["stats"]["spoken_duration_sec"] > 0
    assert "知识管理" in bundle_utf8["chunks"][0]["text"]
    assert utf8_file.read_bytes() == before_bytes

    # UTF-8 with BOM
    bom_file = tmp_path / "notes_bom.txt"
    bom_file.write_bytes(b"\xef\xbb\xbf" + "带BOM的文本内容".encode("utf-8"))
    bundle_bom = ingest_material(bom_file)
    assert bundle_bom["detected_encoding"] == "utf-8-sig"
    assert not bundle_bom["chunks"][0]["text"].startswith("\ufeff")
    assert "带BOM的文本内容" in bundle_bom["chunks"][0]["text"]

    # GB18030 Chinese file
    gb_file = tmp_path / "notes_gb18030.txt"
    gb_text = "这是一份使用国标编码保存的中文资料。\n\n包含生僻字与常规中文段落。"
    gb_file.write_bytes(gb_text.encode("gb18030"))
    bundle_gb = ingest_material(gb_file)
    assert bundle_gb["detected_encoding"] == "gb18030"
    assert "国标编码保存的中文资料" in bundle_gb["chunks"][0]["text"]


def test_ingest_markdown_frontmatter_outline_and_chunking(tmp_path: Path):
    md_file = tmp_path / "architecture.md"
    md_text = (
        "---\n"
        'title: "System Architecture Guide"\n'
        'tags: ["systems", "design"]\n'
        "---\n\n"
        "# Intro Heading\n\n"
        "Opening context about distributed systems.\n\n"
        "## Storage Engine\n\n"
        + ("WAL ensures durability across crashes and power failures. " * 6)
        + "\n\n"
        "```python\n"
        "# This is a Python comment, NOT a Markdown heading\n"
        "def commit():\n"
        "    pass\n"
        "```\n\n"
        "### Compaction Strategy\n\n"
        + ("LSM trees merge sorted runs asynchronously in background threads. " * 6)
        + "\n\n"
        "## Query Planner\n\n"
        + ("Cost-based optimizers estimate selectivity and join order carefully. " * 6)
        + "\n"
    )
    md_file.write_text(md_text, encoding="utf-8")

    bundle = ingest_material(md_file, max_chunk_chars=380)
    assert bundle["parser"] == "markdown"
    assert bundle["frontmatter_present"] is True
    assert bundle["title_hint"] == "System Architecture Guide"
    assert bundle["frontmatter"]["tags"] == ["systems", "design"]

    outline_headings = [item["heading"] for item in bundle["outline"]]
    assert outline_headings == [
        "Intro Heading",
        "Storage Engine",
        "Compaction Strategy",
        "Query Planner",
    ]
    assert all(isinstance(item["line"], int) and item["line"] > 4 for item in bundle["outline"])

    assert bundle["is_long_document"] is True
    assert bundle["stats"]["chunk_count"] >= 3
    for idx, chunk in enumerate(bundle["chunks"], start=1):
        assert chunk["chunk_index"] == idx
        assert chunk["char_count"] <= 380
        assert chunk["char_count"] == len(chunk["text"])
        assert chunk["locator_start"].startswith("line:")
        assert chunk["locator_end"].startswith("line:")
        assert chunk["preview"]
        assert "tags:" not in chunk["text"]


def test_ingest_oversized_single_paragraph_splits_cleanly(tmp_path: Path):
    txt = tmp_path / "long_para.txt"
    txt.write_text("词句片段。" * 100, encoding="utf-8")

    bundle = ingest_material(txt, max_chunk_chars=120)
    assert bundle["is_long_document"] is True
    assert len(bundle["chunks"]) >= 4
    assert all(chunk["char_count"] <= 120 for chunk in bundle["chunks"])
    reconstructed = "".join(chunk["text"] for chunk in bundle["chunks"])
    assert reconstructed == "词句片段。" * 100


def test_ingest_html_and_office_graceful_fallback(tmp_path: Path, monkeypatch):
    html_file = tmp_path / "article.html"
    html_file.write_text(
        "<!doctype html><html><head><title>Vector Search Notes</title>"
        "<style>body { color: red; }</style>"
        "<script>console.log('ignored');</script></head>"
        "<body><h1>HNSW Graph Index</h1><p>Hierarchical navigable small world graphs "
        "enable sub-linear approximate nearest neighbor search.</p>"
        "<h2>Quantization</h2><p>Product quantization compresses embeddings.</p></body></html>",
        encoding="utf-8",
    )

    bundle_html = ingest_material(html_file)
    assert bundle_html["parser"] == "html.parser"
    assert bundle_html["title_hint"] == "Vector Search Notes"
    assert [h["heading"] for h in bundle_html["outline"]] == ["HNSW Graph Index", "Quantization"]
    joined = "\n".join(c["text"] for c in bundle_html["chunks"])
    assert "ignored" not in joined
    assert "color: red" not in joined
    assert "Product quantization compresses embeddings." in joined

    # Office file graceful fallback when officecli is missing
    docx_file = tmp_path / "report.docx"
    docx_file.write_bytes(b"PK\x03\x04fake-docx")
    monkeypatch.setattr(
        forest_intake,
        "_research_parse_document",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("OfficeCLI is unavailable; configure --officecli")
        ),
    )
    bundle_docx = ingest_material(docx_file)
    assert bundle_docx["parser"] == "unavailable"
    assert bundle_docx["recommended_parser"] == "officecli"
    assert bundle_docx["chunks"] == []
    assert any("OfficeCLI is unavailable" in w for w in bundle_docx["warnings"])
    assert "officecli" in bundle_docx["parser_handoff_hint"].lower()

    # Office file success path via mocked research_sources.parse_document
    monkeypatch.setattr(
        forest_intake,
        "_research_parse_document",
        lambda *_args, **_kwargs: {
            "title": "Quarterly Report",
            "parser": "officecli",
            "units": [
                {"locator": "paragraph/0", "text": "Executive summary of quarterly throughput gains."}
            ],
            "warnings": [],
        },
    )
    bundle_docx_ok = ingest_material(docx_file, officecli=True)
    assert bundle_docx_ok["parser"] == "officecli"
    assert bundle_docx_ok["title_hint"] == "Quarterly Report"
    assert bundle_docx_ok["recommended_parser"] is None
    assert bundle_docx_ok["chunks"][0]["locator_start"] == "paragraph/0"

    # GB18030 HTML file
    gb_html = tmp_path / "cn_page.htm"
    gb_html.write_bytes(
        "<html><head><title>中文网页标题</title></head>"
        "<body><h1>核心概念</h1><p>使用国标编码的网页正文段落。</p></body></html>".encode("gb18030")
    )
    bundle_gb_html = ingest_material(gb_html)
    assert bundle_gb_html["detected_encoding"] == "gb18030"
    assert bundle_gb_html["title_hint"] == "中文网页标题"
    assert "国标编码的网页正文段落" in bundle_gb_html["chunks"][0]["text"]


def test_ingest_pdf_missing_fitz_and_mineru_detection(tmp_path: Path, monkeypatch):
    pdf_file = tmp_path / "scan.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%fake-pdf\n")

    monkeypatch.setattr(forest_intake, "_import_fitz", lambda: None)
    monkeypatch.setattr(forest_intake.shutil, "which", lambda name: "/usr/local/bin/mineru" if name == "mineru" else None)

    bundle = ingest_material(pdf_file)
    assert bundle["parser"] == "unavailable"
    assert bundle["recommended_parser"] == "mineru"
    assert bundle["mineru_available"] is True
    assert "mineru" in bundle["parser_handoff_hint"].lower()
    assert "--ocr --xberg" in bundle["parser_handoff_hint"]
    assert bundle["warnings"]


def test_ingest_pdf_clean_vs_scanned_vs_formula_mocked_fitz(tmp_path: Path, monkeypatch):
    pdf_file = tmp_path / "paper.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%mock\n")

    # Case A: Clean text PDF with TOC
    clean_pages = [
        "Chapter 1 discusses attention scaling laws and memory bandwidth in modern GPUs in detail.",
        "Chapter 2 analyzes KV cache quantization, paging, and latency tradeoffs across batch sizes.",
        "Chapter 3 presents benchmark throughput results on long-context inference workloads.",
    ]
    toc = [[1, "Attention Scaling", 1], [1, "KV Cache Paging", 2], [1, "Benchmarks", 3]]
    monkeypatch.setattr(
        forest_intake,
        "_import_fitz",
        lambda: _make_fake_fitz(clean_pages, title="Fast LLM Serving", toc=toc),
    )
    monkeypatch.setattr(forest_intake.shutil, "which", lambda _name: None)

    clean_bundle = ingest_material(pdf_file, max_chunk_chars=140)
    assert clean_bundle["parser"] == "pymupdf"
    assert clean_bundle["title_hint"] == "Fast LLM Serving"
    assert clean_bundle["recommended_parser"] is None
    assert clean_bundle["pdf_quality"]["total_pages"] == 3
    assert clean_bundle["pdf_quality"]["empty_pages"] == 0
    assert [item["heading"] for item in clean_bundle["outline"]] == [
        "Attention Scaling",
        "KV Cache Paging",
        "Benchmarks",
    ]
    assert clean_bundle["is_long_document"] is True
    assert clean_bundle["chunks"][0]["locator_start"] == "pdf:page:1"
    assert clean_bundle["chunks"][0]["heading_hint"] == "Attention Scaling"

    # Case B: Scanned PDF (>= 25% pages under 40 chars) -> recommends mineru
    scanned_pages = [
        "Cover page with enough text to pass the forty character threshold cleanly.",
        "   ",
        "Fig 1",
        "Final references page with sufficient text content to exceed forty characters easily.",
    ]
    monkeypatch.setattr(
        forest_intake,
        "_import_fitz",
        lambda: _make_fake_fitz(scanned_pages, title="Scanned Book"),
    )
    scanned_bundle = ingest_material(pdf_file)
    assert scanned_bundle["recommended_parser"] == "mineru"
    assert scanned_bundle["pdf_quality"]["empty_pages"] == 2
    assert scanned_bundle["pdf_quality"]["empty_page_ratio"] == 0.5
    assert "mineru" in scanned_bundle["parser_handoff_hint"].lower()
    assert "--ocr --xberg" in scanned_bundle["parser_handoff_hint"]
    assert scanned_bundle["warnings"]

    # Case C: Garbled formula/layout signals -> recommends mineru
    garbled_pages = [
        "Theorem 1: ∑∫√≈≠≤≥∞∂∇∈∉ \ufffd\ufffd\ufffd\ufffd formula corruption across multi-column derivation."
    ]
    monkeypatch.setattr(
        forest_intake,
        "_import_fitz",
        lambda: _make_fake_fitz(garbled_pages, title="Math Paper"),
    )
    garbled_bundle = ingest_material(pdf_file)
    assert garbled_bundle["pdf_quality"]["formula_or_layout_suspect"] is True
    assert garbled_bundle["recommended_parser"] == "mineru"

    # Case D: ocr=True delegates to research_sources.parse_document and handles missing xberg gracefully
    monkeypatch.setattr(
        forest_intake,
        "_research_parse_document",
        lambda *_args, **_kwargs: {
            "title": "OCR Scanned Book",
            "parser": "pymupdf",
            "units": [
                {
                    "locator": "pdf:page:1",
                    "text": "Transcribed OCR text from scanned page exceeding forty characters cleanly.",
                }
            ],
            "warnings": [],
        },
    )
    ocr_ok = ingest_material(pdf_file, ocr=True, xberg=True)
    assert ocr_ok["parser"] == "pymupdf+ocr"
    assert ocr_ok["recommended_parser"] is None
    assert "Transcribed OCR text" in ocr_ok["chunks"][0]["text"]

    monkeypatch.setattr(
        forest_intake,
        "_research_parse_document",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("OCR needs a local Xberg executable")
        ),
    )
    ocr_missing = ingest_material(pdf_file, ocr=True, xberg=True)
    assert ocr_missing["parser"] == "unavailable"
    assert ocr_missing["recommended_parser"] == "mineru"
    assert any("Xberg" in w for w in ocr_missing["warnings"])


# ---------------------------------------------------------------------------
# 2. External Provenance & Dedup Ledger
# ---------------------------------------------------------------------------


def test_ledger_crud_upsert_dedup_and_vault_boundary(tmp_path: Path, monkeypatch):
    state_dir = tmp_path / "kr_state"
    monkeypatch.setenv("KNOWLEDGE_ROUTER_STATE_ROOT", str(state_dir))

    # Fail-closed: never allow SQLite ledger inside an Obsidian vault
    vault_with_obsidian = tmp_path / "my_vault"
    (vault_with_obsidian / ".obsidian").mkdir(parents=True)
    with pytest.raises(ValueError, match="Obsidian Vault"):
        ForestIngestLedger(db_path=vault_with_obsidian / "ledger.sqlite3")

    # Read-only lookup when DB does not exist yet does not create an empty file
    empty_check = find_ledger_matches("v1", source_sha256="abc", source_name="paper.pdf")
    assert empty_check["exact_hash_matches"] == []
    assert empty_check["same_name_other_hash_matches"] == []
    assert not (state_dir / "forest_ingest_ledger.sqlite3").exists()

    # Record ingestion and verify upsert merges leaf_ids/locators on same (vault_id, sha, tree, branch)
    rec1 = record_ingestion(
        "v1",
        source_sha256="sha_v1_111",
        source_name="Attention_Survey.pdf",
        source_path=str(tmp_path / "Attention_Survey.pdf"),
        vault_archive_path="200_Area/ML_Systems/_资料/Attention_Survey.pdf",
        tree="ML_Systems",
        branch="Transformer_Inference",
        leaf_ids=["ML_Systems/Transformer_Inference#KV Cache 显存占用机制"],
        locators=["pdf:page:1", "pdf:page:2"],
        notes="chunk 1",
    )
    assert rec1["id"] == 1
    assert (state_dir / "forest_ingest_ledger.sqlite3").is_file()

    rec1_updated = record_ingestion(
        "v1",
        source_sha256="sha_v1_111",
        source_name="Attention_Survey.pdf",
        tree="ML_Systems",
        branch="Transformer_Inference",
        leaf_ids=[
            "ML_Systems/Transformer_Inference#KV Cache 显存占用机制",
            "ML_Systems/Transformer_Inference#PagedAttention 显存分页",
        ],
        locators=["pdf:page:3"],
        status="verified",
    )
    assert rec1_updated["id"] == rec1["id"]
    assert rec1_updated["leaf_ids"] == [
        "ML_Systems/Transformer_Inference#KV Cache 显存占用机制",
        "ML_Systems/Transformer_Inference#PagedAttention 显存分页",
    ]
    assert rec1_updated["locators"] == ["pdf:page:1", "pdf:page:2", "pdf:page:3"]
    assert rec1_updated["status"] == "verified"

    # Exact duplicate detection
    dup = find_ledger_matches(
        "v1", source_sha256="sha_v1_111", source_name="attention_survey.pdf"
    )
    assert len(dup["exact_hash_matches"]) == 1
    assert dup["same_name_other_hash_matches"] == []

    # Same name, different hash -> v2 update alert (case-insensitive filename)
    v2 = find_ledger_matches(
        "v1", source_sha256="sha_v2_222", source_name="attention_survey.pdf"
    )
    assert v2["exact_hash_matches"] == []
    assert len(v2["same_name_other_hash_matches"]) == 1
    assert v2["same_name_other_hash_matches"][0]["source_sha256"] == "sha_v1_111"

    # Vault isolation & tree filtering
    record_ingestion(
        "v2",
        source_sha256="sha_other",
        source_name="Other.md",
        tree="Communication",
        branch="Structured_Speaking",
    )
    v1_records = list_ledger_records("v1")
    assert len(v1_records) == 1
    assert list_ledger_records("v1", tree="Communication") == []
    assert len(list_ledger_records("v2", tree="Communication")) == 1


# ---------------------------------------------------------------------------
# 3. suggest_forest_placement: ranking, dedup, v2 update alert, governance
# ---------------------------------------------------------------------------


def test_suggest_forest_placement_query_routing_and_exclusions(
    sample_vault: Path, tmp_path: Path
):
    db_path = tmp_path / "external_state" / "ledger.sqlite3"

    # Mixed Chinese/English query matching ML_Systems/Transformer_Inference
    res_ml = suggest_forest_placement(
        sample_vault,
        "vault-1",
        query="Transformer KV Cache 显存分页 PagedAttention 优化",
        db_path=db_path,
    )
    assert res_ml["dedup_status"] == "new"
    assert res_ml["action_hint"] == "append_to_branch"
    assert res_ml["candidate_trees"][0]["tree"] == "ML_Systems"
    assert res_ml["candidate_branches"][0]["branch"] == "Transformer_Inference"
    assert res_ml["candidate_branches"][0]["leaf_count"] == 3
    assert "band_counts" in res_ml["candidate_branches"][0]
    assert res_ml["candidate_branches"][0]["score"] > 0
    assert res_ml["overlapping_leaves"]
    assert res_ml["overlapping_leaves"][0]["tree"] == "ML_Systems"
    assert res_ml["overlapping_leaves"][0]["size_band"] in {
        "short",
        "medium",
        "deep",
        "oversized",
        "empty",
    }

    # Protected domains & underscore/unmigrated files must NEVER appear
    all_trees = {row["tree"] for row in res_ml["candidate_trees"]}
    assert "Biography" not in all_trees
    assert "Investment" not in all_trees
    all_branches = {row["branch"] for row in res_ml["candidate_branches"]}
    assert "_scratch" not in all_branches
    assert "legacy_note" not in all_branches

    # Governance notes remind >=3 leaves / >=3 branches
    joined_notes = " ".join(res_ml["governance_notes"])
    assert "≥3 leaves" in joined_notes
    assert "≥3 branches" in joined_notes

    # Chinese query matching Communication/Structured_Speaking
    res_comm = suggest_forest_placement(
        sample_vault,
        "vault-1",
        query="结构化表达 金字塔原理 SCQA 开场与电梯演讲",
        db_path=db_path,
    )
    assert res_comm["candidate_trees"][0]["tree"] == "Communication"
    assert res_comm["candidate_branches"][0]["branch"] == "Structured_Speaking"
    assert res_comm["action_hint"] == "append_to_branch"

    # Completely unrelated query -> create_new_branch
    res_unrelated = suggest_forest_placement(
        sample_vault,
        "vault-1",
        query="酸面团烘焙发酵温度与水合比例",
        db_path=db_path,
    )
    assert res_unrelated["dedup_status"] == "new"
    assert res_unrelated["action_hint"] == "create_new_branch"


def test_suggest_forest_placement_source_path_duplicate_and_v2_update(
    sample_vault: Path, tmp_path: Path
):
    db_path = tmp_path / "external_state" / "ledger.sqlite3"
    material = tmp_path / "kv_cache_notes.md"
    material.write_text(
        "---\ntitle: \"KV Cache 显存优化与 PagedAttention 笔记\"\n---\n\n"
        "## KV Cache 分页原理\n\n"
        "通过 PagedAttention 减少大模型自回归解码阶段的显存碎片。\n",
        encoding="utf-8",
    )

    # First time: new material -> append_to_branch
    first = suggest_forest_placement(
        sample_vault, "vault-1", source_path=material, db_path=db_path
    )
    assert first["dedup_status"] == "new"
    assert first["action_hint"] == "append_to_branch"
    assert first["candidate_branches"][0]["branch"] == "Transformer_Inference"
    sha_v1 = first["source_sha256"]
    assert sha_v1

    # Record into external provenance ledger
    record_ingestion(
        "vault-1",
        source_sha256=sha_v1,
        source_name=material.name,
        source_path=str(material),
        tree="ML_Systems",
        branch="Transformer_Inference",
        leaf_ids=["ML_Systems/Transformer_Inference#PagedAttention 显存分页"],
        db_path=db_path,
    )

    # Same exact file again -> duplicate + revise_existing
    second = suggest_forest_placement(
        sample_vault, "vault-1", source_path=material, db_path=db_path
    )
    assert second["dedup_status"] == "duplicate"
    assert second["action_hint"] == "revise_existing"
    assert len(second["ledger_matches"]["exact_hash_matches"]) == 1

    # Update file content (same filename, new SHA-256) -> updated_version + revise_existing
    material.write_text(
        "---\ntitle: \"KV Cache 显存优化与 PagedAttention 笔记 v2\"\n---\n\n"
        "## 新增 FlashAttention 对比\n\n补充最新版本的吞吐量实测数据。\n",
        encoding="utf-8",
    )
    third = suggest_forest_placement(
        sample_vault, "vault-1", source_path=material, db_path=db_path
    )
    assert third["source_sha256"] != sha_v1
    assert third["dedup_status"] == "updated_version"
    assert third["action_hint"] == "revise_existing"
    assert len(third["ledger_matches"]["same_name_other_hash_matches"]) == 1

    # Fail-closed: ledger db_path inside vault_root is rejected
    with pytest.raises(ValueError):
        suggest_forest_placement(
            sample_vault,
            "vault-1",
            query="KV Cache",
            db_path=sample_vault / "inside_vault.sqlite3",
        )


# ---------------------------------------------------------------------------
# 4. attach_companion_asset: preview, copy, dedup, conflict, security guards
# ---------------------------------------------------------------------------


def test_attach_companion_asset_preview_copy_dedup_and_conflict(
    sample_vault: Path, tmp_path: Path
):
    src_pdf = tmp_path / "vllm_paper.pdf"
    payload_v1 = b"%PDF-1.4\n\x00\x01binary-content-v1\n"
    src_pdf.write_bytes(payload_v1)
    before_stat = src_pdf.stat()

    # 1. Preview mode must not create _资料 directory or copy bytes
    prev = attach_companion_asset(
        sample_vault, src_pdf, tree="ML_Systems", subdir="papers", preview=True
    )
    assert prev["status"] == "preview"
    assert prev["relative_path"] == "200_Area/ML_Systems/_资料/papers/vllm_paper.pdf"
    assert prev["wikilink"] == "[[200_Area/ML_Systems/_资料/papers/vllm_paper.pdf]]"
    assert prev["sha256"] == hashlib.sha256(payload_v1).hexdigest()
    assert prev["size_bytes"] == len(payload_v1)
    assert prev["source_untouched"] is True
    assert not (sample_vault / "200_Area" / "ML_Systems" / "_资料").exists()

    # 2. Actual atomic attach
    attached = attach_companion_asset(
        sample_vault, src_pdf, tree="ML_Systems", subdir="papers", preview=False
    )
    assert attached["status"] == "attached"
    dest_file = sample_vault / "200_Area" / "ML_Systems" / "_资料" / "papers" / "vllm_paper.pdf"
    assert dest_file.is_file()
    assert dest_file.read_bytes() == payload_v1
    # Original source untouched
    assert src_pdf.is_file()
    assert src_pdf.read_bytes() == payload_v1
    assert src_pdf.stat().st_mtime_ns == before_stat.st_mtime_ns

    # 3. SHA-256 deduplication even with a different target_name / subdir
    same_content_copy = tmp_path / "renamed_copy.pdf"
    same_content_copy.write_bytes(payload_v1)
    dedup = attach_companion_asset(
        sample_vault,
        same_content_copy,
        tree="ML_Systems",
        target_name="duplicate_name.pdf",
        preview=False,
    )
    assert dedup["status"] == "deduplicated"
    assert dedup["relative_path"] == "200_Area/ML_Systems/_资料/papers/vllm_paper.pdf"
    assert dedup["wikilink"] == "[[200_Area/ML_Systems/_资料/papers/vllm_paper.pdf]]"
    assert not (
        sample_vault / "200_Area" / "ML_Systems" / "_资料" / "duplicate_name.pdf"
    ).exists()

    # 4. Different content targeting existing filename -> fail-closed FileExistsError
    different_pdf = tmp_path / "vllm_paper_v2.pdf"
    different_pdf.write_bytes(b"%PDF-1.4\n\x00\x02different-content-v2\n")
    with pytest.raises(FileExistsError):
        attach_companion_asset(
            sample_vault,
            different_pdf,
            tree="ML_Systems",
            subdir="papers",
            target_name="vllm_paper.pdf",
            preview=False,
        )
    # Existing file remains uncorrupted
    assert dest_file.read_bytes() == payload_v1


def test_attach_companion_asset_security_rejections(sample_vault: Path, tmp_path: Path):
    src = tmp_path / "diagram.png"
    src.write_bytes(b"\x89PNG\r\n\x1a\nfake-png")

    # Protected trees rejected (case-insensitive)
    for protected in ("Biography", "biography", "BIOGRAPHY", "Investment", "INVESTMENT"):
        with pytest.raises(ValueError, match="Unsafe or reserved tree name"):
            attach_companion_asset(sample_vault, src, tree=protected)

    # Path traversal / hidden / path-separator rejections on tree, subdir, target_name
    for bad_tree in ("", "..", ".hidden", "_资料", "ML/Sub", "ML\\Sub"):
        with pytest.raises(ValueError):
            attach_companion_asset(sample_vault, src, tree=bad_tree)

    for bad_subdir in ("", "   ", ".", "..", ".secret", "a/b", "a\\b", "sub:ads"):
        with pytest.raises(ValueError):
            attach_companion_asset(sample_vault, src, tree="ML_Systems", subdir=bad_subdir)

    for bad_name in ("", "   ", ".", "..", ".env", "../escape.png", "a/b.png", "a\\b.png", "x:y.png"):
        with pytest.raises(ValueError):
            attach_companion_asset(
                sample_vault, src, tree="ML_Systems", target_name=bad_name
            )

    # Nonexistent tree folder fails closed
    with pytest.raises(FileNotFoundError):
        attach_companion_asset(sample_vault, src, tree="NonExistentTree")

    # URL source rejected
    with pytest.raises(ValueError, match="local file paths only"):
        attach_companion_asset(sample_vault, "https://example.com/a.png", tree="ML_Systems")

    # Source remains completely untouched after all rejected attempts
    assert src.is_file()
    assert src.read_bytes() == b"\x89PNG\r\n\x1a\nfake-png"


def test_ingest_corrupt_pdf_caught_into_failed_sources_in_batch(tmp_path: Path, monkeypatch):
    from forest_intake import ingest_materials

    class _FakeFitzDataError(Exception):
        pass

    good_md = tmp_path / "good.md"
    good_md.write_text("# Clean\n\nValid markdown source.\n", encoding="utf-8")
    corrupt_pdf = tmp_path / "corrupt.pdf"
    corrupt_pdf.write_bytes(b"%PDF-corrupt-bytes")

    def _boom_open(*, stream: bytes, filetype: str):
        del stream, filetype
        raise _FakeFitzDataError("cannot open broken pdf document")

    monkeypatch.setattr(forest_intake, "_import_fitz", lambda: SimpleNamespace(open=_boom_open))

    with pytest.raises(RuntimeError, match="Failed to extract PDF"):
        ingest_material(corrupt_pdf)

    batch = ingest_materials([good_md, corrupt_pdf])
    assert batch["aggregate_stats"]["succeeded_count"] == 1
    assert batch["aggregate_stats"]["failed_count"] == 1
    assert batch["sources"][0]["source_name"] == "good.md"
    assert len(batch["failed_sources"]) == 1
    assert "corrupt.pdf" in batch["failed_sources"][0]["source_path"]
    assert "Failed to extract PDF" in batch["failed_sources"][0]["error"]


def test_ledger_helpers_reject_db_inside_vault_root_without_obsidian(tmp_path: Path):
    plain_vault = tmp_path / "plain_vault"
    plain_vault.mkdir()
    bad_db = plain_vault / "nested" / "ledger.sqlite3"

    with pytest.raises(ValueError, match="outside the Vault root"):
        record_ingestion(
            "v1",
            source_sha256="abc",
            source_name="a.md",
            tree="T",
            branch="B",
            db_path=bad_db,
            vault_root=plain_vault,
        )
    with pytest.raises(ValueError, match="outside the Vault root"):
        find_ledger_matches("v1", source_sha256="abc", db_path=bad_db, vault_root=plain_vault)
    with pytest.raises(ValueError, match="outside the Vault root"):
        list_ledger_records("v1", db_path=bad_db, vault_root=plain_vault)
