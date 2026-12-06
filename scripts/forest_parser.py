"""Pure Forest parser, speaking-duration estimator, SRP linter and byte-safe leaf builders."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

from secure_io import SecureParent, is_link_or_reparse, is_reparse
from text_document import TextDocument

FOREST_ROOT_DIR = "200_Area"
BRANCH_MARKER_TYPE = "branch"
EXCLUDED_TREE_DIRS = frozenset({"Biography", "Investment"})
EXCLUDED_TREE_DIRS_FOLDED = frozenset(name.casefold() for name in EXCLUDED_TREE_DIRS)
DEFAULT_CJK_CPM = 300
DEFAULT_EN_WPM = 150
SHORT_MAX_SECONDS = 60.0
MEDIUM_MAX_SECONDS = 120.0
DEEP_MAX_SECONDS = 300.0
VALID_SIZE_BANDS = frozenset({"short", "medium", "deep", "oversized", "empty"})
DEEP_SHARE_INFO_THRESHOLD = 0.5
WALL_OF_TEXT_MAX_UNITS = 260
BULLET_DUMP_MIN_LIST_LINES = 5
BULLET_DUMP_MIN_RATIO = 0.65
BULLET_DUMP_MIN_BOLD_LEADINS = 3
_BRANCH_HEADER_PEEK_BYTES = 2048

_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{2,6})[ \t]+(.+?)\s*$")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]+")
NON_CJK_TOKEN_RE = re.compile(r"[a-z0-9]+(?:['’-][a-z0-9]+)*")
_EN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
_LIST_LINE_RE = re.compile(r"^[ \t]*(?:[-*+]|\d+\.)[ \t]+(.+)$")
_BOLD_LEADIN_RE = re.compile(r"\*\*[^*\n]+?\*\*")
_HR_LINE_RE = re.compile(r"^[ \t]*(?:[-*_][ \t]*){3,}$")
_IMAGE_OR_LINK_TOKEN_RE = re.compile(
    r"!\[\[[^\]]*\]\]|!\[[^\]]*\]\([^)]*\)|\[\[[^\]]+\]\]|\[[^\]]+\]\([^)]*\)|https?://\S+"
)
_LINK_ONLY_PUNCT_RE = re.compile(r"[\s,;|/·•\-–—()\[\]]+")
_LEAF_OCCURRENCE_RE = re.compile(r"(.+)~([2-9]\d*)")
_NEWLINE_BYTE_RE = re.compile(rb"\r\n|\r|\n")

_SPEECH_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", flags=re.DOTALL)
_SPEECH_EMBED_WIKILINK_RE = re.compile(r"!\[\[[^\]]*\]\]")
_SPEECH_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_SPEECH_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_SPEECH_WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
_SPEECH_URL_RE = re.compile(r"https?://\S+")
_SPEECH_FENCE_LINE_RE = re.compile(r"(?m)^[ \t]{0,3}(?:`{3,}|~{3,})[^\r\n]*$")
_SPEECH_HEADING_PREFIX_RE = re.compile(r"(?m)^[ \t]*#{1,6}[ \t]+")
_SPEECH_BLOCKQUOTE_PREFIX_RE = re.compile(r"(?m)^[ \t]*>[ \t]?")
_SPEECH_LIST_PREFIX_RE = re.compile(
    r"(?m)^[ \t]*(?:[-*+]|\d+\.)[ \t]+(?:\[[ xX]\][ \t]+)?",
)
_SPEECH_EMPHASIS_RE = re.compile(r"[*_~]")
_SPEECH_WHITESPACE_RE = re.compile(r"\s+")

_INVALID_NAME_CHARS = set('<>:"/\\|?*')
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

EN_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "not", "but", "you", "your", "have", "has", "had", "can", "will", "into",
        "onto", "about", "what", "when", "how", "why", "who", "all", "any", "its",
        "our", "their", "they", "them", "there", "these", "those", "also", "than",
        "then", "such", "more", "most", "some", "only", "very", "just", "over",
        "under", "between", "through", "being", "been", "each", "other", "should",
        "would", "could",
    }
)

CJK_STOP_BIGRAMS = frozenset(
    {
        "我们", "你们", "他们", "它们", "这个", "那个", "这些", "那些", "一个", "一种",
        "可以", "可能", "应该", "需要", "已经", "还是", "就是", "不是", "没有", "因为",
        "所以", "如果", "但是", "而且", "或者", "以及", "通过", "对于", "关于", "作为",
        "其中", "这样", "那样", "非常", "比较", "什么", "如何", "自己", "这里", "那里",
        "时候", "因此", "此外", "同时", "比如", "例如",
    }
)


def iter_cjk_bigrams(text: str, *, include_single: bool = True) -> Iterator[str]:
    """Yield CJK character bigrams from `text` (and optionally single-char CJK runs)."""
    for run in CJK_RUN_RE.findall(text):
        if len(run) == 1:
            if include_single:
                yield run
        else:
            for idx in range(len(run) - 1):
                yield run[idx : idx + 2]


def count_size_bands(leaves: Sequence[ParsedLeaf]) -> dict[str, int]:
    """Count leaves by SRP size band."""
    counts = {"short": 0, "medium": 0, "deep": 0, "oversized": 0, "empty": 0}
    for leaf in leaves:
        counts[leaf.size_band] = counts.get(leaf.size_band, 0) + 1
    return counts


def speaking_rate_basis(
    *,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
    include_heading: bool = True,
) -> str:
    return (
        f"cjk={cjk_cpm}_cpm, en={en_wpm}_wpm, "
        f"include_heading={str(include_heading).lower()}"
    )


def update_fence_state(
    line: str, fence_state: tuple[str, int] | None
) -> tuple[tuple[str, int] | None, bool]:
    """Track CommonMark §4.5 fenced code blocks by `(fence_char, fence_len)`.

    Returns `(new_fence_state, is_fence_delimiter_line)`.
    """
    fence_match = _FENCE_RE.match(line)
    if not fence_match:
        return fence_state, False
    marker = fence_match.group(1)
    rest = line[fence_match.end() :]
    if fence_state is None:
        if marker[0] == "`" and "`" in rest:
            return None, False
        return (marker[0], len(marker)), True
    fence_char, fence_len = fence_state
    if marker[0] == fence_char and len(marker) >= fence_len and not rest.strip():
        return None, True
    return fence_state, False


def _strip_unquoted_comment(value: str) -> str:
    """Strip a YAML `# ...` comment outside single/double-quoted strings."""
    in_quote: str | None = None
    escaped = False
    length = len(value)
    idx = 0
    while idx < length:
        ch = value[idx]
        if in_quote == '"':
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quote = None
        elif in_quote == "'":
            if ch == "'":
                if idx + 1 < length and value[idx + 1] == "'":
                    idx += 2
                    continue
                in_quote = None
        else:
            if ch in ('"', "'") and (idx == 0 or value[idx - 1].isspace() or value[idx - 1] in "[,"):
                in_quote = ch
            elif ch == "#" and (idx == 0 or value[idx - 1].isspace()):
                return value[:idx].rstrip()
        idx += 1
    return value.rstrip()


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        try:
            decoded = json.loads(value)
            if isinstance(decoded, str):
                return decoded
        except ValueError:
            pass
        return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def _parse_inline_yaml_list(inner: str) -> list[str]:
    """Parse a YAML flow sequence `[...]` honoring single/double-quoted commas and escapes."""
    items: list[str] = []
    buf: list[str] = []
    in_quote: str | None = None
    escaped = False
    length = len(inner)
    idx = 0
    while idx < length:
        ch = inner[idx]
        if in_quote == '"':
            buf.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quote = None
        elif in_quote == "'":
            buf.append(ch)
            if ch == "'":
                if idx + 1 < length and inner[idx + 1] == "'":
                    buf.append(inner[idx + 1])
                    idx += 2
                    continue
                in_quote = None
        else:
            if ch in ('"', "'") and not "".join(buf).strip():
                in_quote = ch
                buf.append(ch)
            elif ch == ",":
                token = "".join(buf).strip()
                if token:
                    items.append(_strip_quotes(token))
                buf.clear()
            else:
                buf.append(ch)
        idx += 1
    tail = "".join(buf).strip()
    if tail:
        items.append(_strip_quotes(tail))
    return items


def parse_frontmatter(text: str) -> tuple[dict[str, Any], int]:
    """Parse top-level YAML frontmatter scalars and simple lists, returning (meta, body_idx)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, 0
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, 0

    meta: dict[str, Any] = {}
    current_list_key: str | None = None
    for raw_line in lines[1:end_idx]:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            item_val = _strip_unquoted_comment(stripped[2:].strip())
            meta.setdefault(current_list_key, []).append(_strip_quotes(item_val))
            continue
        current_list_key = None
        if ":" not in raw_line:
            continue
        key, raw_val = raw_line.split(":", 1)
        key = key.strip()
        if not key:
            continue
        val = _strip_unquoted_comment(raw_val.strip())
        if not val:
            meta[key] = []
            current_list_key = key
        elif val.startswith("[") and val.endswith("]"):
            meta[key] = _parse_inline_yaml_list(val[1:-1].strip())
        else:
            meta[key] = _strip_quotes(val)
    return meta, end_idx + 1


