"""Pure Forest parser, speaking-duration estimator, SRP linter and byte-safe leaf builders."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from text_document import TextDocument

FOREST_ROOT_DIR = "200_Area"
BRANCH_MARKER_TYPE = "branch"
EXCLUDED_TREE_DIRS = frozenset({"Biography", "Investment"})
DEFAULT_CJK_CPM = 300
DEFAULT_EN_WPM = 150
SHORT_MAX_SECONDS = 60.0
MEDIUM_MAX_SECONDS = 120.0
DEEP_MAX_SECONDS = 300.0
VALID_SIZE_BANDS = frozenset({"short", "medium", "deep", "oversized", "empty"})
DEEP_SHARE_INFO_THRESHOLD = 0.5

_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{2,6})[ \t]+(.+?)\s*$")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
_EN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
_INVALID_NAME_CHARS = set('<>:"/\\|?*')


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


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and (
        (value[0] == '"' and value[-1] == '"') or (value[0] == "'" and value[-1] == "'")
    ):
        return value[1:-1]
    return value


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
            meta.setdefault(current_list_key, []).append(_strip_quotes(stripped[2:]))
            continue
        current_list_key = None
        if ":" not in raw_line:
            continue
        key, raw_val = raw_line.split(":", 1)
        key = key.strip()
        if not key:
            continue
        val = raw_val.strip()
        if not val:
            meta[key] = []
            current_list_key = key
        elif val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            items = [_strip_quotes(part) for part in inner.split(",") if part.strip()]
            meta[key] = items
        else:
            meta[key] = _strip_quotes(val)
    return meta, end_idx + 1


def is_forest_branch(raw: bytes) -> bool:
    """Fail-closed check that a Markdown note declares `type: branch` in YAML frontmatter."""
    try:
        text = TextDocument(raw).text
    except (UnicodeError, ValueError):
        return False
    meta, _ = parse_frontmatter(text)
    return str(meta.get("type", "")).strip() == BRANCH_MARKER_TYPE


def strip_markdown_for_speech(text: str) -> str:
    """Strip Markdown/Obsidian syntax while retaining spoken words and link labels."""
    cleaned = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    cleaned = re.sub(r"!\[\[[^\]]*\]\]", " ", cleaned)
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cleaned)

    def _replace_wikilink(match: re.Match[str]) -> str:
        inner = match.group(1)
        if "|" in inner:
            return inner.split("|", 1)[1]
        target = inner.split("#", 1)[0]
        return target.rsplit("/", 1)[-1]

    cleaned = re.sub(r"\[\[([^\]]+)\]\]", _replace_wikilink, cleaned)
    cleaned = re.sub(r"https?://\S+", " ", cleaned)
    cleaned = re.sub(r"(?m)^[ \t]{0,3}(?:```|~~~)[^\r\n]*$", " ", cleaned)
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+", "", cleaned)
    cleaned = re.sub(r"(?m)^[ \t]*>[ \t]?", "", cleaned)
    cleaned = re.sub(r"(?m)^[ \t]*(?:[-*+]|\d+\.)[ \t]+(?:\[[ xX]\][ \t]+)?", "", cleaned)
    cleaned = re.sub(r"[*_~]", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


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
        }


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
    doc = TextDocument(raw)
    text = doc.text
    meta, body_start_idx = parse_frontmatter(text)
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
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            hashes, title_text = heading_match.groups()
            headings.append((idx, len(hashes), title_text.strip()))

    preamble_end = headings[0][0] if headings else len(lines)
    preamble = "\n".join(lines[body_start_idx:preamble_end]).strip()

    terminal_items: list[tuple[int, int, int, str, tuple[str, ...]]] = []
    ancestor_stack: list[tuple[int, str]] = []
    for pos_idx, (sec_start, level, heading) in enumerate(headings):
        while ancestor_stack and ancestor_stack[-1][0] >= level:
            ancestor_stack.pop()
        is_terminal = pos_idx + 1 == len(headings) or headings[pos_idx + 1][1] <= level
        if is_terminal:
            sec_end = headings[pos_idx + 1][0] if pos_idx + 1 < len(headings) else len(lines)
            section_path = tuple(title for _, title in ancestor_stack)
            terminal_items.append((sec_start, sec_end, level, heading, section_path))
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
        file_sha256=doc.checksum,
        newline=doc.newline,
        frontmatter=meta,
        preamble=preamble,
        leaves=tuple(leaves),
    )


def lint_branch(parsed: ParsedBranch) -> list[dict[str, Any]]:
    """Produce non-blocking SRP and structural diagnostics for one parsed branch."""
    findings: list[dict[str, Any]] = []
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


def validate_tree_name(name: str) -> str:
    cleaned = name.strip()
    if (
        not cleaned
        or cleaned in {".", ".."}
        or cleaned.startswith((".", "_"))
        or any(ch in _INVALID_NAME_CHARS for ch in cleaned)
        or any(ord(ch) < 32 for ch in cleaned)
        or cleaned in EXCLUDED_TREE_DIRS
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
        or any(ch in _INVALID_NAME_CHARS for ch in cleaned)
        or any(ord(ch) < 32 for ch in cleaned)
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
    match = re.fullmatch(r"(.+)~([2-9]\d*)", heading_part)
    if match:
        return tree, branch, match.group(1), int(match.group(2))
    return tree, branch, heading_part, None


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
    display_title = (title or stem).replace("\r", " ").replace("\n", " ").strip()
    lines = [
        "---",
        f"type: {BRANCH_MARKER_TYPE}",
        f'title: "{display_title.replace(chr(34), chr(92) + chr(34))}"',
        f"created: {date.today().isoformat()}",
    ]
    if tags:
        clean_tags = ", ".join(f'"{t.strip()}"' for t in tags if t.strip())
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


def _select_leaf_for_edit(
    parsed: ParsedBranch, target_heading: str, occurrence: int | None
) -> ParsedLeaf:
    matches = [leaf for leaf in parsed.leaves if leaf.heading == target_heading]
    if not matches:
        raise ValueError(f"Leaf heading not found: {target_heading!r} in {parsed.relative_path}")
    if occurrence is None:
        if len(matches) > 1:
            raise ValueError(
                f"Ambiguous duplicate leaf heading {target_heading!r}; specify ~occurrence"
            )
        return matches[0]
    for leaf in matches:
        if leaf.occurrence == occurrence:
            return leaf
    raise ValueError(
        f"Leaf occurrence #{occurrence} not found: {target_heading!r} in {parsed.relative_path}"
    )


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
    target = _select_leaf_for_edit(parsed, target_heading, occurrence)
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
    target = _select_leaf_for_edit(parsed, target_heading, occurrence)
    updated = _rewrite_leaf_section(doc, target, parts)
    return updated, target
