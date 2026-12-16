"""Parent-Child + Contextual Enrichment chunker preserving tables and section hierarchy."""

from __future__ import annotations

import re
import uuid
from functools import lru_cache

from src.models import ChildChunk, DocumentMetadata, ParentChunk, ParsedBlock

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；.!?\n])\s*")
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+|[^\s\w]")


@lru_cache(maxsize=1)
def _get_tiktoken_encoding():
    try:
        import tiktoken

        return tiktoken.get_encoding("cl100k_base")
    except Exception:
        return None


def count_tokens(text: str) -> int:
    """Count tokens using tiktoken if available, falling back to an offline CJK/word heuristic."""
    enc = _get_tiktoken_encoding()
    if enc is not None:
        return len(enc.encode(text, disallowed_special=()))
    cjk_count = len(_CJK_RE.findall(text))
    non_cjk = _CJK_RE.sub(" ", text)
    word_count = len(_WORD_RE.findall(non_cjk))
    return max(1, int(cjk_count * 1.1 + word_count * 1.3))


def _split_large_table(table_md: str, max_tokens: int) -> list[str]:
    """Split an oversized Markdown table by rows while repeating header + separator."""
    lines = [line for line in table_md.split("\n") if line.strip()]
    if len(lines) <= 3 or count_tokens(table_md) <= max_tokens:
        return [table_md]

    header = lines[:2]
    header_tokens = count_tokens("\n".join(header))
    body_rows = lines[2:]

    chunks: list[str] = []
    current_rows: list[str] = []
    current_tokens = header_tokens

    for row in body_rows:
        row_tokens = count_tokens(row)
        if current_rows and current_tokens + row_tokens > max_tokens:
            chunks.append("\n".join(header + current_rows))
            current_rows = [row]
            current_tokens = header_tokens + row_tokens
        else:
            current_rows.append(row)
            current_tokens += row_tokens

    if current_rows:
        chunks.append("\n".join(header + current_rows))
    return chunks


def _split_text_with_overlap(
    text: str,
    target_tokens: int,
    overlap_tokens: int,
) -> list[str]:
    """Split prose text into overlapping chunks along paragraph and sentence boundaries."""
    if count_tokens(text) <= target_tokens:
        return [text.strip()] if text.strip() else []

    # Break into sentences/lines first
    units: list[str] = []
    for para in text.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        if count_tokens(para) <= target_tokens:
            units.append(para)
        else:
            sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(para) if s.strip()]
            units.extend(sentences)

    chunks: list[str] = []
    buf: list[str] = []
    buf_tokens = 0

    for unit in units:
        u_tokens = count_tokens(unit)
        # Hard split if a single sentence/line exceeds target_tokens
        if u_tokens > target_tokens:
            if buf:
                chunks.append("\n".join(buf).strip())
                buf.clear()
                buf_tokens = 0
            approx_chars = max(200, int(len(unit) * (target_tokens / u_tokens)))
            step = max(100, approx_chars - int(approx_chars * 0.15))
            for start in range(0, len(unit), step):
                piece = unit[start : start + approx_chars].strip()
                if piece:
                    chunks.append(piece)
            continue

        if buf and buf_tokens + u_tokens > target_tokens:
            chunks.append("\n".join(buf).strip())
            # Keep trailing units up to overlap_tokens
            overlap_buf: list[str] = []
            overlap_sum = 0
            for prev_unit in reversed(buf):
                pt = count_tokens(prev_unit)
                if overlap_sum + pt > overlap_tokens:
                    break
                overlap_buf.insert(0, prev_unit)
                overlap_sum += pt
            buf = overlap_buf + [unit]
            buf_tokens = overlap_sum + u_tokens
        else:
            buf.append(unit)
            buf_tokens += u_tokens

    if buf:
        chunks.append("\n".join(buf).strip())

    return [c for c in chunks if c]


def _format_contextual_prefix(
    doc: DocumentMetadata,
    section_path: str,
    page_number: int | None,
) -> str:
    parts = [
        f"文件: {doc.file_name}",
        f"專案: {doc.project}",
        f"類型: {doc.doc_type}",
        f"章節: {section_path}",
    ]
    if page_number is not None:
        parts.append(f"頁碼: {page_number}")
    if doc.year is not None:
        parts.append(f"年份: {doc.year}")
    return "[" + " | ".join(parts) + "]"