def _decode_branch_bytes(raw: bytes) -> tuple[str, str]:
    """Single-pass UTF-8 decode and newline-style detection matching TextDocument."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise UnicodeError("UTF-16 notes require explicit conversion before mutation")
    text = raw.decode("utf-8-sig")
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n") - crlf
    cr = raw.count(b"\r") - crlf
    maximum = max(crlf, lf, cr)
    if not maximum:
        return text, "\n"
    winners = {
        key for key, count in (("\r\n", crlf), ("\n", lf), ("\r", cr)) if count == maximum
    }
    first = _NEWLINE_BYTE_RE.search(raw)
    preferred = first.group().decode("ascii") if first else "\n"
    newline = preferred if preferred in winners else sorted(winners)[0]
    return text, newline


def _header_peek_may_be_branch(head: bytes) -> bool:
    """Fast 2 KiB frontmatter pre-filter; fail-open on >2 KiB frontmatter to avoid false negatives."""
    if not head or head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return False
    body = head[3:] if head.startswith(b"\xef\xbb\xbf") else head
    first_nl = body.find(b"\n")
    first_cr = body.find(b"\r")
    if first_nl == -1 and first_cr == -1:
        first_line = body
    elif first_nl == -1:
        first_line = body[:first_cr]
    elif first_cr == -1:
        first_line = body[:first_nl]
    else:
        first_line = body[: min(first_nl, first_cr)]
    if first_line.strip() != b"---":
        return False
    text = body.decode("utf-8", errors="ignore")
    lines = text.splitlines()
    truncated_tail = len(head) >= _BRANCH_HEADER_PEEK_BYTES and not body.endswith((b"\n", b"\r"))
    complete_lines = lines[1:-1] if truncated_tail else lines[1:]
    if not any(line.strip() == "---" for line in complete_lines):
        return len(head) >= _BRANCH_HEADER_PEEK_BYTES
    meta, _ = parse_frontmatter(text)
    return str(meta.get("type", "")).strip() == BRANCH_MARKER_TYPE


def is_forest_branch(raw: bytes) -> bool:
    """Fail-closed check that a Markdown note declares `type: branch` in YAML frontmatter."""
    try:
        text, _ = _decode_branch_bytes(raw)
    except (UnicodeError, ValueError):
        return False
    meta, _ = parse_frontmatter(text)
    return str(meta.get("type", "")).strip() == BRANCH_MARKER_TYPE


def _replace_speech_wikilink(match: re.Match[str]) -> str:
    inner = match.group(1)
    if "|" in inner:
        return inner.split("|", 1)[1]
    target = inner.split("#", 1)[0]
    return target.rsplit("/", 1)[-1]


def strip_markdown_for_speech(text: str) -> str:
    """Strip Markdown/Obsidian syntax while retaining spoken words and link labels."""
    cleaned = text
    if "<!--" in cleaned:
        cleaned = _SPEECH_HTML_COMMENT_RE.sub(" ", cleaned)
    if "[[" in cleaned:
        cleaned = _SPEECH_EMBED_WIKILINK_RE.sub(" ", cleaned)
    if "](" in cleaned:
        cleaned = _SPEECH_MD_IMAGE_RE.sub(" ", cleaned)
        cleaned = _SPEECH_MD_LINK_RE.sub(r"\1", cleaned)
    if "[[" in cleaned:
        cleaned = _SPEECH_WIKILINK_RE.sub(_replace_speech_wikilink, cleaned)
    if "http" in cleaned:
        cleaned = _SPEECH_URL_RE.sub(" ", cleaned)
    if "`" in cleaned or "~" in cleaned:
        cleaned = _SPEECH_FENCE_LINE_RE.sub(" ", cleaned)
        if "`" in cleaned:
            cleaned = cleaned.replace("`", "")
    cleaned = _SPEECH_HEADING_PREFIX_RE.sub("", cleaned)
    cleaned = _SPEECH_BLOCKQUOTE_PREFIX_RE.sub("", cleaned)
    cleaned = _SPEECH_LIST_PREFIX_RE.sub("", cleaned)
    cleaned = _SPEECH_EMPHASIS_RE.sub("", cleaned)
    return _SPEECH_WHITESPACE_RE.sub(" ", cleaned).strip()


def _count_spoken_units(text: str) -> tuple[int, int]:
    spoken = strip_markdown_for_speech(text)
    cjk_count = len(_CJK_CHAR_RE.findall(spoken))
    without_cjk = _CJK_CHAR_RE.sub(" ", spoken)
    en_count = len(_EN_WORD_RE.findall(without_cjk))
    return cjk_count, en_count


def estimate_spoken_duration(
    heading: str,
    body: str,
    *,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
    include_heading: bool = True,
) -> dict[str, Any]:
    """Estimate spoken delivery duration and assign SRP size band."""
    if type(cjk_cpm) is not int or cjk_cpm < 1:
        raise ValueError("cjk_cpm must be a positive integer")
    if type(en_wpm) is not int or en_wpm < 1:
        raise ValueError("en_wpm must be a positive integer")

    body_cjk, body_en = _count_spoken_units(body)
    if include_heading:
        head_cjk, head_en = _count_spoken_units(heading)
        total_cjk = body_cjk + head_cjk
        total_en = body_en + head_en
    else:
        total_cjk = body_cjk
        total_en = body_en

    duration = round(60.0 * (total_cjk / cjk_cpm + total_en / en_wpm), 1)
    if body_cjk + body_en == 0:
        band = "empty"
    elif duration <= SHORT_MAX_SECONDS:
        band = "short"
    elif duration <= MEDIUM_MAX_SECONDS:
        band = "medium"
    elif duration <= DEEP_MAX_SECONDS:
        band = "deep"
    else:
        band = "oversized"

    return {
        "cjk_chars": total_cjk,
        "en_words": total_en,
        "body_cjk_chars": body_cjk,
        "body_en_words": body_en,
        "duration_sec": duration,
        "size_band": band,
        "speaking_rate_basis": speaking_rate_basis(
            cjk_cpm=cjk_cpm, en_wpm=en_wpm, include_heading=include_heading
        ),
    }


@dataclass(frozen=True, slots=True)
class ParsedLeaf:
    leaf_id: str
    tree: str
    branch: str
    relative_path: str
    heading: str
    heading_level: int
    section_path: tuple[str, ...]
    occurrence: int
    is_duplicate: bool
    line_start: int
    line_end: int
    section_start_idx: int
    section_end_idx: int
    body: str
    raw_text: str
    leaf_sha256: str
    cjk_chars: int
    en_words: int
    duration_sec: float
    size_band: str
    speaking_rate_basis: str

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["section_path"] = list(self.section_path)
        return data


@dataclass(frozen=True, slots=True)
class ParsedBranch:
    tree: str
    branch: str
    relative_path: str
    file_sha256: str
    newline: str
    frontmatter: dict[str, Any]
    preamble: str
    leaves: tuple[ParsedLeaf, ...]
    orphaned_parent_prose: tuple[dict[str, Any], ...] = ()
    headings: tuple[tuple[int, int, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "tree": self.tree,
            "branch": self.branch,
            "relative_path": self.relative_path,
            "file_sha256": self.file_sha256,
            "frontmatter": dict(self.frontmatter),
            "preamble": self.preamble,
            "leaf_count": len(self.leaves),
            "leaves": [leaf.to_dict() for leaf in self.leaves],
            "orphaned_parent_prose": [dict(item) for item in self.orphaned_parent_prose],
        }


def _scan_headings(
    text: str,
    *,
    meta: dict[str, Any] | None = None,
    body_start_idx: int | None = None,
) -> tuple[dict[str, Any], int, list[str], list[tuple[int, int, str]]]:
    """Scan frontmatter and Markdown `##`..`######` headings outside fenced code blocks."""
    if meta is None or body_start_idx is None:
        meta, body_start_idx = parse_frontmatter(text)
    lines = text.splitlines()
    headings: list[tuple[int, int, str]] = []
    fence_state: tuple[str, int] | None = None
    for idx in range(body_start_idx, len(lines)):
        line = lines[idx]
        fence_state, is_fence = update_fence_state(line, fence_state)
        if is_fence or fence_state is not None:
            continue
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            hashes, title_text = heading_match.groups()
            headings.append((idx, len(hashes), title_text.strip()))
    return meta, body_start_idx, lines, headings


def _is_image_or_link_only_line(stripped: str) -> bool:
    if not stripped:
        return False
    remainder = _IMAGE_OR_LINK_TOKEN_RE.sub("", stripped)
    return not _LINK_ONLY_PUNCT_RE.sub("", remainder)


def _max_prose_paragraph_units(body: str) -> int:
    """Compute max CJK-equivalent spoken units (cjk + en * 2) of any prose paragraph."""
    max_units = 0
    fence_state: tuple[str, int] | None = None
    buf: list[str] = []

    def _flush() -> None:
        nonlocal max_units
        if not buf:
            return
        para_text = "\n".join(buf)
        buf.clear()
        p_cjk, p_en = _count_spoken_units(para_text)
        units = p_cjk + p_en * 2
        if units > max_units:
            max_units = units

    for line in body.splitlines():
        fence_state, is_fence = update_fence_state(line, fence_state)
        if is_fence:
            _flush()
            continue
        if fence_state is not None:
            continue
        stripped = line.strip()
        if not stripped:
            _flush()
            continue
        if (
            stripped.startswith("|")
            or stripped.startswith(">")
            or _HR_LINE_RE.match(stripped)
            or _is_image_or_link_only_line(stripped)
        ):
            _flush()
            continue
        if _LIST_LINE_RE.match(line):
            _flush()
            buf.append(line)
            continue
        buf.append(line)

    _flush()
    return max_units


def _bullet_dump_stats(body: str) -> tuple[int, int, int]:
    """Return (list_line_count, non_empty_line_count, bold_leadin_list_lines) outside fences."""
    fence_state: tuple[str, int] | None = None
    non_empty = 0
    list_lines = 0
    bold_list_lines = 0

    for line in body.splitlines():
        fence_state, is_fence = update_fence_state(line, fence_state)
        if is_fence or fence_state is not None:
            continue
        if not line.strip():
            continue
        non_empty += 1
        if _LIST_LINE_RE.match(line):
            list_lines += 1
            if _BOLD_LEADIN_RE.search(line):
                bold_list_lines += 1

    return list_lines, non_empty, bold_list_lines


def _parse_branch_decoded(
    tree_name: str,
    branch_stem: str,
    relative_path: str,
    raw: bytes,
    text: str,
    newline: str,
    *,
    meta: dict[str, Any] | None = None,
    body_start_idx: int | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
    include_heading: bool = True,
) -> ParsedBranch:
    meta, body_start_idx, lines, headings = _scan_headings(
        text, meta=meta, body_start_idx=body_start_idx
    )
    file_sha256 = hashlib.sha256(raw).hexdigest()

    preamble_end = headings[0][0] if headings else len(lines)
    preamble = "\n".join(lines[body_start_idx:preamble_end]).strip()

    terminal_items: list[tuple[int, int, int, str, tuple[str, ...]]] = []
    orphaned_parent_prose: list[dict[str, Any]] = []
    ancestor_stack: list[tuple[int, str]] = []
    for pos_idx, (sec_start, level, heading) in enumerate(headings):
        while ancestor_stack and ancestor_stack[-1][0] >= level:
            ancestor_stack.pop()
        section_path = tuple(title for _, title in ancestor_stack)
        is_terminal = pos_idx + 1 == len(headings) or headings[pos_idx + 1][1] <= level
        if is_terminal:
            sec_end = headings[pos_idx + 1][0] if pos_idx + 1 < len(headings) else len(lines)
            terminal_items.append((sec_start, sec_end, level, heading, section_path))
        else:
            next_sec_start = headings[pos_idx + 1][0]
            parent_body = "\n".join(lines[sec_start + 1 : next_sec_start]).strip()
            if parent_body:
                p_cjk, p_en = _count_spoken_units(parent_body)
                if p_cjk + p_en > 0:
                    last_non_blank = sec_start
                    for line_idx in range(next_sec_start - 1, sec_start, -1):
                        if lines[line_idx].strip():
                            last_non_blank = line_idx
                            break
                    spoken_parent = strip_markdown_for_speech(parent_body)
                    excerpt = (
                        spoken_parent
                        if len(spoken_parent) <= 120
                        else spoken_parent[:117] + "..."
                    )
                    orphaned_parent_prose.append(
                        {
                            "heading": heading,
                            "level": level,
                            "section_path": list(section_path),
                            "line_start": sec_start + 1,
                            "line_end": last_non_blank + 1,
                            "spoken_chars": len(spoken_parent),
                            "excerpt": excerpt,
                        }
                    )
        ancestor_stack.append((level, heading))

    counts: dict[str, int] = {}
    for _, _, _, heading, _ in terminal_items:
        counts[heading] = counts.get(heading, 0) + 1

    seen: dict[str, int] = {}
    leaves: list[ParsedLeaf] = []
    for sec_start, sec_end, level, heading, section_path in terminal_items:
        occurrence = seen.get(heading, 0) + 1
        seen[heading] = occurrence
        is_duplicate = counts[heading] > 1
        leaf_id = (
            f"{tree_name}/{branch_stem}#{heading}"
            if occurrence == 1
            else f"{tree_name}/{branch_stem}#{heading}~{occurrence}"
        )

        last_non_blank = sec_start
        for line_idx in range(sec_end - 1, sec_start, -1):
            if lines[line_idx].strip():
                last_non_blank = line_idx
                break

        line_start = sec_start + 1
        line_end = last_non_blank + 1
        raw_lines = lines[sec_start:line_end]
        raw_text = "\n".join(raw_lines)
        body_lines = lines[sec_start + 1 : line_end]
        body = "\n".join(body_lines).strip()

        metrics = estimate_spoken_duration(
            heading,
            body,
            cjk_cpm=cjk_cpm,
            en_wpm=en_wpm,
            include_heading=include_heading,
        )
        leaves.append(
            ParsedLeaf(
                leaf_id=leaf_id,
                tree=tree_name,
                branch=branch_stem,
                relative_path=relative_path,
                heading=heading,
                heading_level=level,
                section_path=section_path,
                occurrence=occurrence,
                is_duplicate=is_duplicate,
                line_start=line_start,
                line_end=line_end,
                section_start_idx=sec_start,
                section_end_idx=sec_end,
                body=body,
                raw_text=raw_text,
                leaf_sha256=hashlib.sha256(raw_text.encode("utf-8")).hexdigest(),
                cjk_chars=metrics["cjk_chars"],
                en_words=metrics["en_words"],
                duration_sec=metrics["duration_sec"],
                size_band=metrics["size_band"],
                speaking_rate_basis=metrics["speaking_rate_basis"],
            )
        )

    return ParsedBranch(
        tree=tree_name,
        branch=branch_stem,
        relative_path=relative_path,
        file_sha256=file_sha256,
        newline=newline,
        frontmatter=meta,
        preamble=preamble,
        leaves=tuple(leaves),
        orphaned_parent_prose=tuple(orphaned_parent_prose),
        headings=tuple((idx + 1, lvl, title) for idx, lvl, title in headings),
    )


def parse_branch(
    tree_name: str,
    branch_stem: str,
    relative_path: str,
    raw: bytes,
    *,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
    include_heading: bool = True,
) -> ParsedBranch:
    """Parse one branch Markdown file into preamble and terminal heading leaves (`##`..`######`)."""
    text, newline = _decode_branch_bytes(raw)
    return _parse_branch_decoded(
        tree_name,
        branch_stem,
        relative_path,
        raw,
        text,
        newline,
        cjk_cpm=cjk_cpm,
        en_wpm=en_wpm,
        include_heading=include_heading,
    )


def _try_parse_branch_single_pass(
    tree_name: str,
    branch_stem: str,
    relative_path: str,
    raw: bytes,
    *,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
    include_heading: bool = True,
) -> ParsedBranch | None:
    """Decode once, verify `type: branch`, and parse in a single pass."""
    try:
        text, newline = _decode_branch_bytes(raw)
    except (UnicodeError, ValueError):
        return None
    meta, body_start_idx = parse_frontmatter(text)
    if str(meta.get("type", "")).strip() != BRANCH_MARKER_TYPE:
        return None
    return _parse_branch_decoded(
        tree_name,
        branch_stem,
        relative_path,
        raw,
        text,
        newline,
        meta=meta,
        body_start_idx=body_start_idx,
        cjk_cpm=cjk_cpm,
        en_wpm=en_wpm,
        include_heading=include_heading,
    )


def lint_branch(parsed: ParsedBranch) -> list[dict[str, Any]]:
    """Produce non-blocking SRP and structural diagnostics for one parsed branch."""
    findings: list[dict[str, Any]] = []
    leaf_by_line = {leaf.line_start: leaf for leaf in parsed.leaves}

    for orphan in parsed.orphaned_parent_prose:
        findings.append(
            {
                "tree": parsed.tree,
                "branch": parsed.branch,
                "relative_path": parsed.relative_path,
                "leaf_id": None,
                "heading": orphan["heading"],
                "heading_level": orphan["level"],
                "section_path": list(orphan["section_path"]),
                "line_start": orphan["line_start"],
                "line_end": orphan["line_end"],
                "spoken_chars": orphan["spoken_chars"],
                "excerpt": orphan["excerpt"],
                "duration_sec": None,
                "size_band": None,
                "code": "orphaned_parent_prose",
                "severity": "warning",
                "message": (
                    f"非末端父标题 '{orphan['heading']}' 下方在子标题之前存在正文"
                    f"（{orphan['spoken_chars']} 字符），不会被解析为树叶；建议移入子标题或拆分。"
                ),
            }
        )

    prev_level = 1
    prev_heading: str | None = None
    for line_no, level, heading in parsed.headings:
        if level - prev_level > 1:
            matched_leaf = leaf_by_line.get(line_no)
            findings.append(
                {
                    "tree": parsed.tree,
                    "branch": parsed.branch,
                    "relative_path": parsed.relative_path,
                    "leaf_id": matched_leaf.leaf_id if matched_leaf else None,
                    "heading": heading,
                    "line_start": line_no,
                    "line_end": matched_leaf.line_end if matched_leaf else line_no,
                    "duration_sec": matched_leaf.duration_sec if matched_leaf else None,
                    "size_band": matched_leaf.size_band if matched_leaf else None,
                    "from_level": prev_level,
                    "to_level": level,
                    "previous_heading": prev_heading,
                    "code": "skipped_heading_level",
                    "severity": "warning",
                    "message": (
                        f"标题层级跳级：从 H{prev_level} 直接跳到 H{level}（'{heading}'），"
                        f"中间缺少 H{prev_level + 1} 层级。"
                    ),
                }
            )
        prev_level = level
        prev_heading = heading

    for leaf in parsed.leaves:
        base = {
            "tree": parsed.tree,
            "branch": parsed.branch,
            "relative_path": parsed.relative_path,
            "leaf_id": leaf.leaf_id,
            "heading": leaf.heading,
            "line_start": leaf.line_start,
            "line_end": leaf.line_end,
            "duration_sec": leaf.duration_sec,
            "size_band": leaf.size_band,
        }
        if leaf.size_band == "oversized":
            findings.append(
                {
                    **base,
                    "code": "oversized_leaf",
                    "severity": "warning",
                    "message": (
                        f"树叶口语预计 {leaf.duration_sec}s（超过 300s 深度上限），"
                        "建议按单一职责原则拆分为多片独立知识点。"
                    ),
                }
            )
        elif leaf.size_band == "empty":
            findings.append(
                {
                    **base,
                    "code": "empty_leaf",
                    "severity": "warning",
                    "message": "树叶只有标题没有正文表达内容。",
                }
            )

        if leaf.is_duplicate and leaf.occurrence >= 2:
            findings.append(
                {
                    **base,
                    "code": "duplicate_heading",
                    "severity": "warning",
                    "occurrence": leaf.occurrence,
                    "message": f"同一枝干内存在重复树叶标题 '{leaf.heading}'（第 {leaf.occurrence} 次出现）。",
                }
            )

        if leaf.body:
            max_para_units = _max_prose_paragraph_units(leaf.body)
            if max_para_units > WALL_OF_TEXT_MAX_UNITS:
                findings.append(
                    {
                        **base,
                        "max_paragraph_units": max_para_units,
                        "code": "wall_of_text",
                        "severity": "info",
                        "message": (
                            f"树叶存在过长连续段落（{max_para_units} 等效字，超过 {WALL_OF_TEXT_MAX_UNITS} 上限），"
                            "建议增加分段或拆句以提升可读性与口语节奏。"
                        ),
                    }
                )

            list_lines, non_empty_lines, bold_list_lines = _bullet_dump_stats(leaf.body)
            if (
                list_lines >= BULLET_DUMP_MIN_LIST_LINES
                and non_empty_lines > 0
                and (list_lines / non_empty_lines) >= BULLET_DUMP_MIN_RATIO
                and bold_list_lines >= BULLET_DUMP_MIN_BOLD_LEADINS
            ):
                findings.append(
                    {
                        **base,
                        "list_line_count": list_lines,
                        "non_empty_line_count": non_empty_lines,
                        "list_ratio": round(list_lines / non_empty_lines, 2),
                        "bold_list_line_count": bold_list_lines,
                        "code": "bullet_dump",
                        "severity": "info",
                        "message": (
                            f"树叶过度堆砌加粗列表（{list_lines}/{non_empty_lines} 行为列表，其中 "
                            f"{bold_list_lines} 行带加粗前导），建议改写为连贯观点叙述。"
                        ),
                    }
                )

    if len(parsed.leaves) >= 2:
        deep_count = sum(1 for leaf in parsed.leaves if leaf.size_band == "deep")
        if deep_count / len(parsed.leaves) > DEEP_SHARE_INFO_THRESHOLD:
            findings.append(
                {
                    "tree": parsed.tree,
                    "branch": parsed.branch,
                    "relative_path": parsed.relative_path,
                    "leaf_id": None,
                    "heading": None,
                    "line_start": 1,
                    "line_end": 1,
                    "duration_sec": round(sum(leaf.duration_sec for leaf in parsed.leaves), 1),
                    "size_band": "deep",
                    "deep_ratio": round(deep_count / len(parsed.leaves), 2),
                    "code": "deep_heavy_branch",
                    "severity": "info",
                    "message": (
                        f"枝干中 deep（120-300s）树叶占比 {deep_count}/{len(parsed.leaves)}"
                        "（超过 50%），请确认确实为深度推演模块而非未充分切片。"
                    ),
                }
            )
    return findings


def _is_windows_reserved_name(name: str) -> bool:
    stem = name.split(".", 1)[0].strip().upper()
    return stem in _WINDOWS_RESERVED_NAMES


def validate_tree_name(name: str) -> str:
    cleaned = name.strip()
    if (
        not cleaned
        or cleaned in {".", ".."}
        or cleaned.startswith((".", "_"))
        or cleaned.endswith(".")
        or any(ch in _INVALID_NAME_CHARS for ch in cleaned)
        or any(ord(ch) < 32 for ch in cleaned)
        or _is_windows_reserved_name(cleaned)
        or cleaned.casefold() in EXCLUDED_TREE_DIRS_FOLDED
    ):
        raise ValueError(f"Unsafe or reserved tree name: {name!r}")
    return cleaned


def validate_branch_name(name: str) -> str:
    cleaned = name.strip()
    if cleaned.casefold().endswith(".md"):
        cleaned = cleaned[:-3].strip()
    if (
        not cleaned
        or cleaned in {".", ".."}
        or cleaned.startswith((".", "_"))
        or cleaned.endswith(".")
        or any(ch in _INVALID_NAME_CHARS for ch in cleaned)
        or any(ord(ch) < 32 for ch in cleaned)
        or _is_windows_reserved_name(cleaned)
    ):
        raise ValueError(f"Unsafe or reserved branch name: {name!r}")
    return cleaned


def validate_leaf_heading(heading: str) -> str:
    cleaned = heading.strip()
    if not cleaned or "\r" in cleaned or "\n" in cleaned or cleaned.startswith("#"):
        raise ValueError("Leaf heading must be a non-empty single line without leading '#'")
    return cleaned


def validate_leaf_body(body: str) -> str:
    cleaned = body.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        raise ValueError("Leaf body cannot be empty")
    return cleaned


def parse_leaf_selector(selector: str) -> tuple[str, str, str, int | None]:
    """Parse `<tree>/<branch>#<heading>` (and optional trailing `~N` occurrence)."""
    if "/" not in selector or "#" not in selector:
        raise ValueError("Leaf id must follow '<tree>/<branch>#<heading>'")
    tree_part, rest = selector.split("/", 1)
    if "#" not in rest:
        raise ValueError("Leaf id must follow '<tree>/<branch>#<heading>'")
    branch_part, heading_part = rest.split("#", 1)
    tree = validate_tree_name(tree_part)
    branch = validate_branch_name(branch_part)
    if not heading_part.strip():
        raise ValueError("Leaf heading cannot be empty")
    match = _LEAF_OCCURRENCE_RE.fullmatch(heading_part)
    if match:
        return tree, branch, match.group(1), int(match.group(2))
    return tree, branch, heading_part, None


def _yaml_quote(value: str) -> str:
    cleaned = value.replace("\r", " ").replace("\n", " ").strip()
    return json.dumps(cleaned, ensure_ascii=False)


def render_new_branch(
    branch_stem: str,
    *,
    title: str | None = None,
    intro: str = "",
    body: str = "",
    tags: tuple[str, ...] = (),
) -> bytes:
    """Render a new Branch `.md` file with `type: branch` frontmatter and optional sections."""
    stem = validate_branch_name(branch_stem)
    cleaned_title = (title or "").replace("\r", " ").replace("\n", " ").strip()
    display_title = cleaned_title or stem
    lines = [
        "---",
        f"type: {BRANCH_MARKER_TYPE}",
        f"title: {_yaml_quote(display_title)}",
        f"created: {date.today().isoformat()}",
    ]
    if tags:
        clean_tags = ", ".join(
            _yaml_quote(t) for t in tags if t.replace("\r", " ").replace("\n", " ").strip()
        )
        if clean_tags:
            lines.append(f"tags: [{clean_tags}]")
    lines.extend(["---", "", f"# {display_title}", ""])
    clean_intro = intro.replace("\r\n", "\n").replace("\r", "\n").strip()
    if clean_intro:
        lines.extend([clean_intro, ""])
    clean_body = body.replace("\r\n", "\n").replace("\r", "\n").strip()
    if clean_body:
        _, fm_end = parse_frontmatter(clean_body)
        if fm_end > 0:
            raise ValueError("Branch --body must contain Markdown content without YAML frontmatter")
        lines.extend([clean_body, ""])
    return "\n".join(lines).encode("utf-8")


def build_append_leaf(doc: TextDocument, heading: str, body: str, *, level: int = 2) -> bytes:
    """Append a heading leaf (`##`..`######`) strictly at EOF without altering prefix bytes."""
    if type(level) is not int or not 2 <= level <= 6:
        raise ValueError("Leaf heading level must be between 2 and 6")
    clean_heading = validate_leaf_heading(heading)
    clean_body = validate_leaf_body(body)
    text, nl = doc.text, doc.newline
    suffix = ""
    if text:
        if not text.endswith(("\r", "\n")):
            suffix = nl * 2
        elif not text.endswith(nl * 2):
            suffix = nl
    normalized_body = clean_body.replace("\n", nl)
    hashes = "#" * level
    suffix += f"{hashes} {clean_heading}{nl}{nl}{normalized_body}{nl}"
    return doc.raw + suffix.encode("utf-8")


def build_batch_append_leaves(
    doc: TextDocument,
    leaves: Sequence[dict[str, Any]],
) -> bytes:
    """Append multiple heading leaves (`##`..`######`) at EOF in one byte-preserving pass."""
    if not leaves:
        raise ValueError("Batch append requires at least one leaf entry")

    validated: list[tuple[int, str, str]] = []
    for idx, entry in enumerate(leaves):
        if not isinstance(entry, dict) or "heading" not in entry or "body" not in entry:
            raise ValueError(f"Leaf entry #{idx + 1} must be a dict with 'heading' and 'body'")
        raw_level = entry.get("level", 2)
        if type(raw_level) is not int or not 2 <= raw_level <= 6:
            raise ValueError("Leaf heading level must be between 2 and 6")
        raw_heading = entry["heading"]
        raw_body = entry["body"]
        if not isinstance(raw_heading, str) or not isinstance(raw_body, str):
            raise ValueError(f"Leaf entry #{idx + 1} 'heading' and 'body' must be strings")
        validated.append(
            (raw_level, validate_leaf_heading(raw_heading), validate_leaf_body(raw_body))
        )

    parsed_existing = parse_branch("_", "_", "_batch.md", doc.raw)
    if parsed_existing.leaves:
        last_existing = parsed_existing.leaves[-1]
        first_level = validated[0][0]
        if (
            first_level > last_existing.heading_level
            and _count_spoken_units(last_existing.body) != (0, 0)
        ):
            raise ValueError(
                f"Cannot batch-append level-{first_level} leaf after existing "
                f"level-{last_existing.heading_level} prose-bearing leaf "
                f"'{last_existing.heading}': doing so would orphan its prose; "
                "use split-leaf or an equal/shallower heading level"
            )

    for idx in range(len(validated) - 1):
        cur_level, cur_heading, cur_body = validated[idx]
        next_level, next_heading, _ = validated[idx + 1]
        if next_level > cur_level and _count_spoken_units(cur_body) != (0, 0):
            raise ValueError(
                f"Cannot batch-append level-{next_level} leaf '{next_heading}' after "
                f"level-{cur_level} prose-bearing leaf '{cur_heading}': "
                "doing so would orphan its prose; use equal/shallower heading levels "
                "or split the parent section first"
            )

    text, nl = doc.text, doc.newline
    prefix = ""
    if text:
        if not text.endswith(("\r", "\n")):
            prefix = nl * 2
        elif not text.endswith(nl * 2):
            prefix = nl

    blocks = [
        f"{'#' * level} {clean_heading}{nl}{nl}{clean_body.replace(chr(10), nl)}{nl}"
        for level, clean_heading, clean_body in validated
    ]
    suffix = prefix + nl.join(blocks)
    return doc.raw + suffix.encode("utf-8")


def _insert_leaf_before_line(
    doc: TextDocument,
    insert_before_idx: int,
    clean_heading: str,
    clean_body: str,
    level: int,
) -> bytes:
    raw_lines = doc.text.splitlines(keepends=True)
    if insert_before_idx >= len(raw_lines):
        return build_append_leaf(doc, clean_heading, clean_body, level=level)
    nl = doc.newline
    prefix = "".join(raw_lines[:insert_before_idx])
    rest = "".join(raw_lines[insert_before_idx:])
    sep_before = ""
    if prefix:
        if not prefix.endswith(("\r", "\n")):
            sep_before = nl * 2
        elif not prefix.endswith(nl * 2):
            sep_before = nl
    normalized_body = clean_body.replace("\n", nl)
    hashes = "#" * level
    block = f"{sep_before}{hashes} {clean_heading}{nl}{nl}{normalized_body}{nl}{nl}"
    return doc.encode(prefix + block + rest)


def build_insert_leaf(
    doc: TextDocument,
    *,
    heading: str,
    body: str,
    level: int | None = None,
    under_heading: str | None = None,
    after_leaf_id: str | None = None,
    tree_name: str = "",
    branch_stem: str = "",
    relative_path: str = "",
) -> bytes:
    """Insert a leaf at EOF, at the end of a parent heading's subtree, or after an existing leaf."""
    if under_heading is not None and after_leaf_id is not None:
        raise ValueError("Specify at most one of 'under_heading' or 'after_leaf_id'")

    clean_heading = validate_leaf_heading(heading)
    clean_body = validate_leaf_body(body)

    if under_heading is None and after_leaf_id is None:
        return build_append_leaf(
            doc, clean_heading, clean_body, level=2 if level is None else level
        )

    if under_heading is not None:
        target_parent = under_heading.strip()
        if not target_parent:
            raise ValueError("under_heading cannot be empty")
        _, _, lines, headings = _scan_headings(doc.text)
        matches = [pos for pos, (_, _, title) in enumerate(headings) if title == target_parent]
        if not matches:
            raise ValueError(f"Parent heading not found: {target_parent!r}")
        if len(matches) > 1:
            raise ValueError(
                f"Ambiguous parent heading {target_parent!r}: found {len(matches)} matches"
            )
        parent_pos = matches[0]
        parent_line_idx, parent_level, parent_title = headings[parent_pos]

        if level is None:
            effective_level = parent_level + 1
            if effective_level > 6:
                raise ValueError(
                    f"Cannot insert child under level-{parent_level} heading '{parent_title}' "
                    "(exceeds max Markdown heading level 6)"
                )
        else:
            if type(level) is not int or not 2 <= level <= 6:
                raise ValueError("Leaf heading level must be between 2 and 6")
            if level <= parent_level:
                raise ValueError(
                    f"Child heading level ({level}) must be greater than parent "
                    f"'{parent_title}' level ({parent_level})"
                )
            effective_level = level

        subtree_end_idx = len(lines)
        for next_pos in range(parent_pos + 1, len(headings)):
            if headings[next_pos][1] <= parent_level:
                subtree_end_idx = headings[next_pos][0]
                break

        has_children = (
            parent_pos + 1 < len(headings) and headings[parent_pos + 1][1] > parent_level
        )
        if not has_children:
            parent_body = "\n".join(lines[parent_line_idx + 1 : subtree_end_idx]).strip()
            if parent_body:
                p_cjk, p_en = _count_spoken_units(parent_body)
                if p_cjk + p_en > 0:
                    raise ValueError(
                        f"Cannot insert child under '{parent_title}': section already contains "
                        "prose that would become orphaned; use split-leaf or move existing prose "
                        "into a child leaf first"
                    )

        return _insert_leaf_before_line(
            doc, subtree_end_idx, clean_heading, clean_body, effective_level
        )

    assert after_leaf_id is not None
    sel_tree, sel_branch, sel_heading, sel_occ = parse_leaf_selector(after_leaf_id)
    if tree_name and tree_name != sel_tree:
        raise ValueError(
            f"after_leaf_id tree {sel_tree!r} does not match target tree {tree_name!r}"
        )
    if branch_stem and branch_stem != sel_branch:
        raise ValueError(
            f"after_leaf_id branch {sel_branch!r} does not match target branch {branch_stem!r}"
        )
    parsed = parse_branch(
        tree_name or sel_tree,
        branch_stem or sel_branch,
        relative_path or f"{FOREST_ROOT_DIR}/{sel_tree}/{sel_branch}.md",
        doc.raw,
    )
    target_leaf = select_leaf(parsed, sel_heading, sel_occ)
    if level is None:
        effective_level = target_leaf.heading_level
    else:
        if type(level) is not int or not 2 <= level <= 6:
            raise ValueError("Leaf heading level must be between 2 and 6")
        effective_level = level
    if (
        effective_level > target_leaf.heading_level
        and _count_spoken_units(target_leaf.body) != (0, 0)
    ):
        raise ValueError(
            f"Cannot insert level-{effective_level} child leaf immediately after "
            f"level-{target_leaf.heading_level} prose-bearing leaf '{target_leaf.heading}': "
            "doing so would orphan that leaf's prose; use split-leaf or choose an "
            "equal/shallower heading level"
        )
    return _insert_leaf_before_line(
        doc, target_leaf.section_end_idx, clean_heading, clean_body, effective_level
    )


