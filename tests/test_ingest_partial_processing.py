from __future__ import annotations

import time
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import duckdb
import pytest

from src.ingest import text_extract as te
from src.ingest import vision
from src.ingest.text_extract import UnsupportedDocument, extract_text


def _new_corpus(slug: str) -> str:
    from src.repositories import file_corpora_repo

    return file_corpora_repo().create(name=slug, slug=slug, description=None, created_by="u1")


def _add_file(corpus_id: str, filename: str, file_type: str, path: Path) -> str:
    from src.repositories import corpus_files_repo

    return corpus_files_repo().add(
        corpus_id=corpus_id,
        filename=filename,
        sha256="sha_" + filename,
        file_type=file_type,
        size_bytes=path.stat().st_size,
        storage_path=str(path),
    )


def _detail(file_id: str) -> dict:
    from src.repositories import corpus_files_repo

    return corpus_files_repo().get(file_id)["processing_detail"]


def _write_xlsx(path: Path, sheets: dict[str, list[list[str]]]) -> Path:
    names = list(sheets)
    workbook_sheets = "".join(
        f'<sheet name="{escape(name, {chr(34): "&quot;"})}" sheetId="{i}" r:id="rId{i}"/>'
        for i, name in enumerate(names, 1)
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{workbook_sheets}</sheets></workbook>"
    )
    rels = "".join(
        f'<Relationship Id="rId{i}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(names) + 1)
    )
    overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(1, len(names) + 1)
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            f"{overrides}</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>',
        )
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{rels}</Relationships>",
        )
        for i, name in enumerate(names, 1):
            rows = "".join(
                f'<row r="{r}">'
                + "".join(
                    f'<c r="{chr(65 + c)}{r}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
                    for c, value in enumerate(row)
                )
                + "</row>"
                for r, row in enumerate(sheets[name], 1)
            )
            zf.writestr(
                f"xl/worksheets/sheet{i}.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"<sheetData>{rows}</sheetData></worksheet>",
            )
    return path


def _query(table_id: str, corpus_id: str) -> list[tuple]:
    import os

    parquet = Path(os.environ["DATA_DIR"]) / "extracts" / f"collection_{corpus_id}" / "data" / f"{table_id}.parquet"
    return duckdb.connect().execute(f"SELECT * FROM read_parquet('{parquet}')").fetchall()


@pytest.fixture
def no_docling(monkeypatch):
    monkeypatch.setattr(te, "_try_docling", lambda path: None)


def _scanned_pdf(tmp_path: Path) -> Path:
    from pypdf import PdfWriter

    path = tmp_path / "scan.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with open(path, "wb") as fh:
        writer.write(fh)
    return path


def test_scanned_pdf_is_not_blamed_on_a_missing_extractor(tmp_path, no_docling):
    path = _scanned_pdf(tmp_path)
    with pytest.raises(UnsupportedDocument) as exc:
        extract_text(str(path), "pdf")
    message = str(exc.value)
    assert "neither is available" not in message
    assert "no extractable text" in message
    assert "scan" in message


def test_missing_pdf_extractor_keeps_its_own_message(tmp_path, monkeypatch, no_docling):
    monkeypatch.setattr(te, "_try_pdf", lambda path: None)
    path = tmp_path / "doc.pdf"
    path.write_bytes(b"%PDF-1.4")
    with pytest.raises(UnsupportedDocument, match="neither is available"):
        extract_text(str(path), "pdf")


def test_damaged_pdf_is_reported_as_damaged(tmp_path, no_docling):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"this is not a pdf at all")
    with pytest.raises(UnsupportedDocument) as exc:
        extract_text(str(path), "pdf")
    assert "could not be parsed" in str(exc.value)
    assert "neither is available" not in str(exc.value)


def test_scanned_pdf_upload_is_rejected_with_the_real_cause_when_scan_ocr_is_off(
    e2e_env, tmp_path, monkeypatch, no_docling
):
    from src.ingest import scan_ocr
    from src.ingest.runner import ingest_file
    from src.repositories import corpus_files_repo

    monkeypatch.setattr(scan_ocr, "scan_ocr_enabled", lambda: False)

    corpus_id = _new_corpus("scan-pdf")
    file_id = _add_file(corpus_id, "scan.pdf", "pdf", _scanned_pdf(tmp_path))
    assert ingest_file(file_id) == "rejected"
    reason = corpus_files_repo().get(file_id)["processing_detail"]["reason"]
    assert "no extractable text" in reason
    assert "neither is available" not in reason


