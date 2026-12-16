"""Layout-aware PDF parser supporting Docling (default on GB10) and PyMuPDF4LLM."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from src.ingestion.cleaner import remove_repeated_pdf_headers_footers
from src.ingestion.parsers.md_parser import parse_markdown_text
from src.models import ParsedBlock

_DOCLING_PAGE_BREAK = "<!-- DOCLING_PAGE_BREAK -->"


class PDFParser:
    """Converts scientific PDFs into structure-preserving Markdown blocks with page numbers."""

    def __init__(
        self,
        backend: Literal["docling", "pymupdf4llm"] = "docling",
        enable_ocr: bool = False,
    ) -> None:
        self.backend = backend
        self.enable_ocr = enable_ocr
        self._docling_converter = None

    def _get_docling_converter(self):
        if self._docling_converter is not None:
            return self._docling_converter

        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        pipeline_options = PdfPipelineOptions()
        pipeline_options.do_ocr = self.enable_ocr
        pipeline_options.do_table_structure = True

        self._docling_converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
            }
        )
        return self._docling_converter

    def _parse_with_docling(self, file_path: Path) -> list[str]:
        converter = self._get_docling_converter()
        result = converter.convert(str(file_path))
        md_text = result.document.export_to_markdown(
            page_break_placeholder=_DOCLING_PAGE_BREAK
        )
        pages = md_text.split(_DOCLING_PAGE_BREAK)
        return [page.strip() for page in pages]

    def _parse_with_pymupdf4llm(self, file_path: Path) -> list[str]:
        import pymupdf4llm

        page_chunks = pymupdf4llm.to_markdown(str(file_path), page_chunks=True)
        return [str(chunk.get("text", "")).strip() for chunk in page_chunks]

    def parse(self, file_path: Path) -> list[ParsedBlock]:
        """Parse a PDF file into cleaned, page-tagged ParsedBlocks."""
        if self.backend == "docling":
            pages = self._parse_with_docling(file_path)
        elif self.backend == "pymupdf4llm":
            pages = self._parse_with_pymupdf4llm(file_path)
        else:
            raise ValueError(f"Unsupported PDF parser backend: {self.backend}")

        pages = remove_repeated_pdf_headers_footers(pages)

        # Combine pages with explicit page markers so section headers carry across page breaks
        combined_parts: list[str] = []
        for page_idx, page_md in enumerate(pages, start=1):
            combined_parts.append(f"<!-- PAGE:{page_idx} -->")
            if page_md:
                combined_parts.append(page_md)

        combined_md = "\n\n".join(combined_parts)
        return parse_markdown_text(
            combined_md,
            default_title=file_path.stem,
            initial_page=1,
        )
