"""End-to-end offline ingestion pipeline with incremental SHA-256 sync and atomic updates."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from src.config import Settings, settings as default_settings
from src.ingestion.chunker import build_parent_child_chunks
from src.ingestion.cleaner import clean_blocks
from src.ingestion.embedder import BaseEmbedder, build_embedder
from src.ingestion.parsers.md_parser import parse_markdown_file
from src.ingestion.parsers.pdf_parser import PDFParser
from src.ingestion.scanner import scan_directory
from src.models import DocumentMetadata, ParsedBlock
from src.storage.qdrant_store import QdrantHybridStore
from src.storage.sqlite_store import SQLiteStore


@dataclass(slots=True)
class IngestionReport:
    added: int = 0
    modified: int = 0
    deleted: int = 0
    unchanged: int = 0
    parent_chunks_created: int = 0
    child_chunks_created: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)


class IngestionPipeline:
    """Orchestrates scanning, parsing, cleaning, chunking, embedding, and atomic storage."""

    def __init__(
        self,
        config: Settings | None = None,
        sqlite_store: SQLiteStore | None = None,
        qdrant_store: QdrantHybridStore | None = None,
        embedder: BaseEmbedder | None = None,
    ) -> None:
        self.config = config or default_settings
        self.config.ensure_directories()

        self.sqlite = sqlite_store or SQLiteStore(self.config.sqlite_path)
        self.qdrant = qdrant_store or QdrantHybridStore(
            qdrant_path=self.config.qdrant_path,
            collection_name=self.config.qdrant_collection,
            embedding_dim=self.config.embedding_dim,
        )
        self.embedder = embedder or build_embedder(self.config)
        self.pdf_parser = PDFParser(
            backend=self.config.pdf_parser_backend,
            enable_ocr=self.config.docling_enable_ocr,
        )

    def _parse_file(self, file_path: Path, doc: DocumentMetadata) -> list[ParsedBlock]:
        if doc.doc_type == "pdf":
            return self.pdf_parser.parse(file_path)
        return parse_markdown_file(file_path)

    def _index_single_document(
        self,
        file_path: Path,
        doc: DocumentMetadata,
        is_update: bool,
    ) -> tuple[int, int]:
        # Parse -> Clean -> Chunk
        raw_blocks = self._parse_file(file_path, doc)
        cleaned_blocks = clean_blocks(raw_blocks)
        parents, children = build_parent_child_chunks(
            doc=doc,
            blocks=cleaned_blocks,
            parent_chunk_tokens=self.config.parent_chunk_tokens,
            child_chunk_tokens=self.config.child_chunk_tokens,
            child_chunk_overlap=self.config.child_chunk_overlap,
            min_chunk_tokens=self.config.min_chunk_tokens,
        )

        # Embed contextualized child chunks
        embeddings = self.embedder.embed_texts([c.contextual_text for c in children])

        # Atomic replacement when updating an existing document
        if is_update:
            self.qdrant.delete_by_doc_id(doc.doc_id)

        self.qdrant.upsert_children(children, embeddings)
        self.sqlite.upsert_document_and_parents(doc, parents)
        return len(parents), len(children)

    def run(
        self,
        raw_data_dir: Path | None = None,
        force_reindex: bool = False,
        progress_callback: Callable[[str], None] | None = None,
    ) -> IngestionReport:
        """Run incremental ingestion across all PDF and Markdown files in raw_data_dir."""
        target_dir = raw_data_dir or self.config.raw_data_dir
        existing_docs = self.sqlite.get_all_documents()
        diff = scan_directory(
            raw_data_dir=target_dir,
            existing_docs=existing_docs,
            supported_extensions=self.config.supported_extensions,
            force_reindex=force_reindex,
        )

        report = IngestionReport(unchanged=diff.unchanged_count)

        # 1. Remove deleted files atomically from both stores
        for doc_id in diff.deleted_doc_ids:
            try:
                self.qdrant.delete_by_doc_id(doc_id)
                self.sqlite.delete_document(doc_id)
                report.deleted += 1
                if progress_callback:
                    progress_callback(f"[DELETED] doc_id={doc_id}")
            except Exception as exc:
                report.errors.append((doc_id, f"Delete failed: {exc}"))

        # 2. Index added and modified files
        work_items: list[tuple[Path, DocumentMetadata, bool]] = [
            (path, doc, False) for path, doc in diff.added
        ] + [(path, doc, True) for path, doc in diff.modified]

        for idx, (file_path, doc, is_update) in enumerate(work_items, start=1):
            action = "UPDATE" if is_update else "ADD"
            if progress_callback:
                progress_callback(f"[{idx}/{len(work_items)}] {action}: {doc.file_path}")
            try:
                p_cnt, c_cnt = self._index_single_document(file_path, doc, is_update=is_update)
                report.parent_chunks_created += p_cnt
                report.child_chunks_created += c_cnt
                if is_update:
                    report.modified += 1
                else:
                    report.added += 1
            except Exception as exc:
                report.errors.append((doc.file_path, str(exc)))
                if progress_callback:
                    progress_callback(f"[ERROR] {doc.file_path}: {exc}")

        return report
