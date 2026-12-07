"""Stdlib-only native OOXML PPTX slide parser and secure Phase-2 slide media extractor.

Python 3.11+, zero external dependencies. Designed for race-resistant, fail-closed
extraction of PowerPoint decks (`.pptx`) with slide order fidelity, PowerPoint native
sections, tables, grouped shapes, speaker notes, role triage, continuation detection,
and SHA-256 deduplicated archival of selected slide images into `200_Area/<Tree>/_资料/`.
"""

from __future__ import annotations

import hashlib
import io
import os
import posixpath
import re
import stat
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from forest_parser import (
    EXCLUDED_TREE_DIRS_FOLDED,
    FOREST_ROOT_DIR,
    validate_tree_name,
)
from secure_io import (
    SecureParent,
    ensure_directory_tree,
    is_link_or_reparse,
    is_reparse,
    is_unsafe_link_or_reparse,
    secure_read_source_bytes,
    write_all,
)

# ---------------------------------------------------------------------------
# Guardrail Constants
# ---------------------------------------------------------------------------

MAX_PPTX_ENTRIES = 2000
MAX_PPTX_XML_BYTES = 50 * 1024 * 1024
MAX_MEDIA_EXTRACT_BYTES = 50 * 1024 * 1024
MAX_MEDIA_EXTRACT_TOTAL_BYTES = 100 * 1024 * 1024
MAX_PPTX_FILE_BYTES = 100 * 1024 * 1024
DEFAULT_MIN_MEDIA_BYTES = 4096


class _PptxSecurityError(ValueError):
    """Fail-closed security or resource-limit violation inside a PPTX archive."""

FOREST_ASSETS_DIR = "_资料"
SAFE_IMAGE_EXTENSIONS = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".svg"}
)

_CHUNK_READ_SIZE = 64 * 1024

# OOXML Namespaces
_NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_NS_P14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
_NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_DC = "http://purl.org/dc/elements/1.1/"
_NS_MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"

_CHROME_PLACEHOLDER_TYPES = frozenset({"ftr", "dt", "sldNum", "hdr"})
_TITLE_PLACEHOLDER_TYPES = frozenset({"title", "ctrTitle"})
_SUBTITLE_PLACEHOLDER_TYPES = frozenset({"subTitle"})
_NOTES_IGNORED_PLACEHOLDER_TYPES = frozenset({"sldNum", "sldImg", "hdr", "ftr", "dt"})

_FORBIDDEN_XML_DECL_RE = re.compile(rb"<!\s*(?:doctype|entity)\b", re.IGNORECASE)
_SLIDE_PART_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$", re.IGNORECASE)
_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][\w+.-]*://")
_EXTERNAL_PREFIXES = ("http://", "https://", "ftp://", "file:", "mailto:", "//")
_INVALID_SEGMENT_CHARS = set('<>:"/\\|?*')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

# Boilerplate title detection (English word-boundary + CJK exact/substring)
_BOILERPLATE_EN_RE = re.compile(
    r"(?:^|\b)(?:agenda|table\s+of\s+contents|contents|thank\s+you|thanks|"
    r"q\s*&\s*a|disclaimer|contact\s+us)(?:\b|$)",
    re.IGNORECASE,
)
_BOILERPLATE_CJK_TERMS = (
    "目录",
    "议程",
    "谢谢",
    "感谢",
    "致谢",
    "联系我们",
    "免责声明",
)