def select_leaf(
    parsed: ParsedBranch,
    heading: str,
    occurrence: int | None = None,
) -> ParsedLeaf:
    """Resolve one leaf by heading and optional 1-based occurrence within a parsed branch."""
    matches = [leaf for leaf in parsed.leaves if leaf.heading == heading]
    if not matches:
        raise ValueError(
            f"Leaf heading not found: {heading!r} in {parsed.tree}/{parsed.branch} "
            f"({parsed.relative_path})"
        )
    if occurrence is None:
        if len(matches) > 1:
            raise ValueError(
                f"Ambiguous duplicate leaf heading {heading!r} in "
                f"{parsed.tree}/{parsed.branch}; specify ~occurrence"
            )
        return matches[0]
    for leaf in matches:
        if leaf.occurrence == occurrence:
            return leaf
    raise ValueError(
        f"Leaf occurrence #{occurrence} not found: {heading!r} in "
        f"{parsed.tree}/{parsed.branch} ({parsed.relative_path})"
    )


def iter_vault_branches(
    vault_root: Path,
    *,
    tree: str | None = None,
    branch: str | None = None,
    cjk_cpm: int = DEFAULT_CJK_CPM,
    en_wpm: int = DEFAULT_EN_WPM,
    include_heading: bool = True,
    unmigrated_counts: dict[str, int] | None = None,
) -> Iterator[ParsedBranch]:
    """Yield parsed `type: branch` notes under `200_Area/<Tree>/*.md` in deterministic order."""
    if tree is not None:
        tree = validate_tree_name(tree)
    branch_filter = validate_branch_name(branch) if branch is not None else None

    forest_dir = vault_root / FOREST_ROOT_DIR
    if not forest_dir.exists():
        if tree is not None:
            raise FileNotFoundError(f"Forest tree not found: {tree}")
        return
    if not forest_dir.is_dir() or is_link_or_reparse(forest_dir):
        raise ValueError(f"Forest root must be a regular directory: {FOREST_ROOT_DIR}")

    resolved_vault = vault_root.expanduser().resolve(strict=True)
    tree_folded = tree.casefold() if tree is not None else None
    branch_folded = branch_filter.casefold() if branch_filter is not None else None
    case_insensitive_fs = os.name == "nt"

    matched_tree_dir = False
    matched_any = False
    with os.scandir(forest_dir) as forest_entries:
        sorted_trees = sorted(forest_entries, key=lambda item: item.name.casefold())
    for entry in sorted_trees:
        if entry.name.startswith((".", "_")) or entry.name.casefold() in EXCLUDED_TREE_DIRS_FOLDED:
            continue
        if tree is not None:
            if case_insensitive_fs:
                if entry.name.casefold() != tree_folded:
                    continue
            elif entry.name != tree:
                continue
        try:
            entry_info = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if (
            stat.S_ISLNK(entry_info.st_mode)
            or is_reparse(entry_info)
            or not stat.S_ISDIR(entry_info.st_mode)
        ):
            continue
        entry_path = forest_dir / entry.name
        matched_tree_dir = True

        with os.scandir(entry_path) as child_entries:
            sorted_children = sorted(child_entries, key=lambda item: item.name.casefold())

        md_children: list[str] = []
        for child in sorted_children:
            if child.name.startswith((".", "_")):
                continue
            if not child.name.casefold().endswith(".md"):
                continue
            if branch_filter is not None:
                stem = child.name[:-3]
                if case_insensitive_fs:
                    if stem.casefold() != branch_folded:
                        continue
                elif stem != branch_filter:
                    continue
            try:
                child_info = child.stat(follow_symlinks=False)
            except OSError:
                continue
            if (
                stat.S_ISLNK(child_info.st_mode)
                or is_reparse(child_info)
                or not stat.S_ISREG(child_info.st_mode)
            ):
                continue
            md_children.append(child.name)

        if not md_children:
            continue

        unmigrated = 0
        tree_has_branch = False
        with SecureParent(
            resolved_vault,
            f"{FOREST_ROOT_DIR}/{entry.name}/.forest-scan-anchor",
            allow_hidden=True,
        ) as tree_guard:
            for child_name in md_children:
                raw_note = tree_guard.peek_and_read_sibling(
                    child_name,
                    peek_bytes=_BRANCH_HEADER_PEEK_BYTES,
                    predicate=_header_peek_may_be_branch,
                    allow_hardlinks=True,
                )
                if raw_note is None:
                    unmigrated += 1
                    continue

                rel = f"{FOREST_ROOT_DIR}/{entry.name}/{child_name}"
                parsed = _try_parse_branch_single_pass(
                    entry.name,
                    child_name[:-3],
                    rel,
                    raw_note,
                    cjk_cpm=cjk_cpm,
                    en_wpm=en_wpm,
                    include_heading=include_heading,
                )
                if parsed is None:
                    unmigrated += 1
                    continue

                tree_has_branch = True
                matched_any = True
                yield parsed

        if tree_has_branch and branch_filter is None and unmigrated_counts is not None:
            unmigrated_counts[entry.name] = unmigrated

    if tree is not None and not matched_tree_dir:
        raise FileNotFoundError(f"Forest tree not found: {tree}")
    if tree is not None and branch_filter is None and not matched_any:
        raise FileNotFoundError(f"Forest tree not found (no `type: branch` notes): {tree}")


