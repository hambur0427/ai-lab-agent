"""Structure-aware Markdown parser preserving header hierarchy, tables, and code blocks."""

from __future__ import annotations

import re
from pathlib import Path

from src.models import ParsedBlock

_HEADER_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_PAGE_MARKER_RE = re.compile(r"^\s*<!--\s*PAGE:(\d+)\s*-->\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")


def _is_table_row(line: str) -> bool:
    stripped = line.strip()
    return "|" in stripped and not stripped.startswith(">")


def parse_markdown_text(
    markdown_text: str,
    default_title: str = "Document",
    initial_page: int | None = None,
) -> list[ParsedBlock]:
    """Parse Markdown text into logical blocks with hierarchical section paths."""
    lines = markdown_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[ParsedBlock] = []

    header_stack: list[tuple[int, str]] = []
    current_page: int | None = initial_page
    para_buf: list[str] = []

    def current_section_path() -> str:
        if not header_stack:
            return default_title
        return " > ".join(title for _, title in header_stack)

    def flush_paragraph() -> None:
        if not para_buf:
            return
        text = "\n".join(para_buf).strip()
        para_buf.clear()
        if text:
            blocks.append(
                ParsedBlock(
                    content=text,
                    section_path=current_section_path(),
                    page_number=current_page,
                    block_type="text",
                )
            )

    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]

        # Page marker injected by PDF parsers
        page_match = _PAGE_MARKER_RE.match(line)
        if page_match:
            flush_paragraph()
            current_page = int(page_match.group(1))
            i += 1
            continue

        # Fenced code block (atomic)
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            flush_paragraph()
            fence_marker = fence_match.group(1)[0]
            fence_len = len(fence_match.group(1))
            code_lines = [line]
            i += 1
            while i < total:
                code_lines.append(lines[i])
                close_match = _FENCE_RE.match(lines[i])
                if (
                    close_match
                    and close_match.group(1)[0] == fence_marker
                    and len(close_match.group(1)) >= fence_len
                ):
                    i += 1
                    break
                i += 1
            blocks.append(
                ParsedBlock(
                    content="\n".join(code_lines),
                    section_path=current_section_path(),
                    page_number=current_page,
                    block_type="code",
                )
            )
            continue

        # Markdown header
        header_match = _HEADER_RE.match(line)
        if header_match:
            flush_paragraph()
            level = len(header_match.group(1))
            title = header_match.group(2).strip()
            while header_stack and header_stack[-1][0] >= level:
                header_stack.pop()
            header_stack.append((level, title))
            i += 1
            continue

        # Markdown table (atomic: header row + separator row + body rows)
        if (
            i + 1 < total
            and _is_table_row(line)
            and _TABLE_SEP_RE.match(lines[i + 1])
        ):
            flush_paragraph()
            table_lines = [line, lines[i + 1]]
            i += 2
            while i < total and lines[i].strip() and _is_table_row(lines[i]):
                table_lines.append(lines[i])
                i += 1
            blocks.append(
                ParsedBlock(
                    content="\n".join(table_lines),
                    section_path=current_section_path(),
                    page_number=current_page,
                    block_type="table",
                )
            )
            continue

        # Blank line separates paragraphs
        if not line.strip():
            flush_paragraph()
            i += 1
            continue

        para_buf.append(line)
        i += 1

    flush_paragraph()
    return blocks


def parse_markdown_file(file_path: Path) -> list[ParsedBlock]:
    """Read a Markdown file from disk and parse it into structured blocks."""
    text = file_path.read_text(encoding="utf-8", errors="replace")
    # Strip optional YAML frontmatter at the top of Markdown notes
    if text.startswith("---\n"):
        end_idx = text.find("\n---\n", 4)
        if end_idx != -1:
            text = text[end_idx + 5 :]
    return parse_markdown_text(text, default_title=file_path.stem)