# Continuation title detection & normalization
_CONTINUATION_SUFFIX_RE = re.compile(
    r"(?:\s*[\(（]\s*(?:续|cont\.?|continued|(?:[2-9]|[1-9]\d+)\s*/\s*\d+)\s*[\)）]"
    r"|\s+续|\s*[-–—]\s*(?:续|cont\.?|continued))\s*$",
    re.IGNORECASE,
)
_BARE_CONTINUATION_CJK_RE = re.compile(r"(?<=[\u4e00-\u9fffA-Za-z0-9])续$")
_NORM_STRIP_SUFFIX_RE = re.compile(
    r"(?:\s*[\(（]\s*(?:续|cont\.?|continued|\d+\s*/\s*\d+)\s*[\)）]"
    r"|\s*[-–—]\s*(?:续|cont\.?|continued)"
    r"|\s*续)\s*$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Security & XML Helpers
# ---------------------------------------------------------------------------


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _safe_parse_xml(raw: bytes) -> ET.Element:
    """Parse XML bytes fail-closed, rejecting DOCTYPE and ENTITY declarations."""
    probe = raw.replace(b"\x00", b"") if b"\x00" in raw else raw
    if _FORBIDDEN_XML_DECL_RE.search(probe):
        raise _PptxSecurityError(
            "Unsafe XML rejected: DOCTYPE and ENTITY declarations are not allowed"
        )
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed OOXML XML content: {exc}") from exc


def _resolve_zip_target(
    base_part: str,
    rel_target: str,
    *,
    target_mode: str | None = None,
) -> str | None:
    """Resolve an OOXML relationship target inside the archive, rejecting traversal/URLs."""
    if target_mode and target_mode.strip().casefold() == "external":
        return None
    if not isinstance(rel_target, str):
        return None
    target = rel_target.strip()
    if not target:
        return None
    if any(ord(ch) < 32 for ch in target):
        return None
    if "\\" in target or "://" in target or ":" in target:
        return None
    lowered = target.casefold()
    if lowered.startswith(_EXTERNAL_PREFIXES):
        return None

    if target.startswith("/"):
        # OPC package-rooted path: allow only known package subtrees without `..`.
        segments = [seg for seg in target.split("/") if seg]
        if not segments or any(seg in {".", ".."} for seg in segments):
            return None
        normalized = posixpath.normpath("/".join(segments))
        if not normalized.startswith(("ppt/", "docProps/")):
            return None
    else:
        base_dir = posixpath.dirname(base_part.lstrip("/"))
        joined = posixpath.join(base_dir, target) if base_dir else target
        normalized = posixpath.normpath(joined)

    if (
        not normalized
        or normalized in {".", ".."}
        or normalized.startswith("../")
        or normalized.startswith("/")
    ):
        return None

    clean_base = base_part.lstrip("/")
    if clean_base.startswith("ppt/") and not normalized.startswith("ppt/"):
        return None
    return normalized


def _read_zip_member_bounded(
    zf: zipfile.ZipFile, member_name: str, *, max_bytes: int
) -> bytes:
    """Read a ZIP member incrementally, aborting if decompressed size exceeds `max_bytes`."""
    info = zf.getinfo(member_name)
    if info.file_size > max_bytes:
        raise _PptxSecurityError(
            f"Archive entry {member_name!r} exceeds {max_bytes} byte safety limit "
            f"(declared {info.file_size} bytes)"
        )
    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as stream:
        while True:
            to_read = min(_CHUNK_READ_SIZE, max_bytes - total + 1)
            chunk = stream.read(to_read)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise _PptxSecurityError(
                    f"Archive entry {member_name!r} exceeds {max_bytes} byte safety limit"
                )
            chunks.append(chunk)
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


def _read_zip_xml(
    zf: zipfile.ZipFile, member_name: str, xml_budget: list[int]
) -> ET.Element:
    """Read and safely parse an XML archive entry within the cumulative XML byte budget."""
    remaining = MAX_PPTX_XML_BYTES - xml_budget[0]
    if remaining <= 0:
        raise _PptxSecurityError(
            f"PPTX cumulative uncompressed XML exceeds {MAX_PPTX_XML_BYTES} byte safety limit"
        )
    raw = _read_zip_member_bounded(zf, member_name, max_bytes=remaining)
    xml_budget[0] += len(raw)
    return _safe_parse_xml(raw)


def _lookup_member(
    member_map: dict[str, str], target: str | None
) -> str | None:
    if not target:
        return None
    if target in member_map:
        return member_map[target]
    return member_map.get(target.casefold())


def _rels_path_for(part_path: str) -> str:
    clean = part_path.lstrip("/")
    if not clean:
        return "_rels/.rels"
    dirname, basename = posixpath.split(clean)
    return posixpath.join(dirname, "_rels", f"{basename}.rels")


def _parse_relationships(
    zf: zipfile.ZipFile,
    member_map: dict[str, str],
    part_path: str,
    xml_budget: list[int],
    warnings: list[str],
) -> dict[str, dict[str, Any]]:
    """Parse OOXML `.rels` for `part_path`, resolving safe internal targets only."""
    rels_member = _lookup_member(member_map, _rels_path_for(part_path))
    if rels_member is None:
        return {}
    root = _read_zip_xml(zf, rels_member, xml_budget)
    rels: dict[str, dict[str, Any]] = {}
    for elem in root:
        if _local_name(elem.tag) != "Relationship":
            continue
        rid = elem.attrib.get("Id", "").strip()
        if not rid:
            continue
        rtype = elem.attrib.get("Type", "").strip()
        raw_target = elem.attrib.get("Target", "")
        target_mode = elem.attrib.get("TargetMode", "")
        resolved = _resolve_zip_target(part_path, raw_target, target_mode=target_mode)
        if (
            raw_target.strip()
            and target_mode.strip().casefold() != "external"
            and resolved is None
        ):
            warnings.append(
                f"Rejected unsafe relationship target {raw_target!r} in {rels_member}"
            )
        rels[rid] = {
            "type": rtype,
            "target": resolved,
            "raw_target": raw_target,
            "target_mode": target_mode,
        }
    return rels


# ---------------------------------------------------------------------------
# Slide Content Extraction Helpers
# ---------------------------------------------------------------------------


def _extract_paragraphs(tx_body: ET.Element, *, preserve_indent: bool = True) -> list[str]:
    """Extract paragraph lines from a DrawingML `txBody` element."""
    lines: list[str] = []
    for p_elem in tx_body.findall(f"{{{_NS_A}}}p"):
        lvl = 0
        if preserve_indent:
            ppr = p_elem.find(f"{{{_NS_A}}}pPr")
            if ppr is not None:
                raw_lvl = ppr.attrib.get("lvl")
                if raw_lvl is not None:
                    try:
                        lvl = max(0, min(8, int(raw_lvl)))
                    except ValueError:
                        lvl = 0
        parts: list[str] = []
        for child in p_elem:
            lname = _local_name(child.tag)
            if lname == "r":
                t_elem = child.find(f"{{{_NS_A}}}t")
                if t_elem is not None and t_elem.text:
                    parts.append(t_elem.text)
            elif lname == "fld":
                t_elem = child.find(f"{{{_NS_A}}}t")
                if t_elem is not None and t_elem.text:
                    parts.append(t_elem.text)
            elif lname == "br":
                parts.append("\n")
            elif lname == "tab":
                parts.append("\t")
        para_text = "".join(parts)
        if not para_text.strip():
            continue
        indent = "  " * lvl if preserve_indent and lvl > 0 else ""
        for sub_line in para_text.split("\n"):
            cleaned = sub_line.strip()
            if cleaned:
                lines.append(f"{indent}{cleaned}")
    return lines


def _extract_placeholder_type(sp_elem: ET.Element) -> str:
    nv_sp = sp_elem.find(f"{{{_NS_P}}}nvSpPr")
    if nv_sp is None:
        return ""
    nv_pr = nv_sp.find(f"{{{_NS_P}}}nvPr")
    if nv_pr is None:
        return ""
    ph = nv_pr.find(f"{{{_NS_P}}}ph")
    if ph is None:
        return ""
    return ph.attrib.get("type", "").strip()


def _extract_table_markdown(tbl_elem: ET.Element) -> str:
    """Convert a DrawingML `a:tbl` element into a clean Markdown table."""
    rows: list[list[str]] = []
    for tr in tbl_elem.findall(f"{{{_NS_A}}}tr"):
        row_cells: list[str] = []
        for tc in tr.findall(f"{{{_NS_A}}}tc"):
            tx_body = tc.find(f"{{{_NS_A}}}txBody")
            if tx_body is not None:
                cell_lines = _extract_paragraphs(tx_body, preserve_indent=False)
                cell_text = " ".join(cell_lines)
            else:
                cell_text = ""
            cell_text = re.sub(r"\s+", " ", cell_text).strip().replace("|", "\\|")
            row_cells.append(cell_text)
        if row_cells:
            rows.append(row_cells)

    if not rows or all(all(not cell for cell in row) for row in rows):
        return ""

    col_count = max(len(row) for row in rows)
    normalized_rows = [row + [""] * (col_count - len(row)) for row in rows]
    header = "| " + " | ".join(normalized_rows[0]) + " |"
    separator = "| " + " | ".join("---" for _ in range(col_count)) + " |"
    data_lines = ["| " + " | ".join(row) + " |" for row in normalized_rows[1:]]
    return "\n".join([header, separator, *data_lines])


def _collect_blip_rids(elem: ET.Element) -> list[str]:
    """Collect `r:embed` relationship IDs from `a:blip` elements under `elem`."""
    rids: list[str] = []
    for blip in elem.iter(f"{{{_NS_A}}}blip"):
        rid = blip.attrib.get(f"{{{_NS_R}}}embed", "").strip()
        if rid:
            rids.append(rid)
    return rids


def _extract_chart_title(chart_root: ET.Element) -> str:
    """Extract optional chart title text from a DrawingML chart XML (`c:title`)."""
    title_elem = chart_root.find(f".//{{{_NS_C}}}title")
    if title_elem is None:
        return ""
    rich_texts = [
        t.text.strip()
        for t in title_elem.iter(f"{{{_NS_A}}}t")
        if t.text and t.text.strip()
    ]
    if rich_texts:
        return re.sub(r"\s+", " ", " ".join(rich_texts)).strip()
    val_texts = [
        v.text.strip()
        for v in title_elem.iter(f"{{{_NS_C}}}v")
        if v.text and v.text.strip()
    ]
    if val_texts:
        return re.sub(r"\s+", " ", " ".join(val_texts)).strip()
    return ""


def _walk_slide_tree(
    container: ET.Element,
    *,
    titles: list[str],
    subtitles: list[str],
    body_blocks: list[str],
    tables: list[str],
    foreground_blip_rids: set[str],
) -> None:
    """Recursively traverse `p:spTree` / `p:grpSp` / `mc:AlternateContent` in order."""
    for child in container:
        lname = _local_name(child.tag)
        if lname == "sp":
            ph_type = _extract_placeholder_type(child)
            if ph_type in _CHROME_PLACEHOLDER_TYPES:
                continue
            tx_body = child.find(f"{{{_NS_P}}}txBody")
            if tx_body is None:
                continue
            if ph_type in _TITLE_PLACEHOLDER_TYPES:
                lines = _extract_paragraphs(tx_body, preserve_indent=False)
                joined = re.sub(r"\s+", " ", " ".join(lines)).strip()
                if joined:
                    titles.append(joined)
            elif ph_type in _SUBTITLE_PLACEHOLDER_TYPES:
                lines = _extract_paragraphs(tx_body, preserve_indent=False)
                joined = re.sub(r"\s+", " ", " ".join(lines)).strip()
                if joined:
                    subtitles.append(joined)
            else:
                lines = _extract_paragraphs(tx_body, preserve_indent=True)
                if lines:
                    body_blocks.append("\n".join(lines))
        elif lname == "grpSp":
            _walk_slide_tree(
                child,
                titles=titles,
                subtitles=subtitles,
                body_blocks=body_blocks,
                tables=tables,
                foreground_blip_rids=foreground_blip_rids,
            )
        elif lname == "graphicFrame":
            for tbl in child.iter(f"{{{_NS_A}}}tbl"):
                md_table = _extract_table_markdown(tbl)
                if md_table:
                    tables.append(md_table)
        elif lname == "pic":
            foreground_blip_rids.update(_collect_blip_rids(child))
        elif lname == "AlternateContent":
            choice = child.find(f"{{{_NS_MC}}}Choice")
            fallback = child.find(f"{{{_NS_MC}}}Fallback")
            branch = choice if (choice is not None and len(choice) > 0) else fallback
            if branch is not None:
                _walk_slide_tree(
                    branch,
                    titles=titles,
                    subtitles=subtitles,
                    body_blocks=body_blocks,
                    tables=tables,
                    foreground_blip_rids=foreground_blip_rids,
                )


def _extract_notes_text(notes_root: ET.Element, slide_no: int) -> str:
    """Extract speaker notes text, excluding `sldNum` placeholders and bare slide numbers."""
    sp_tree = notes_root.find(f".//{{{_NS_P}}}cSld/{{{_NS_P}}}spTree")
    if sp_tree is None:
        return ""

    blocks: list[str] = []
    slide_no_str = str(slide_no)

    def _walk_notes(node: ET.Element) -> None:
        for child in node:
            lname = _local_name(child.tag)
            if lname == "sp":
                ph_type = _extract_placeholder_type(child)
                if ph_type in _NOTES_IGNORED_PLACEHOLDER_TYPES:
                    continue
                tx_body = child.find(f"{{{_NS_P}}}txBody")
                if tx_body is None:
                    continue
                lines = _extract_paragraphs(tx_body, preserve_indent=True)
                filtered = [line for line in lines if line.strip() != slide_no_str]
                if filtered:
                    blocks.append("\n".join(filtered))
            elif lname == "grpSp":
                _walk_notes(child)
            elif lname == "AlternateContent":
                choice = child.find(f"{{{_NS_MC}}}Choice")
                fallback = child.find(f"{{{_NS_MC}}}Fallback")
                branch = choice if (choice is not None and len(choice) > 0) else fallback
                if branch is not None:
                    _walk_notes(branch)

    _walk_notes(sp_tree)
    return "\n\n".join(blocks).strip()


# ---------------------------------------------------------------------------
# Role Triage & Continuation Detection
# ---------------------------------------------------------------------------


def _is_boilerplate_title(title: str) -> bool:
    cleaned = title.strip()
    if not cleaned or len(cleaned) > 60:
        return False
    if _BOILERPLATE_EN_RE.search(cleaned):
        return True
    return any(term in cleaned for term in _BOILERPLATE_CJK_TERMS)


def _classify_slide_role(
    *,
    slide_no: int,
    title: str,
    body: str,
    tables: list[str],
    speaker_notes: str,
    image_count: int,
    foreground_image_count: int,
    chart_count: int,
) -> str:
    """Classify slide into title_cover / boilerplate / section_divider / visual_heavy / content."""
    body_len = len(body.strip())
    notes_len = len(speaker_notes.strip())

    if (
        slide_no == 1
        and bool(title.strip())
        and body_len < 80
        and not tables
        and chart_count == 0
        and notes_len < 80
    ):
        return "title_cover"

    if (
        _is_boilerplate_title(title)
        and body_len < 80
        and notes_len < 80
        and chart_count == 0
    ):
        return "boilerplate"

    if (
        slide_no > 1
        and bool(title.strip())
        and body_len < 25
        and not tables
        and chart_count == 0
        and not speaker_notes.strip()
        and (image_count == 0 or foreground_image_count == 0)
    ):
        return "section_divider"

    if (image_count > 0 or chart_count > 0) and (body_len + notes_len) < 60 and not tables:
        return "visual_heavy"

    return "content"


def _has_continuation_marker(title: str) -> bool:
    cleaned = title.strip()
    if not cleaned:
        return False
    return bool(
        _CONTINUATION_SUFFIX_RE.search(cleaned)
        or _BARE_CONTINUATION_CJK_RE.search(cleaned)
    )


def _normalize_title_for_continuation(title: str) -> str:
    cleaned = _NORM_STRIP_SUFFIX_RE.sub("", title.strip())
    return re.sub(r"\s+", " ", cleaned).strip().casefold()


# ---------------------------------------------------------------------------
# Presentation Parsing Entry Point
# ---------------------------------------------------------------------------


def _extract_core_metadata(
    zf: zipfile.ZipFile,
    member_map: dict[str, str],
    xml_budget: list[int],
    warnings: list[str],
) -> tuple[str, str]:
    core_member = _lookup_member(member_map, "docProps/core.xml")
    if core_member is None:
        return "", ""
    try:
        core_root = _read_zip_xml(zf, core_member, xml_budget)
    except _PptxSecurityError:
        raise
    except ValueError as exc:
        warnings.append(f"Failed to parse docProps/core.xml: {exc}")
        return "", ""

    title_elem = core_root.find(f"{{{_NS_DC}}}title")
    creator_elem = core_root.find(f"{{{_NS_DC}}}creator")
    core_title = (title_elem.text or "").strip() if title_elem is not None else ""
    author = (creator_elem.text or "").strip() if creator_elem is not None else ""
    return core_title, author


def _extract_presentation_structure(
    zf: zipfile.ZipFile,
    member_map: dict[str, str],
    xml_budget: list[int],
    warnings: list[str],
) -> tuple[list[tuple[str, str]], dict[str, str], bool]:
    """Return `(ordered_slides, section_by_sld_id, has_native_sections)`."""
    pres_member = _lookup_member(member_map, "ppt/presentation.xml")
    ordered_slides: list[tuple[str, str]] = []
    section_by_sld_id: dict[str, str] = {}
    has_native_sections = False

    if pres_member is not None:
        pres_root = _read_zip_xml(zf, pres_member, xml_budget)
        pres_rels = _parse_relationships(zf, member_map, pres_member, xml_budget, warnings)

        # Native PowerPoint sections (`p14:sectionLst/p14:section`)
        for sec_elem in pres_root.iter():
            if _local_name(sec_elem.tag) != "section":
                continue
            sec_name = sec_elem.attrib.get("name", "").strip()
            if not sec_name:
                continue
            has_native_sections = True
            for sld_ref in sec_elem.iter():
                if _local_name(sld_ref.tag) == "sldId":
                    sid = sld_ref.attrib.get("id", "").strip()
                    if sid:
                        section_by_sld_id[sid] = sec_name

        # Exact slide presentation order (`p:sldIdLst/p:sldId/@r:id`)
        sld_id_lst = pres_root.find(f"{{{_NS_P}}}sldIdLst")
        if sld_id_lst is not None:
            for sld_id_elem in sld_id_lst.findall(f"{{{_NS_P}}}sldId"):
                sid = sld_id_elem.attrib.get("id", "").strip()
                rid = sld_id_elem.attrib.get(f"{{{_NS_R}}}id", "").strip()
                rel = pres_rels.get(rid)
                target = rel["target"] if rel else None
                resolved_member = _lookup_member(member_map, target)
                if resolved_member is not None:
                    ordered_slides.append((sid, resolved_member))
                elif rid:
                    warnings.append(
                        f"Slide relationship {rid!r} did not resolve to an archive member"
                    )

    if not ordered_slides:
        fallback_matches: list[tuple[int, str]] = []
        for name in zf.namelist():
            match = _SLIDE_PART_RE.match(name)
            if match:
                fallback_matches.append((int(match.group(1)), name))
        fallback_matches.sort(key=lambda item: item[0])
        if fallback_matches:
            warnings.append(
                "Fell back to numeric ppt/slides/slideN.xml ordering "
                "(presentation.xml sldIdLst unavailable)"
            )
            ordered_slides = [("", name) for _, name in fallback_matches]

    return ordered_slides, section_by_sld_id, has_native_sections


def _format_slide_unit_text(slide: dict[str, Any]) -> str:
    """Render a clean textual representation of a slide for chunking and routing."""
    sections: list[str] = []
    slide_no = slide["slide_no"]
    title = slide["title"]
    subtitle = slide["subtitle"]
    body = slide["body"]
    tables = slide["tables"]
    speaker_notes = slide["speaker_notes"]
    images = slide["images"]
    chart_titles = slide["chart_titles"]
    chart_count = slide["chart_count"]

    has_any_content = bool(
        title
        or subtitle
        or body
        or tables
        or speaker_notes
        or images
        or chart_count > 0
    )
    if not has_any_content:
        return ""

    header = f"### Slide {slide_no}: {title}" if title else f"### Slide {slide_no}"
    sections.append(header)

    if subtitle:
        sections.append(subtitle)
    if body:
        sections.append(body)
    for tbl in tables:
        sections.append(tbl)
    if speaker_notes:
        sections.append(f"[Speaker Notes]\n{speaker_notes}")

    asset_notes: list[str] = []
    if images:
        names = ", ".join(img["filename"] for img in images)
        noun = "image" if len(images) == 1 else "images"
        asset_notes.append(f"{len(images)} {noun} ({names})")
    if chart_count > 0:
        noun = "chart" if chart_count == 1 else "charts"
        if chart_titles:
            asset_notes.append(f"{chart_count} {noun} ({', '.join(chart_titles)})")
        else:
            asset_notes.append(f"{chart_count} {noun}")
    if asset_notes:
        sections.append(f"[Visual Assets: {'; '.join(asset_notes)}]")

    return "\n\n".join(sections).strip()


def parse_pptx_slides(
    raw: bytes, *, fallback_title: str = "Untitled"
) -> dict[str, Any]:
    """Parse a `.pptx` binary payload into structured slides, summary, outline, and units."""
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ValueError("PPTX payload must be bytes")
    raw_bytes = bytes(raw)
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"Invalid PPTX archive: {exc}") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_PPTX_ENTRIES:
            raise ValueError(
                f"PPTX archive exceeds {MAX_PPTX_ENTRIES} entry safety limit "
                f"({len(infos)} entries)"
            )

        member_map: dict[str, str] = {}
        info_by_name: dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            member_map[info.filename] = info.filename
            member_map.setdefault(info.filename.casefold(), info.filename)
            info_by_name[info.filename] = info

        xml_budget = [0]
        warnings: list[str] = []

        core_title, author = _extract_core_metadata(zf, member_map, xml_budget, warnings)
        ordered_slides, section_by_sld_id, has_native_sections = (
            _extract_presentation_structure(zf, member_map, xml_budget, warnings)
        )

        slides: list[dict[str, Any]] = []
        prev_norm_title = ""

        for slide_no, (sld_id, slide_member) in enumerate(ordered_slides, start=1):
            slide_root = _read_zip_xml(zf, slide_member, xml_budget)
            slide_rels = _parse_relationships(
                zf, member_map, slide_member, xml_budget, warnings
            )

            titles: list[str] = []
            subtitles: list[str] = []
            body_blocks: list[str] = []
            tables: list[str] = []
            foreground_blip_rids: set[str] = set()

            c_sld = slide_root.find(f"{{{_NS_P}}}cSld")
            bg_blip_rids: set[str] = set()
            if c_sld is not None:
                bg_elem = c_sld.find(f"{{{_NS_P}}}bg")
                if bg_elem is not None:
                    bg_blip_rids.update(_collect_blip_rids(bg_elem))
                sp_tree = c_sld.find(f"{{{_NS_P}}}spTree")
                if sp_tree is not None:
                    _walk_slide_tree(
                        sp_tree,
                        titles=titles,
                        subtitles=subtitles,
                        body_blocks=body_blocks,
                        tables=tables,
                        foreground_blip_rids=foreground_blip_rids,
                    )

            title = titles[0] if titles else ""
            if len(titles) > 1:
                body_blocks = titles[1:] + body_blocks
            subtitle = " / ".join(subtitles) if subtitles else ""

            # Fallback title: first short single-line non-empty text shape (<= 120 chars)
            if not title and body_blocks:
                for idx, candidate in enumerate(body_blocks):
                    stripped = candidate.strip()
                    if (
                        stripped
                        and "\n" not in stripped
                        and len(stripped) <= 120
                        and stripped != str(slide_no)
                    ):
                        title = stripped
                        body_blocks.pop(idx)
                        break

            body = "\n\n".join(body_blocks).strip()

            # Speaker notes via notesSlide relationship
            notes_parts: list[str] = []
            seen_notes_targets: set[str] = set()
            for rel in slide_rels.values():
                if not rel["type"].endswith("/relationships/notesSlide"):
                    continue
                notes_member = _lookup_member(member_map, rel["target"])
                if notes_member is None or notes_member in seen_notes_targets:
                    continue
                seen_notes_targets.add(notes_member)
                notes_root = _read_zip_xml(zf, notes_member, xml_budget)
                notes_text = _extract_notes_text(notes_root, slide_no)
                if notes_text:
                    notes_parts.append(notes_text)
            speaker_notes = "\n\n".join(notes_parts).strip()

            # Embedded images inside ppt/media/ (deduped per slide)
            images: list[dict[str, Any]] = []
            seen_img_paths: set[str] = set()
            foreground_image_paths: set[str] = set()
            background_only_paths: set[str] = set()
            for rid, rel in slide_rels.items():
                if not rel["type"].endswith("/relationships/image"):
                    continue
                target = rel["target"]
                if not target or not target.startswith("ppt/media/"):
                    continue
                img_member = _lookup_member(member_map, target)
                if img_member is None:
                    continue
                if rid in foreground_blip_rids:
                    foreground_image_paths.add(img_member)
                elif rid in bg_blip_rids:
                    background_only_paths.add(img_member)
                if img_member in seen_img_paths:
                    continue
                seen_img_paths.add(img_member)
                filename = posixpath.basename(img_member)
                extension = posixpath.splitext(filename)[1].lower()
                images.append(
                    {
                        "archive_path": img_member,
                        "filename": filename,
                        "extension": extension,
                        "size_bytes": info_by_name[img_member].file_size,
                    }
                )

            # Foreground image count: treat images not explicitly background-only as foreground
            foreground_image_count = sum(
                1
                for img in images
                if img["archive_path"] in foreground_image_paths
                or img["archive_path"] not in background_only_paths
            )

            # Charts via chart relationship
            chart_targets: list[str] = []
            seen_charts: set[str] = set()
            chart_titles: list[str] = []
            for rel in slide_rels.values():
                if not rel["type"].endswith("/relationships/chart"):
                    continue
                chart_member = _lookup_member(member_map, rel["target"])
                if chart_member is None or chart_member in seen_charts:
                    continue
                seen_charts.add(chart_member)
                chart_targets.append(chart_member)
                try:
                    chart_root = _read_zip_xml(zf, chart_member, xml_budget)
                except _PptxSecurityError:
                    raise
                except ValueError as exc:
                    warnings.append(f"Failed to parse chart {chart_member}: {exc}")
                    continue
                ctitle = _extract_chart_title(chart_root)
                if ctitle:
                    chart_titles.append(ctitle)

            chart_count = len(chart_targets)
            role = _classify_slide_role(
                slide_no=slide_no,
                title=title,
                body=body,
                tables=tables,
                speaker_notes=speaker_notes,
                image_count=len(images),
                foreground_image_count=foreground_image_count,
                chart_count=chart_count,
            )

            norm_title = _normalize_title_for_continuation(title)
            continuation_of_slide: int | None = None
            if slide_no > 1 and title:
                if _has_continuation_marker(title) or (
                    norm_title and prev_norm_title and norm_title == prev_norm_title
                ):
                    continuation_of_slide = slide_no - 1
            prev_norm_title = norm_title

            section_name = section_by_sld_id.get(sld_id, "")
            slides.append(
                {
                    "slide_no": slide_no,
                    "archive_path": slide_member,
                    "section": section_name,
                    "role": role,
                    "title": title,
                    "subtitle": subtitle,
                    "body": body,
                    "tables": tables,
                    "speaker_notes": speaker_notes,
                    "images": images,
                    "image_count": len(images),
                    "chart_titles": chart_titles,
                    "chart_count": chart_count,
                    "continuation_of_slide": continuation_of_slide,
                }
            )

        # Resolve deck title
        first_slide_title = slides[0]["title"] if slides else ""
        deck_title = core_title or first_slide_title or fallback_title

        # Build slide-aligned outline & units
        outline: list[dict[str, Any]] = []
        units: list[dict[str, Any]] = []
        role_counts = {
            "title_cover": 0,
            "boilerplate": 0,
            "section_divider": 0,
            "visual_heavy": 0,
            "content": 0,
        }
        last_outline_section = ""

        for slide in slides:
            slide_no = slide["slide_no"]
            role = slide["role"]
            role_counts[role] = role_counts.get(role, 0) + 1

            section_name = slide["section"]
            if section_name and section_name != last_outline_section:
                outline.append(
                    {
                        "level": 2,
                        "title": section_name,
                        "heading": section_name,
                        "line": slide_no,
                        "locator": f"pptx:slide:{slide_no}",
                    }
                )
                last_outline_section = section_name

            if role == "section_divider":
                divider_title = slide["title"] or f"Slide {slide_no}"
                if divider_title != last_outline_section:
                    outline.append(
                        {
                            "level": 2,
                            "title": divider_title,
                            "heading": divider_title,
                            "line": slide_no,
                            "locator": f"pptx:slide:{slide_no}",
                        }
                    )
                    last_outline_section = divider_title
            elif role in {"content", "visual_heavy"}:
                entry_title = slide["title"] or f"Slide {slide_no}"
                outline.append(
                    {
                        "level": 3,
                        "title": entry_title,
                        "heading": entry_title,
                        "line": slide_no,
                        "locator": f"pptx:slide:{slide_no}",
                    }
                )

            unit_text = _format_slide_unit_text(slide)
            if unit_text:
                units.append(
                    {
                        "locator_start": f"pptx:slide:{slide_no}",
                        "locator_end": f"pptx:slide:{slide_no}",
                        "heading_hint": slide["title"],
                        "text": unit_text,
                    }
                )

        slide_summary = {
            "total_slides": len(slides),
            "role_counts": role_counts,
            "with_speaker_notes": sum(1 for s in slides if s["speaker_notes"]),
            "visual_heavy_slides": [
                s["slide_no"] for s in slides if s["role"] == "visual_heavy"
            ],
            "continuation_slides": [
                s["slide_no"] for s in slides if s["continuation_of_slide"] is not None
            ],
            "total_images": sum(s["image_count"] for s in slides),
            "total_charts": sum(s["chart_count"] for s in slides),
            "has_native_sections": has_native_sections,
        }

        return {
            "parser": "pptx_native_xml",
            "title": deck_title,
            "author": author,
            "slides": slides,
            "slide_summary": slide_summary,
            "outline": outline,
            "units": units,
            "warnings": warnings,
        }


