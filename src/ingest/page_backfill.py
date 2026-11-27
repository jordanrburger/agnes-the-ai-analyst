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

Stored PDF conversions are held back unless the admin starts the job with
``{"scan_ocr_never_used": true}``. A scan transcribed by scan OCR before rule
lines were escaped can hold a lone ``---`` inside a page, which reads exactly
like a page break, and nothing on file says which conversions were
transcripts; only someone who knows scan OCR was never switched on for the
instance can vouch for them. Held-back files are counted, so the admin sees
what a confirmed run would cover.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from src.ingest.chunking import chunk_text
from src.ingest.convert import docling_capability
from src.ingest.document import SourceDocument, extract_document
from src.ingest.pages import pdf_page_starts, source_kind, stored_source_name
from src.repositories import corpus_chunks_repo, corpus_files_repo, jobs_repo

logger = logging.getLogger(__name__)

KIND = "corpus-chunks-pages"
FILE_BATCH = 50
TIME_BUDGET_SECONDS = 60.0
CONTINUATION_PRIORITY = -1

_STORED_MARKDOWN_EXTS = {"md", "markdown"}
MAX_FILE_BYTES = 50 * 1024 * 1024
_OCR_MARKER = "<!-- scan_ocr:"
_OUTCOMES = ("paged", "no_pages", "changed", "unreadable", "held_back")


def _ext_of(filename: str, file_type: str | None) -> str:
    if file_type and "/" not in file_type:
        return file_type.lower().lstrip(".")
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _is_a_known_transcript(storage_path: str) -> bool:
    from src.ingest import scan_ocr

    if scan_ocr.scan_ocr_enabled():
        return True
    with open(storage_path, encoding="utf-8", errors="replace") as fh:
        return _OCR_MARKER in fh.read(4096)


def page_one_file(file_id: str, *, scan_ocr_never_used: bool = False) -> tuple[str, int]:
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
        return "no_pages", 0
    storage_path = row.get("storage_path")
    if not storage_path or not os.path.isfile(storage_path) or os.path.getsize(storage_path) > MAX_FILE_BYTES:
        return "unreadable", 0
    stored_pdf = kind == "pdf" and ext in _STORED_MARKDOWN_EXTS
    if stored_pdf:
        try:
            if _is_a_known_transcript(storage_path):
                return "no_pages", 0
        except OSError:
            return "unreadable", 0
        if not scan_ocr_never_used:
            return "held_back", 0
    try:
        extracted = extract_document(SourceDocument(name=name, file_type=row.get("file_type"), path=storage_path))
    except Exception as exc:  # noqa: BLE001
        logger.info("page backfill: %s could not be re-read (%s)", file_id, type(exc).__name__)
        return "unreadable", 0
    if stored_pdf:
        extracted = replace(extracted, page_starts=pdf_page_starts(extracted.full_text))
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
    scan_ocr_never_used: bool = False,
    time_budget_seconds: float = TIME_BUDGET_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    deadline = clock() + time_budget_seconds
    counts = {f"files_{outcome}": 0 for outcome in _OUTCOMES}
    chunks_paged = 0
    repo = corpus_chunks_repo()
    confirmed = {"scan_ocr_never_used": scan_ocr_never_used}
    while True:
        file_ids = repo.list_files_missing_pages(after_file_id=after_file_id, limit=FILE_BATCH)
        if not file_ids:
            return {
                "status": "ok",
                "remaining": False,
                "after_file_id": None,
                "chunks_paged": chunks_paged,
                **confirmed,
                **counts,
            }
        for file_id in file_ids:
            outcome, updated = page_one_file(file_id, scan_ocr_never_used=scan_ocr_never_used)
            counts[f"files_{outcome}"] += 1
            chunks_paged += updated
            after_file_id = file_id
            if clock() >= deadline:
                return {
                    "status": "ok",
                    "remaining": True,
                    "after_file_id": after_file_id,
                    "chunks_paged": chunks_paged,
                    **confirmed,
                    **counts,
                }


def continue_backfill(result: dict[str, Any] | None) -> bool:
    """Enqueue the next slice when a run stopped on its time budget."""
    if not result or result.get("status") != "ok" or not result.get("remaining"):
        return False
    row = jobs_repo().enqueue(
        KIND,
        {"after_file_id": result["after_file_id"], "scan_ocr_never_used": bool(result.get("scan_ocr_never_used"))},
        priority=CONTINUATION_PRIORITY,
        idempotency_key=f"{KIND}:scan-ocr-never-used" if result.get("scan_ocr_never_used") else KIND,
    )
    return bool(row) and not row.get("deduped")
