"""Incremental file scanner using SHA-256 content hashes."""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from src.models import DocumentMetadata

YEAR_PATTERN = re.compile(r"(?<!\d)(20\d{2}|19\d{2})(?!\d)")


@dataclass(slots=True)
class ScanDiff:
    added: list[tuple[Path, DocumentMetadata]]
    modified: list[tuple[Path, DocumentMetadata]]
    deleted_doc_ids: list[str]
    unchanged_count: int


def compute_file_hash(file_path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA-256 hash of a file in streaming chunks."""
    hasher = hashlib.sha256()
    with file_path.open("rb") as f:
        while chunk := f.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()


def infer_project_name(file_path: Path, raw_data_dir: Path) -> str:
    """Infer project name from the first subdirectory under raw_data_dir."""
    rel = file_path.relative_to(raw_data_dir)
    if len(rel.parts) >= 2:
        return rel.parts[0]
    return "general"


def infer_year(file_path: Path, raw_data_dir: Path) -> int | None:
    """Infer document year from relative path/filename, falling back to file mtime."""
    rel_str = file_path.relative_to(raw_data_dir).as_posix()
    matches = YEAR_PATTERN.findall(rel_str)
    if matches:
        year = int(matches[-1])
        if 1990 <= year <= 2100:
            return year
    mtime = datetime.fromtimestamp(file_path.stat().st_mtime, tz=timezone.utc)
    return mtime.year


def detect_doc_type(file_path: Path) -> str:
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        return "pdf"
    return "markdown"


def build_doc_metadata(file_path: Path, raw_data_dir: Path) -> DocumentMetadata:
    rel_posix = file_path.relative_to(raw_data_dir).as_posix()
    doc_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"lab-rag://{rel_posix}"))
    updated_at = datetime.fromtimestamp(
        file_path.stat().st_mtime, tz=timezone.utc
    ).isoformat()
    return DocumentMetadata(
        doc_id=doc_id,
        file_path=rel_posix,
        file_name=file_path.name,
        file_hash=compute_file_hash(file_path),
        doc_type=detect_doc_type(file_path),
        project=infer_project_name(file_path, raw_data_dir),
        year=infer_year(file_path, raw_data_dir),
        updated_at=updated_at,
    )


def scan_directory(
    raw_data_dir: Path,
    existing_docs: dict[str, dict],
    supported_extensions: tuple[str, ...] = (".pdf", ".md", ".markdown"),
    force_reindex: bool = False,
) -> ScanDiff:
    """Compare files on disk against SQLite state to detect added, modified, and deleted docs."""
    raw_data_dir.mkdir(parents=True, exist_ok=True)
    exts = {e.lower() for e in supported_extensions}

    discovered_paths: dict[str, Path] = {}
    for path in sorted(raw_data_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.name.startswith(".") or path.name.startswith("~$"):
            continue
        if path.suffix.lower() not in exts:
            continue
        rel_posix = path.relative_to(raw_data_dir).as_posix()
        discovered_paths[rel_posix] = path

    added: list[tuple[Path, DocumentMetadata]] = []
    modified: list[tuple[Path, DocumentMetadata]] = []
    unchanged_count = 0

    for rel_posix, path in discovered_paths.items():
        meta = build_doc_metadata(path, raw_data_dir)
        prev = existing_docs.get(rel_posix)
        if prev is None:
            added.append((path, meta))
        elif force_reindex or prev["file_hash"] != meta.file_hash:
            modified.append((path, meta))
        else:
            unchanged_count += 1

    deleted_doc_ids = [
        record["doc_id"]
        for rel_posix, record in existing_docs.items()
        if rel_posix not in discovered_paths
    ]

    return ScanDiff(
        added=added,
        modified=modified,
        deleted_doc_ids=deleted_doc_ids,
        unchanged_count=unchanged_count,
    )