def _rewrite_leaf_section(
    doc: TextDocument,
    target: ParsedLeaf,
    replacement_sections: list[tuple[str, str]],
) -> bytes:
    lines = doc.text.splitlines()
    nl = doc.newline
    hashes = "#" * target.heading_level
    rendered_lines: list[str] = []
    for idx, (heading, body) in enumerate(replacement_sections):
        clean_heading = validate_leaf_heading(heading)
        clean_body = validate_leaf_body(body)
        rendered_lines.append(f"{hashes} {clean_heading}")
        rendered_lines.append("")
        rendered_lines.extend(clean_body.split("\n"))
        if idx + 1 < len(replacement_sections) or target.section_end_idx < len(lines):
            rendered_lines.append("")

    updated_lines = (
        lines[: target.section_start_idx] + rendered_lines + lines[target.section_end_idx :]
    )
    rendered_text = nl.join(updated_lines)
    if doc.text.endswith(("\r", "\n")) or not rendered_text.endswith(nl):
        rendered_text += nl
    return doc.encode(rendered_text)


def build_replace_leaf(
    doc: TextDocument,
    tree_name: str,
    branch_stem: str,
    relative_path: str,
    target_heading: str,
    *,
    new_heading: str | None = None,
    new_body: str,
    occurrence: int | None = None,
) -> tuple[bytes, ParsedLeaf]:
    """Replace one leaf section while preserving frontmatter and all other sections."""
    parsed = parse_branch(tree_name, branch_stem, relative_path, doc.raw)
    target = select_leaf(parsed, target_heading, occurrence)
    final_heading = new_heading if new_heading is not None else target.heading
    updated = _rewrite_leaf_section(doc, target, [(final_heading, new_body)])
    return updated, target


def build_split_leaf(
    doc: TextDocument,
    tree_name: str,
    branch_stem: str,
    relative_path: str,
    target_heading: str,
    parts: list[tuple[str, str]],
    *,
    occurrence: int | None = None,
) -> tuple[bytes, ParsedLeaf]:
    """Split one leaf section into two or more ordered `##` leaves."""
    if len(parts) < 2:
        raise ValueError("split-leaf requires at least 2 parts")
    parsed = parse_branch(tree_name, branch_stem, relative_path, doc.raw)
    target = select_leaf(parsed, target_heading, occurrence)
    updated = _rewrite_leaf_section(doc, target, parts)
    return updated, target