# ---------------------------------------------------------------------------
# Phase 2 Media Extractor (`200_Area/<Tree>/_资料/[subdir/]<safe_name>`)
# ---------------------------------------------------------------------------


def _resolve_local_source(source_path: str | Path) -> Path:
    """Validate and resolve a safe local regular file without mutating it."""
    raw = str(source_path).strip()
    if not raw:
        raise ValueError("Source path cannot be empty")
    if _URL_SCHEME_RE.match(raw) or raw.startswith(("\\\\", "//")):
        raise ValueError("PPTX media extractor accepts local file paths only, not URLs or UNC")

    candidate = Path(raw)
    if ".." in candidate.parts:
        raise ValueError(f"Path traversal is not allowed in source path: {raw!r}")

    has_drive_prefix = (
        os.name == "nt"
        and len(raw) >= 3
        and raw[0].isalpha()
        and raw[1] == ":"
        and raw[2] in ("\\", "/")
    )
    ads_tail = raw[2:] if has_drive_prefix else raw
    if ":" in ads_tail:
        raise ValueError(f"Alternate data streams / invalid colons are not allowed: {raw!r}")

    expanded = candidate.expanduser().absolute()
    try:
        root_info = os.lstat(expanded)
    except FileNotFoundError:
        raise FileNotFoundError(f"Source file not found: {source_path}") from None

    for part in reversed([expanded, *expanded.parents]):
        try:
            part_info = os.lstat(part)
        except OSError:
            continue
        if is_unsafe_link_or_reparse(part_info):
            raise ValueError(f"Linked or reparse source paths are refused: {part}")

    if not stat.S_ISREG(root_info.st_mode):
        raise ValueError(f"Source path must be a regular file: {expanded}")
    if root_info.st_size > MAX_PPTX_FILE_BYTES:
        raise ValueError(
            f"Source file exceeds {MAX_PPTX_FILE_BYTES // (1024 * 1024)} MiB guard "
            f"({root_info.st_size} bytes): {expanded.name}"
        )
    return expanded.resolve(strict=True)


