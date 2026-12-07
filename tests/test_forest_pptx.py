"""Unit and E2E CLI tests for KnowledgeRouter 0.5.0 native PPTX intake, media extraction, and slides blueprint."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import xml.sax.saxutils as saxutils
import zipfile
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import forest_intake  # noqa: E402
import forest_pptx  # noqa: E402
import forest_service  # noqa: E402
import knowledge_router  # noqa: E402
from registry import VaultRegistry  # noqa: E402

_NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_NS_P14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
_NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_NS_CP = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
_NS_DC = "http://purl.org/dc/elements/1.1/"

_REL_TYPE_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
_REL_TYPE_NOTES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
_REL_TYPE_IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
_REL_TYPE_CHART = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart"


def _xml_escape(text: str) -> str:
    return saxutils.escape(text, {'"': "&quot;", "'": "&apos;"})


def _make_paragraphs_xml(paragraphs: list[str | tuple[str, int]]) -> str:
    parts: list[str] = []
    for item in paragraphs:
        if isinstance(item, tuple):
            text, lvl = item
        else:
            text, lvl = item, 0
        ppr = f'<a:pPr lvl="{lvl}"/>' if lvl > 0 else ""
        parts.append(f"<a:p>{ppr}<a:r><a:t>{_xml_escape(text)}</a:t></a:r></a:p>")
    return "".join(parts)


def _make_shape_xml(
    shape_id: int,
    name: str,
    paragraphs: list[str | tuple[str, int]],
    *,
    ph_type: str | None = None,
) -> str:
    ph_xml = f'<p:ph type="{_xml_escape(ph_type)}"/>' if ph_type else ""
    return (
        "<p:sp>"
        "<p:nvSpPr>"
        f'<p:cNvPr id="{shape_id}" name="{_xml_escape(name)}"/>'
        "<p:cNvSpPr/>"
        f"<p:nvPr>{ph_xml}</p:nvPr>"
        "</p:nvSpPr>"
        "<p:spPr/>"
        f"<p:txBody><a:bodyPr/><a:lstStyle/>{_make_paragraphs_xml(paragraphs)}</p:txBody>"
        "</p:sp>"
    )


def _make_table_xml(rows: list[list[str]]) -> str:
    tr_xml: list[str] = []
    for row in rows:
        tc_xml = []
        for cell in row:
            tc_xml.append(
                "<a:tc>"
                f"<a:txBody><a:bodyPr/><a:lstStyle/>{_make_paragraphs_xml([cell])}</a:txBody>"
                "</a:tc>"
            )
        tr_xml.append(f"<a:tr h=\"370840\">{''.join(tc_xml)}</a:tr>")
    return (
        "<p:graphicFrame>"
        '<p:nvGraphicFramePr><p:cNvPr id="50" name="Table 1"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
        "<a:graphic><a:graphicData>"
        f"<a:tbl>{''.join(tr_xml)}</a:tbl>"
        "</a:graphicData></a:graphic>"
        "</p:graphicFrame>"
    )


def _make_pic_xml(shape_id: int, name: str, rel_id: str) -> str:
    return (
        "<p:pic>"
        "<p:nvPicPr>"
        f'<p:cNvPr id="{shape_id}" name="{_xml_escape(name)}"/>'
        "<p:cNvPicPr/><p:nvPr/>"
        "</p:nvPicPr>"
        f'<p:blipFill><a:blip r:embed="{_xml_escape(rel_id)}"/></p:blipFill>'
        "<p:spPr/>"
        "</p:pic>"
    )


def _build_test_pptx(
    slides: list[dict[str, Any]],
    *,
    core_title: str = "",
    author: str = "",
    sections: list[tuple[str, list[str]]] | None = None,
    extra_zip_entries: dict[str, bytes] | None = None,
) -> bytes:
    """Build a pure-Python valid OOXML `.pptx` archive in memory."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        if core_title or author:
            core_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<cp:coreProperties xmlns:cp="{_NS_CP}" xmlns:dc="{_NS_DC}">'
                f"<dc:title>{_xml_escape(core_title)}</dc:title>"
                f"<dc:creator>{_xml_escape(author)}</dc:creator>"
                "</cp:coreProperties>"
            )
            zf.writestr("docProps/core.xml", core_xml.encode("utf-8"))

        pres_sld_ids: list[str] = []
        pres_rels: list[str] = []
        notes_counter = 0
        chart_counter = 0

        for idx, spec in enumerate(slides, start=1):
            part_name = spec.get("part_name", f"ppt/slides/slide{idx}.xml")
            sld_id = str(spec.get("sld_id", 255 + idx))
            rid = f"rId{idx}"
            rel_target = part_name.removeprefix("ppt/")
            pres_sld_ids.append(f'<p:sldId id="{sld_id}" r:id="{rid}"/>')
            pres_rels.append(
                f'<Relationship Id="{rid}" Type="{_REL_TYPE_SLIDE}" Target="{_xml_escape(rel_target)}"/>'
            )

            slide_rels: list[str] = []
            rel_seq = 1
            shapes_xml: list[str] = []
            shape_id = 2

            if spec.get("title"):
                ph = spec.get("title_ph", "title")
                shapes_xml.append(_make_shape_xml(shape_id, "Title", [spec["title"]], ph_type=ph))
                shape_id += 1

            if spec.get("subtitle"):
                shapes_xml.append(
                    _make_shape_xml(shape_id, "Subtitle", [spec["subtitle"]], ph_type="subTitle")
                )
                shape_id += 1

            if spec.get("chrome_footer"):
                shapes_xml.append(
                    _make_shape_xml(shape_id, "Footer", [spec["chrome_footer"]], ph_type="ftr")
                )
                shape_id += 1
                shapes_xml.append(_make_shape_xml(shape_id, "SlideNum", [str(idx)], ph_type="sldNum"))
                shape_id += 1

            if spec.get("body_paragraphs"):
                shapes_xml.append(_make_shape_xml(shape_id, "Body", spec["body_paragraphs"]))
                shape_id += 1

            if spec.get("grouped_texts"):
                inner = []
                for gtext in spec["grouped_texts"]:
                    inner.append(_make_shape_xml(shape_id, "GroupedBox", [gtext]))
                    shape_id += 1
                shapes_xml.append(
                    "<p:grpSp>"
                    '<p:nvGrpSpPr><p:cNvPr id="90" name="Group 1"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                    "<p:grpSpPr/>"
                    f"{''.join(inner)}"
                    "</p:grpSp>"
                )

            if spec.get("table_rows"):
                shapes_xml.append(_make_table_xml(spec["table_rows"]))

            bg_xml = ""
            for img in spec.get("images", []):
                img_filename, img_bytes = img[0], img[1]
                is_bg = bool(img[2]) if len(img) > 2 else False
                img_rid = f"rIdImg{rel_seq}"
                rel_seq += 1
                media_path = f"ppt/media/{img_filename}"
                zf.writestr(media_path, img_bytes)
                slide_rels.append(
                    f'<Relationship Id="{img_rid}" Type="{_REL_TYPE_IMAGE}" Target="../media/{_xml_escape(img_filename)}"/>'
                )
                if is_bg:
                    bg_xml = f'<p:bg><p:bgPr><a:blipFill><a:blip r:embed="{img_rid}"/></a:blipFill></p:bgPr></p:bg>'
                else:
                    shapes_xml.append(_make_pic_xml(shape_id, img_filename, img_rid))
                    shape_id += 1

            if spec.get("chart_title"):
                chart_counter += 1
                chart_rid = f"rIdChart{rel_seq}"
                rel_seq += 1
                chart_file = f"chart{chart_counter}.xml"
                chart_xml = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    f'<c:chartSpace xmlns:c="{_NS_C}" xmlns:a="{_NS_A}">'
                    "<c:chart><c:title><c:tx><c:rich><a:bodyPr/><a:lstStyle/>"
                    f"<a:p><a:r><a:t>{_xml_escape(spec['chart_title'])}</a:t></a:r></a:p>"
                    "</c:rich></c:tx></c:title></c:chart></c:chartSpace>"
                )
                zf.writestr(f"ppt/charts/{chart_file}", chart_xml.encode("utf-8"))
                slide_rels.append(
                    f'<Relationship Id="{chart_rid}" Type="{_REL_TYPE_CHART}" Target="../charts/{chart_file}"/>'
                )

            if spec.get("speaker_notes") is not None:
                notes_counter += 1
                notes_rid = f"rIdNotes{rel_seq}"
                rel_seq += 1
                notes_file = f"notesSlide{notes_counter}.xml"
                notes_body = _make_shape_xml(2, "Notes Placeholder", [spec["speaker_notes"]], ph_type="body")
                notes_sldnum = _make_shape_xml(3, "Slide Number", [str(idx)], ph_type="sldNum")
                notes_xml = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    f'<p:notes xmlns:p="{_NS_P}" xmlns:a="{_NS_A}" xmlns:r="{_NS_R}">'
                    f"<p:cSld><p:spTree>{notes_body}{notes_sldnum}</p:spTree></p:cSld>"
                    "</p:notes>"
                )
                zf.writestr(f"ppt/notesSlides/{notes_file}", notes_xml.encode("utf-8"))
                slide_rels.append(
                    f'<Relationship Id="{notes_rid}" Type="{_REL_TYPE_NOTES}" Target="../notesSlides/{notes_file}"/>'
                )

            for extra_rel in spec.get("extra_rels", []):
                extra_rid = f"rIdExtra{rel_seq}"
                rel_seq += 1
                slide_rels.append(
                    f'<Relationship Id="{extra_rid}" Type="{_xml_escape(extra_rel["type"])}" '
                    f'Target="{_xml_escape(extra_rel["target"])}"/>'
                )

            if "raw_xml" in spec:
                slide_bytes = spec["raw_xml"]
            else:
                slide_xml = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    f'<p:sld xmlns:p="{_NS_P}" xmlns:a="{_NS_A}" xmlns:r="{_NS_R}">'
                    f"<p:cSld>{bg_xml}<p:spTree>{''.join(shapes_xml)}</p:spTree></p:cSld>"
                    "</p:sld>"
                )
                slide_bytes = slide_xml.encode("utf-8")
            zf.writestr(part_name, slide_bytes)

            if slide_rels:
                base_name = part_name.rsplit("/", 1)[-1]
                rels_xml = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    f'<Relationships xmlns="{_NS_REL}">{"".join(slide_rels)}</Relationships>'
                )
                zf.writestr(f"ppt/slides/_rels/{base_name}.rels", rels_xml.encode("utf-8"))

        ext_lst_xml = ""
        if sections:
            sec_blocks: list[str] = []
            for sec_name, sec_sld_ids in sections:
                refs = "".join(f'<p14:sldId id="{sid}"/>' for sid in sec_sld_ids)
                sec_blocks.append(
                    f'<p14:section name="{_xml_escape(sec_name)}"><p14:sldIdLst>{refs}</p14:sldIdLst></p14:section>'
                )
            ext_lst_xml = (
                "<p:extLst><p:ext uri=\"{521415D9-36F7-43E2-AB2F-B90AF26B5E84}\">"
                f'<p14:sectionLst xmlns:p14="{_NS_P14}">{"".join(sec_blocks)}</p14:sectionLst>'
                "</p:ext></p:extLst>"
            )

        pres_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<p:presentation xmlns:p="{_NS_P}" xmlns:r="{_NS_R}">'
            f"<p:sldIdLst>{''.join(pres_sld_ids)}</p:sldIdLst>"
            f"{ext_lst_xml}"
            "</p:presentation>"
        )
        zf.writestr("ppt/presentation.xml", pres_xml.encode("utf-8"))
        pres_rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="{_NS_REL}">{"".join(pres_rels)}</Relationships>'
        )
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels_xml.encode("utf-8"))

        if extra_zip_entries:
            for entry_name, entry_bytes in extra_zip_entries.items():
                zf.writestr(entry_name, entry_bytes)

    return buf.getvalue()


