"""Parent Chunk fetcher, deduplicator, and context assembler."""

from __future__ import annotations

from src.ingestion.chunker import count_tokens
from src.models import ContextItem, RetrievedChild
from src.storage.sqlite_store import SQLiteStore


class ContextBuilder:
    """Maps winning Child Chunks back to deduplicated, ordered Parent Chunks."""

    def __init__(self, sqlite_store: SQLiteStore, max_context_tokens: int = 8000) -> None:
        self.sqlite = sqlite_store
        self.max_context_tokens = max_context_tokens

    def build(self, reranked_children: list[RetrievedChild]) -> list[ContextItem]:
        """Fetch parent chunks, deduplicate, order by document relevance + section order."""
        if not reranked_children:
            return []

        # Track best rerank score per unique parent_id
        parent_best_score: dict[str, float] = {}
        for child in reranked_children:
            score = child.rerank_score if child.rerank_score is not None else child.retrieval_score
            prev = parent_best_score.get(child.parent_id)
            if prev is None or score > prev:
                parent_best_score[child.parent_id] = score

        parent_records = self.sqlite.get_parents_by_ids(list(parent_best_score.keys()))
        if not parent_records:
            return []

        # Determine document-level max score so chunks from the most relevant document appear first,
        # while chunks within the same document stay in original reading order (chunk_index).
        doc_best_score: dict[str, float] = {}
        for pid, rec in parent_records.items():
            did = rec["doc_id"]
            score = parent_best_score[pid]
            if did not in doc_best_score or score > doc_best_score[did]:
                doc_best_score[did] = score

        ordered_parents = sorted(
            parent_records.values(),
            key=lambda r: (-doc_best_score[r["doc_id"]], r["doc_id"], r["chunk_index"]),
        )

        contexts: list[ContextItem] = []
        used_tokens = 0
        for rec in ordered_parents:
            tok = int(rec["token_count"]) or count_tokens(rec["content"])
            if contexts and used_tokens + tok > self.max_context_tokens:
                continue
            contexts.append(
                ContextItem(
                    citation_id=len(contexts) + 1,
                    parent_id=rec["parent_id"],
                    doc_id=rec["doc_id"],
                    file_name=rec["file_name"],
                    file_path=rec["file_path"],
                    doc_type=rec["doc_type"],
                    project=rec["project"],
                    section_path=rec["section_path"],
                    page_start=rec["page_start"],
                    page_end=rec["page_end"],
                    content=rec["content"],
                    best_score=parent_best_score[rec["parent_id"]],
                )
            )
            used_tokens += tok

        return contexts
