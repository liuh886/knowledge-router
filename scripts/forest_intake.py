"""Read-only Forest intake engine, routing suggester, external provenance ledger, and asset attacher.

Stdlib-only (Python 3.11+). Optional PyMuPDF (`fitz`) is lazy-imported with graceful fallback.
The provenance ledger is ALWAYS stored in the external KnowledgeRouter state directory — never
inside an Obsidian Vault.
"""

from __future__ import annotations

import codecs
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import stat
from collections import Counter
from collections.abc import Sequence
from contextlib import closing
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from forest_parser import (
    EXCLUDED_TREE_DIRS_FOLDED,
    FOREST_ROOT_DIR,
    ParsedBranch,
    ParsedLeaf,
    estimate_spoken_duration,
    is_forest_branch,
    parse_branch,
    parse_frontmatter,
    validate_tree_name,
)
from registry import default_state_root
from research_sources import parse_document as _research_parse_document
from secure_io import SecureParent, ensure_directory_tree, is_reparse, secure_read_source_bytes

FOREST_ASSETS_DIR = "_资料"
LEDGER_FILENAME = "forest_ingest_ledger.sqlite3"
MAX_INTAKE_BYTES = 100 * 1024 * 1024
DEFAULT_MAX_CHUNK_CHARS = 12000
DEFAULT_MAX_BATCH_FILES = 50
CLUSTER_JACCARD_THRESHOLD = 0.15
PDF_EMPTY_PAGE_CHAR_THRESHOLD = 40
PDF_EMPTY_PAGE_RATIO_THRESHOLD = 0.25
APPEND_BRANCH_SCORE_THRESHOLD = 4.0

SUPPORTED_INTAKE_EXTENSIONS = frozenset(
    {".md", ".txt", ".pdf", ".docx", ".pptx", ".xlsx", ".html", ".htm"}
)

_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][\w+.-]*://")
_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_ALL_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)\s*$")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]+")
_NON_CJK_TOKEN_RE = re.compile(r"[a-z0-9]+(?:['’-][a-z0-9]+)*")
_INVALID_SEGMENT_CHARS = set('<>:"/\\|?*')
_PUA_GLYPH_RE = re.compile(r"[\ue000-\uf8ff]")
_MATH_SYMBOL_RE = re.compile(r"[∑∫∬∭∮√∛∜≈≠≤≥∞∂∇∈∉⊂⊃∪∩∀∃⇒⇔±×÷αβγδεζηθλμνξπρστυφχψω]")

_EN_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "were",
        "not",
        "but",
        "you",
        "your",
        "have",
        "has",
        "had",
        "can",
        "will",
        "into",
        "onto",
        "about",
        "what",
        "when",
        "how",
        "why",
        "who",
        "all",
        "any",
        "its",
        "our",
        "their",
        "they",
        "them",
        "there",
        "these",
        "those",
        "also",
        "than",
        "then",
        "such",
        "more",
        "most",
        "some",
        "only",
        "very",
        "just",
        "over",
        "under",
        "between",
        "through",
        "being",
        "been",
        "each",
        "other",
        "should",
        "would",
        "could",
    }
)