def _make_fake_png(size_bytes: int, tag: bytes = b"A") -> bytes:
    header = b"\x89PNG\r\n\x1a\n"
    if size_bytes <= len(header):
        return header[:size_bytes]
    pad_len = size_bytes - len(header)
    return header + (tag * ((pad_len // len(tag)) + 1))[:pad_len]


def _make_fake_jpg(size_bytes: int, tag: bytes = b"J") -> bytes:
    header = b"\xff\xd8\xff\xe0"
    footer = b"\xff\xd9"
    body_len = max(0, size_bytes - len(header) - len(footer))
    return header + (tag * ((body_len // len(tag)) + 1))[:body_len] + footer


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
def pptx_vault_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Create an attached Forest vault with ML_Systems and protected Biography trees."""
    state_root = tmp_path / "state"
    monkeypatch.setenv("KNOWLEDGE_ROUTER_STATE_ROOT", str(state_root))

    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    area = vault / "200_Area"
    ml = area / "ML_Systems"
    ml.mkdir(parents=True)
    bio = area / "Biography"
    bio.mkdir(parents=True)

    (ml / "KV_Cache.md").write_text(
        "---\n"
        "type: branch\n"
        'title: "KV Cache 推理优化"\n'
        'tags: ["llm", "inference"]\n'
        "---\n\n"
        "# KV Cache 推理优化\n\n"
        "## 显存管理\n\n"
        "### PagedAttention 显存分页\n\n"
        "![[200_Area/ML_Systems/_资料/paged_arch.png]]\n\n"
        "传统连续预分配会浪费超过六成显存空间，导致高并发推理吞吐量受限。\n\n"
        "PagedAttention 将 KV Cache 切分为固定大小的物理块，按需映射逻辑块表，显著提升吞吐。\n\n"
        "原始论文图见 [[200_Area/ML_Systems/_资料/vllm_paper.pdf|论文原图]] 与 ![对比图](charts/throughput.png)。\n\n"
        "### Prefill 与 Decode 算力分化\n\n"
        "Prefill 阶段并行计算整个提示词矩阵，瓶颈在 GPU 算力利用率。Decode 阶段逐 Token 读取权重与缓存，瓶颈完全落在显存带宽。理解两阶段差异是做 PD 分离调度的前提。\n",
        encoding="utf-8",
    )

    registry = VaultRegistry(state_root)
    config = registry.attach(vault, name="demo", write_policy="append-create")
    return registry, config, vault, state_root


# ---------------------------------------------------------------------------
# 1. Native PPTX Parser Unit Tests
# ---------------------------------------------------------------------------


def test_parser_slide_order_sections_core_roles_tables_groups_notes_and_continuations():
    diagram_png = _make_fake_png(5200, b"D")
    chart_png = _make_fake_png(4800, b"C")

    # Intentionally out-of-order archive filenames (slide10 before slide2, slide9 before slide3)
    raw = _build_test_pptx(
        [
            {
                "part_name": "ppt/slides/slide10.xml",
                "sld_id": "256",
                "title": "大模型推理系统架构",
                "title_ph": "ctrTitle",
                "subtitle": "从 KV Cache 到 PD 分离",
                "chrome_footer": "Confidential 2026",
            },
            {
                "part_name": "ppt/slides/slide2.xml",
                "sld_id": "257",
                "title": "目录 Agenda",
                "body_paragraphs": ["1. 背景", "2. 核心机制"],
            },
            {
                "part_name": "ppt/slides/slide9.xml",
                "sld_id": "258",
                "title": "一、核心机制与优化",
            },
            {
                "part_name": "ppt/slides/slide3.xml",
                "sld_id": "259",
                "title": "PagedAttention 显存分页机制",
                "body_paragraphs": [
                    "将连续显存拆分为固定大小 Block",
                    ("支持多请求共享系统提示词前缀", 1),
                ],
                "grouped_texts": ["分组组件：Block Table 逻辑到物理页表映射"],
                "table_rows": [
                    ["方案", "显存浪费率", "吞吐提升"],
                    ["传统连续分配", "60%+", "1.0x"],
                    ["PagedAttention", "<4%", "2.4x"],
                ],
                "speaker_notes": "这一页先强调连续预分配为什么浪费显存，再引出页表映射。",
                "images": [("arch_s4.png", diagram_png, False)],
            },
            {
                "part_name": "ppt/slides/slide4.xml",
                "sld_id": "260",
                "title": "PagedAttention 显存分页机制 (续)",
                "body_paragraphs": [
                    "写时复制（Copy-on-Write）让 Beam Search 仅在分叉时复制单个物理块，大幅降低峰值显存。"
                ],
            },
            {
                "part_name": "ppt/slides/slide5.xml",
                "sld_id": "261",
                "title": "PagedAttention 显存分页机制",
                "body_paragraphs": [
                    "在并发请求抢占场景下，采用换出（Swap）与重计算（Recompute）两套恢复策略保障尾延迟。"
                ],
            },
            {
                "part_name": "ppt/slides/slide6.xml",
                "sld_id": "262",
                "title": "端到端推理流水线总览图",
                "images": [("pipeline_overview.png", chart_png, False)],
                "chart_title": "TTFT vs TPOT",
            },
            {
                "part_name": "ppt/slides/slide7.xml",
                "sld_id": "263",
                "title": "Thank You & Q&A",
                "body_paragraphs": ["欢迎交流"],
            },
        ],
        core_title="LLM Serving Architecture Deck",
        author="Alice Architect",
        sections=[
            ("开场与概览", ["256", "257"]),
            ("核心机制", ["258", "259", "260", "261", "262"]),
            ("收尾", ["263"]),
        ],
    )

    parsed = forest_pptx.parse_pptx_slides(raw, fallback_title="fallback")
    assert parsed["parser"] == "pptx_native_xml"
    assert parsed["title"] == "LLM Serving Architecture Deck"
    assert parsed["author"] == "Alice Architect"
    assert parsed["warnings"] == []

    slides = parsed["slides"]
    assert len(slides) == 8

    # Strict p:sldIdLst ordering (NOT numeric slideN.xml order!)
    assert [s["archive_path"] for s in slides[:4]] == [
        "ppt/slides/slide10.xml",
        "ppt/slides/slide2.xml",
        "ppt/slides/slide9.xml",
        "ppt/slides/slide3.xml",
    ]
    assert [s["slide_no"] for s in slides] == [1, 2, 3, 4, 5, 6, 7, 8]

    # Native sections preserved
    assert slides[0]["section"] == "开场与概览"
    assert slides[3]["section"] == "核心机制"
    assert slides[7]["section"] == "收尾"

    # All 5 roles accurately classified
    assert [s["role"] for s in slides] == [
        "title_cover",
        "boilerplate",
        "section_divider",
        "content",
        "content",
        "content",
        "visual_heavy",
        "boilerplate",
    ]

    # Chrome footer & slide number placeholder excluded from cover body
    assert "Confidential" not in slides[0]["body"]
    assert slides[0]["subtitle"] == "从 KV Cache 到 PD 分离"

    # Slide 4: table, grouped shape, indented bullet, notes (excluding sldNum), image
    s4 = slides[3]
    assert "  支持多请求共享系统提示词前缀" in s4["body"]
    assert "分组组件：Block Table 逻辑到物理页表映射" in s4["body"]
    assert len(s4["tables"]) == 1
    assert "| 方案 | 显存浪费率 | 吞吐提升 |" in s4["tables"][0]
    assert "| PagedAttention | <4% | 2.4x |" in s4["tables"][0]
    assert s4["speaker_notes"] == "这一页先强调连续预分配为什么浪费显存，再引出页表映射。"
    assert s4["image_count"] == 1
    assert s4["images"][0]["archive_path"] == "ppt/media/arch_s4.png"

    # Continuation detection: both explicit `(续)` and repeated normalized title
    assert slides[3]["continuation_of_slide"] is None
    assert slides[4]["continuation_of_slide"] == 4
    assert slides[5]["continuation_of_slide"] == 5

    # Visual-heavy slide with chart title
    s7 = slides[6]
    assert s7["role"] == "visual_heavy"
    assert s7["image_count"] == 1
    assert s7["chart_count"] == 1
    assert s7["chart_titles"] == ["TTFT vs TPOT"]

    # Summary & units
    summary = parsed["slide_summary"]
    assert summary["total_slides"] == 8
    assert summary["has_native_sections"] is True
    assert summary["with_speaker_notes"] == 1
    assert summary["visual_heavy_slides"] == [7]
    assert summary["continuation_slides"] == [5, 6]
    assert summary["total_images"] == 2
    assert summary["total_charts"] == 1
    assert summary["role_counts"] == {
        "title_cover": 1,
        "boilerplate": 2,
        "section_divider": 1,
        "visual_heavy": 1,
        "content": 3,
    }

    assert all(u["locator_start"].startswith("pptx:slide:") for u in parsed["units"])
    assert any("[Speaker Notes]" in u["text"] for u in parsed["units"])
    assert any(item["heading"] == "核心机制" for item in parsed["outline"])


def test_parser_security_xxe_zip_bomb_traversal_and_bad_zip():
    # 1. XXE DOCTYPE in slide XML -> fail closed
    xxe_slide = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree/></p:cSld></p:sld>'
    )
    xxe_raw = _build_test_pptx([{"raw_xml": xxe_slide}])
    with pytest.raises(ValueError, match="DOCTYPE"):
        forest_pptx.parse_pptx_slides(xxe_raw)

    # 2. Zip-bomb entry count limit (> MAX_PPTX_ENTRIES) -> fail closed
    extra_entries = {f"ppt/junk/e{i}.txt": b"x" for i in range(forest_pptx.MAX_PPTX_ENTRIES + 2)}
    bomb_raw = _build_test_pptx([{"title": "Tiny"}], extra_zip_entries=extra_entries)
    with pytest.raises(ValueError, match="entry safety limit"):
        forest_pptx.parse_pptx_slides(bomb_raw)

    # 3. `../` relationship traversal -> rejected with warning, never resolved
    traversal_raw = _build_test_pptx(
        [
            {
                "title": "Traversal Test",
                "body_paragraphs": ["Regular content paragraph for security test."],
                "extra_rels": [
                    {"type": _REL_TYPE_IMAGE, "target": "../../../etc/passwd"},
                    {"type": _REL_TYPE_NOTES, "target": "../../secret.xml"},
                ],
            }
        ]
    )
    parsed_trav = forest_pptx.parse_pptx_slides(traversal_raw)
    assert parsed_trav["slides"][0]["image_count"] == 0
    assert parsed_trav["slides"][0]["speaker_notes"] == ""
    assert len(parsed_trav["warnings"]) >= 2
    assert any("Rejected unsafe relationship target" in w for w in parsed_trav["warnings"])

    # 4. BadZipFile -> clean ValueError
    with pytest.raises(ValueError, match="Invalid PPTX archive"):
        forest_pptx.parse_pptx_slides(b"not-a-valid-zip-archive")


def test_ingest_pptx_error_fallback_and_non_pptx_schema_compat(tmp_path: Path, monkeypatch):
    # Corrupt .pptx without --officecli -> clean unavailable bundle
    broken = tmp_path / "broken.pptx"
    broken.write_bytes(b"corrupt-pptx-payload")
    bundle_broken = forest_intake.ingest_material(broken)
    assert bundle_broken["parser"] == "unavailable"
    assert bundle_broken["chunks"] == []
    assert bundle_broken["slides"] is None
    assert bundle_broken["slide_summary"] is None
    assert any("Native PPTX parsing failed" in w for w in bundle_broken["warnings"])

    # Corrupt .pptx WITH explicit officecli path -> falls back cleanly
    monkeypatch.setattr(
        forest_intake,
        "_research_parse_document",
        lambda *_args, **_kwargs: {
            "title": "Recovered Deck",
            "parser": "officecli",
            "units": [{"locator": "slide/1", "text": "Fallback extracted slide text."}],
            "warnings": [],
        },
    )
    bundle_fb = forest_intake.ingest_material(broken, officecli="/usr/local/bin/officecli")
    assert bundle_fb["parser"] == "officecli"
    assert bundle_fb["title_hint"] == "Recovered Deck"
    assert bundle_fb["chunks"][0]["text"] == "Fallback extracted slide text."
    assert any("fell back to officecli" in w for w in bundle_fb["warnings"])

    # Non-PPTX file schema remains 100% unchanged (no `slides` / `slide_summary` keys)
    md_file = tmp_path / "plain.md"
    md_file.write_text("# Note\n\nSimple paragraph.\n", encoding="utf-8")
    bundle_md = forest_intake.ingest_material(md_file)
    assert "slides" not in bundle_md
    assert "slide_summary" not in bundle_md


# ---------------------------------------------------------------------------
# 2. Phase 2 Media Extractor Unit & CLI Tests
# ---------------------------------------------------------------------------


def test_extract_media_preview_extract_dedup_min_bytes_and_fail_closed(
    pptx_vault_env, tmp_path: Path, monkeypatch, capsys
):
    registry, config, vault, _ = pptx_vault_env

    tiny_icon = _make_fake_png(256, b"I")
    arch_png = _make_fake_png(6000, b"P")
    perf_jpg = _make_fake_jpg(5500, b"J")

    deck_path = tmp_path / "Serving_Deck.pptx"
    deck_bytes = _build_test_pptx(
        [
            {"title": "封面", "images": [("icon_logo.png", tiny_icon, False)]},
            {"title": "架构图", "images": [("system_arch.png", arch_png, False)]},
            {"title": "性能对比", "images": [("perf_chart.jpg", perf_jpg, False)]},
        ],
        core_title="Serving Deck",
    )
    deck_path.write_bytes(deck_bytes)
    orig_sha = hashlib.sha256(deck_bytes).hexdigest()

    assets_dir = vault / "200_Area" / "ML_Systems" / "_资料"

    # 1. --preview writes zero files
    rc, out, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "extract-media",
            str(deck_path),
            "--tree",
            "ML_Systems",
            "--vault",
            config.name,
            "--preview",
            "--json",
        ],
    )
    assert rc == 0, err
    prev = json.loads(out)
    assert prev["preview"] is True
    assert prev["counts"]["preview"] == 2
    assert prev["counts"]["extracted"] == 0
    assert prev["counts"]["skipped"] == 1
    assert prev["skipped"][0]["reason"] == "below_min_bytes"
    assert not assets_dir.exists()

    # 2. Actual extraction writes via SecureParent, returns valid wikilink/embed, leaves source untouched
    rc, out, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "extract-media",
            str(deck_path),
            "--tree",
            "ML_Systems",
            "--subdir",
            "slides",
            "--vault",
            config.name,
            "--json",
        ],
    )
    assert rc == 0, err
    ext_res = json.loads(out)
    assert ext_res["counts"]["extracted"] == 2
    assert ext_res["counts"]["skipped"] == 1
    assert ext_res["source_untouched"] is True
    for item in ext_res["extracted"]:
        assert item["status"] == "extracted"
        rel = item["relative_path"]
        assert rel.startswith("200_Area/ML_Systems/_资料/slides/")
        assert item["wikilink"] == f"[[{rel}]]"
        assert item["embed"] == f"![[{rel}]]"
        assert (vault / rel).is_file()
    assert hashlib.sha256(deck_path.read_bytes()).hexdigest() == orig_sha

    # 3. Second run deduplicates via SHA-256 (`dedup_existing`)
    rc, out, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "extract-media",
            str(deck_path),
            "--tree",
            "ML_Systems",
            "--vault",
            config.name,
            "--json",
        ],
    )
    assert rc == 0, err
    dedup_res = json.loads(out)
    assert dedup_res["counts"]["extracted"] == 0
    assert dedup_res["counts"]["dedup_existing"] == 2
    assert all(item["status"] == "dedup_existing" for item in dedup_res["extracted"])

    # 4. --min-bytes 0 keeps tiny icon on slide 1
    rc, out, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "extract-media",
            str(deck_path),
            "--tree",
            "ML_Systems",
            "--slide",
            "1",
            "--min-bytes",
            "0",
            "--vault",
            config.name,
            "--json",
        ],
    )
    assert rc == 0, err
    tiny_res = json.loads(out)
    assert tiny_res["counts"]["extracted"] == 1
    assert tiny_res["extracted"][0]["slide_no"] == 1
    assert tiny_res["extracted"][0]["size_bytes"] == 256

    # 4b. Text mode output for extract-media (dedup run)
    rc, text_out, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "extract-media",
            str(deck_path),
            "--tree",
            "ML_Systems",
            "--slide",
            "2",
            "--vault",
            config.name,
        ],
    )
    assert rc == 0, err
    assert "[dedup_existing] S02 ->" in text_out
    assert "![[200_Area/ML_Systems/_资料/" in text_out

    # 5. Excluded tree (`Biography`) fails closed
    with pytest.raises(ValueError, match="Unsafe or reserved tree name"):
        forest_service.extract_pptx_media_for_vault(
            registry, config, deck_path, "Biography"
        )

    # 6. Invalid slide number (--slide 99) fails closed
    with pytest.raises(ValueError, match="out of range"):
        forest_service.extract_pptx_media_for_vault(
            registry, config, deck_path, "ML_Systems", slides=(99,)
        )

    # 7. Read-only vault blocks non-preview write, permits --preview
    registry.attach(config.root_path, name=config.name, write_policy="off")
    with pytest.raises(PermissionError, match="read-only"):
        forest_service.extract_pptx_media_for_vault(
            registry, config.id, deck_path, "ML_Systems", slides=(2,), preview=False
        )
    ro_preview = forest_service.extract_pptx_media_for_vault(
        registry, config.id, deck_path, "ML_Systems", slides=(2,), preview=True
    )
    assert ro_preview["preview"] is True
    assert hashlib.sha256(deck_path.read_bytes()).hexdigest() == orig_sha


# ---------------------------------------------------------------------------
# 3. E2E CLI Tests: ingest, ledger record, assemble --format slides, lazy import
# ---------------------------------------------------------------------------


def test_e2e_cli_ingest_ledger_and_assemble_slides(
    pptx_vault_env, tmp_path: Path, monkeypatch, capsys
):
    _, config, vault, _ = pptx_vault_env

    diagram = _make_fake_png(5120, b"E")
    deck = tmp_path / "KV_Serving_Talk.pptx"
    deck.write_bytes(
        _build_test_pptx(
            [
                {"title": "KV Cache 工程实践", "title_ph": "ctrTitle", "subtitle": "2026 技术分享"},
                {"title": "一、分页显存管理"},
                {
                    "title": "PagedAttention 原理",
                    "body_paragraphs": ["分页机制消除连续预分配碎片并提升并发吞吐。"],
                    "table_rows": [["指标", "数值"], ["显存利用率", "96%"]],
                    "speaker_notes": "这里结合线上压测数据说明显存利用率如何从四成提升到九成六。",
                    "images": [("paged_diagram.png", diagram, False)],
                },
                {
                    "title": "PagedAttention 原理 (续)",
                    "body_paragraphs": ["进一步介绍跨请求共享前缀与写时复制机制。"],
                },
                {
                    "title": "线上集群拓扑图",
                    "images": [("cluster_topology.png", _make_fake_png(5300, b"T"), False)],
                },
            ],
            core_title="KV Cache 工程实践",
            author="Speaker",
        )
    )

    # 1. `kr forest ingest <deck.pptx> --vault <name> --json` (zero officecli required!)
    rc, out_json, err = _run_cli(
        monkeypatch,
        capsys,
        ["forest", "ingest", str(deck), "--vault", config.name, "--json"],
    )
    assert rc == 0, err
    ing = json.loads(out_json)
    assert ing["parser"] == "pptx_native_xml"
    assert ing["title_hint"] == "KV Cache 工程实践"
    assert len(ing["slides"]) == 5
    assert ing["slide_summary"]["total_slides"] == 5
    assert ing["slide_summary"]["visual_heavy_slides"] == [5]
    assert ing["slide_summary"]["continuation_slides"] == [4]
    assert ing["chunks"][0]["locator_start"] == "pptx:slide:1"

    # 2. `kr forest ingest <deck.pptx> --vault <name>` human text mode
    rc, out_txt, err = _run_cli(
        monkeypatch,
        capsys,
        ["forest", "ingest", str(deck), "--vault", config.name],
    )
    assert rc == 0, err
    assert "Slide S01 [title_cover]" in out_txt
    assert "Slide S02 [section_divider]" in out_txt
    assert "Slide S03 [content | notes | 1 img | 1 tbl]" in out_txt
    assert "Visual-heavy slides" in out_txt
    assert "S05" in out_txt
    assert "Continuation slides" in out_txt
    assert "S04" in out_txt

    # 3. `kr forest ledger record` with `pptx:slide:3` locator
    rc, ledger_out, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "ledger",
            "record",
            "--vault",
            config.name,
            "--tree",
            "ML_Systems",
            "--branch",
            "KV_Cache",
            "--source",
            str(deck),
            "--locator",
            "pptx:slide:3",
            "--json",
        ],
    )
    assert rc == 0, err
    rec = json.loads(ledger_out)["record"]
    assert rec["tree"] == "ML_Systems"
    assert rec["branch"] == "KV_Cache"
    assert rec["locators"] == ["pptx:slide:3"]

    # 4. `kr forest assemble --format slides` (text Markdown blueprint AND --json, never persists!)
    before_files = sorted(p.relative_to(vault).as_posix() for p in vault.rglob("*") if p.is_file())
    leaf1 = "ML_Systems/KV_Cache#PagedAttention 显存分页"
    leaf2 = "ML_Systems/KV_Cache#Prefill 与 Decode 算力分化"

    rc, slides_md, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "assemble",
            "--vault",
            config.name,
            "--leaf",
            leaf1,
            "--leaf",
            leaf2,
            "--format",
            "slides",
        ],
    )
    assert rc == 0, err
    assert "# Slide Deck Blueprint (2 slides · ~" in slides_md
    assert "---" in slides_md
    assert "## Slide 1: PagedAttention 显存分页" in slides_md
    assert "## Slide 2: Prefill 与 Decode 算力分化" in slides_md
    assert "**页内要点参考**" in slides_md
    assert "**视觉素材（_资料/图链）**" in slides_md
    assert "**Speaker Notes（演讲逐字稿）**" in slides_md
    assert "![[200_Area/ML_Systems/_资料/paged_arch.png]]" in slides_md

    rc, slides_json_out, err = _run_cli(
        monkeypatch,
        capsys,
        [
            "forest",
            "assemble",
            "--vault",
            config.name,
            "--leaf",
            leaf1,
            "--leaf",
            leaf2,
            "--format",
            "slides",
            "--json",
        ],
    )
    assert rc == 0, err
    payload = json.loads(slides_json_out)
    assert payload["ephemeral"] is True
    assert payload["persisted"] is False
    assert payload["output_format"] == "slides"
    assert len(payload["slides"]) == 2
    assert "rendered_slides_markdown" in payload

    slide1, slide2 = payload["slides"]
    assert slide1["slide_no"] == 1
    assert slide1["action_title"] == "PagedAttention 显存分页"
    assert slide1["section"] == "显存管理"
    assert slide1["leaf_id"] == leaf1
    assert slide1["visual_assets"] == [
        "![[200_Area/ML_Systems/_资料/paged_arch.png]]",
        "[[200_Area/ML_Systems/_资料/vllm_paper.pdf|论文原图]]",
        "![对比图](charts/throughput.png)",
    ]
    assert 1 <= len(slide1["key_points_hint"]) <= 4
    assert all(len(cue) <= 90 for cue in slide1["key_points_hint"])
    assert "![[" not in slide1["speaker_notes"]
    assert "传统连续预分配" in slide1["speaker_notes"]

    assert slide2["slide_no"] == 2
    assert slide2["visual_assets"] == []
    assert 2 <= len(slide2["key_points_hint"]) <= 4
    assert all(len(cue) <= 90 for cue in slide2["key_points_hint"])

    # Ephemeral guarantee: vault files strictly unchanged
    after_files = sorted(p.relative_to(vault).as_posix() for p in vault.rglob("*") if p.is_file())
    assert after_files == before_files


def test_lazy_import_forest_pptx_not_loaded_on_cli_startup():
    code = (
        "import json, sys\n"
        f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
        "import knowledge_router\n"
        "after_import = 'forest_pptx' in sys.modules\n"
        "knowledge_router._parser()\n"
        "after_parser = 'forest_pptx' in sys.modules\n"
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
    assert data["after_import"] is False
    assert data["after_parser"] is False



def test_pptx_zip_bomb_cumulative_xml_and_media_budgets_plus_batch_ingest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA regressions: spoofed ZipInfo.file_size, cumulative XML budget on charts,
    cumulative media extraction budget, and directory batch ingest with .pptx + .md.
    """

    # 1. Spoofed ZipInfo.file_size in _read_zip_member_bounded
    class _SpoofedZip:
        def getinfo(self, name: str) -> zipfile.ZipInfo:
            zi = zipfile.ZipInfo(name)
            zi.file_size = 10  # spoof declared uncompressed size far below cap
            return zi

        def open(self, info: zipfile.ZipInfo, mode: str = "r") -> io.BytesIO:
            return io.BytesIO(b"A" * 4096)

    with pytest.raises(forest_pptx._PptxSecurityError, match="safety limit"):
        forest_pptx._read_zip_member_bounded(_SpoofedZip(), "payload.bin", max_bytes=512)  # type: ignore[arg-type]

    # 2. Cumulative XML budget exhaustion right at chart1.xml must fail closed (not be swallowed)
    raw_chart_deck = _build_test_pptx(
        [
            {
                "title": "Chart Slide",
                "body_paragraphs": ["Revenue comparison across regions"],
                "chart_title": "Q4 Chart",
            }
        ]
    )
    with zipfile.ZipFile(io.BytesIO(raw_chart_deck), "r") as zf:
        pre_chart_xml_bytes = sum(
            len(zf.read(name))
            for name in (
                "docProps/core.xml",
                "ppt/presentation.xml",
                "ppt/_rels/presentation.xml.rels",
                "ppt/slides/slide1.xml",
                "ppt/slides/_rels/slide1.xml.rels",
            )
            if name in zf.namelist()
        )
    monkeypatch.setattr(forest_pptx, "MAX_PPTX_XML_BYTES", pre_chart_xml_bytes)
    with pytest.raises(forest_pptx._PptxSecurityError, match="cumulative uncompressed XML"):
        forest_pptx.parse_pptx_slides(raw_chart_deck)
    monkeypatch.undo()

    # 3. Cumulative media extraction byte cap prevents multi-entry disk fill
    vault_root = tmp_path / "vault"
    (vault_root / "200_Area" / "Tech").mkdir(parents=True)
    multi_img_deck = tmp_path / "multi_img.pptx"
    multi_img_deck.write_bytes(
        _build_test_pptx(
            [
                {
                    "title": "Images 1",
                    "body_paragraphs": ["Diagram A"],
                    "images": [("img1.png", b"\x89PNG\r\n\x1a\n" + b"1" * 6000)],
                },
                {
                    "title": "Images 2",
                    "body_paragraphs": ["Diagram B"],
                    "images": [("img2.png", b"\x89PNG\r\n\x1a\n" + b"2" * 6000)],
                },
            ]
        )
    )
    monkeypatch.setattr(forest_pptx, "MAX_MEDIA_EXTRACT_TOTAL_BYTES", 9000)
    with pytest.raises(forest_pptx._PptxSecurityError, match="cumulative media"):
        forest_pptx.extract_pptx_slide_media(
            multi_img_deck, vault_root, "Tech", min_bytes=0, preview=False
        )
    monkeypatch.undo()

    # 4. Batch ingest_materials on a mixed directory (.pptx + .md)
    mixed_dir = tmp_path / "mixed_batch"
    mixed_dir.mkdir()
    (mixed_dir / "slides.pptx").write_bytes(
        _build_test_pptx(
            [
                {
                    "title": "CCUS Storage Monitoring",
                    "body_paragraphs": [
                        "4D seismic tracks CO2 plume migration in saline aquifers."
                    ],
                    "speaker_notes": "Key speaker note on MMV verification.",
                }
            ]
        )
    )
    (mixed_dir / "notes.md").write_text(
        "# CCUS Notes\n\nCO2 plume monitoring uses 4D seismic and DAS sensors.\n",
        encoding="utf-8",
    )
    batch = forest_intake.ingest_materials([mixed_dir])
    assert batch["aggregate_stats"]["succeeded_count"] == 2
    by_name = {item["source_name"]: item for item in batch["sources"]}
    assert by_name["slides.pptx"]["parser"] == "pptx_native_xml"
    assert by_name["slides.pptx"]["slide_summary"]["total_slides"] == 1
    assert by_name["slides.pptx"]["slide_summary"]["with_speaker_notes"] == 1
    assert by_name["notes.md"]["parser"] == "markdown"
