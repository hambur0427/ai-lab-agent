"""Text cleaning and normalization tailored for scientific PDFs and Markdown."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

from src.models import ParsedBlock

# Control characters excluding \n and \t
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
# Line-broken English word: "experi-\nment" -> "experiment"
_DEHYPHEN_RE = re.compile(r"(?<=[A-Za-z])-\s*\n\s*(?=[a-z])")
# Standalone page number lines like "- 12 -", "Page 3 of 10", "3"
_PAGE_NUMBER_LINE_RE = re.compile(
    r"^\s*(?:[-–—]?\s*\d{1,4}\s*[-–—]?|page\s+\d+(?:\s*(?:of|/)\s*\d+)?)\s*$",
    re.IGNORECASE,
)
# Excessive blank lines
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
# Horizontal spaces (excluding newlines)
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def normalize_unicode(text: str) -> str:
    """Normalize Unicode to NFC and replace non-breaking spaces without harming scientific symbols."""
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS_RE.sub("", text)
    return text


def remove_repeated_pdf_headers_footers(pages: list[str], min_pages: int = 4) -> list[str]:
    """Remove lines that repeat verbatim at the top or bottom of >= 50% of PDF pages."""
    if len(pages) < min_pages:
        return pages

    top_counter: Counter[str] = Counter()
    bottom_counter: Counter[str] = Counter()
    split_pages: list[list[str]] = []

    for page_text in pages:
        lines = [line.strip() for line in page_text.split("\n")]
        split_pages.append(lines)
        non_empty = [line for line in lines if line]
        if not non_empty:
            continue
        for candidate in non_empty[:2]:
            if len(candidate) <= 120:
                top_counter[candidate] += 1
        for candidate in non_empty[-2:]:
            if len(candidate) <= 120:
                bottom_counter[candidate] += 1

    threshold = max(3, int(len(pages) * 0.5))
    repeated_headers = {line for line, cnt in top_counter.items() if cnt >= threshold}
    repeated_footers = {line for line, cnt in bottom_counter.items() if cnt >= threshold}

    cleaned_pages: list[str] = []
    for lines in split_pages:
        kept: list[str] = []
        for idx, line in enumerate(lines):
            if idx < 3 and line in repeated_headers:
                continue
            if idx >= len(lines) - 3 and line in repeated_footers:
                continue
            if _PAGE_NUMBER_LINE_RE.match(line):
                continue
            kept.append(line)
        cleaned_pages.append("\n".join(kept))
    return cleaned_pages


def clean_text_block(text: str, block_type: str = "text") -> str:
    """Clean a parsed block while preserving Markdown tables, code blocks, and scientific symbols."""
    text = normalize_unicode(text)

    if block_type == "code":
        return text.strip("\n")

    if block_type == "table":
        lines = [line.rstrip() for line in text.split("\n") if line.strip()]
        return "\n".join(lines)

    # Regular prose block: fix PDF line-break hyphenation and normalize whitespace
    text = _DEHYPHEN_RE.sub("", text)
    lines = [_MULTI_SPACE_RE.sub(" ", line).rstrip() for line in text.split("\n")]
    lines = [line for line in lines if not _PAGE_NUMBER_LINE_RE.match(line)]
    text = "\n".join(lines)
    text = _MULTI_NEWLINE_RE.sub("\n\n", text)
    return text.strip()


def clean_blocks(blocks: list[ParsedBlock]) -> list[ParsedBlock]:
    """Clean all parsed blocks and drop empty ones."""
    cleaned: list[ParsedBlock] = []
    for block in blocks:
        content = clean_text_block(block.content, block_type=block.block_type)
        if not content:
            continue
        cleaned.append(
            ParsedBlock(
                content=content,
                section_path=normalize_unicode(block.section_path).strip() or "Document",
                page_number=block.page_number,
                block_type=block.block_type,
            )
        )
    return cleaned
