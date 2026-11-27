"""The admin page backfill: fills pages on chunks indexed before chunks carried them, never anything else."""

from __future__ import annotations

from src.ingest.chunking import chunk_text
from src.ingest.convert import PAGE_BREAK
from src.ingest.text_extract import ExtractResult


def _pdf_markdown(pages: int) -> str:
    return PAGE_BREAK.join(
        "\n".join(f"p{n}w{line:02d} " + " ".join(f"word{n}x{line}x{k}" for k in range(6)) for line in range(45))
        for n in range(1, pages + 1)
    )


def test_backfill_fills_only_unchanged_documents_and_touches_nothing_else(e2e_env, tmp_path):
    from src.ingest.page_backfill import KIND, backfill_missing_pages, continue_backfill
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo, jobs_repo

    corpus_id = file_corpora_repo().create(name="backfill", slug="backfill", description=None, created_by="u1")
    chunks_repo = corpus_chunks_repo()
    markdown = _pdf_markdown(3)

    def seed(n: int, filename: str, path: str, stored_text: str | None, indexed_text: str) -> str:
        stored = tmp_path / f"{n}.md"
        if stored_text is not None:
            stored.write_text(stored_text, encoding="utf-8")
        file_id = corpus_files_repo().add(
            corpus_id=corpus_id,
            filename=filename,
            sha256=f"sha_{n}",
            file_type="md",
            size_bytes=len(indexed_text),
            storage_path=str(stored),
            path=path,
        )
        corpus_files_repo().set_status(file_id, status="indexed", detail={"tier": 1, "kind": "document"})
        # Indexed the way chunks were before pages existed: same text, page NULL.
        chunks_repo.add_many(
            [
                {"corpus_id": corpus_id, "file_id": file_id, "ordinal": c.ordinal, "text": c.text}
                for c in chunk_text(ExtractResult(full_text=indexed_text))
            ]
        )
        return file_id

    report = seed(1, "report.md", "Finance/report.pdf", markdown, markdown)
    changed = seed(2, "plan.md", "Finance/plan.pdf", _pdf_markdown(2), markdown)
    notes = seed(3, "notes.md", "Team/notes.docx", markdown, markdown)
    gone = seed(4, "lost.md", "Finance/lost.pdf", None, markdown)
    transcript = "<!-- scan_ocr: preview 5 of 9 pages; triage: form; continue=true; reason=- -->\n\n" + markdown
    scanned = seed(5, "scan.md", "Finance/scan.pdf", transcript, transcript)
    before = {fid: [(c["id"], c["text"]) for c in chunks_repo.list_chunk_pages(fid)] for fid in (report, changed)}

    unconfirmed = backfill_missing_pages()
    assert (unconfirmed["files_held_back"], unconfirmed["files_paged"], unconfirmed["chunks_paged"]) == (3, 0, 0)
    assert all(c["page"] is None for c in chunks_repo.list_chunk_pages(report))

    result = backfill_missing_pages(scan_ocr_never_used=True)

    assert result["status"] == "ok" and result["remaining"] is False
    assert result["files_held_back"] == 0
    assert (result["files_paged"], result["files_changed"], result["files_no_pages"], result["files_unreadable"]) == (
        1,
        1,
        2,
        1,
    )
    paged = chunks_repo.list_chunk_pages(report)
    assert {c["page"] for c in paged} == {1, 2, 3}
    assert result["chunks_paged"] == len(paged)
    # Same chunk rows and text: nothing was deleted or re-chunked, only pages set.
    assert [(c["id"], c["text"]) for c in paged] == before[report]
    assert [(c["id"], c["text"]) for c in chunks_repo.list_chunk_pages(changed)] == before[changed]
    for untouched in (changed, notes, gone, scanned):
        assert {c["page"] for c in chunks_repo.list_chunk_pages(untouched)} == {None}

    # A second run finds nothing new to fill.
    again = backfill_missing_pages(scan_ocr_never_used=True)
    assert again["chunks_paged"] == 0 and again["files_paged"] == 0

    # Out of time: it stops after one file and queues the rest.
    ticks = iter([0.0, 100.0])
    sliced = backfill_missing_pages(scan_ocr_never_used=True, time_budget_seconds=1.0, clock=lambda: next(ticks, 100.0))
    assert sliced["remaining"] is True and sliced["after_file_id"]
    assert continue_backfill(sliced) is True
    payloads = [j.get("payload_json") or {} for j in jobs_repo().list(kind=KIND)]
    assert {"after_file_id": sliced["after_file_id"], "scan_ocr_never_used": True} in payloads