def _is_windows_reserved_name(name: str) -> bool:
    stem = name.split(".", 1)[0].strip().upper()
    return stem in _WINDOWS_RESERVED_NAMES


def _validate_subdir(subdir: str) -> list[str]:
    """Validate optional relative subdir under `_资料/` (no `..`, leading `/`, `\\`, or ctrl)."""
    if not isinstance(subdir, str):
        raise ValueError("subdir must be a string")
    if subdir == "":
        return []
    if not subdir.strip():
        raise ValueError("subdir cannot be whitespace-only")
    if subdir.startswith("/") or subdir.endswith("/") or "\\" in subdir or ":" in subdir:
        raise ValueError(f"Unsafe subdir path: {subdir!r}")
    if any(ord(ch) < 32 for ch in subdir):
        raise ValueError(f"Control characters are not allowed in subdir: {subdir!r}")

    parts = subdir.split("/")
    cleaned_parts: list[str] = []
    for seg in parts:
        cleaned = seg.strip()
        if (
            not cleaned
            or cleaned != seg
            or cleaned in {".", ".."}
            or cleaned.startswith(".")
            or cleaned.endswith(".")
            or any(ch in _INVALID_SEGMENT_CHARS for ch in cleaned)
            or _is_windows_reserved_name(cleaned)
        ):
            raise ValueError(f"Unsafe subdir segment {seg!r} in {subdir!r}")
        cleaned_parts.append(cleaned)
    return cleaned_parts


