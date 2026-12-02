"""Ingestion router — drive a single uploaded file through Tier-1 ingestion.

Routes by file type: tabular → a registered DuckDB table; prose → ``corpus_chunks``
(text only; embeddings are Slice 4); images (tier-2) → left ``pending`` for the
vision slice (Slice 5). Moves ``processing_status`` pending → processing →
indexed | needs_review | rejected. Idempotent: re-ingesting a document replaces its chunks.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence

from src.corpus_allowlist import classify
from src.ingest.chunking import chunk_text, chunks_as_stored
from src.ingest.collection_lock import (
    CollectionIngestBusy,
    CollectionLockLost,
    collection_ingest_lock,
    ensure_master_views,
)
from src.ingest.collection_rebuild import AWAITING_REBUILD, is_awaiting_rebuild
from src.ingest.document import SourceDocument, embed_chunks, extract_document
from src.ingest.embeddings import embedding_dimension, embedding_reuse_identity
from src.ingest.formats import TABULAR_EXTS
from src.ingest.markdown_sections import SECTION_VERSION
from src.ingest.pages import pdf_page_starts, stored_source_name
from src.ingest.spreadsheet import (
    TEXT_COLUMNS_NOTE,
    XLSX_EXTENSIONS,
    XLSX_SCHEMAS_KEY,
    XLSX_TYPING_NOTE_KEY,
)
from src.ingest.tabular import (
    EmptyExtraction,
    SheetTypeMismatch,
    TabularIngest,
    UnsupportedTabular,
    _invalidate_catalog,
    ingest_tabular_detailed,
)
from src.ingest.text_extract import _PLAIN_EXTS, ExtractResult, ScannedPdf, UnsupportedDocument
from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

logger = logging.getLogger(__name__)

# Only formats the vision API (src/ingest/vision._EXT_MEDIA) can actually read.
# tif/tiff/bmp would route to vision but always return None → stuck 'pending'
# with a misleading reason, so they fall through to the text path and get an
# honest "no extractor" rejection instead (conversion is a future slice).
IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "webp"}


def _ext_of(filename: str, file_type: str | None) -> str:
    if file_type and "/" not in file_type:
        return file_type.lower().lstrip(".")
    if "." in filename:
        return filename.rsplit(".", 1)[-1].lower()
    return ""


def _image_pending_detail(result) -> dict:
    detail = {"tier": 2, "kind": "image"}
    if result.outcome == "failed":
        detail["note"] = f"vision call failed, image not transcribed: {result.error}"
        detail["vision_error"] = result.error
    elif result.outcome == "disabled":
        detail["note"] = "image transcription is disabled in Instance settings"
    elif result.outcome == "empty":
        detail["note"] = "vision model returned no text for this image"
    elif result.outcome == "unsupported":
        detail["note"] = f"vision cannot read this image: {result.error}"
    else:
        detail["note"] = "awaiting vision (no model/key)"
    return detail


_VIEW_UNAVAILABLE = "table_view_unavailable"
_REINGEST_REQUESTED = "reingest requested"
_PASSING_VIEW_ERRORS = frozenset({"analytics_db_unavailable", "rebuild_failed"})
_CARRIED_ACROSS_REBUILD = ("previous_reason", "previous_view_errors")
_STOPPED_DETAIL = {"tier": 1, "reason": "ingest stopped because the collection was deleted; reingest the file"}


class IngestTargetGone(Exception):
    pass


def _collection_live(corpus_id: str) -> bool:
    from src.source_anchors import is_anchor_collection

    return is_anchor_collection(corpus_id) or file_corpora_repo().get(corpus_id) is not None


def _live_corpus_id(file_id: str) -> str:
    previous = None
    while True:
        current = corpus_files_repo().get(file_id)
        if not current:
            raise IngestTargetGone(file_id)
        corpus_id = current["corpus_id"]
        if _collection_live(corpus_id):
            return corpus_id
        if corpus_id == previous:
            raise IngestTargetGone(file_id)
        previous = corpus_id


def mark_reingest_requested(file_id: str, previous_detail: dict | None) -> dict:
    previous = previous_detail or {}
    schemas = xlsx_schema_detail(previous)
    if previous.get("reason") == _REINGEST_REQUESTED:
        previous = {"reason": previous.get("previous_reason"), "view_errors": previous.get("previous_view_errors")}
    detail: dict = {"reason": _REINGEST_REQUESTED, **schemas}
    if previous.get("reason"):
        detail["previous_reason"] = str(previous["reason"])
    if previous.get("view_errors"):
        detail["previous_view_errors"] = previous["view_errors"]
    corpus_files_repo().set_status(file_id, status="pending", detail=detail)
    return detail


def _view_failure_repeats(view_errors: dict[str, str], started_detail: dict) -> bool:
    return (
        str(started_detail.get("previous_reason") or "").startswith(_VIEW_UNAVAILABLE)
        and started_detail.get("previous_view_errors") == view_errors
        and not _PASSING_VIEW_ERRORS & set(view_errors.values())
    )


def _view_unavailable_detail(table_ids: list[str], view_errors: dict[str, str], started_row: dict) -> dict:
    detail: dict = {
        "tier": 1,
        "kind": "tabular",
        "derived_table_id": table_ids[0],
        "derived_table_ids": table_ids,
        "view_errors": view_errors,
    }
    if _view_failure_repeats(view_errors, started_row.get("processing_detail") or {}):
        detail["reason"] = (
            f"{_VIEW_UNAVAILABLE}: the table was written but its query view did not appear again after a "
            "re-ingest; re-ingesting will not help, contact your operator"
        )
        detail["reingest_will_not_help"] = True
    else:
        detail["reason"] = (
            f"{_VIEW_UNAVAILABLE}: the table was written but its query view did not appear; reingest the file"
        )
    return detail


def _tabular_note(table_ids: Sequence[str], skipped: Sequence[str]) -> str:
    if len(table_ids) > 1:
        loaded = f"Loaded {len(table_ids)} sheets as {len(table_ids)} tables."
    else:
        loaded = "Loaded as a table."
    parts = [
        loaded,
        "Its contents are not in collection text search; query the table instead.",
    ]
    parts.extend(skipped)
    return " ".join(parts)


def _text_columns_note(loaded: TabularIngest) -> str:
    if len(loaded.table_ids) == 1:
        return TEXT_COLUMNS_NOTE
    names = ", ".join(repr(sheet) for sheet in loaded.text_sheets)
    return (
        f"Sheets {names} were loaded with every column as text because some of their columns "
        "could not be typed automatically."
    )


def _ingest_error_detail(exc: Exception) -> dict[str, object]:
    from src.db_pg import exceeded_statement_bound

    detail: dict[str, object] = {"reason": f"ingest_error: {exc}"}
    if exceeded_statement_bound(exc):
        detail["database_bound"] = True
    return detail


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _vectors_reusing(chunks, known: dict[str, list[float]], before_slice) -> list[list[float]] | None:
    fresh = {_digest(c.text): c for c in chunks if _digest(c.text) not in known}
    if fresh:
        made = embed_chunks(list(fresh.values()), before_slice)
        if made is None:
            return None
        known = {**known, **dict(zip(fresh, made))}
    return [known[_digest(c.text)] for c in chunks] if chunks else None


def _chunk_embed_store(corpus_id: str, file_id: str, source) -> tuple[int, bool]:
    """Chunk ``source`` (ExtractResult or str), embed best-effort, store.

    Returns ``(chunk_count, embedded)``. Idempotent: clears the file's prior
    chunks first. Embedding is best-effort (optional extra); failure → vectors
    NULL and lexical-only retrieval, never an ingest failure.
    """
    chunks = chunk_text(source)
    chunks_repo = corpus_chunks_repo()
    current = corpus_files_repo().get(file_id) or {}
    corpus_id = current.get("corpus_id") or corpus_id
    pages = [c.page for c in chunks]
    if not any(page is not None for page in pages):
        previous = chunks_repo.list_chunk_pages(file_id)
        if any(p["page"] is not None for p in previous):
            kept = chunks_as_stored(source, [(p["ordinal"], p["text"]) for p in previous])
            if kept is not None:
                chunks, pages = kept, [p["page"] for p in previous]
    model = embedding_reuse_identity()
    try:
        known = chunks_repo.reusable_vectors(file_id, model)
    except Exception:
        logger.warning("could not read the kept vectors of file_id=%s — embedding every chunk", file_id, exc_info=True)
        known = {}
    chunks_repo.delete_for_file(file_id)
    rows = [
        {
            "corpus_id": corpus_id,
            "file_id": file_id,
            "ordinal": c.ordinal,
            "text": c.text,
            "section_path": c.section_path,
            "page": page,
        }
        for c, page in zip(chunks, pages)
    ]
    embedded = False
    try:
        vectors = _vectors_reusing(chunks, known, lambda: _live_corpus_id(file_id))
        if vectors is not None:
            for r, v in zip(rows, vectors):
                r["embedding"] = v
                r["embedding_model"] = model
            embedded = True
    except IngestTargetGone:
        raise
    except Exception:  # pragma: no cover - model runtime issues
        logger.warning("embedding failed for file_id=%s — storing without vectors", file_id)
    corpus_id = _live_corpus_id(file_id)
    dim = embedding_dimension()
    for r in rows:
        r["corpus_id"] = corpus_id
        if len(r.get("embedding") or ()) not in (0, dim):
            del r["embedding"]
    n = chunks_repo.add_many(rows)
    if embedded and embedding_reuse_identity() != model:
        chunks_repo.clear_stale_vectors(file_id, model)
        embedded = False
    try:
        chunks_repo.clear_parked_vectors(file_id)
    except Exception:
        logger.warning("could not clear the kept vectors of file_id=%s", file_id, exc_info=True)
    return n, embedded


def _clear_chunks_with_retry(file_id: str) -> bool:
    for attempt in (1, 2):
        try:
            corpus_chunks_repo().delete_for_file(file_id)
            return True
        except Exception:
            logger.exception("could not clear chunks for file_id=%s (attempt %d)", file_id, attempt)
    return False


def _superseded_status(cf_repo, started_row: dict) -> str | None:
    current = cf_repo.get(started_row["id"]) or {}
    if current.get("sha256") != started_row.get("sha256") or current.get("processing_status") != "processing":
        return current.get("processing_status") or "missing"
    return None


def _set_unsearchable_status(cf_repo, started_row: dict, *, status: str, detail: dict) -> str:
    file_id = started_row["id"]
    superseded = _superseded_status(cf_repo, started_row)
    if superseded is not None:
        return superseded
    schemas = xlsx_schema_detail(started_row.get("processing_detail"))
    if not _clear_chunks_with_retry(file_id):
        cf_repo.set_status(
            file_id,
            status="needs_review",
            detail={
                "tier": 1,
                "reason": "chunk_cleanup_failed: earlier text may still be searchable; reingest the file",
                **schemas,
            },
        )
        return "rejected"
    cf_repo.set_status(file_id, status=status, detail={**schemas, **detail})
    return status


class ScanOcrFailed(Exception):
    pass


class ScanOcrPaused(ScanOcrFailed):
    pass


def _keep_indexed_text(cf_repo, started_row: dict, reason: str) -> str | None:
    file_id = started_row["id"]
    kept = len(corpus_chunks_repo().list_for_file(file_id))
    if not kept:
        return None
    superseded = _superseded_status(cf_repo, started_row)
    if superseded is not None:
        return superseded
    note = f"{reason}; the text indexed before is kept, reingest the file to read it again"
    cf_repo.set_status(
        file_id, status="indexed", detail={"tier": 1, "kind": "document", "chunk_count": kept, "note": note}
    )
    return "indexed"


def _transcribe_scanned_pdf(storage_path: str, filename: str) -> ExtractResult:
    from src.ingest import scan_ocr

    try:
        text = scan_ocr.transcribe_upload_scan(storage_path, source_path=filename)
    except scan_ocr.ScanOcrCapped as exc:
        raise ScanOcrPaused(f"scan OCR failed: {exc}") from exc
    except scan_ocr.ScanOcrUnavailable as exc:
        raise ScanOcrFailed(f"scan OCR failed: {exc}") from exc
    if not text.strip():
        raise ScanOcrFailed("scan OCR read no text on the pages")
    return ExtractResult(full_text=text, page_starts=pdf_page_starts(text))


def _awaiting_detail(detail: dict, started_row: dict) -> dict:
    started = started_row.get("processing_detail") or {}
    carried = {key: started[key] for key in _CARRIED_ACROSS_REBUILD if started.get(key)}
    return {**detail, AWAITING_REBUILD: True, **carried}


def keeps_text_vectors(filename: str) -> bool:
    return classify(filename) in ("tier1", "tier2") and _ext_of(filename, None) not in TABULAR_EXTS


def xlsx_schema_detail(detail: dict | None) -> dict:
    if not detail or not detail.get(XLSX_SCHEMAS_KEY):
        return {}
    return {key: detail[key] for key in (XLSX_SCHEMAS_KEY, "derived_table_id", "derived_table_ids") if key in detail}


def is_xlsx_file(row: dict) -> bool:
    return _ext_of(row.get("filename") or "", row.get("file_type")) in XLSX_EXTENSIONS


def is_tabular_file(row: dict) -> bool:
    return _ext_of(row.get("filename") or "", row.get("file_type")) in TABULAR_EXTS


def finish_awaiting_rows(corpus_id: str, rows: Sequence[dict]) -> None:
    cf_repo = corpus_files_repo()
    unchanged = []
    for row in rows:
        current = cf_repo.get(row["id"]) or {}
        if is_awaiting_rebuild(current) and current.get("sha256") == row.get("sha256"):
            if current.get("processing_detail") == row.get("processing_detail"):
                unchanged.append(row)
    ids_by_row = {
        row["id"]: [str(t) for t in row["processing_detail"].get("derived_table_ids") or []] for row in unchanged
    }
    table_ids = [t for ids in ids_by_row.values() for t in ids]
    missing = ensure_master_views(corpus_id, table_ids)
    for row in unchanged:
        ids = ids_by_row[row["id"]]
        view_errors = {t: missing[t] for t in ids if t in missing}
        if view_errors:
            _set_unsearchable_status(
                cf_repo, row, status="needs_review", detail=_view_unavailable_detail(ids, view_errors, row)
            )
            continue
        detail = {
            key: value
            for key, value in row["processing_detail"].items()
            if key not in (AWAITING_REBUILD, *_CARRIED_ACROSS_REBUILD)
        }
        cf_repo.set_status(row["id"], status="indexed", detail=detail)
    _invalidate_catalog(table_ids)


def ingest_file(
    file_id: str, *, preloaded_text: str | None = None, image_count: int = 0, defer_rebuild: bool = False
) -> str:
    """Ingest one uploaded file. Returns the final ``processing_status``.

    ``preloaded_text`` lets a caller that already holds the document's TEXT
    in memory (the SharePoint crawl: ``_prepare_document`` converts a source
    file to markdown, then ``_Ingestor.ingest`` writes it and calls this
    function) skip the redundant ``extract_text`` read of the SAME content
    back off disk — a real, measured contributor to that crawl's
    parent-process memory pressure: a second full-size copy of the
    converted markdown on top of every copy convert/anonymize/encode/store
    already held. Only used for the plain-text branch below (the one
    ``extract_text`` itself would read verbatim, no transform) — a
    caller's preloaded text for any other extension is ignored and the
    normal disk read runs, since e.g. the HTML branch still needs
    ``_strip_html`` applied.

    ``image_count`` is the SAME ``src.ingest.convert.ConvertResult.
    image_count`` a disk-read ``extract_text`` call would have picked up on
    its own office branch — but a ``preloaded_text`` caller converted the
    document itself, BEFORE this function ever sees it, so there is no
    ``ExtractResult`` here to carry that count unless the caller hands it
    over explicitly (live finding 2026-09-09: the SharePoint crawl's
    preloaded-text path recorded ``image_count: 0`` on every document,
    even one whose disclosed-image markdown was sitting right there in
    ``preloaded_text``). Ignored for every other branch — they build their
    own ``ExtractResult`` via ``extract_text``, which already carries its
    own count.
    """
    cf_repo = corpus_files_repo()
    row = cf_repo.get(file_id)
    if not row:
        return "missing"
    if row.get("processing_status") == "rejected":
        return "rejected"  # already rejected at upload (unsupported type)

    try:
        corpus_id = _live_corpus_id(file_id)
    except IngestTargetGone:
        current = cf_repo.get(file_id) or {}
        guarded = (
            ("sha256", "processing_status", "updated_at")
            if row.get("processing_status") == "processing"
            else ("sha256", "processing_status")
        )
        if any(current.get(key) != row.get(key) for key in guarded):
            return current.get("processing_status") or "missing"
        cf_repo.set_status(file_id, status="needs_review", detail=_STOPPED_DETAIL)
        return "needs_review"
    filename = row.get("filename") or ""
    storage_path = row.get("storage_path")
    file_type = row.get("file_type")

    schemas = xlsx_schema_detail(row.get("processing_detail"))
    cf_repo.set_status(file_id, status="processing", detail=schemas or None)
    if not storage_path:
        return _set_unsearchable_status(cf_repo, row, status="rejected", detail={"reason": "no_storage_path"})

    ext = _ext_of(filename, file_type)

    try:
        if ext == "zip":
            # Bundle (K1): unpack + per-member child ingestion. ingest_bundle
            # sets the archive row's own status in every path.
            import src.ingest.bundle as _bundle

            return _bundle.ingest_bundle(corpus_id, file_id, storage_path)

        if ext in TABULAR_EXTS:
            # Stamp the uploader as owner so the derived table is queryable by
            # them (rbac.can_access_table admits collection-derived tables via the
            # owning collection's access). Fall back to "ingest" if the corpus
            # owner can't be resolved.
            try:
                _corpus = file_corpora_repo().get(corpus_id)
                _owner = (_corpus or {}).get("created_by") or "ingest"
            except Exception:
                _owner = "ingest"
            with collection_ingest_lock(corpus_id) as lock:
                loaded = ingest_tabular_detailed(
                    corpus_id,
                    file_id,
                    storage_path,
                    file_type,
                    filename=filename,
                    registered_by=_owner,
                    rebuild=not defer_rebuild,
                    xlsx_schemas=schemas.get(XLSX_SCHEMAS_KEY),
                )
                lock.ensure_held()
                table_ids = [str(t) for t in loaded.table_ids]
                missing_views = {} if defer_rebuild else ensure_master_views(corpus_id, table_ids)
                lock.ensure_held()
            for table in loaded.table_ids:
                schema = getattr(table, "xlsx_schema", None)
                if schema is not None:
                    schemas.setdefault(XLSX_SCHEMAS_KEY, {})[str(table)] = schema
            published_ids = table_ids + loaded.retained_tables
            if XLSX_SCHEMAS_KEY in schemas:
                schemas[XLSX_SCHEMAS_KEY] = {
                    key: value for key, value in schemas[XLSX_SCHEMAS_KEY].items() if key in published_ids
                }
            if missing_views:
                return _set_unsearchable_status(
                    cf_repo,
                    row,
                    status="needs_review",
                    detail={**schemas, **_view_unavailable_detail(published_ids, missing_views, row)},
                )
            detail = {
                **schemas,
                "tier": 1,
                "kind": "tabular",
                "derived_table_id": table_ids[0],
                "derived_table_ids": published_ids,
                "note": _tabular_note(loaded.table_ids, loaded.skipped),
            }
            notes = list(loaded.typing_notes)
            if loaded.columns_read_as_text:
                detail["columns_read_as_text"] = True
                if loaded.text_sheets or not notes:
                    notes.append(_text_columns_note(loaded))
            if notes:
                typing_note = " ".join(notes)
                detail[XLSX_TYPING_NOTE_KEY] = typing_note
                detail["note"] = f"{detail['note']} {typing_note}"
            if defer_rebuild:
                cf_repo.set_status(file_id, status="processing", detail=_awaiting_detail(detail, row))
                return "processing"
            cf_repo.set_status(file_id, status="indexed", detail=detail)
            return "indexed"

        if ext in IMAGE_EXTS:
            from src.ingest.vision import transcribe_image

            vision_result = transcribe_image(storage_path, ext=ext)
            text = vision_result.text
            if not text:
                return _set_unsearchable_status(
                    cf_repo, row, status="pending", detail=_image_pending_detail(vision_result)
                )
            n, embedded = _chunk_embed_store(corpus_id, file_id, text)
            if n == 0:
                return _set_unsearchable_status(
                    cf_repo,
                    row,
                    status="needs_review",
                    detail={"tier": 2, "kind": "image", "reason": "extraction produced no text chunks"},
                )
            cf_repo.set_status(
                file_id,
                status="indexed",
                detail={"tier": 2, "kind": "image", "chunk_count": n, "vision_used": True, "embedded": embedded},
            )
            return "indexed"

        # Prose document → extract + chunk → corpus_chunks. A preloaded text
        # is only trusted for the plain-text branch `extract_text` itself
        # would take (`_PLAIN_EXTS` — see this function's docstring): any
        # other extension still needs its real transform (e.g. HTML's
        # `_strip_html`), so a mismatched `preloaded_text` there is ignored
        # rather than risking un-transformed content reaching storage.
        scan_ocr_used = False
        source_document = SourceDocument(
            name=stored_source_name(filename, row.get("path")),
            file_type=file_type,
            path=storage_path,
            text=preloaded_text if ext in _PLAIN_EXTS or ext == "" else None,
            image_count=image_count,
        )
        try:
            result: ExtractResult | str = extract_document(source_document)
        except ScannedPdf:
            from src.ingest import scan_ocr

            if not scan_ocr.scan_ocr_enabled():
                raise
            result = _transcribe_scanned_pdf(storage_path, filename)
            scan_ocr_used = True
        # 0 for every non-office reader (plain text, HTML, .eml, .epub, PDF)
        # — none of them can ever embed a picture markitdown drops; see
        # `ExtractResult.image_count`'s docstring for why this is the one
        # field this function reads off `result` before handing it to
        # `_chunk_embed_store`, which only wants `full_text`/`elements`.
        image_count = result.image_count if isinstance(result, ExtractResult) else 0
        notes = result.notes if isinstance(result, ExtractResult) else []
        n, embedded = _chunk_embed_store(corpus_id, file_id, result)
        if n == 0:
            return _set_unsearchable_status(
                cf_repo,
                row,
                status="needs_review",
                detail={"tier": 1, "kind": "document", "reason": "extraction produced no text chunks"},
            )
        detail = {
            "tier": 1,
            "kind": "document",
            "chunk_count": n,
            "embedded": embedded,
            "image_count": image_count,
            "sections": SECTION_VERSION,
        }
        if scan_ocr_used:
            detail["scan_ocr"] = True
        if notes:
            detail["note"] = " ".join(notes)
        cf_repo.set_status(file_id, status="indexed", detail=detail)
        return "indexed"

    except IngestTargetGone:
        logger.info("ingest stopped for file_id=%s: the file or its collection was deleted", file_id)
        superseded = _superseded_status(cf_repo, row)
        if superseded is not None:
            return superseded
        cf_repo.set_status(file_id, status="needs_review", detail=_STOPPED_DETAIL)
        return "needs_review"
    except SheetTypeMismatch as exc:
        note = str(exc)
        return _set_unsearchable_status(
            cf_repo, row, status="needs_review", detail={"reason": note, XLSX_TYPING_NOTE_KEY: note}
        )
    except (UnsupportedTabular, UnsupportedDocument) as exc:
        return _set_unsearchable_status(cf_repo, row, status="rejected", detail={"reason": str(exc)})
    except ScanOcrFailed as exc:
        if isinstance(exc, ScanOcrPaused):
            kept = _keep_indexed_text(cf_repo, row, str(exc))
            if kept is not None:
                return kept
        return _set_unsearchable_status(
            cf_repo,
            row,
            status="needs_review",
            detail={"tier": 1, "kind": "document", "reason": f"{exc}; reingest the file to try again"},
        )
    except EmptyExtraction as exc:
        return _set_unsearchable_status(
            cf_repo,
            row,
            status="needs_review",
            detail={"tier": 1, "kind": "tabular", "reason": str(exc)},
        )
    except CollectionIngestBusy as exc:
        cf_repo.set_status(
            file_id,
            status="needs_review",
            detail={
                "tier": 1,
                "kind": "tabular",
                "reason": f"collection_ingest_busy: {exc}; reingest the file",
                **schemas,
            },
        )
        return "needs_review"
    except CollectionLockLost as exc:
        cf_repo.set_status(
            file_id,
            status="needs_review",
            detail={
                "tier": 1,
                "kind": "tabular",
                "reason": f"collection_lock_lost: {exc}; reingest the file",
                **schemas,
            },
        )
        return "needs_review"
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("ingest_file failed file_id=%s", file_id)
        cf_repo.set_status(file_id, status="rejected", detail={**schemas, **_ingest_error_detail(exc)})
        return "rejected"