def _write_instance_config(text: str) -> None:
    import os

    state = Path(os.environ["DATA_DIR"]) / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(text)


def _enable_upload_scan_ocr() -> None:
    import os

    state = Path(os.environ["DATA_DIR"]) / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text("extraction:\n  scan_ocr:\n    enabled: true\n")


def test_scanned_pdf_upload_is_transcribed_when_upload_scan_ocr_is_on(e2e_env, tmp_path, monkeypatch, no_docling):
    from src.ingest import scan_ocr
    from src.ingest.runner import ingest_file
    from src.repositories import corpus_chunks_repo

    _enable_upload_scan_ocr()
    calls = []
    monkeypatch.setattr(
        scan_ocr,
        "transcribe_upload_scan",
        lambda path, *, source_path=None: calls.append(source_path) or "Invoice 2026-17 total due 4200 EUR",
    )
    corpus_id = _new_corpus("scan-pdf-ocr")
    file_id = _add_file(corpus_id, "scan.pdf", "pdf", _scanned_pdf(tmp_path))
    assert ingest_file(file_id) == "indexed"
    assert calls == ["scan.pdf"]
    assert _detail(file_id)["scan_ocr"] is True
    assert any("Invoice 2026-17" in text for text in corpus_chunks_repo().list_text_for_file(file_id))


def test_scanned_pdf_upload_is_transcribed_with_a_model_credential_and_no_setting(
    e2e_env, tmp_path, monkeypatch, no_docling
):
    from src.ingest import scan_ocr
    from src.ingest.runner import ingest_file

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    calls = []
    monkeypatch.setattr(
        scan_ocr,
        "transcribe_upload_scan",
        lambda path, *, source_path=None: calls.append(source_path) or "Invoice 2026-17 total due 4200 EUR",
    )
    corpus_id = _new_corpus("scan-pdf-default")
    file_id = _add_file(corpus_id, "scan.pdf", "pdf", _scanned_pdf(tmp_path))
    assert ingest_file(file_id) == "indexed"
    assert calls == ["scan.pdf"]


@pytest.mark.parametrize(("key", "shown"), [("", False), ("test-key-not-real", True)])
def test_the_settings_page_shows_scan_ocr_as_it_runs_when_nothing_is_set(e2e_env, monkeypatch, key, shown):
    from app.api.admin import _feature_flags_inventory

    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)

    (row,) = [r for r in _feature_flags_inventory() if r["name"] == "scan_ocr"]

    assert (row["effective"], row["source"]) == (shown, "default")