def _sanitize_asset_filename(stem: str) -> str:
    """Produce a safe deterministic filename stem preserving Unicode word chars."""
    replaced = re.sub(r"[^\w\-]+", "_", stem, flags=re.UNICODE)
    collapsed = re.sub(r"_+", "_", replaced).strip("._-")
    if not collapsed:
        collapsed = "deck"
    if len(collapsed) > 64:
        collapsed = collapsed[:64].rstrip("._-") or "deck"
    if _is_windows_reserved_name(collapsed):
        collapsed = f"deck_{collapsed}"
    return collapsed


def _find_duplicate_asset_by_sha256(
    assets_root: Path, vault_root: Path, *, target_sha256: str, target_size: int
) -> str | None:
    """Scan `200_Area/<Tree>/_资料/` recursively for an identical SHA-256 regular file."""
    try:
        assets_info = assets_root.lstat()
    except FileNotFoundError:
        return None
    if (
        stat.S_ISLNK(assets_info.st_mode)
        or is_reparse(assets_info)
        or not stat.S_ISDIR(assets_info.st_mode)
    ):
        raise ValueError(f"Companion asset directory must be a regular directory: {assets_root}")

    for current_dir, dirnames, filenames in os.walk(assets_root, followlinks=False):
        current_path = Path(current_dir)
        safe_dirs: list[str] = []
        for d in sorted(dirnames, key=str.casefold):
            if d.startswith("."):
                continue
            try:
                if is_link_or_reparse(current_path / d):
                    continue
            except OSError:
                continue
            safe_dirs.append(d)
        dirnames[:] = safe_dirs
        for fname in sorted(filenames, key=str.casefold):
            if fname.startswith("."):
                continue
            candidate = current_path / fname
            try:
                info = candidate.lstat()
            except OSError:
                continue
            if (
                stat.S_ISLNK(info.st_mode)
                or is_reparse(info)
                or not stat.S_ISREG(info.st_mode)
            ):
                continue
            if info.st_size != target_size:
                continue
            data = secure_read_source_bytes(current_path, fname)
            if _sha256_bytes(data) == target_sha256:
                return candidate.relative_to(vault_root).as_posix()
    return None


