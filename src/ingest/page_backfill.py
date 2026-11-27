"""Fill ``corpus_chunks.page`` for documents indexed before chunks carried pages.

Admin-triggered (``POST /api/jobs`` with kind ``corpus-chunks-pages``), never
scheduled. It never deletes a chunk or touches its text or embedding, so search
keeps working unchanged while it runs: for each file with page-less chunks it
re-reads the stored copy the same way ingest does, re-chunks it, and sets the
pages only when every chunk's ordinal and text match what is stored. Any
difference (a file re-converted by a newer extractor, a stored copy that is
gone) leaves that file's pages empty rather than risking a wrong page.

Formats with no page markers (Word, spreadsheets, Docling-read uploads) are
skipped without being read.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from typing import Any

from src.ingest.chunking import chunk_text
from src.ingest.convert import docling_capability
from src.ingest.document import SourceDocument, extract_document
from src.ingest.pages import source_kind, stored_source_name
from src.repositories import corpus_chunks_repo, corpus_files_repo, jobs_repo

logger = logging.getLogger(__name__)

KIND = "corpus-chunks-pages"
FILE_BATCH = 50
TIME_BUDGET_SECONDS = 60.0
CONTINUATION_PRIORITY = -1

_STORED_MARKDOWN_EXTS = {"md", "markdown"}
# Re-reading is extraction work; a file this large is skipped rather than
# holding a worker slot well past the slice's time budget.
MAX_FILE_BYTES = 50 * 1024 * 1024
_OCR_MARKER = "<!-- scan_ocr:"
_OUTCOMES = ("paged", "no_pages", "changed", "unreadable")


def _ext_of(filename: str, file_type: str | None) -> str:
    if file_type and "/" not in file_type:
        return file_type.lower().lstrip(".")
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _may_be_an_old_transcript(storage_path: str) -> bool:
    """Whether a stored PDF conversion could be a scan OCR transcript.

    Transcripts converted before rule lines were escaped may hold a lone
    ``---`` inside a page, which reads exactly like a page break, and the
    stored text cannot tell them apart. Text-layer PDFs are safe (their
    escaped or ``\\r\\n``-delimited lines never form a separator), so only a
    transcript is a risk: a triaged one carries a marker, and an untriaged
    one is only possible on an instance with scan OCR switched on.
    """
    from src.ingest import scan_ocr

    if scan_ocr.scan_ocr_enabled():
        return True
    with open(storage_path, encoding="utf-8", errors="replace") as fh:
        return _OCR_MARKER in fh.read(4096)


def page_one_file(file_id: str) -> tuple[str, int]:
    """Fill one file's missing pages. Returns ``(outcome, chunks updated)``."""
    row = corpus_files_repo().get(file_id)
    if not row or row.get("processing_status") != "indexed":
        return "unreadable", 0
    filename = row.get("filename") or ""
    ext = _ext_of(filename, row.get("file_type"))
    name = stored_source_name(filename, row.get("path"))
    kind = source_kind(name, ext)
    if kind is None:
        return "no_pages", 0
    if ext not in _STORED_MARKDOWN_EXTS and docling_capability():
        # An upload on a Docling image was read by Docling, which writes no
        # page markers; re-reading it here could only come back page-less.
        return "no_pages", 0
    storage_path = row.get("storage_path")
    if not storage_path or not os.path.isfile(storage_path) or os.path.getsize(storage_path) > MAX_FILE_BYTES:
        return "unreadable", 0
    if kind == "pdf" and ext in _STORED_MARKDOWN_EXTS and _may_be_an_old_transcript(storage_path):
        return "no_pages", 0
    try:
        extracted = extract_document(SourceDocument(name=name, file_type=row.get("file_type"), path=storage_path))
    except Exception as exc:  # noqa: BLE001 — a file that will not re-read keeps its NULL pages
        logger.info("page backfill: %s could not be re-read (%s)", file_id, type(exc).__name__)
        return "unreadable", 0
    if not extracted.page_starts:
        return "no_pages", 0

    repo = corpus_chunks_repo()
    stored = repo.list_chunk_pages(file_id)
    fresh = chunk_text(extracted)
    if [(c.ordinal, c.text) for c in fresh] != [(s["ordinal"], s["text"]) for s in stored]:
        return "changed", 0
    pages = {s["id"]: c.page for c, s in zip(fresh, stored) if s["page"] is None and c.page is not None}
    return "paged", repo.set_missing_pages(pages) if pages else 0


def backfill_missing_pages(
    *,
    after_file_id: str | None = None,
    time_budget_seconds: float = TIME_BUDGET_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    deadline = clock() + time_budget_seconds
    counts = {f"files_{outcome}": 0 for outcome in _OUTCOMES}
    chunks_paged = 0
    repo = corpus_chunks_repo()
    while True:
        file_ids = repo.list_files_missing_pages(after_file_id=after_file_id, limit=FILE_BATCH)
        if not file_ids:
            return {"status": "ok", "remaining": False, "after_file_id": None, "chunks_paged": chunks_paged, **counts}
        for file_id in file_ids:
            outcome, updated = page_one_file(file_id)
            counts[f"files_{outcome}"] += 1
            chunks_paged += updated
            after_file_id = file_id
            if clock() >= deadline:
                return {
                    "status": "ok",
                    "remaining": True,
                    "after_file_id": after_file_id,
                    "chunks_paged": chunks_paged,
                    **counts,
                }


def continue_backfill(result: dict[str, Any] | None) -> bool:
    """Enqueue the next slice when a run stopped on its time budget."""
    if not result or result.get("status") != "ok" or not result.get("remaining"):
        return False
    row = jobs_repo().enqueue(
        KIND,
        {"after_file_id": result["after_file_id"]},
        priority=CONTINUATION_PRIORITY,
        idempotency_key=KIND,
    )
    return bool(row) and not row.get("deduped")