def build_parent_child_chunks(
    doc: DocumentMetadata,
    blocks: list[ParsedBlock],
    parent_chunk_tokens: int = 1200,
    child_chunk_tokens: int = 350,
    child_chunk_overlap: int = 50,
    min_chunk_tokens: int = 30,
) -> tuple[list[ParentChunk], list[ChildChunk]]:
    """Build two-level Parent-Child chunks with contextual enrichment prefixes."""
    if not blocks:
        return [], []

    # Step 1: Expand oversized tables while keeping regular blocks intact
    normalized_blocks: list[ParsedBlock] = []
    for block in blocks:
        if block.block_type == "table" and count_tokens(block.content) > parent_chunk_tokens:
            for part in _split_large_table(block.content, parent_chunk_tokens):
                normalized_blocks.append(
                    ParsedBlock(
                        content=part,
                        section_path=block.section_path,
                        page_number=block.page_number,
                        block_type="table",
                    )
                )
        else:
            normalized_blocks.append(block)

    # Step 2: Assemble Parent Chunks grouped by section_path
    parents: list[ParentChunk] = []
    parent_blocks_map: dict[str, list[ParsedBlock]] = {}

    cur_blocks: list[ParsedBlock] = []
    cur_tokens = 0
    cur_section: str | None = None

    def flush_parent() -> None:
        nonlocal cur_tokens
        if not cur_blocks:
            return
        content = "\n\n".join(b.content for b in cur_blocks).strip()
        tok = count_tokens(content)
        pages = [b.page_number for b in cur_blocks if b.page_number is not None]
        parent_id = str(uuid.uuid4())
        parent = ParentChunk(
            parent_id=parent_id,
            doc_id=doc.doc_id,
            section_path=cur_blocks[0].section_path,
            page_start=min(pages) if pages else None,
            page_end=max(pages) if pages else None,
            chunk_index=len(parents),
            content=content,
            token_count=tok,
        )
        parents.append(parent)
        parent_blocks_map[parent_id] = list(cur_blocks)
        cur_blocks.clear()
        cur_tokens = 0

    for block in normalized_blocks:
        b_tokens = count_tokens(block.content)
        section_changed = cur_section is not None and block.section_path != cur_section
        exceeds_limit = cur_blocks and (cur_tokens + b_tokens > parent_chunk_tokens)

        if section_changed or exceeds_limit:
            flush_parent()

        cur_section = block.section_path
        cur_blocks.append(block)
        cur_tokens += b_tokens

    flush_parent()

    # Step 3: Split each Parent into Child Chunks + inject contextual prefix
    children: list[ChildChunk] = []
    for parent in parents:
        p_blocks = parent_blocks_map[parent.parent_id]
        raw_child_pieces: list[tuple[str, int | None]] = []

        # Keep table/code blocks atomic when creating children
        prose_buf: list[ParsedBlock] = []

        def flush_prose() -> None:
            if not prose_buf:
                return
            combined = "\n\n".join(b.content for b in prose_buf)
            first_page = next((b.page_number for b in prose_buf if b.page_number is not None), None)
            for piece in _split_text_with_overlap(
                combined,
                target_tokens=child_chunk_tokens,
                overlap_tokens=child_chunk_overlap,
            ):
                raw_child_pieces.append((piece, first_page))
            prose_buf.clear()

        for blk in p_blocks:
            if blk.block_type in ("table", "code"):
                flush_prose()
                if blk.block_type == "table" and count_tokens(blk.content) > child_chunk_tokens:
                    for part in _split_large_table(blk.content, child_chunk_tokens):
                        raw_child_pieces.append((part, blk.page_number))
                else:
                    raw_child_pieces.append((blk.content, blk.page_number))
            else:
                prose_buf.append(blk)
        flush_prose()

        # Merge tiny trailing child pieces if below min_chunk_tokens
        merged_pieces: list[tuple[str, int | None]] = []
        for piece, page_num in raw_child_pieces:
            if (
                merged_pieces
                and count_tokens(piece) < min_chunk_tokens
                and count_tokens(merged_pieces[-1][0]) + count_tokens(piece)
                <= int(child_chunk_tokens * 1.35)
            ):
                prev_text, prev_page = merged_pieces[-1]
                merged_pieces[-1] = (f"{prev_text}\n\n{piece}", prev_page or page_num)
            else:
                merged_pieces.append((piece, page_num))

        for raw_text, page_num in merged_pieces:
            effective_page = page_num if page_num is not None else parent.page_start
            prefix = _format_contextual_prefix(doc, parent.section_path, effective_page)
            contextual_text = f"{prefix}\n{raw_text}"
            children.append(
                ChildChunk(
                    child_id=str(uuid.uuid4()),
                    doc_id=doc.doc_id,
                    parent_id=parent.parent_id,
                    file_name=doc.file_name,
                    file_path=doc.file_path,
                    doc_type=doc.doc_type,
                    project=doc.project,
                    year=doc.year,
                    section_path=parent.section_path,
                    page_number=effective_page,
                    raw_text=raw_text,
                    contextual_text=contextual_text,
                    token_count=count_tokens(contextual_text),
                )
            )

    return parents, children