def _secure_write_new_file(vault_root: Path, rel_path: str, payload: bytes) -> None:
    """Atomically write payload to a brand-new pinned file under `vault_root`."""
    with SecureParent(vault_root, rel_path) as parent:
        descriptor = parent.create_new(mode=0o600)
        created_path = parent.path
        succeeded = False
        try:
            write_all(descriptor, payload)
            os.fsync(descriptor)
            succeeded = True
        finally:
            os.close(descriptor)
            if not succeeded:
                created_path.unlink(missing_ok=True)


def extract_pptx_slide_media(
    source_path: str | Path,
    vault_root: Path,
    tree: str,
    *,
    slides: Sequence[int] = (),
    subdir: str = "",
    min_bytes: int = DEFAULT_MIN_MEDIA_BYTES,
    preview: bool = False,
) -> dict[str, Any]:
    """Extract embedded images from selected `.pptx` slides into `200_Area/<Tree>/_资料/`."""
    if type(min_bytes) is not int or min_bytes < 0:
        raise ValueError("min_bytes must be a non-negative integer")

    clean_tree = validate_tree_name(tree)
    if clean_tree.casefold() in EXCLUDED_TREE_DIRS_FOLDED:
        raise ValueError(f"Tree is excluded from Forest media extraction: {tree!r}")

    subdir_parts = _validate_subdir(subdir)
    resolved_source = _resolve_local_source(source_path)
    if resolved_source.suffix.lower() != ".pptx":
        raise ValueError(
            f"PPTX media extraction requires a .pptx file, got {resolved_source.suffix!r}"
        )

    resolved_vault = Path(vault_root).expanduser().resolve()
    if not resolved_vault.is_dir() or is_link_or_reparse(resolved_vault):
        raise ValueError(f"Vault root must be an existing regular directory: {vault_root}")

    forest_root = resolved_vault / FOREST_ROOT_DIR
    try:
        forest_info = forest_root.lstat()
    except FileNotFoundError:
        raise FileNotFoundError(
            f"Forest root directory does not exist: {FOREST_ROOT_DIR}"
        ) from None
    if (
        stat.S_ISLNK(forest_info.st_mode)
        or is_reparse(forest_info)
        or not stat.S_ISDIR(forest_info.st_mode)
    ):
        raise ValueError(f"Forest root must be a regular directory: {FOREST_ROOT_DIR}")

    tree_dir = forest_root / clean_tree
    try:
        tree_info = tree_dir.lstat()
    except FileNotFoundError:
        raise FileNotFoundError(
            f"Forest tree folder does not exist: {FOREST_ROOT_DIR}/{clean_tree}"
        ) from None
    if (
        not stat.S_ISDIR(tree_info.st_mode)
        or stat.S_ISLNK(tree_info.st_mode)
        or is_reparse(tree_info)
    ):
        raise ValueError(
            f"Forest tree must be a regular directory: {FOREST_ROOT_DIR}/{clean_tree}"
        )

    assets_root = tree_dir / FOREST_ASSETS_DIR
    dest_dir = assets_root.joinpath(*subdir_parts) if subdir_parts else assets_root

    # Containment & ancestor symlink/reparse verification (even in preview mode)
    resolved_assets_root = assets_root.resolve(strict=False)
    resolved_dest_dir = dest_dir.resolve(strict=False)
    try:
        resolved_dest_dir.relative_to(resolved_assets_root)
    except ValueError:
        raise ValueError(f"Destination escapes companion asset root: {dest_dir}") from None

    ancestors: list[Path] = [assets_root]
    cur = assets_root
    for seg in subdir_parts:
        cur = cur / seg
        ancestors.append(cur)
    for anc in ancestors:
        try:
            anc_info = anc.lstat()
        except FileNotFoundError:
            continue
        if (
            stat.S_ISLNK(anc_info.st_mode)
            or is_reparse(anc_info)
            or not stat.S_ISDIR(anc_info.st_mode)
        ):
            raise ValueError(f"Destination directory must be a regular directory: {anc}")

    # Read `.pptx` safely without mutating or deleting source_path
    raw_bytes = secure_read_source_bytes(resolved_source.parent, resolved_source.name)
    parsed = parse_pptx_slides(raw_bytes, fallback_title=resolved_source.stem)
    all_slides: list[dict[str, Any]] = parsed["slides"]
    total_slides = len(all_slides)

    # Validate & select target slide numbers
    selected_slide_nos: list[int] = []
    if slides:
        seen_nos: set[int] = set()
        for num in slides:
            if type(num) is not int or num < 1 or num > total_slides:
                raise ValueError(
                    f"Slide number {num!r} out of range (deck has {total_slides} slides)"
                )
            if num not in seen_nos:
                seen_nos.add(num)
                selected_slide_nos.append(num)
    else:
        selected_slide_nos = [s["slide_no"] for s in all_slides if s["image_count"] > 0]

    slides_by_no = {s["slide_no"]: s for s in all_slides}
    safe_stem = _sanitize_asset_filename(resolved_source.stem)

    extracted: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    seen_archive_paths: set[str] = set()
    session_sha_to_rel: dict[str, str] = {}
    reserved_rel_paths: set[str] = set()
    dir_ensured = False
    media_bytes_budget_used = 0

    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        for slide_no in selected_slide_nos:
            slide_info = slides_by_no[slide_no]
            for img_idx, img_meta in enumerate(slide_info["images"], start=1):
                archive_path = img_meta["archive_path"]
                if archive_path in seen_archive_paths:
                    continue
                seen_archive_paths.add(archive_path)

                ext = img_meta["extension"].lower()
                if ext not in SAFE_IMAGE_EXTENSIONS:
                    skipped.append(
                        {
                            "slide_no": slide_no,
                            "archive_path": archive_path,
                            "size_bytes": img_meta["size_bytes"],
                            "reason": "unsupported_extension",
                        }
                    )
                    continue

                if img_meta["size_bytes"] < min_bytes:
                    skipped.append(
                        {
                            "slide_no": slide_no,
                            "archive_path": archive_path,
                            "size_bytes": img_meta["size_bytes"],
                            "reason": "below_min_bytes",
                        }
                    )
                    continue

                remaining_total_budget = MAX_MEDIA_EXTRACT_TOTAL_BYTES - media_bytes_budget_used
                if remaining_total_budget <= 0:
                    raise _PptxSecurityError(
                        "PPTX cumulative media extraction exceeds "
                        f"{MAX_MEDIA_EXTRACT_TOTAL_BYTES} byte safety limit"
                    )

                if img_meta["size_bytes"] > MAX_MEDIA_EXTRACT_BYTES:
                    skipped.append(
                        {
                            "slide_no": slide_no,
                            "archive_path": archive_path,
                            "size_bytes": img_meta["size_bytes"],
                            "reason": "exceeds_max_bytes",
                        }
                    )
                    continue

                if img_meta["size_bytes"] > remaining_total_budget:
                    raise _PptxSecurityError(
                        "PPTX cumulative media extraction exceeds "
                        f"{MAX_MEDIA_EXTRACT_TOTAL_BYTES} byte safety limit"
                    )

                read_cap = min(MAX_MEDIA_EXTRACT_BYTES, remaining_total_budget)
                try:
                    img_bytes = _read_zip_member_bounded(
                        zf, archive_path, max_bytes=read_cap
                    )
                except _PptxSecurityError:
                    if remaining_total_budget < MAX_MEDIA_EXTRACT_BYTES:
                        raise _PptxSecurityError(
                            "PPTX cumulative media extraction exceeds "
                            f"{MAX_MEDIA_EXTRACT_TOTAL_BYTES} byte safety limit"
                        ) from None
                    skipped.append(
                        {
                            "slide_no": slide_no,
                            "archive_path": archive_path,
                            "size_bytes": img_meta["size_bytes"],
                            "reason": "exceeds_max_bytes",
                        }
                    )
                    continue

                actual_size = len(img_bytes)
                media_bytes_budget_used += actual_size
                if actual_size < min_bytes:
                    skipped.append(
                        {
                            "slide_no": slide_no,
                            "archive_path": archive_path,
                            "size_bytes": actual_size,
                            "reason": "below_min_bytes",
                        }
                    )
                    continue

                img_sha256 = _sha256_bytes(img_bytes)

                # Deduplicate against already-archived files under 200_Area/<Tree>/_资料/
                existing_rel = session_sha_to_rel.get(img_sha256)
                if existing_rel is None:
                    existing_rel = _find_duplicate_asset_by_sha256(
                        assets_root,
                        resolved_vault,
                        target_sha256=img_sha256,
                        target_size=actual_size,
                    )
                if existing_rel is not None:
                    session_sha_to_rel[img_sha256] = existing_rel
                    extracted.append(
                        {
                            "status": "dedup_existing",
                            "slide_no": slide_no,
                            "archive_path": archive_path,
                            "relative_path": existing_rel,
                            "wikilink": f"[[{existing_rel}]]",
                            "embed": f"![[{existing_rel}]]",
                            "sha256": img_sha256,
                            "size_bytes": actual_size,
                        }
                    )
                    continue

                # Construct collision-safe deterministic filename
                base_prefix = f"{safe_stem}_s{slide_no:02d}_{img_idx}"
                suffix_num = 1
                while True:
                    fname = (
                        f"{base_prefix}{ext}"
                        if suffix_num == 1
                        else f"{base_prefix}_{suffix_num}{ext}"
                    )
                    candidate_path = dest_dir / fname
                    rel_path = candidate_path.relative_to(resolved_vault).as_posix()
                    if rel_path in reserved_rel_paths:
                        suffix_num += 1
                        continue
                    try:
                        candidate_path.lstat()
                    except FileNotFoundError:
                        pass
                    else:
                        suffix_num += 1
                        continue

                    if preview:
                        reserved_rel_paths.add(rel_path)
                        session_sha_to_rel[img_sha256] = rel_path
                        extracted.append(
                            {
                                "status": "preview",
                                "slide_no": slide_no,
                                "archive_path": archive_path,
                                "relative_path": rel_path,
                                "wikilink": f"[[{rel_path}]]",
                                "embed": f"![[{rel_path}]]",
                                "sha256": img_sha256,
                                "size_bytes": actual_size,
                            }
                        )
                        break

                    if not dir_ensured:
                        ensure_directory_tree(tree_dir, dest_dir)
                        dir_ensured = True

                    try:
                        _secure_write_new_file(resolved_vault, rel_path, img_bytes)
                    except FileExistsError:
                        suffix_num += 1
                        continue

                    reserved_rel_paths.add(rel_path)
                    session_sha_to_rel[img_sha256] = rel_path
                    extracted.append(
                        {
                            "status": "extracted",
                            "slide_no": slide_no,
                            "archive_path": archive_path,
                            "relative_path": rel_path,
                            "wikilink": f"[[{rel_path}]]",
                            "embed": f"![[{rel_path}]]",
                            "sha256": img_sha256,
                            "size_bytes": actual_size,
                        }
                    )
                    break

    return {
        "source_path": str(resolved_source),
        "source_name": resolved_source.name,
        "tree": clean_tree,
        "subdir": "/".join(subdir_parts),
        "preview": bool(preview),
        "selected_slides": selected_slide_nos,
        "extracted": extracted,
        "skipped": skipped,
        "counts": {
            "extracted": sum(1 for item in extracted if item["status"] == "extracted"),
            "preview": sum(1 for item in extracted if item["status"] == "preview"),
            "dedup_existing": sum(
                1 for item in extracted if item["status"] == "dedup_existing"
            ),
            "skipped": len(skipped),
        },
        "source_untouched": True,
    }