@pytest.mark.parametrize(
    ("provider", "variable", "on"),
    [
        ("openai_compat", "LLM_API_KEY", False),
        ("openai_compat", "ANTHROPIC_API_KEY", False),
        ("anthropic", "LLM_API_KEY", True),
        ("", "LLM_API_KEY", False),
        ("", "ANTHROPIC_API_KEY", True),
    ],
)
def test_scan_ocr_is_on_by_default_only_with_a_key_that_belongs_to_the_model_provider(
    e2e_env, monkeypatch, provider, variable, on
):
    from app.instance_config import reset_cache
    from src.ingest import scan_ocr

    for name in ("ANTHROPIC_API_KEY", "LLM_API_KEY", "ANTHROPIC_VERTEX_PROJECT_ID", "CLAUDE_CODE_USE_VERTEX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(variable, "test-key-not-real")
    _write_instance_config(f"ai:\n  provider: '{provider}'\n" if provider else "ai: {}\n")
    reset_cache()

    assert scan_ocr.scan_ocr_enabled() is on


def test_saving_the_toggle_decides_what_happens_to_the_next_scanned_upload(
    seeded_app, tmp_path, monkeypatch, no_docling
):
    from src.ingest import scan_ocr
    from src.ingest.runner import ingest_file

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setattr(
        scan_ocr, "transcribe_upload_scan", lambda path, *, source_path=None: "Invoice 2026-17 total due 4200 EUR"
    )
    client, admin = seeded_app["client"], {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    for number, (enabled, outcome) in enumerate([(False, "rejected"), (True, "indexed")]):
        saved = client.post(
            "/api/admin/server-config",
            json={"sections": {"extraction": {"scan_ocr": {"enabled": enabled}}}},
            headers=admin,
        )
        assert saved.status_code == 200, saved.text
        corpus_id = _new_corpus(f"scan-toggle-{number}")
        assert ingest_file(_add_file(corpus_id, "scan.pdf", "pdf", _scanned_pdf(tmp_path))) == outcome


def test_a_forked_child_gets_a_free_pdfium_lock_while_the_parent_holds_it():
    import os
    import signal
    import threading

    from src.pdfium_lock import PDFIUM_LOCK

    held, release = threading.Event(), threading.Event()

    def hold():
        with PDFIUM_LOCK:
            held.set()
            release.wait(30)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(10)
    try:
        pid = os.fork()
        if pid == 0:
            signal.alarm(5)
            with PDFIUM_LOCK:
                os._exit(0)
        _, status = os.waitpid(pid, 0)
    finally:
        release.set()
        thread.join()
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0


@pytest.mark.parametrize(
    ("failure", "status", "kept"), [("ScanOcrCapped", "indexed", True), ("ScanOcrUnavailable", "needs_review", False)]
)
def test_only_a_reingest_paused_by_the_ocr_spend_cap_keeps_the_indexed_text(
    e2e_env, tmp_path, monkeypatch, no_docling, failure, status, kept
):
    from src.ingest import scan_ocr
    from src.ingest.runner import ingest_file
    from src.repositories import corpus_chunks_repo

    def _fail(path, *, source_path=None):
        raise getattr(scan_ocr, failure)("daily spend cap reached")

    _enable_upload_scan_ocr()
    corpus_id = _new_corpus("scan-pdf-ocr-cap")
    monkeypatch.setattr(scan_ocr, "transcribe_upload_scan", _fail)
    never_read = _add_file(corpus_id, "new.pdf", "pdf", _scanned_pdf(tmp_path))
    assert ingest_file(never_read) == "needs_review"
    monkeypatch.setattr(scan_ocr, "transcribe_upload_scan", lambda path, *, source_path=None: "Invoice total due 42")
    file_id = _add_file(corpus_id, "scan.pdf", "pdf", _scanned_pdf(tmp_path))
    assert ingest_file(file_id) == "indexed"

    monkeypatch.setattr(scan_ocr, "transcribe_upload_scan", _fail)
    assert ingest_file(file_id) == status
    assert bool(corpus_chunks_repo().list_for_file(file_id)) is kept
    assert "daily spend cap reached" in _detail(file_id)["note" if kept else "reason"]


def test_a_forked_child_does_not_reuse_the_parents_postgres_engine(monkeypatch):
    import os

    import sqlalchemy as sa

    from src import db_pg

    parent = sa.create_engine("sqlite://")
    monkeypatch.setattr(db_pg, "_engine", parent)
    pid = os.fork()
    if pid == 0:
        os._exit(0 if db_pg._engine is None else 1)
    _, status = os.waitpid(pid, 0)
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0
    assert db_pg._engine is parent


def test_scanned_pdf_upload_with_failed_ocr_needs_review(e2e_env, tmp_path, monkeypatch, no_docling):
    from src.ingest import scan_ocr
    from src.ingest.runner import ingest_file
    from src.repositories import corpus_files_repo

    _enable_upload_scan_ocr()

    def _fail(path, *, source_path=None):
        raise scan_ocr.ScanOcrUnavailable("every page failed")

    monkeypatch.setattr(scan_ocr, "transcribe_upload_scan", _fail)
    corpus_id = _new_corpus("scan-pdf-ocr-fail")
    file_id = _add_file(corpus_id, "scan.pdf", "pdf", _scanned_pdf(tmp_path))
    assert ingest_file(file_id) == "needs_review"
    row = corpus_files_repo().get(file_id)
    assert "scan OCR failed: every page failed" in row["processing_detail"]["reason"]


RTF_MEMO = (
    r"{\rtf1\ansi\deff0 {\fonttbl{\f0 Times New Roman;}}{\colortbl;\red0\green0\blue0;}"
    r"{\*\generator Msftedit 5.41;}\pard\fs24 Quarterly \b memo\b0  for caf\'e9 team \u269?esky.\par "
    r"Second paragraph {\field{\*\fldinst HYPERLINK \"http://example.com\"}{\fldrslt linked words}}"
    r"\tab end \\ \{literal\}\par}"
)


def test_rtf_control_words_are_stripped_without_docling(tmp_path, no_docling):
    path = tmp_path / "memo.rtf"
    path.write_text(RTF_MEMO, encoding="utf-8")
    text = extract_text(str(path), "rtf").full_text
    for markup in (
        "\\par",
        "{\\rtf",
        "\\fs",
        "\\b ",
        "fonttbl",
        "colortbl",
        "Times New Roman",
        "generator",
        "HYPERLINK",
    ):
        assert markup not in text
    assert "Quarterly memo for café team česky." in text
    assert "Second paragraph" in text
    assert "linked words" in text
    assert "\\ {literal}" in text


def test_rtf_without_rtf_header_is_read_as_plain_text(tmp_path, no_docling):
    path = tmp_path / "plain.rtf"
    path.write_text("just words with a \\backslash", encoding="utf-8")
    assert extract_text(str(path), "rtf").full_text == "just words with a \\backslash"


@pytest.mark.parametrize(
    "payload",
    [
        "{\\rtf1" + "{\\" * 200_000 + "x",
        "{\\rtf1" + " " * 1_000_000 + "\\",
        "{\\rtf1" + "\\u" * 200_000,
        "{\\rtf1{\\*" * 100_000,
    ],
)
def test_rtf_stripping_is_linear_on_hostile_input(tmp_path, no_docling, payload):
    path = tmp_path / "hostile.rtf"
    path.write_text(payload, encoding="utf-8")
    started = time.monotonic()
    extract_text(str(path), "rtf")
    assert time.monotonic() - started < 5


def test_rtf_upload_chunks_carry_no_markup(e2e_env, tmp_path, no_docling):
    from src.ingest.runner import ingest_file
    from src.repositories import corpus_chunks_repo

    corpus_id = _new_corpus("rtf-up")
    path = tmp_path / "memo.rtf"
    path.write_text(RTF_MEMO, encoding="utf-8")
    file_id = _add_file(corpus_id, "memo.rtf", "rtf", path)
    assert ingest_file(file_id) == "indexed"
    joined = " ".join(c["text"] for c in corpus_chunks_repo().list_for_file(file_id))
    assert "Second paragraph" in joined
    assert "\\par" not in joined
    assert "{\\rtf" not in joined


def test_multi_sheet_xlsx_becomes_one_table_per_sheet(e2e_env, tmp_path):
    from src.ingest.runner import ingest_file

    corpus_id = _new_corpus("xlsx-3")
    path = _write_xlsx(
        tmp_path / "quarterly_regional_sales_and_costs.xlsx",
        {
            "Sales": [["region", "amount"], ["north", "10"]],
            "Costs 2024": [["item", "cost"], ["rent", "99"]],
            "Notes": [["topic"], ["zebra"]],
        },
    )
    file_id = _add_file(corpus_id, path.name, "xlsx", path)
    assert ingest_file(file_id) == "indexed"
    detail = _detail(file_id)
    ids = detail["derived_table_ids"]
    assert len(ids) == 3
    assert detail["derived_table_id"] == ids[0]
    assert "_sales_" in ids[0] and "_costs_2024_" in ids[1] and "_notes_" in ids[2]
    assert _query(ids[0], corpus_id) == [("north", "10")]
    assert _query(ids[1], corpus_id) == [("rent", "99")]
    assert _query(ids[2], corpus_id) == [("zebra",)]
    assert "3 sheets" in detail["note"]


def test_a_csv_with_a_long_name_gets_a_queryable_table(e2e_env, tmp_path):
    from src.ingest.collection_lock import master_view_answers
    from src.ingest.runner import ingest_file

    corpus_id = _new_corpus("long-name")
    path = tmp_path / "quarterly_product_catalog_export.csv"
    path.write_text("sku,price\nA1,10\nB2,20\n", encoding="utf-8")
    file_id = _add_file(corpus_id, path.name, "csv", path)

    assert ingest_file(file_id) == "indexed"
    table_id = _detail(file_id)["derived_table_id"]
    assert master_view_answers(table_id)
    assert len(_query(table_id, corpus_id)) == 2


def test_multi_sheet_xlsx_reports_a_sheet_it_could_not_load(e2e_env, tmp_path):
    from src.ingest.runner import ingest_file

    corpus_id = _new_corpus("xlsx-empty")
    path = _write_xlsx(
        tmp_path / "book.xlsx",
        {"Data": [["a"], ["1"]], "Blank": [], "More": [["b"], ["2"]]},
    )
    file_id = _add_file(corpus_id, "book.xlsx", "xlsx", path)
    assert ingest_file(file_id) == "indexed"
    detail = _detail(file_id)
    assert len(detail["derived_table_ids"]) == 2
    assert "Skipped sheet 'Blank'" in detail["note"]


def test_single_sheet_xlsx_keeps_its_plain_table_id(e2e_env, tmp_path):
    from src.ingest.runner import ingest_file

    corpus_id = _new_corpus("xlsx-1")
    path = _write_xlsx(tmp_path / "one.xlsx", {"Only": [["a"], ["1"]]})
    file_id = _add_file(corpus_id, "one.xlsx", "xlsx", path)
    assert ingest_file(file_id) == "indexed"
    detail = _detail(file_id)
    assert len(detail["derived_table_ids"]) == 1
    assert "_only_" not in detail["derived_table_id"]
    assert "sheets" not in detail["note"]


def test_sheet_tables_are_purged_with_their_file(e2e_env, tmp_path):
    from app.api.collections import _purge_derived_tabular_row_for_file
    from src.ingest.runner import ingest_file
    from src.repositories import table_registry_repo

    corpus_id = _new_corpus("xlsx-purge")
    path = _write_xlsx(tmp_path / "book.xlsx", {"A": [["x"], ["1"]], "B": [["y"], ["2"]]})
    file_id = _add_file(corpus_id, "book.xlsx", "xlsx", path)
    assert ingest_file(file_id) == "indexed"
    ids = _detail(file_id)["derived_table_ids"]
    assert all(table_registry_repo().get(t) for t in ids)
    _purge_derived_tabular_row_for_file(corpus_id, file_id)
    assert not any(table_registry_repo().get(t) for t in ids)


@pytest.mark.parametrize(
    ("filename", "file_type", "content"),
    [
        ("data.csv", "csv", "a,b\n1,2\n"),
        ("data.json", "json", '[{"title": "zebra crossing"}]'),
        ("data.jsonl", "jsonl", '{"title": "zebra crossing"}\n'),
    ],
)
def test_tabular_upload_says_its_contents_are_not_text_searchable(e2e_env, tmp_path, filename, file_type, content):
    from src.ingest.runner import ingest_file

    corpus_id = _new_corpus(f"tab-{file_type}")
    path = tmp_path / filename
    path.write_text(content, encoding="utf-8")
    file_id = _add_file(corpus_id, filename, file_type, path)
    assert ingest_file(file_id) == "indexed"
    note = _detail(file_id)["note"]
    assert "not in collection text search" in note


def _png(tmp_path: Path) -> Path:
    path = tmp_path / "big.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n fake")
    return path


def test_vision_failure_is_not_reported_as_unconfigured(e2e_env, tmp_path, monkeypatch):
    from src.ingest.runner import ingest_file

    monkeypatch.setattr(
        vision,
        "transcribe_image",
        lambda path, *, ext: vision.VisionResult(None, "failed", "BadRequestError: image exceeds 5 MB maximum"),
    )
    corpus_id = _new_corpus("vis-fail")
    file_id = _add_file(corpus_id, "big.png", "png", _png(tmp_path))
    assert ingest_file(file_id) == "pending"
    detail = _detail(file_id)
    assert "no model/key" not in detail["note"]
    assert "vision call failed" in detail["note"]
    assert "image exceeds 5 MB maximum" in detail["note"]
    assert detail["vision_error"] == "BadRequestError: image exceeds 5 MB maximum"


def test_vision_unconfigured_still_says_so(e2e_env, tmp_path, monkeypatch):
    from src.ingest.runner import ingest_file

    monkeypatch.setattr(vision, "transcribe_image", lambda path, *, ext: vision.VisionResult(None, "unconfigured"))
    corpus_id = _new_corpus("vis-off")
    file_id = _add_file(corpus_id, "big.png", "png", _png(tmp_path))
    assert ingest_file(file_id) == "pending"
    assert "no model/key" in _detail(file_id)["note"]
    assert "vision_error" not in _detail(file_id)


def test_transcribe_image_separates_failure_from_missing_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir()
    (state / "instance.yaml").write_text(
        "extraction:\n  image_transcription:\n    enabled: true\n  scan_ocr:\n    provider: anthropic\n"
    )
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    image = _png(tmp_path)
    assert vision.transcribe_image(str(image), ext="png").outcome == "unconfigured"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    class _Messages:
        def create(self, **kwargs):
            raise RuntimeError("image exceeds 5 MB maximum\nrequest_id=abc")

    class _Client:
        def __init__(self, **kwargs):
            self.messages = _Messages()

    import anthropic

    monkeypatch.setattr(anthropic, "Anthropic", _Client)
    result = vision.transcribe_image(str(image), ext="png")
    assert result.outcome == "failed"
    assert result.text is None
    assert result.error == "RuntimeError: image exceeds 5 MB maximum request_id=abc"
    assert vision.extract_image_text(str(image), ext="png") is None


def _eml_with_attachment(tmp_path: Path) -> Path:
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = "a@example.com"
    msg["To"] = "b@example.com"
    msg["Subject"] = "Report"
    msg.set_content("see attached")
    msg.add_attachment(b"data", maintype="application", subtype="pdf", filename="report.pdf")
    path = tmp_path / "mail.eml"
    path.write_bytes(msg.as_bytes())
    return path


def test_eml_upload_names_the_attachments_it_skipped(e2e_env, tmp_path, no_docling):
    from src.ingest.runner import ingest_file

    corpus_id = _new_corpus("eml-att")
    file_id = _add_file(corpus_id, "mail.eml", "eml", _eml_with_attachment(tmp_path))
    assert ingest_file(file_id) == "indexed"
    note = _detail(file_id)["note"]
    assert "Skipped 1 attachment(s): report.pdf" in note


def test_rtf_unicode_escape_never_emits_a_lone_surrogate():
    from src.ingest.text_extract import _rtf_to_text

    text = _rtf_to_text("{\\rtf1 a\\u-10240?b\\u55296?c}")
    assert text == "abc"
    text.encode("utf-8")


def test_sheet_suffixes_are_unique_even_when_names_collide_with_generated_ones():
    from src.ingest.tabular import _sheet_suffixes

    suffixes = _sheet_suffixes(["Sales", "Sales!", "Sales_2"])
    assert len(set(suffixes)) == 3
    assert suffixes[0] == "sales" and suffixes[1] == "sales_2" and suffixes[2] != "sales_2"


def test_rtf_uc_controls_how_many_fallback_characters_follow_a_unicode_escape():
    from src.ingest.text_extract import _rtf_to_text

    assert _rtf_to_text("{\\rtf1\\uc0 \\u233Z}") == "éZ"
    assert _rtf_to_text("{\\rtf1\\uc2 \\u233abZ}") == "éZ"
    assert _rtf_to_text("{\\rtf1 {\\uc0 \\u233Z} \\u233?Z}") == "éZ éZ"


def test_rtf_surrogate_pairs_become_one_character():
    from src.ingest.text_extract import _rtf_to_text

    text = _rtf_to_text("{\\rtf1 smile \\u-10179?\\u-8704?}")
    assert text == "smile \U0001f600"
    text.encode("utf-8")


def test_rtf_hex_escapes_follow_the_declared_code_page():
    from src.ingest.text_extract import _rtf_to_text

    assert _rtf_to_text("{\\rtf1\\ansi\\ansicpg1251 \\'ef\\'f0\\'e8\\'e2\\'e5\\'f2}") == "привет"
    assert _rtf_to_text("{\\rtf1\\ansi\\ansicpg99999 caf\\'e9}") == "café"
    assert _rtf_to_text("{\\rtf1\\ansi\\ansicpg932 \\'82\\'a0}") == "あ"


def test_rtf_surrogate_halves_separated_by_text_do_not_pair():
    from src.ingest.text_extract import _rtf_to_text

    assert _rtf_to_text("{\\rtf1\\uc0 \\u55357\\'41\\u56832}") == "A"
    assert _rtf_to_text("{\\rtf1\\uc0 \\u55357 B\\u56832}") == "B"
    assert _rtf_to_text("{\\rtf1 \\u-10179?\\u-8704?}") == "\U0001f600"


def test_an_unreadable_sheet_outranks_an_empty_one_when_nothing_loads(e2e_env, tmp_path, monkeypatch):
    from src.ingest import tabular
    from src.ingest.runner import ingest_file

    def no_sheet_loads(*args, sheet=None, **kwargs):
        if sheet == "Empty":
            raise tabular.EmptyExtraction("no rows")
        raise tabular.SheetUnreadable("broken sheet")

    monkeypatch.setattr(tabular, "ingest_tabular", no_sheet_loads)
    corpus_id = _new_corpus("xlsx-empty-then-bad")
    path = _write_xlsx(tmp_path / "book.xlsx", {"Empty": [], "Bad": [["a"], ["1"]]})
    file_id = _add_file(corpus_id, "book.xlsx", "xlsx", path)

    assert ingest_file(file_id) == "rejected"
    assert "broken sheet" in _detail(file_id)["reason"]


def test_a_workbook_note_names_only_the_sheets_read_as_text(e2e_env, tmp_path, monkeypatch):
    from src.ingest import tabular
    from src.ingest.runner import ingest_file
    from src.ingest.spreadsheet import TEXT_COLUMNS_NOTE, XlsxReader

    real_open_xlsx = tabular.open_xlsx

    def notes_fall_back_to_text(conn, path, *, sheet=None):
        reader = real_open_xlsx(conn, path, sheet=sheet)
        if sheet == "Notes":
            return XlsxReader(relation=reader.relation, columns_read_as_text=True)
        return reader

    monkeypatch.setattr(tabular, "open_xlsx", notes_fall_back_to_text)
    corpus_id = _new_corpus("xlsx-mixed-types")
    path = _write_xlsx(
        tmp_path / "book.xlsx",
        {"Sales": [["amount"], ["1"], ["2"]], "Notes": [["text"], ["x"], ["y"]]},
    )
    file_id = _add_file(corpus_id, "book.xlsx", "xlsx", path)

    assert ingest_file(file_id) == "indexed"
    detail = _detail(file_id)
    assert detail["columns_read_as_text"] is True
    assert "Sheets 'Notes' were loaded with every column as text" in detail["note"]
    assert TEXT_COLUMNS_NOTE not in detail["note"]


def test_missing_sheet_views_cost_one_retry_rebuild_not_one_per_sheet(e2e_env, tmp_path, monkeypatch):
    from src.ingest.runner import ingest_file
    from src.orchestrator import SyncOrchestrator

    calls: list[str] = []
    monkeypatch.setattr(SyncOrchestrator, "rebuild_source", lambda self, name: calls.append(name))
    corpus_id = _new_corpus("xlsx-no-views")
    path = _write_xlsx(
        tmp_path / "book.xlsx",
        {"A": [["a"], ["1"]], "B": [["b"], ["2"]], "C": [["c"], ["3"]]},
    )
    file_id = _add_file(corpus_id, "book.xlsx", "xlsx", path)

    assert ingest_file(file_id) == "needs_review"
    detail = _detail(file_id)
    assert detail["reason"].startswith("table_view_unavailable")
    assert len(detail["derived_table_ids"]) == 3
    assert len(calls) == 2
