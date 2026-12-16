"""Shared data models across ingestion, storage, retrieval, and generation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class DocumentMetadata:
    doc_id: str
    file_path: str
    file_name: str
    file_hash: str
    doc_type: str  # "pdf" | "markdown"
    project: str
    year: int | None
    updated_at: str


@dataclass(slots=True)
class ParsedBlock:
    """A logical content unit (paragraph, table, code block) inside a section."""

    content: str
    section_path: str
    page_number: int | None = None
    block_type: str = "text"  # "text" | "table" | "code"


@dataclass(slots=True)
class ParentChunk:
    parent_id: str
    doc_id: str
    section_path: str
    page_start: int | None
    page_end: int | None
    chunk_index: int
    content: str
    token_count: int


@dataclass(slots=True)
class ChildChunk:
    child_id: str
    doc_id: str
    parent_id: str
    file_name: str
    file_path: str
    doc_type: str
    project: str
    year: int | None
    section_path: str
    page_number: int | None
    raw_text: str
    contextual_text: str
    token_count: int


@dataclass(slots=True)
class EmbeddingOutput:
    dense: list[float]
    sparse_indices: list[int]
    sparse_values: list[float]


@dataclass(slots=True)
class RetrievedChild:
    child_id: str
    doc_id: str
    parent_id: str
    file_name: str
    file_path: str
    doc_type: str
    project: str
    year: int | None
    section_path: str
    page_number: int | None
    raw_text: str
    contextual_text: str
    retrieval_score: float
    rerank_score: float | None = None


@dataclass(slots=True)
class ContextItem:
    citation_id: int
    parent_id: str
    doc_id: str
    file_name: str
    file_path: str
    doc_type: str
    project: str
    section_path: str
    page_start: int | None
    page_end: int | None
    content: str
    best_score: float


@dataclass(slots=True)
class QueryAnalysis:
    original_query: str
    search_queries: list[str]
    filters: dict[str, Any] = field(default_factory=dict)
    matched_terms: list[str] = field(default_factory=list)


@dataclass(slots=True)
class RAGResponse:
    answer: str
    contexts: list[ContextItem]
    query_analysis: QueryAnalysis
    refused: bool = False
    refusal_reason: str | None = None