_CJK_STOP_BIGRAMS = frozenset(
    {
        "我们",
        "你们",
        "他们",
        "它们",
        "这个",
        "那个",
        "这些",
        "那些",
        "一个",
        "一种",
        "可以",
        "可能",
        "应该",
        "需要",
        "已经",
        "还是",
        "就是",
        "不是",
        "没有",
        "因为",
        "所以",
        "如果",
        "但是",
        "而且",
        "或者",
        "以及",
        "通过",
        "对于",
        "关于",
        "作为",
        "其中",
        "这样",
        "那样",
        "非常",
        "比较",
        "什么",
        "如何",
        "自己",
        "这里",
        "那里",
        "时候",
        "因此",
        "此外",
        "同时",
        "比如",
        "例如",
    }
)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _is_link_or_reparse(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or is_reparse(info)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _resolve_local_source(source_path: str | Path) -> Path:
    """Validate and resolve a safe local regular file without mutating it."""
    raw = str(source_path).strip()
    if not raw:
        raise ValueError("Source path cannot be empty")
    if _URL_SCHEME_RE.match(raw) or raw.startswith(("\\\\", "//")):
        raise ValueError("Intake accepts local file paths only, not URLs or UNC paths")

    candidate = Path(raw)
    if ".." in candidate.parts:
        raise ValueError(f"Path traversal is not allowed in source path: {raw!r}")

    ads_tail = raw[2:] if os.name == "nt" and len(raw) >= 2 and raw[1] == ":" else raw
    if ":" in ads_tail:
        raise ValueError(f"Alternate data streams / invalid colons are not allowed: {raw!r}")

    expanded = candidate.expanduser().absolute()
    if not expanded.exists() and not expanded.is_symlink():
        raise FileNotFoundError(f"Source file not found: {source_path}")

    for part in reversed([expanded, *expanded.parents]):
        if part.exists() or part.is_symlink():
            if _is_link_or_reparse(part):
                raise ValueError(f"Linked or reparse source paths are refused: {part}")

    resolved = expanded.resolve(strict=True)
    info = resolved.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Source path must be a regular file: {resolved}")
    if info.st_size > MAX_INTAKE_BYTES:
        raise ValueError(
            f"Source file exceeds {MAX_INTAKE_BYTES // (1024 * 1024)} MiB intake guard "
            f"({info.st_size} bytes): {resolved.name}"
        )
    return resolved


def _decode_text_smart(raw: bytes) -> tuple[str, str]:
    """Decode text trying utf-8-sig, utf-8, gb18030, then gbk, returning (text, encoding)."""
    if raw.startswith(codecs.BOM_UTF8):
        try:
            text = raw.decode("utf-8-sig")
            return text.replace("\r\n", "\n").replace("\r", "\n"), "utf-8-sig"
        except UnicodeDecodeError:
            pass

    for encoding in ("utf-8", "gb18030", "gbk"):
        try:
            text = raw.decode(encoding)
            return text.replace("\r\n", "\n").replace("\r", "\n"), encoding
        except UnicodeDecodeError:
            continue

    raise UnicodeError(
        "Unable to decode source text with utf-8-sig, utf-8, gb18030, or gbk"
    )


def _extract_markdown_outline_and_units(
    text: str, body_start_idx: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract heading outline and heading-delimited section units from Markdown text."""
    lines = text.splitlines()
    headings: list[tuple[int, int, str]] = []
    in_fence: str | None = None

    for idx in range(body_start_idx, len(lines)):
        line = lines[idx]
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if in_fence is None:
                in_fence = marker[0]
            elif marker[0] == in_fence:
                in_fence = None
            continue
        if in_fence is not None:
            continue
        heading_match = _ALL_HEADING_RE.match(line)
        if heading_match:
            hashes, title_text = heading_match.groups()
            headings.append((idx, len(hashes), title_text.strip()))

    outline = [
        {"level": level, "heading": heading, "line": idx + 1}
        for idx, level, heading in headings
    ]

    units: list[dict[str, Any]] = []
    if not headings:
        body_text = "\n".join(lines[body_start_idx:]).strip()
        if body_text:
            units.append(
                {
                    "locator_start": f"line:{body_start_idx + 1}",
                    "locator_end": f"line:{len(lines)}",
                    "heading_hint": "",
                    "text": body_text,
                }
            )
        return outline, units

    if headings[0][0] > body_start_idx:
        preamble_text = "\n".join(lines[body_start_idx : headings[0][0]]).strip()
        if preamble_text:
            units.append(
                {
                    "locator_start": f"line:{body_start_idx + 1}",
                    "locator_end": f"line:{headings[0][0]}",
                    "heading_hint": "Preamble",
                    "text": preamble_text,
                }
            )

    for pos, (start_idx, _level, heading) in enumerate(headings):
        end_idx = headings[pos + 1][0] if pos + 1 < len(headings) else len(lines)
        section_text = "\n".join(lines[start_idx:end_idx]).strip()
        if not section_text:
            continue
        units.append(
            {
                "locator_start": f"line:{start_idx + 1}",
                "locator_end": f"line:{end_idx}",
                "heading_hint": heading,
                "text": section_text,
            }
        )

    return outline, units


def _extract_plain_text_units(text: str) -> list[dict[str, Any]]:
    """Split plain text into paragraph-delimited units with source line locators."""
    lines = text.splitlines()
    units: list[dict[str, Any]] = []
    para_lines: list[str] = []
    para_start = 1

    for line_no, line in enumerate(lines, start=1):
        if line.strip():
            if not para_lines:
                para_start = line_no
            para_lines.append(line)
        else:
            if para_lines:
                units.append(
                    {
                        "locator_start": f"line:{para_start}",
                        "locator_end": f"line:{line_no - 1}",
                        "heading_hint": "",
                        "text": "\n".join(para_lines).strip(),
                    }
                )
                para_lines = []

    if para_lines:
        units.append(
            {
                "locator_start": f"line:{para_start}",
                "locator_end": f"line:{len(lines)}",
                "heading_hint": "",
                "text": "\n".join(para_lines).strip(),
            }
        )
    return units


class _HTMLDocumentParser(HTMLParser):
    """Stdlib HTML extractor preserving paragraph breaks, title, and h1-h6 outline."""

    _IGNORED_TAGS = frozenset({"script", "style", "noscript"})
    _BLOCK_TAGS = frozenset(
        {
            "p",
            "div",
            "section",
            "article",
            "main",
            "header",
            "footer",
            "li",
            "tr",
            "blockquote",
            "pre",
            "br",
            "hr",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignored_depth = 0
        self._in_title = False
        self._heading_level: int | None = None
        self._heading_buf: list[str] = []
        self._title_buf: list[str] = []
        self._current_block: list[str] = []
        self.blocks: list[tuple[str, str]] = []
        self.outline: list[dict[str, Any]] = []
        self._active_heading = ""

    def _flush_block(self) -> None:
        raw = " ".join(part.strip() for part in self._current_block if part.strip())
        cleaned = re.sub(r"\s+", " ", raw).strip()
        if cleaned:
            self.blocks.append((self._active_heading, cleaned))
        self._current_block = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        lowered = tag.lower()
        if lowered in self._IGNORED_TAGS:
            self._ignored_depth += 1
            return
        if self._ignored_depth:
            return
        if lowered == "title":
            self._in_title = True
        elif lowered in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._flush_block()
            self._heading_level = int(lowered[1])
            self._heading_buf = []
        elif lowered in self._BLOCK_TAGS:
            self._flush_block()

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in self._IGNORED_TAGS:
            self._ignored_depth = max(0, self._ignored_depth - 1)
            return
        if self._ignored_depth:
            return
        if lowered == "title":
            self._in_title = False
        elif lowered in {"h1", "h2", "h3", "h4", "h5", "h6"} and self._heading_level is not None:
            heading_text = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip()
            if heading_text:
                self.outline.append(
                    {
                        "level": self._heading_level,
                        "heading": heading_text,
                        "line": len(self.blocks) + 1,
                    }
                )
                self._active_heading = heading_text
                self.blocks.append((heading_text, f"{'#' * self._heading_level} {heading_text}"))
            self._heading_level = None
            self._heading_buf = []
        elif lowered in self._BLOCK_TAGS:
            self._flush_block()

    def handle_data(self, data: str) -> None:
        if self._ignored_depth or not data:
            return
        if self._in_title:
            self._title_buf.append(data)
            return
        if self._heading_level is not None:
            self._heading_buf.append(data)
            return
        if data.strip():
            self._current_block.append(data)

    @property
    def title(self) -> str:
        return re.sub(r"\s+", " ", "".join(self._title_buf)).strip()

    def finish(self) -> None:
        self._flush_block()


def _import_fitz() -> Any | None:
    """Lazy-import optional PyMuPDF (`fitz` / `pymupdf`) without requiring it at runtime."""
    try:
        import fitz  # type: ignore[import-not-found]

        return fitz
    except ImportError:
        try:
            import pymupdf  # type: ignore[import-not-found]

            return pymupdf
        except ImportError:
            return None


def _detect_pdf_layout_signals(page_texts: list[str]) -> tuple[bool, list[str]]:
    """Detect replacement glyphs, broken multi-column lines, or heavy math formula artifacts."""
    reasons: list[str] = []
    combined = "\n".join(page_texts)
    if not combined.strip():
        return False, reasons

    replacement_count = combined.count("\ufffd")
    pua_count = len(_PUA_GLYPH_RE.findall(combined))
    if replacement_count >= 3 or pua_count >= 5:
        reasons.append(
            f"garbled_glyphs(replacement={replacement_count}, pua={pua_count})"
        )

    non_empty_lines = [line.strip() for line in combined.splitlines() if line.strip()]
    if len(non_empty_lines) >= 20:
        tiny_lines = sum(1 for line in non_empty_lines if len(line) <= 2)
        if tiny_lines / len(non_empty_lines) >= 0.35:
            reasons.append(
                f"fragmented_lines({tiny_lines}/{len(non_empty_lines)} lines <=2 chars)"
            )

    math_hits = len(_MATH_SYMBOL_RE.findall(combined))
    if math_hits >= 12 and (replacement_count > 0 or pua_count > 0 or len(reasons) > 0):
        reasons.append(f"formula_artifacts(math_symbols={math_hits})")

    return bool(reasons), reasons


def _split_oversized_text(text: str, max_chunk_chars: int) -> list[str]:
    """Split a single text block exceeding `max_chunk_chars` along natural boundaries."""
    if len(text) <= max_chunk_chars:
        return [text]

    pieces: list[str] = []

    def _split_hard(segment: str) -> list[str]:
        result: list[str] = []
        cursor = 0
        total = len(segment)
        while cursor < total:
            end = min(total, cursor + max_chunk_chars)
            if end < total:
                window_start = cursor + int(max_chunk_chars * 0.8)
                split_at = -1
                for sep in ("\n", "。", ". ", "；", "; ", " "):
                    pos = segment.rfind(sep, window_start, end)
                    if pos > split_at:
                        split_at = pos + len(sep)
                if split_at > cursor:
                    end = split_at
            chunk_part = segment[cursor:end].strip()
            if chunk_part:
                result.append(chunk_part)
            cursor = end
        return result

    paragraphs = [part.strip() for part in re.split(r"\n{2,}", text) if part.strip()]
    current = ""
    for para in paragraphs:
        if len(para) > max_chunk_chars:
            if current:
                pieces.append(current)
                current = ""
            lines = para.splitlines()
            line_buf = ""
            for line in lines:
                if len(line) > max_chunk_chars:
                    if line_buf:
                        pieces.append(line_buf)
                        line_buf = ""
                    pieces.extend(_split_hard(line))
                    continue
                candidate = f"{line_buf}\n{line}" if line_buf else line
                if len(candidate) <= max_chunk_chars:
                    line_buf = candidate
                else:
                    if line_buf:
                        pieces.append(line_buf)
                    line_buf = line
            if line_buf:
                pieces.append(line_buf)
            continue

        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= max_chunk_chars:
            current = candidate
        else:
            if current:
                pieces.append(current)
            current = para

    if current:
        pieces.append(current)
    return pieces


def _make_preview(text: str, limit: int = 200) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= limit:
        return compact
    return compact[: max(1, limit - 1)].rstrip() + "…"


def _pack_units_into_chunks(
    units: list[dict[str, Any]], max_chunk_chars: int
) -> list[dict[str, Any]]:
    """Pack ordered logical units into chunks of at most `max_chunk_chars` characters."""
    expanded: list[dict[str, Any]] = []
    for unit in units:
        text = str(unit.get("text", "")).strip()
        if not text:
            continue
        if len(text) <= max_chunk_chars:
            expanded.append(
                {
                    "locator_start": unit["locator_start"],
                    "locator_end": unit["locator_end"],
                    "heading_hint": unit.get("heading_hint", ""),
                    "text": text,
                }
            )
        else:
            for part in _split_oversized_text(text, max_chunk_chars):
                expanded.append(
                    {
                        "locator_start": unit["locator_start"],
                        "locator_end": unit["locator_end"],
                        "heading_hint": unit.get("heading_hint", ""),
                        "text": part,
                    }
                )

    chunks: list[dict[str, Any]] = []
    current_texts: list[str] = []
    current_len = 0
    loc_start = ""
    loc_end = ""
    heading_hint = ""

    def _flush() -> None:
        nonlocal current_texts, current_len, loc_start, loc_end, heading_hint
        if not current_texts:
            return
        body = "\n\n".join(current_texts)
        chunks.append(
            {
                "chunk_index": len(chunks) + 1,
                "locator_start": loc_start,
                "locator_end": loc_end,
                "heading_hint": heading_hint,
                "char_count": len(body),
                "preview": _make_preview(body),
                "text": body,
            }
        )
        current_texts = []
        current_len = 0
        loc_start = ""
        loc_end = ""
        heading_hint = ""

    for unit in expanded:
        text = unit["text"]
        sep_len = 2 if current_texts else 0
        if current_texts and current_len + sep_len + len(text) > max_chunk_chars:
            _flush()
            sep_len = 0
        if not current_texts:
            loc_start = unit["locator_start"]
            heading_hint = unit["heading_hint"]
        elif not heading_hint and unit["heading_hint"]:
            heading_hint = unit["heading_hint"]
        loc_end = unit["locator_end"]
        current_texts.append(text)
        current_len += sep_len + len(text)

    _flush()
    return chunks


def _toc_heading_for_page(toc_entries: list[dict[str, Any]], page_num: int) -> str:
    matched = ""
    for item in toc_entries:
        page = item.get("page")
        if isinstance(page, int) and page <= page_num:
            matched = str(item.get("heading", ""))
    return matched or f"Page {page_num}"


def ingest_material(
    source_path: str | Path,
    *,
    max_chunk_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    ocr: bool = False,
    xberg: bool | str | None = None,
    officecli: bool | str | None = None,
) -> dict[str, Any]:
    """Read-only preprocessor normalizing local material into a structured Intake Bundle."""
    if type(max_chunk_chars) is not int or max_chunk_chars < 1:
        raise ValueError("max_chunk_chars must be a positive integer")

    resolved = _resolve_local_source(source_path)
    ext = resolved.suffix.lower()
    if ext not in SUPPORTED_INTAKE_EXTENSIONS:
        raise ValueError(
            f"Unsupported intake material extension {ext or '(none)'!r}; "
            f"supported: {', '.join(sorted(SUPPORTED_INTAKE_EXTENSIONS))}"
        )

    raw_bytes = secure_read_source_bytes(resolved.parent, resolved.name)
    source_sha256 = _sha256_bytes(raw_bytes)
    size_bytes = len(raw_bytes)

    detected_encoding: str | None = None
    parser_name = "unknown"
    title_hint = resolved.stem
    frontmatter_present = False
    frontmatter: dict[str, Any] = {}
    outline: list[dict[str, Any]] = []
    units: list[dict[str, Any]] = []
    warnings: list[str] = []
    recommended_parser: str | None = None
    parser_handoff_hint = ""
    mineru_available = shutil.which("mineru") is not None
    pdf_quality: dict[str, Any] | None = None
    page_count_or_units = 0

    xberg_bin = xberg.strip() if isinstance(xberg, str) and xberg.strip() else None
    officecli_bin = (
        officecli.strip() if isinstance(officecli, str) and officecli.strip() else None
    )

    if ext in {".md", ".txt"}:
        text, detected_encoding = _decode_text_smart(raw_bytes)
        if ext == ".md":
            parser_name = "markdown"
            meta, body_start_idx = parse_frontmatter(text)
            frontmatter_present = body_start_idx > 0
            frontmatter = meta
            outline, units = _extract_markdown_outline_and_units(text, body_start_idx)
            fm_title = str(meta.get("title", "")).strip()
            if fm_title:
                title_hint = fm_title
            elif outline:
                h1 = next((item["heading"] for item in outline if item["level"] == 1), None)
                title_hint = h1 or outline[0]["heading"]
            page_count_or_units = len(units)
        else:
            parser_name = "text"
            units = _extract_plain_text_units(text)
            page_count_or_units = len(units)

    elif ext == ".pdf":
        fitz_mod = _import_fitz()
        if fitz_mod is None:
            parser_name = "unavailable"
            recommended_parser = "mineru"
            availability_note = (
                "local `mineru` CLI detected on PATH"
                if mineru_available
                else "install local `mineru` CLI (or PyMuPDF + optional `--ocr --xberg <path>`)"
            )
            parser_handoff_hint = (
                "PyMuPDF (fitz) is not installed. For complex, scanned, or formula-heavy PDFs, "
                f"parse via local `mineru` CLI ({availability_note}) or re-run with `--ocr --xberg <path>`."
            )
            warnings.append(
                "PyMuPDF (fitz) is not installed; PDF text extraction could not run locally."
            )
            pdf_quality = {
                "total_pages": 0,
                "empty_pages": 0,
                "empty_page_ratio": 0.0,
                "formula_or_layout_suspect": False,
                "layout_signals": [],
                "mineru_available": mineru_available,
            }
        elif ocr:
            try:
                parsed = _research_parse_document(resolved, ocr=True, xberg=xberg_bin)
                parser_name = f"{parsed.get('parser', 'pymupdf')}+ocr"
                title_hint = str(parsed.get("title") or resolved.stem).strip() or resolved.stem
                warnings.extend(str(w) for w in parsed.get("warnings", []))
                page_texts: list[str] = []
                for idx, unit in enumerate(parsed.get("units", []), start=1):
                    text = str(unit.get("text", "")).replace("\r\n", "\n").replace("\r", "\n")
                    page_texts.append(text)
                    loc = str(unit.get("locator") or f"pdf:page:{idx}")
                    if text.strip():
                        units.append(
                            {
                                "locator_start": loc,
                                "locator_end": loc,
                                "heading_hint": f"Page {idx}",
                                "text": text.strip(),
                            }
                        )
                total_pages = len(page_texts)
                empty_pages = sum(
                    1 for t in page_texts if len(t.strip()) < PDF_EMPTY_PAGE_CHAR_THRESHOLD
                )
                empty_ratio = round(empty_pages / total_pages, 4) if total_pages else 0.0
                layout_suspect, layout_signals = _detect_pdf_layout_signals(page_texts)
                page_count_or_units = total_pages
                pdf_quality = {
                    "total_pages": total_pages,
                    "empty_pages": empty_pages,
                    "empty_page_ratio": empty_ratio,
                    "formula_or_layout_suspect": layout_suspect,
                    "layout_signals": layout_signals,
                    "mineru_available": mineru_available,
                }
                if total_pages > 0 and empty_ratio >= PDF_EMPTY_PAGE_RATIO_THRESHOLD:
                    recommended_parser = "mineru"
                    parser_handoff_hint = (
                        f"Even after OCR, {empty_pages}/{total_pages} pages remain sparse "
                        "(<40 chars). Consider local `mineru` CLI for layout-heavy/scanned PDFs."
                    )
            except (RuntimeError, ValueError, OSError) as exc:
                parser_name = "unavailable"
                recommended_parser = "mineru"
                warnings.append(f"PDF OCR extraction failed: {exc}")
                parser_handoff_hint = (
                    "Local OCR extraction failed. Use local `mineru` CLI "
                    f"(mineru_available={mineru_available}) or verify local `xberg` installation."
                )
                pdf_quality = {
                    "total_pages": 0,
                    "empty_pages": 0,
                    "empty_page_ratio": 0.0,
                    "formula_or_layout_suspect": False,
                    "layout_signals": [],
                    "mineru_available": mineru_available,
                }
        else:
            parser_name = "pymupdf"
            page_texts = []
            try:
                with fitz_mod.open(stream=raw_bytes, filetype="pdf") as doc:
                    if getattr(doc, "needs_pass", False):
                        raise RuntimeError(
                            f"PDF is encrypted/password-protected: {resolved.name}"
                        )
                    meta_title = ""
                    if getattr(doc, "metadata", None):
                        meta_title = str(doc.metadata.get("title") or "").strip()
                    if meta_title:
                        title_hint = meta_title

                    if hasattr(doc, "get_toc"):
                        try:
                            raw_toc = doc.get_toc() or []
                        except Exception:
                            raw_toc = []
                        for entry in raw_toc:
                            if isinstance(entry, (list, tuple)) and len(entry) >= 3:
                                level, heading, page_num = entry[0], entry[1], entry[2]
                                heading_str = str(heading).strip()
                                if heading_str:
                                    outline.append(
                                        {
                                            "level": int(level),
                                            "heading": heading_str,
                                            "page": int(page_num),
                                            "locator": f"pdf:page:{int(page_num)}",
                                        }
                                    )

                    for idx, page in enumerate(doc, start=1):
                        text = (
                            str(page.get_text("text") or "")
                            .replace("\r\n", "\n")
                            .replace("\r", "\n")
                        )
                        page_texts.append(text)
                        stripped = text.strip()
                        if stripped:
                            units.append(
                                {
                                    "locator_start": f"pdf:page:{idx}",
                                    "locator_end": f"pdf:page:{idx}",
                                    "heading_hint": _toc_heading_for_page(outline, idx),
                                    "text": stripped,
                                }
                            )
            except RuntimeError:
                raise
            except Exception as exc:
                raise RuntimeError(
                    f"Failed to extract PDF '{resolved.name}': {exc}"
                ) from exc

            total_pages = len(page_texts)
            empty_pages = sum(
                1 for t in page_texts if len(t.strip()) < PDF_EMPTY_PAGE_CHAR_THRESHOLD
            )
            empty_ratio = round(empty_pages / total_pages, 4) if total_pages else 0.0
            layout_suspect, layout_signals = _detect_pdf_layout_signals(page_texts)
            page_count_or_units = total_pages
            pdf_quality = {
                "total_pages": total_pages,
                "empty_pages": empty_pages,
                "empty_page_ratio": empty_ratio,
                "formula_or_layout_suspect": layout_suspect,
                "layout_signals": layout_signals,
                "mineru_available": mineru_available,
            }

            if total_pages > 0 and empty_ratio >= PDF_EMPTY_PAGE_RATIO_THRESHOLD:
                recommended_parser = "mineru"
                mineru_status = (
                    "detected on PATH" if mineru_available else "not detected on PATH"
                )
                warnings.append(
                    f"Scanned or image-heavy PDF detected: {empty_pages}/{total_pages} pages "
                    f"({int(empty_ratio * 100)}%) contain fewer than {PDF_EMPTY_PAGE_CHAR_THRESHOLD} chars."
                )
                parser_handoff_hint = (
                    "This PDF appears scanned, image-heavy, or complex. Parse it locally via "
                    f"`mineru` CLI ({mineru_status}) or re-run intake with `--ocr --xberg <path>`."
                )
            elif layout_suspect:
                recommended_parser = "mineru"
                mineru_status = (
                    "detected on PATH" if mineru_available else "not detected on PATH"
                )
                warnings.append(
                    "Suspicious PDF layout/formula extraction signals detected: "
                    + ", ".join(layout_signals)
                )
                parser_handoff_hint = (
                    "Complex layout or mathematical formula artifacts detected. For higher "
                    f"fidelity, parse locally via `mineru` CLI ({mineru_status})."
                )

    elif ext in {".html", ".htm"}:
        text, detected_encoding = _decode_text_smart(raw_bytes)
        parser_name = "html.parser"
        html_parser = _HTMLDocumentParser()
        html_parser.feed(text)
        html_parser.finish()
        outline = html_parser.outline
        if html_parser.title:
            title_hint = html_parser.title
        elif outline:
            title_hint = outline[0]["heading"]
        for idx, (heading, block_text) in enumerate(html_parser.blocks, start=1):
            units.append(
                {
                    "locator_start": f"html:block:{idx}",
                    "locator_end": f"html:block:{idx}",
                    "heading_hint": heading,
                    "text": block_text,
                }
            )
        page_count_or_units = len(units)

    elif ext in {".docx", ".pptx", ".xlsx"}:
        try:
            parsed = _research_parse_document(resolved, officecli=officecli_bin)
            parser_name = str(parsed.get("parser") or "officecli")
            title_hint = str(parsed.get("title") or resolved.stem).strip() or resolved.stem
            warnings.extend(str(w) for w in parsed.get("warnings", []))
            for idx, unit in enumerate(parsed.get("units", []), start=1):
                unit_text = str(unit.get("text", "")).strip()
                if not unit_text:
                    continue
                loc = str(unit.get("locator") or f"office:unit:{idx}")
                units.append(
                    {
                        "locator_start": loc,
                        "locator_end": loc,
                        "heading_hint": "",
                        "text": unit_text,
                    }
                )
            page_count_or_units = len(units)
        except (RuntimeError, ValueError, OSError) as exc:
            parser_name = "unavailable"
            recommended_parser = "officecli"
            warnings.append(f"Office document extraction unavailable for {ext}: {exc}")
            parser_handoff_hint = (
                "Install or configure local `officecli` (`--officecli <path>`) to extract "
                f"{ext} files, or export the document to Markdown/PDF first."
            )

    chunks = _pack_units_into_chunks(units, max_chunk_chars)
    full_text = "\n\n".join(chunk["text"] for chunk in chunks)
    total_chars = len(full_text)
    spoken_duration_sec = (
        estimate_spoken_duration("", full_text)["duration_sec"] if full_text else 0.0
    )

    return {
        "schema_version": 1,
        "source_path": str(resolved),
        "source_name": resolved.name,
        "extension": ext,
        "size_bytes": size_bytes,
        "source_sha256": source_sha256,
        "detected_encoding": detected_encoding,
        "parser": parser_name,
        "title_hint": title_hint,
        "frontmatter_present": frontmatter_present,
        "frontmatter": frontmatter,
        "recommended_parser": recommended_parser,
        "parser_handoff_hint": parser_handoff_hint,
        "mineru_available": mineru_available,
        "pdf_quality": pdf_quality,
        "is_long_document": len(chunks) > 1,
        "max_chunk_chars": max_chunk_chars,
        "outline": outline,
        "chunks": chunks,
        "stats": {
            "total_chars": total_chars,
            "spoken_duration_sec": spoken_duration_sec,
            "chunk_count": len(chunks),
            "page_count_or_units": page_count_or_units,
        },
        "warnings": warnings,
    }


def _resolve_local_entry(source_path: str | Path) -> Path:
    """Validate and resolve a safe local regular file or directory without mutating it."""
    raw = str(source_path).strip()
    if not raw:
        raise ValueError("Source path cannot be empty")
    if _URL_SCHEME_RE.match(raw) or raw.startswith(("\\\\", "//")):
        raise ValueError("Intake accepts local paths only, not URLs or UNC paths")

    candidate = Path(raw)
    if ".." in candidate.parts:
        raise ValueError(f"Path traversal is not allowed in source path: {raw!r}")

    ads_tail = raw[2:] if os.name == "nt" and len(raw) >= 2 and raw[1] == ":" else raw
    if ":" in ads_tail:
        raise ValueError(f"Alternate data streams / invalid colons are not allowed: {raw!r}")

    expanded = candidate.expanduser().absolute()
    if not expanded.exists() and not expanded.is_symlink():
        raise FileNotFoundError(f"Source path not found: {source_path}")

    for part in reversed([expanded, *expanded.parents]):
        if part.exists() or part.is_symlink():
            if _is_link_or_reparse(part):
                raise ValueError(f"Linked or reparse source paths are refused: {part}")

    resolved = expanded.resolve(strict=True)
    info = resolved.lstat()
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ValueError(f"Source path must be a regular file or directory: {resolved}")
    return resolved


def _expand_supported_dir_files(root_dir: Path) -> list[Path]:
    """Recursively collect supported files in deterministic order, skipping hidden/links."""
    discovered: list[tuple[str, Path]] = []
    for current_dir, dirnames, filenames in os.walk(root_dir, followlinks=False):
        current_path = Path(current_dir)
        safe_dirs: list[str] = []
        for dirname in sorted(dirnames, key=str.casefold):
            if dirname.startswith("."):
                continue
            sub = current_path / dirname
            try:
                if _is_link_or_reparse(sub):
                    continue
            except OSError:
                continue
            safe_dirs.append(dirname)
        dirnames[:] = safe_dirs

        for fname in sorted(filenames, key=str.casefold):
            if fname.startswith("."):
                continue
            if Path(fname).suffix.lower() not in SUPPORTED_INTAKE_EXTENSIONS:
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
            resolved = candidate.resolve(strict=True)
            rel_posix = resolved.relative_to(root_dir).as_posix()
            discovered.append((rel_posix, resolved))

    discovered.sort(key=lambda item: (item[0].casefold(), item[0]))
    return [path for _, path in discovered]


def _meaningful_source_tokens(bundle: dict[str, Any]) -> set[str]:
    """Extract meaningful CJK/EN tokens from a single ingested source bundle."""
    pieces: list[str] = []
    title = str(bundle.get("title_hint") or "").strip()
    if title:
        pieces.append(title)
    stem = Path(str(bundle.get("source_name") or "")).stem
    if stem:
        pieces.append(stem)
    for item in (bundle.get("outline") or [])[:40]:
        heading = str(item.get("heading") or "").strip()
        if heading:
            pieces.append(heading)
    budget = 20000
    for chunk in bundle.get("chunks") or []:
        text = str(chunk.get("text") or "")
        if not text:
            continue
        if len(text) >= budget:
            pieces.append(text[:budget])
            break
        pieces.append(text)
        budget -= len(text)

    combined = "\n".join(pieces)
    tokens: set[str] = set()
    for term in _extract_terms(combined):
        if len(term) < 2 or term.isdigit():
            continue
        if term in _CJK_STOP_BIGRAMS or term in _EN_STOPWORDS:
            continue
        tokens.add(term)
    return tokens


def _cluster_sources(
    sources: list[dict[str, Any]],
    token_sets: list[set[str]],
    *,
    min_jaccard: float = CLUSTER_JACCARD_THRESHOLD,
) -> list[dict[str, Any]]:
    """Group succeeded sources into connected components by token Jaccard similarity."""
    count = len(sources)
    if count == 0:
        return []

    parent = list(range(count))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    for idx_a in range(count):
        tok_a = token_sets[idx_a]
        if not tok_a:
            continue
        for idx_b in range(idx_a + 1, count):
            tok_b = token_sets[idx_b]
            if not tok_b:
                continue
            union_size = len(tok_a | tok_b)
            if union_size == 0:
                continue
            jaccard = len(tok_a & tok_b) / union_size
            if jaccard >= min_jaccard:
                _union(idx_a, idx_b)

    components: dict[int, list[int]] = {}
    for idx in range(count):
        root = _find(idx)
        components.setdefault(root, []).append(idx)

    clusters: list[dict[str, Any]] = []
    for cluster_idx, (_root, member_indices) in enumerate(
        sorted(components.items(), key=lambda pair: pair[0]), start=1
    ):
        term_df: Counter[str] = Counter()
        for member in member_indices:
            for tok in token_sets[member]:
                term_df[tok] += 1
        shared = (
            [
                term
                for term, df in sorted(
                    ((t, c) for t, c in term_df.items() if c >= 2),
                    key=lambda item: (-item[1], item[0]),
                )[:10]
            ]
            if len(member_indices) >= 2
            else []
        )
        clusters.append(
            {
                "cluster_id": cluster_idx,
                "sources": [sources[i]["source_path"] for i in member_indices],
                "source_names": [sources[i]["source_name"] for i in member_indices],
                "shared_terms": shared,
            }
        )
    return clusters


def ingest_materials(
    source_paths: Sequence[str | Path],
    *,
    max_chunk_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    max_files: int = DEFAULT_MAX_BATCH_FILES,
    ocr: bool = False,
    xberg: bool | str | None = None,
    officecli: bool | str | None = None,
) -> dict[str, Any]:
    """Read-only batch preprocessor for multiple local files and/or directories with clustering."""
    if (
        isinstance(source_paths, (str, bytes))
        or not isinstance(source_paths, Sequence)
        or not source_paths
    ):
        raise ValueError("source_paths must be a non-empty sequence of local file or directory paths")
    if type(max_chunk_chars) is not int or max_chunk_chars < 1:
        raise ValueError("max_chunk_chars must be a positive integer")
    if type(max_files) is not int or max_files < 1:
        raise ValueError("max_files must be a positive integer")

    candidate_files: list[Path] = []
    seen_resolved: set[Path] = set()
    failed_sources: list[dict[str, str]] = []

    for raw_item in source_paths:
        try:
            resolved = _resolve_local_entry(raw_item)
        except (ValueError, OSError) as exc:
            failed_sources.append({"source_path": str(raw_item), "error": str(exc)})
            continue

        if resolved.is_dir():
            for discovered in _expand_supported_dir_files(resolved):
                if discovered not in seen_resolved:
                    seen_resolved.add(discovered)
                    candidate_files.append(discovered)
        else:
            if resolved not in seen_resolved:
                seen_resolved.add(resolved)
                candidate_files.append(resolved)

    truncated_by_max_files = len(candidate_files) > max_files
    skipped_overflow_count = max(0, len(candidate_files) - max_files)
    selected_files = candidate_files[:max_files]

    sources: list[dict[str, Any]] = []
    for file_path in selected_files:
        try:
            bundle = ingest_material(
                file_path,
                max_chunk_chars=max_chunk_chars,
                ocr=ocr,
                xberg=xberg,
                officecli=officecli,
            )
        except (ValueError, OSError, UnicodeError, RuntimeError) as exc:
            failed_sources.append({"source_path": str(file_path), "error": str(exc)})
            continue
        sources.append(bundle)

    token_sets = [_meaningful_source_tokens(src) for src in sources]
    global_df: Counter[str] = Counter()
    for tok_set in token_sets:
        for tok in tok_set:
            global_df[tok] += 1

    shared_terms = [
        {"term": term, "source_count": count}
        for term, count in sorted(
            ((t, c) for t, c in global_df.items() if c >= 2),
            key=lambda item: (-item[1], item[0]),
        )[:20]
    ]
    source_clusters = _cluster_sources(sources, token_sets, min_jaccard=CLUSTER_JACCARD_THRESHOLD)

    aggregate_stats = {
        "total_sources": len(sources) + len(failed_sources),
        "succeeded_count": len(sources),
        "failed_count": len(failed_sources),
        "total_chars": sum(int(src["stats"]["total_chars"]) for src in sources),
        "total_spoken_duration_sec": round(
            sum(float(src["stats"]["spoken_duration_sec"]) for src in sources), 1
        ),
        "total_chunks": sum(int(src["stats"]["chunk_count"]) for src in sources),
        "mineru_recommended_sources": [
            src["source_path"] for src in sources if src.get("recommended_parser") == "mineru"
        ],
    }

    synthesis_guidance = (
        "Cluster and synthesize across sources by topic (never 1 branch per raw file): "
        "merge overlapping points into canonical leaves and note scope boundaries for "
        "divergent claims per assets/forest/multi_source_synthesis_sop.md."
    )

    return {
        "schema_version": 1,
        "mode": "multi",
        "input_paths": [str(p) for p in source_paths],
        "max_files": max_files,
        "truncated_by_max_files": truncated_by_max_files,
        "skipped_overflow_count": skipped_overflow_count,
        "sources": sources,
        "failed_sources": failed_sources,
        "shared_terms": shared_terms,
        "source_clusters": source_clusters,
        "aggregate_stats": aggregate_stats,
        "synthesis_guidance": synthesis_guidance,
    }


# ---------------------------------------------------------------------------
# External Provenance & Dedup Ledger (SQLite in KR external state root)
# ---------------------------------------------------------------------------


def _resolve_ledger_db_path(
    db_path: Path | str | None = None,
    *,
    state_root: Path | str | None = None,
    vault_root: Path | str | None = None,
) -> Path:
    if db_path is not None:
        resolved = Path(db_path).expanduser().resolve()
    elif state_root is not None:
        resolved = Path(state_root).expanduser().resolve() / LEDGER_FILENAME
    else:
        resolved = default_state_root() / LEDGER_FILENAME

    for ancestor in (resolved.parent, *resolved.parent.parents):
        if (ancestor / ".obsidian").is_dir():
            raise ValueError(
                f"Forest ingest ledger must not be stored inside an Obsidian Vault: {resolved}"
            )
    if vault_root is not None:
        vr = Path(vault_root).expanduser().resolve()
        if resolved == vr or vr in resolved.parents:
            raise ValueError(
                f"Forest ingest ledger must remain outside the Vault root: {resolved}"
            )
    return resolved


def _row_to_ledger_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "vault_id": str(row["vault_id"]),
        "source_sha256": str(row["source_sha256"]),
        "source_name": str(row["source_name"]),
        "source_path": str(row["source_path"]),
        "vault_archive_path": str(row["vault_archive_path"]),
        "tree": str(row["tree"]),
        "branch": str(row["branch"]),
        "leaf_ids": json.loads(row["leaf_ids_json"] or "[]"),
        "locators": json.loads(row["locators_json"] or "[]"),
        "status": str(row["status"]),
        "notes": str(row["notes"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


class ForestIngestLedger:
    """External SQLite provenance & deduplication ledger for Forest ingestion."""

    _SCHEMA_SQL = """
    CREATE TABLE IF NOT EXISTS ingest_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        vault_id TEXT NOT NULL,
        source_sha256 TEXT NOT NULL,
        source_name TEXT NOT NULL,
        source_path TEXT NOT NULL,
        vault_archive_path TEXT NOT NULL DEFAULT '',
        tree TEXT NOT NULL,
        branch TEXT NOT NULL,
        leaf_ids_json TEXT NOT NULL DEFAULT '[]',
        locators_json TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'ingested',
        notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (vault_id, source_sha256, tree, branch)
    );
    CREATE INDEX IF NOT EXISTS idx_ingest_vault_sha
        ON ingest_records (vault_id, source_sha256);
    CREATE INDEX IF NOT EXISTS idx_ingest_vault_name
        ON ingest_records (vault_id, source_name);
    CREATE INDEX IF NOT EXISTS idx_ingest_vault_tree
        ON ingest_records (vault_id, tree, updated_at);
    """

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        state_root: Path | str | None = None,
        vault_root: Path | str | None = None,
    ) -> None:
        self.db_path = _resolve_ledger_db_path(
            db_path, state_root=state_root, vault_root=vault_root
        )

    def _connect(self, *, create: bool = True) -> sqlite3.Connection:
        if create:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        if create:
            conn.executescript(self._SCHEMA_SQL)
        return conn

    def record_ingestion(
        self,
        vault_id: str,
        *,
        source_sha256: str,
        source_name: str,
        source_path: str = "",
        vault_archive_path: str = "",
        tree: str,
        branch: str,
        leaf_ids: tuple[str, ...] | list[str] = (),
        locators: tuple[str, ...] | list[str] = (),
        status: str = "ingested",
        notes: str = "",
    ) -> dict[str, Any]:
        if not str(vault_id).strip():
            raise ValueError("vault_id cannot be empty")
        if not str(source_sha256).strip():
            raise ValueError("source_sha256 cannot be empty")
        if not str(source_name).strip():
            raise ValueError("source_name cannot be empty")
        if not str(tree).strip() or not str(branch).strip():
            raise ValueError("tree and branch cannot be empty")

        now = _utc_now()
        clean_leaf_ids = [str(item) for item in leaf_ids if str(item).strip()]
        clean_locators = [str(item) for item in locators if str(item).strip()]

        with closing(self._connect(create=True)) as conn:
            with conn:
                existing = conn.execute(
                    """
                    SELECT * FROM ingest_records
                    WHERE vault_id = ? AND source_sha256 = ? AND tree = ? AND branch = ?
                    """,
                    (vault_id, source_sha256, tree, branch),
                ).fetchone()

                if existing is not None:
                    prev_leaves = json.loads(existing["leaf_ids_json"] or "[]")
                    prev_locators = json.loads(existing["locators_json"] or "[]")
                    merged_leaves = list(dict.fromkeys([*prev_leaves, *clean_leaf_ids]))
                    merged_locators = list(dict.fromkeys([*prev_locators, *clean_locators]))
                    final_source_path = source_path or str(existing["source_path"])
                    final_archive = vault_archive_path or str(existing["vault_archive_path"])
                    final_notes = notes if notes != "" else str(existing["notes"])
                    conn.execute(
                        """
                        UPDATE ingest_records
                        SET source_name = ?,
                            source_path = ?,
                            vault_archive_path = ?,
                            leaf_ids_json = ?,
                            locators_json = ?,
                            status = ?,
                            notes = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            source_name,
                            final_source_path,
                            final_archive,
                            json.dumps(merged_leaves, ensure_ascii=False),
                            json.dumps(merged_locators, ensure_ascii=False),
                            status,
                            final_notes,
                            now,
                            existing["id"],
                        ),
                    )
                    row = conn.execute(
                        "SELECT * FROM ingest_records WHERE id = ?", (existing["id"],)
                    ).fetchone()
                    return _row_to_ledger_dict(row)

                cursor = conn.execute(
                    """
                    INSERT INTO ingest_records (
                        vault_id, source_sha256, source_name, source_path,
                        vault_archive_path, tree, branch, leaf_ids_json,
                        locators_json, status, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        vault_id,
                        source_sha256,
                        source_name,
                        source_path,
                        vault_archive_path,
                        tree,
                        branch,
                        json.dumps(list(dict.fromkeys(clean_leaf_ids)), ensure_ascii=False),
                        json.dumps(list(dict.fromkeys(clean_locators)), ensure_ascii=False),
                        status,
                        notes,
                        now,
                        now,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM ingest_records WHERE id = ?", (cursor.lastrowid,)
                ).fetchone()
                return _row_to_ledger_dict(row)

    def find_matches(
        self,
        vault_id: str,
        *,
        source_sha256: str | None = None,
        source_name: str | None = None,
        tree: str | None = None,
    ) -> dict[str, Any]:
        exact_matches: list[dict[str, Any]] = []
        same_name_other_hash: list[dict[str, Any]] = []

        if not self.db_path.is_file():
            return {
                "vault_id": vault_id,
                "source_sha256": source_sha256,
                "source_name": source_name,
                "tree": tree,
                "exact_hash_matches": exact_matches,
                "same_name_other_hash_matches": same_name_other_hash,
            }

        with closing(self._connect(create=False)) as conn:
            table_exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ingest_records'"
            ).fetchone()
            if not table_exists:
                return {
                    "vault_id": vault_id,
                    "source_sha256": source_sha256,
                    "source_name": source_name,
                    "tree": tree,
                    "exact_hash_matches": exact_matches,
                    "same_name_other_hash_matches": same_name_other_hash,
                }

            if source_sha256:
                params: list[Any] = [vault_id, source_sha256]
                sql = (
                    "SELECT * FROM ingest_records "
                    "WHERE vault_id = ? AND source_sha256 = ?"
                )
                if tree is not None:
                    sql += " AND tree = ?"
                    params.append(tree)
                sql += " ORDER BY updated_at DESC, id DESC"
                exact_matches = [
                    _row_to_ledger_dict(row) for row in conn.execute(sql, params).fetchall()
                ]

            if source_name:
                params = [vault_id, source_name]
                sql = (
                    "SELECT * FROM ingest_records "
                    "WHERE vault_id = ? AND LOWER(source_name) = LOWER(?)"
                )
                if source_sha256:
                    sql += " AND source_sha256 != ?"
                    params.append(source_sha256)
                if tree is not None:
                    sql += " AND tree = ?"
                    params.append(tree)
                sql += " ORDER BY updated_at DESC, id DESC"
                same_name_other_hash = [
                    _row_to_ledger_dict(row) for row in conn.execute(sql, params).fetchall()
                ]

        return {
            "vault_id": vault_id,
            "source_sha256": source_sha256,
            "source_name": source_name,
            "tree": tree,
            "exact_hash_matches": exact_matches,
            "same_name_other_hash_matches": same_name_other_hash,
        }

    def list_records(
        self,
        vault_id: str,
        *,
        tree: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("limit must be an integer between 1 and 500")
        if not self.db_path.is_file():
            return []

        with closing(self._connect(create=False)) as conn:
            table_exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ingest_records'"
            ).fetchone()
            if not table_exists:
                return []
            params: list[Any] = [vault_id]
            sql = "SELECT * FROM ingest_records WHERE vault_id = ?"
            if tree is not None:
                sql += " AND tree = ?"
                params.append(tree)
            sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
            params.append(limit)
            return [_row_to_ledger_dict(row) for row in conn.execute(sql, params).fetchall()]


def record_ingestion(
    vault_id: str,
    *,
    source_sha256: str,
    source_name: str,
    source_path: str = "",
    vault_archive_path: str = "",
    tree: str,
    branch: str,
    leaf_ids: tuple[str, ...] | list[str] = (),
    locators: tuple[str, ...] | list[str] = (),
    status: str = "ingested",
    notes: str = "",
    db_path: Path | str | None = None,
    state_root: Path | str | None = None,
    vault_root: Path | str | None = None,
) -> dict[str, Any]:
    """Record or upsert one Forest ingestion provenance entry in the external SQLite ledger."""
    ledger = ForestIngestLedger(db_path=db_path, state_root=state_root, vault_root=vault_root)
    return ledger.record_ingestion(
        vault_id,
        source_sha256=source_sha256,
        source_name=source_name,
        source_path=source_path,
        vault_archive_path=vault_archive_path,
        tree=tree,
        branch=branch,
        leaf_ids=leaf_ids,
        locators=locators,
        status=status,
        notes=notes,
    )


def find_ledger_matches(
    vault_id: str,
    *,
    source_sha256: str | None = None,
    source_name: str | None = None,
    tree: str | None = None,
    db_path: Path | str | None = None,
    state_root: Path | str | None = None,
    vault_root: Path | str | None = None,
) -> dict[str, Any]:
    """Check the external ledger for exact SHA-256 duplicates and same-name v2 updates."""
    ledger = ForestIngestLedger(db_path=db_path, state_root=state_root, vault_root=vault_root)
    return ledger.find_matches(
        vault_id,
        source_sha256=source_sha256,
        source_name=source_name,
        tree=tree,
    )


def list_ledger_records(
    vault_id: str,
    *,
    tree: str | None = None,
    limit: int = 50,
    db_path: Path | str | None = None,
    state_root: Path | str | None = None,
    vault_root: Path | str | None = None,
) -> list[dict[str, Any]]:
    """List recent provenance entries from the external SQLite ledger."""
    ledger = ForestIngestLedger(db_path=db_path, state_root=state_root, vault_root=vault_root)
    return ledger.list_records(vault_id, tree=tree, limit=limit)


# ---------------------------------------------------------------------------
# Routing & Placement Suggester
# ---------------------------------------------------------------------------


def _extract_terms(text: str) -> list[str]:
    """Tokenize mixed Chinese/English text into CJK bigrams and normalized word tokens."""
    lowered = text.strip().casefold()
    if not lowered:
        return []
    terms: list[str] = []
    for run in _CJK_RUN_RE.findall(lowered):
        if len(run) == 1:
            terms.append(run)
        else:
            terms.extend(run[i : i + 2] for i in range(len(run) - 1))
    without_cjk = _CJK_RUN_RE.sub(" ", lowered)
    for token in _NON_CJK_TOKEN_RE.findall(without_cjk):
        if token in _EN_STOPWORDS:
            continue
        if len(token) >= 2 or token.isdigit():
            terms.append(token)
    return terms


def _build_query_profile(
    *,
    query: str | None,
    bundle: dict[str, Any] | None,
    max_terms: int = 60,
) -> tuple[dict[str, float], str]:
    """Return weighted query term importance map and short phrase for exact-match boosts."""
    weights: Counter[str] = Counter()
    phrase = ""

    if query and query.strip():
        clean_q = query.strip()
        phrase = clean_q.casefold() if len(clean_q) <= 60 else ""
        for term in _extract_terms(clean_q):
            weights[term] += 3.0

    if bundle is not None:
        title = str(bundle.get("title_hint") or "").strip()
        if title:
            if not phrase and len(title) <= 60:
                phrase = title.casefold()
            for term in _extract_terms(title):
                weights[term] += 3.5

        stem = Path(str(bundle.get("source_name") or "")).stem
        for term in _extract_terms(stem):
            weights[term] += 2.0

        outline_headings = [
            str(item.get("heading", "")) for item in bundle.get("outline", [])[:20]
        ]
        for heading in outline_headings:
            for term in _extract_terms(heading):
                weights[term] += 2.0

        chunks = bundle.get("chunks") or []
        if chunks:
            excerpt = str(chunks[0].get("text", ""))[:2400]
            for term in _extract_terms(excerpt):
                weights[term] += 1.0

    if not weights:
        return {}, phrase

    top_items = sorted(weights.items(), key=lambda pair: (-pair[1], pair[0]))[:max_terms]
    return dict(top_items), phrase


def _count_bands(leaves: tuple[ParsedLeaf, ...] | list[ParsedLeaf]) -> dict[str, int]:
    counts = {"short": 0, "medium": 0, "deep": 0, "oversized": 0, "empty": 0}
    for leaf in leaves:
        counts[leaf.size_band] = counts.get(leaf.size_band, 0) + 1
    return counts


def _scan_vault_branches(vault_root: Path) -> list[ParsedBranch]:
    """Scan `200_Area/<Tree>/*.md` branches safely, respecting EXCLUDED_TREE_DIRS and `_` skips."""
    forest_dir = vault_root / FOREST_ROOT_DIR
    if not forest_dir.exists():
        return []
    if not forest_dir.is_dir() or _is_link_or_reparse(forest_dir):
        raise ValueError(f"Forest root must be a regular directory: {FOREST_ROOT_DIR}")

    branches: list[ParsedBranch] = []
    for entry in sorted(os.scandir(forest_dir), key=lambda item: item.name.casefold()):
        if entry.name.startswith((".", "_")) or entry.name.casefold() in EXCLUDED_TREE_DIRS_FOLDED:
            continue
        tree_dir = forest_dir / entry.name
        if _is_link_or_reparse(tree_dir) or not tree_dir.is_dir():
            continue

        for child in sorted(os.scandir(tree_dir), key=lambda item: item.name.casefold()):
            if child.name.startswith((".", "_")):
                continue
            child_path = tree_dir / child.name
            if _is_link_or_reparse(child_path) or child_path.is_dir():
                continue
            if not child.name.casefold().endswith(".md"):
                continue

            rel = f"{FOREST_ROOT_DIR}/{entry.name}/{child.name}"
            raw_note = secure_read_source_bytes(vault_root, rel)
            if not is_forest_branch(raw_note):
                continue
            parsed = parse_branch(entry.name, Path(child.name).stem, rel, raw_note)
            branches.append(parsed)

    return branches


def suggest_forest_placement(
    vault_root: str | Path,
    vault_id: str,
    *,
    query: str | None = None,
    source_path: str | Path | None = None,
    top_trees: int = 3,
    top_branches: int = 5,
    top_leaves: int = 8,
    db_path: Path | str | None = None,
    state_root: Path | str | None = None,
) -> dict[str, Any]:
    """Suggest Tree/Branch placement, detect overlapping leaves, and run ledger dedup checks."""
    if (query is None or not str(query).strip()) and source_path is None:
        raise ValueError("Provide a non-empty `query` or a `source_path` for placement suggestion")
    if type(top_trees) is not int or top_trees < 1:
        raise ValueError("top_trees must be a positive integer")
    if type(top_branches) is not int or top_branches < 1:
        raise ValueError("top_branches must be a positive integer")
    if type(top_leaves) is not int or top_leaves < 1:
        raise ValueError("top_leaves must be a positive integer")

    resolved_vault = Path(vault_root).expanduser().resolve()
    if not resolved_vault.is_dir():
        raise FileNotFoundError(f"Vault directory does not exist: {resolved_vault}")

    # Enforce ledger-outside-vault invariant before reading the ledger.
    ledger = ForestIngestLedger(
        db_path=db_path, state_root=state_root, vault_root=resolved_vault
    )

    bundle: dict[str, Any] | None = None
    source_sha256: str | None = None
    source_name: str | None = None
    if source_path is not None:
        bundle = ingest_material(source_path)
        source_sha256 = bundle["source_sha256"]
        source_name = bundle["source_name"]

    ledger_matches = ledger.find_matches(
        vault_id,
        source_sha256=source_sha256,
        source_name=source_name,
    )

    query_weights, phrase = _build_query_profile(query=query, bundle=bundle)
    branches = _scan_vault_branches(resolved_vault)

    # Precompute tokenized field sets per branch and per leaf.
    branch_fields: list[dict[str, Any]] = []
    leaf_entries: list[dict[str, Any]] = []
    doc_freq: Counter[str] = Counter()

    for branch in branches:
        tags_raw = branch.frontmatter.get("tags", [])
        if isinstance(tags_raw, str):
            tags_list = [tags_raw]
        elif isinstance(tags_raw, list):
            tags_list = [str(t) for t in tags_raw]
        else:
            tags_list = []

        title_str = str(branch.frontmatter.get("title") or branch.branch)
        tree_terms = set(_extract_terms(branch.tree))
        title_terms = set(_extract_terms(f"{branch.branch} {title_str}"))
        tag_terms = set(_extract_terms(" ".join(tags_list)))
        preamble_terms = set(_extract_terms(branch.preamble))

        branch_all_terms = tree_terms | title_terms | tag_terms | preamble_terms
        branch_fields.append(
            {
                "branch": branch,
                "title": title_str,
                "tags": tags_list,
                "tree_terms": tree_terms,
                "title_terms": title_terms,
                "tag_terms": tag_terms,
                "preamble_terms": preamble_terms,
                "all_terms": branch_all_terms,
            }
        )

        if not branch.leaves:
            for term in branch_all_terms:
                doc_freq[term] += 1
            continue

        for leaf in branch.leaves:
            heading_terms = set(_extract_terms(leaf.heading))
            section_terms = set(_extract_terms(" ".join(leaf.section_path)))
            body_terms = set(_extract_terms(leaf.body))
            combined_terms = (
                tree_terms | title_terms | tag_terms | heading_terms | section_terms | body_terms
            )
            for term in combined_terms:
                doc_freq[term] += 1
            leaf_entries.append(
                {
                    "branch": branch,
                    "leaf": leaf,
                    "tree_terms": tree_terms,
                    "title_terms": title_terms,
                    "tag_terms": tag_terms,
                    "heading_terms": heading_terms,
                    "section_terms": section_terms,
                    "body_terms": body_terms,
                }
            )

    total_docs = max(1, len(leaf_entries) if leaf_entries else len(branches))
    idf_map: dict[str, float] = {}
    for term in query_weights:
        df = doc_freq.get(term, 0)
        idf_map[term] = math.log((total_docs + 1.0) / (df + 0.5)) + 1.0

    # Normalize query weights using smooth sqrt(tf) * idf so repeated terms don't explode scores.
    term_norm: dict[str, float] = {
        term: math.sqrt(weight) * idf_map[term] for term, weight in query_weights.items()
    }
    total_query_mass = sum(term_norm.values()) or 1.0

    # Score overlapping leaves.
    leaf_scores_by_branch: dict[tuple[str, str], list[dict[str, Any]]] = {}
    overlapping_leaves: list[dict[str, Any]] = []

    for entry in leaf_entries:
        leaf: ParsedLeaf = entry["leaf"]
        branch: ParsedBranch = entry["branch"]
        weighted_hit = 0.0
        matched_count = 0
        direct_leaf_hit = False

        for term, q_mass in term_norm.items():
            field_weight = 0.0
            if term in entry["heading_terms"]:
                field_weight = max(field_weight, 3.0)
                direct_leaf_hit = True
            if term in entry["tag_terms"] or term in entry["title_terms"]:
                field_weight = max(field_weight, 2.0)
            if term in entry["section_terms"] or term in entry["tree_terms"]:
                field_weight = max(field_weight, 1.5)
            if term in entry["body_terms"]:
                field_weight = max(field_weight, 1.2)
                direct_leaf_hit = True
            if field_weight > 0.0:
                matched_count += 1
                weighted_hit += q_mass * field_weight

        if matched_count == 0:
            continue

        coverage = matched_count / len(term_norm)
        score = (weighted_hit / total_query_mass) * 10.0 + coverage * 2.5
        if phrase:
            if phrase in leaf.heading.casefold():
                score += 4.0
                direct_leaf_hit = True
            elif phrase in leaf.body.casefold():
                score += 2.0
                direct_leaf_hit = True
        if not direct_leaf_hit:
            score *= 0.65

        row = {
            "leaf_id": leaf.leaf_id,
            "tree": leaf.tree,
            "branch": leaf.branch,
            "relative_path": leaf.relative_path,
            "heading": leaf.heading,
            "size_band": leaf.size_band,
            "duration_sec": leaf.duration_sec,
            "score": round(score, 4),
            "coverage": round(coverage, 3),
        }
        overlapping_leaves.append(row)
        leaf_scores_by_branch.setdefault((branch.tree, branch.branch), []).append(row)

    overlapping_leaves.sort(key=lambda row: (-row["score"], row["leaf_id"]))

    # Score candidate branches.
    candidate_branches: list[dict[str, Any]] = []
    branches_by_tree: dict[str, list[dict[str, Any]]] = {}

    for bf in branch_fields:
        branch = bf["branch"]
        meta_hit = 0.0
        meta_matched = 0
        for term, q_mass in term_norm.items():
            field_weight = 0.0
            if term in bf["title_terms"]:
                field_weight = max(field_weight, 3.0)
            if term in bf["tag_terms"]:
                field_weight = max(field_weight, 2.5)
            if term in bf["tree_terms"]:
                field_weight = max(field_weight, 1.8)
            if term in bf["preamble_terms"]:
                field_weight = max(field_weight, 1.2)
            if field_weight > 0.0:
                meta_matched += 1
                meta_hit += q_mass * field_weight

        meta_score = (meta_hit / total_query_mass) * 8.0 if meta_matched else 0.0
        if phrase and phrase in bf["title"].casefold():
            meta_score += 4.0

        matched_leaves = sorted(
            leaf_scores_by_branch.get((branch.tree, branch.branch), []),
            key=lambda item: (-item["score"], item["leaf_id"]),
        )
        if matched_leaves:
            top3 = matched_leaves[:3]
            max_leaf = top3[0]["score"]
            avg_top3 = sum(item["score"] for item in top3) / len(top3)
            multi_leaf_bonus = min(2.0, 0.5 * (len(matched_leaves) - 1))
            branch_score = meta_score * 0.55 + max_leaf * 0.65 + avg_top3 * 0.25 + multi_leaf_bonus
        else:
            branch_score = meta_score

        branch_row = {
            "tree": branch.tree,
            "branch": branch.branch,
            "relative_path": branch.relative_path,
            "title": bf["title"],
            "leaf_count": len(branch.leaves),
            "band_counts": _count_bands(branch.leaves),
            "matched_leaf_count": len(matched_leaves),
            "top_leaf_heading": matched_leaves[0]["heading"] if matched_leaves else None,
            "score": round(branch_score, 4),
        }
        branches_by_tree.setdefault(branch.tree, []).append(branch_row)
        if branch_score > 0.0:
            candidate_branches.append(branch_row)

    candidate_branches.sort(key=lambda row: (-row["score"], row["tree"], row["branch"]))

    # Score candidate trees.
    candidate_trees: list[dict[str, Any]] = []
    for tree_name, tree_branch_rows in branches_by_tree.items():
        tree_terms = set(_extract_terms(tree_name))
        direct_tree_hit = sum(
            q_mass * 2.0 for term, q_mass in term_norm.items() if term in tree_terms
        )
        direct_tree_score = (direct_tree_hit / total_query_mass) * 6.0 if direct_tree_hit else 0.0

        ranked_branches = sorted(
            tree_branch_rows, key=lambda row: (-row["score"], row["branch"])
        )
        positive_branches = [row for row in ranked_branches if row["score"] > 0.0]
        if positive_branches:
            top2 = positive_branches[:2]
            top_branch_score = top2[0]["score"]
            avg_top2 = sum(row["score"] for row in top2) / len(top2)
            tree_score = direct_tree_score + top_branch_score * 0.7 + avg_top2 * 0.3
        else:
            tree_score = direct_tree_score

        if tree_score <= 0.0:
            continue

        candidate_trees.append(
            {
                "tree": tree_name,
                "relative_path": f"{FOREST_ROOT_DIR}/{tree_name}",
                "branch_count": len(tree_branch_rows),
                "leaf_count": sum(row["leaf_count"] for row in tree_branch_rows),
                "top_branch": ranked_branches[0]["branch"] if ranked_branches else None,
                "score": round(tree_score, 4),
            }
        )

    candidate_trees.sort(key=lambda row: (-row["score"], row["tree"]))

    # Determine dedup_status and action_hint.
    exact_matches = ledger_matches["exact_hash_matches"]
    updated_matches = ledger_matches["same_name_other_hash_matches"]
    if exact_matches:
        dedup_status = "duplicate"
        action_hint = "revise_existing"
    elif updated_matches:
        dedup_status = "updated_version"
        action_hint = "revise_existing"
    elif candidate_branches and candidate_branches[0]["score"] >= APPEND_BRANCH_SCORE_THRESHOLD:
        dedup_status = "new"
        action_hint = "append_to_branch"
    else:
        dedup_status = "new"
        action_hint = "create_new_branch"

    governance_notes = [
        "New Branch governance: create a new branch only when the topic supports ≥3 leaves; otherwise append leaves to the closest existing branch.",
        "New Tree governance: initialize a new topic tree only when the domain supports ≥3 branches.",
    ]
    if dedup_status == "duplicate":
        targets = ", ".join(f"{m['tree']}/{m['branch']}" for m in exact_matches[:3])
        governance_notes.insert(
            0,
            f"Duplicate SHA-256 detected in provenance ledger ({targets}): review/revise existing leaves instead of re-ingesting.",
        )
    elif dedup_status == "updated_version":
        targets = ", ".join(f"{m['tree']}/{m['branch']}" for m in updated_matches[:3])
        governance_notes.insert(
            0,
            f"Updated version alert: same source filename with a new SHA-256 previously ingested into {targets}; diff and revise existing leaves.",
        )

    effective_query = (
        query.strip()
        if query and query.strip()
        else (bundle["title_hint"] if bundle else "")
    )

    return {
        "schema_version": 1,
        "vault_id": vault_id,
        "query": effective_query,
        "source_path": bundle["source_path"] if bundle else None,
        "source_name": source_name,
        "source_sha256": source_sha256,
        "dedup_status": dedup_status,
        "ledger_matches": ledger_matches,
        "action_hint": action_hint,
        "candidate_trees": candidate_trees[:top_trees],
        "candidate_branches": candidate_branches[:top_branches],
        "overlapping_leaves": overlapping_leaves[:top_leaves],
        "governance_notes": governance_notes,
    }


# ---------------------------------------------------------------------------
# Companion Asset Attachment (`200_Area/<Tree>/_资料/[subdir/]<safe_name>`)
# ---------------------------------------------------------------------------


def _validate_single_segment(value: str, *, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    cleaned = value.strip()
    if (
        not cleaned
        or cleaned in {".", ".."}
        or cleaned.startswith(".")
        or cleaned.endswith(".")
        or any(ch in _INVALID_SEGMENT_CHARS for ch in cleaned)
        or any(ord(ch) < 32 for ch in cleaned)
        or Path(cleaned).name != cleaned
    ):
        raise ValueError(f"Unsafe or invalid {label}: {value!r}")
    return cleaned


def _find_duplicate_asset_by_sha256(
    assets_root: Path, vault_root: Path, *, target_sha256: str, target_size: int
) -> str | None:
    """Scan `200_Area/<Tree>/_资料/` recursively for an identical SHA-256 file."""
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
        dirnames[:] = sorted(
            [
                d
                for d in dirnames
                if not d.startswith(".") and not _is_link_or_reparse(current_path / d)
            ],
            key=str.casefold,
        )
        for fname in sorted(filenames, key=str.casefold):
            if fname.startswith("."):
                continue
            candidate = current_path / fname
            try:
                info = candidate.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(info.st_mode) or is_reparse(info) or not stat.S_ISREG(info.st_mode):
                continue
            if info.st_size != target_size:
                continue
            data = secure_read_source_bytes(current_path, fname)
            if _sha256_bytes(data) == target_sha256:
                return candidate.relative_to(vault_root).as_posix()
    return None


def _secure_write_new_file(vault_root: Path, rel_path: str, payload: bytes) -> None:
    """Write payload exclusively to a pinned new file under `vault_root` without TOCTOU."""
    with SecureParent(vault_root, rel_path) as parent:
        descriptor = parent.create_new(mode=0o600)
        created_path = parent.path
        succeeded = False
        try:
            view = memoryview(payload)
            offset = 0
            while offset < len(view):
                written = os.write(descriptor, view[offset:])
                if written <= 0:
                    raise OSError(f"Short write copying companion asset: {rel_path}")
                offset += written
            os.fsync(descriptor)
            succeeded = True
        finally:
            os.close(descriptor)
            if not succeeded:
                created_path.unlink(missing_ok=True)


def attach_companion_asset(
    vault_root: str | Path,
    source_path: str | Path,
    *,
    tree: str,
    target_name: str | None = None,
    subdir: str | None = None,
    preview: bool = False,
) -> dict[str, Any]:
    """Safely copy an external file into `200_Area/<Tree>/_资料/[subdir/]<safe_name>`."""
    clean_tree = validate_tree_name(tree)
    clean_subdir = (
        _validate_single_segment(subdir, label="subdir") if subdir is not None else None
    )

    resolved_source = _resolve_local_source(source_path)
    chosen_name = resolved_source.name if target_name is None else target_name
    clean_name = _validate_single_segment(chosen_name, label="target_name")

    resolved_vault = Path(vault_root).expanduser().resolve()
    if not resolved_vault.is_dir() or _is_link_or_reparse(resolved_vault):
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
    dest_dir = assets_root / clean_subdir if clean_subdir is not None else assets_root
    dest_path = dest_dir / clean_name

    # Strict containment verification inside `200_Area/<Tree>/_资料`.
    resolved_assets_root = assets_root.resolve(strict=False)
    resolved_dest = dest_path.resolve(strict=False)
    try:
        resolved_dest.relative_to(resolved_assets_root)
    except ValueError:
        raise ValueError(
            f"Destination escapes companion asset root: {dest_path}"
        ) from None
    if resolved_dest == resolved_assets_root:
        raise ValueError("Destination must point to a file inside _资料")

    # Verify any existing ancestors via lstat() so dangling symlinks are rejected even in preview.
    for ancestor in (assets_root, *((dest_dir,) if clean_subdir is not None else ())):
        try:
            anc_info = ancestor.lstat()
        except FileNotFoundError:
            continue
        if (
            stat.S_ISLNK(anc_info.st_mode)
            or is_reparse(anc_info)
            or not stat.S_ISDIR(anc_info.st_mode)
        ):
            raise ValueError(f"Destination directory must be a regular directory: {ancestor}")

    # Read source bytes without mutating or deleting source_path.
    raw_bytes = secure_read_source_bytes(resolved_source.parent, resolved_source.name)
    source_sha256 = _sha256_bytes(raw_bytes)
    size_bytes = len(raw_bytes)

    # Deduplicate by SHA-256 across `200_Area/<Tree>/_资料/`.
    existing_rel = _find_duplicate_asset_by_sha256(
        assets_root,
        resolved_vault,
        target_sha256=source_sha256,
        target_size=size_bytes,
    )
    if existing_rel is not None:
        return {
            "status": "deduplicated",
            "tree": clean_tree,
            "relative_path": existing_rel,
            "wikilink": f"[[{existing_rel}]]",
            "sha256": source_sha256,
            "size_bytes": size_bytes,
            "source_untouched": True,
        }

    rel_path = dest_path.relative_to(resolved_vault).as_posix()
    try:
        dest_info = dest_path.lstat()
    except FileNotFoundError:
        pass
    else:
        if stat.S_ISLNK(dest_info.st_mode) or is_reparse(dest_info):
            raise ValueError(f"Destination path cannot be a symlink or reparse point: {rel_path}")
        raise FileExistsError(
            f"Companion asset already exists with different content: {rel_path}"
        )

    if preview:
        return {
            "status": "preview",
            "tree": clean_tree,
            "relative_path": rel_path,
            "wikilink": f"[[{rel_path}]]",
            "sha256": source_sha256,
            "size_bytes": size_bytes,
            "source_untouched": True,
        }

    ensure_directory_tree(tree_dir, dest_dir)
    _secure_write_new_file(resolved_vault, rel_path, raw_bytes)

    return {
        "status": "attached",
        "tree": clean_tree,
        "relative_path": rel_path,
        "wikilink": f"[[{rel_path}]]",
        "sha256": source_sha256,
        "size_bytes": size_bytes,
        "source_untouched": True,
    }
