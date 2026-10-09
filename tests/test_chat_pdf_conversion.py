from __future__ import annotations

import shutil
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.chat import pdf_conversion, sandbox_uploads
from app.chat.pdf_conversion import ConversionOutcome, UploadConversions
from app.chat.sandbox_uploads import UploadEntry, text_sidecars
from src.ingest import convert

UPLOAD_ID = "cup_0123456789abcdef"
OWNER = "alice@example.com"


class _FakeConversionsRepo:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.pending_total = 0

    def get(self, upload_id):
        return self.rows.get(upload_id)

    def start(self, *, upload_id, owner_email, chat_id):
        self.rows.setdefault(
            upload_id,
            {
                "upload_id": upload_id,
                "owner_email": owner_email,
                "chat_id": chat_id,
                "status": "pending",
                "error_class": None,
                "derived_name": None,
                "updated_at": datetime.now(UTC) - timedelta(minutes=10),
            },
        )
        return self.rows[upload_id]

    def enter_pending(self, upload_id, *, owner_email, expected_status, max_pending):
        row = self.rows.get(upload_id)
        if row is None or row["owner_email"] != owner_email or row["status"] != expected_status:
            return False
        if self.pending_total + len(self.pending_rows(owner_email)) >= max_pending:
            return False
        row.update(status="pending", error_class=None, derived_name=None, updated_at=datetime.now(UTC))
        return True

    def finish(self, upload_id, status, *, error_class=None, derived_name=None):
        row = self.rows[upload_id]
        if row["status"] != "pending":
            return False
        row.update(status=status, error_class=error_class, derived_name=derived_name)
        return True

    def fail_if_pending(self, upload_id, error_class):
        row = self.rows.get(upload_id)
        if row is None or row["status"] != "pending":
            return False
        row.update(status="failed", error_class=error_class, derived_name=None)
        return True

    def pending_rows(self, owner_email):
        return [r for r in self.rows.values() if r["owner_email"] == owner_email and r["status"] == "pending"]

    def try_start(self, *, upload_id, owner_email, chat_id, max_pending):
        if self.pending_total + len(self.pending_rows(owner_email)) >= max_pending:
            return False
        existing = self.rows.get(upload_id)
        if existing is not None:
            return existing["status"] == "pending"
        self.start(upload_id=upload_id, owner_email=owner_email, chat_id=chat_id)
        return True

    def statuses(self, owner_email, upload_ids):
        return {i: r["status"] for i, r in self.rows.items() if i in upload_ids}


class _FakeJobsRepo:
    def __init__(self):
        self.enqueued: list[tuple[str, dict, str | None]] = []
        self.live: set[str] = set()

    def enqueue(self, kind, payload, *, idempotency_key=None, **_):
        self.enqueued.append((kind, payload, idempotency_key))
        self.live.add(idempotency_key)
        return {"deduped": False}

    def list_by_idempotency_prefix(self, prefix, *, statuses=None):
        return [{"idempotency_key": k} for k in self.live if k and k.startswith(prefix)]


@pytest.fixture
def repos(monkeypatch):
    from src import repositories

    conversions = _FakeConversionsRepo()
    jobs = _FakeJobsRepo()
    monkeypatch.setattr(repositories, "chat_upload_conversions_repo", lambda: conversions)
    monkeypatch.setattr(repositories, "jobs_repo", lambda: jobs)
    monkeypatch.setattr(pdf_conversion, "record_outcome", lambda *a, **k: None)
    monkeypatch.setattr(pdf_conversion, "soffice_available", lambda: True)
    return SimpleNamespace(conversions=conversions, jobs=jobs)


@pytest.fixture
def objects_dir(tmp_path):
    directory = tmp_path / "uploads" / ".objects" / UPLOAD_ID
    directory.mkdir(parents=True)
    return directory


def _entry(directory: Path, name: str, payload: bytes = b"x" * 2048) -> UploadEntry:
    path = directory / name
    path.write_bytes(payload)
    stat = path.stat()
    return UploadEntry(name=name, path=path, size=stat.st_size, mtime_ns=stat.st_mtime_ns, inode=stat.st_ino)


def _docx(directory: Path, name: str = "report.docx", markup: bytes = b"<w:document/>") -> UploadEntry:
    path = directory / name
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", markup)
    stat = path.stat()
    return UploadEntry(name=name, path=path, size=stat.st_size, mtime_ns=stat.st_mtime_ns, inode=stat.st_ino)


def _pdf_bytes(text: str) -> bytes:
    """A minimal, real, pypdf-extractable one-page PDF carrying ``text``.

    Same hand-written, computed-xref construction as
    ``test_ingest_text_extract.py``'s ``test_pypdf_is_a_core_dependency`` —
    kept local rather than imported so this file stays independent of that
    one's internals.
    """
    stream_content = f"BT /F1 12 Tf 100 700 Td ({text}) Tj ET\n".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>\n",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>\n",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>\n",
        f"<< /Length {len(stream_content)} >>\nstream\n".encode("ascii") + stream_content + b"endstream\n",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\n",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf += f"{i} 0 obj\n".encode("ascii")
        buf += body
        buf += b"endobj\n"
    startxref = len(buf)
    buf += b"xref\n"
    buf += f"0 {len(objects) + 1}\n".encode("ascii")
    buf += b"0000000000 65535 f \n"
    for off in offsets:
        buf += f"{off:010d} 00000 n \n".encode("ascii")
    buf += b"trailer\n"
    buf += f"<< /Size {len(objects) + 1} /Root 1 0 R >>\n".encode("ascii")
    buf += b"startxref\n"
    buf += f"{startxref}\n".encode("ascii")
    buf += b"%%EOF\n"
    return bytes(buf)


def _pdf(directory: Path, name: str, text: str) -> UploadEntry:
    return _entry(directory, name, payload=_pdf_bytes(text))


@pytest.fixture(autouse=True)
def _network_isolation_present(monkeypatch):
    monkeypatch.setattr(pdf_conversion, "network_isolation_available", lambda: True)


class _Conversions:
    def __init__(self, outcome: ConversionOutcome):
        self.outcome = outcome
        self.asked: list[str] = []

    def resolve(self, entry):
        self.asked.append(entry.name)
        return self.outcome


def _room() -> int:
    return sandbox_uploads._NOTE_ALLOWANCE_BYTES + 100_000


@pytest.fixture(autouse=True)
def _fresh_extractions():
    sandbox_uploads._extractions.clear()
    yield
    sandbox_uploads._extractions.clear()


class TestTriggerClassification:
    def test_a_convertible_format_without_a_text_reader_goes_to_conversion(self, objects_dir):
        entry = _entry(objects_dir, "old.doc")
        conversions = _Conversions(pdf_conversion.PENDING)

        plan = text_sidecars([entry], _room(), frozenset(), conversions=conversions)

        assert plan.converting == [entry]
        assert plan.failed == [] and plan.unreadable == []
        assert conversions.asked == ["old.doc"]

    def test_without_a_conversions_object_nothing_changes(self, objects_dir):
        entry = _entry(objects_dir, "old.doc")

        assert text_sidecars([entry], _room()).failed == [entry]

    def test_a_spreadsheet_is_never_converted(self, objects_dir):
        entry = _entry(objects_dir, "sales.xlsx")
        conversions = _Conversions(pdf_conversion.PENDING)

        plan = text_sidecars([entry], _room(), frozenset(), conversions=conversions)

        assert plan.failed == [entry]
        assert conversions.asked == []

    def test_a_docx_with_extractable_text_is_not_converted(self, objects_dir, monkeypatch):
        monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path: "hello")
        entry = _entry(objects_dir, "report.docx")
        conversions = _Conversions(pdf_conversion.PENDING)

        plan = text_sidecars([entry], _room(), frozenset(), conversions=conversions)

        assert [s.name for s in plan.sidecars] == ["report.docx.txt"]
        assert conversions.asked == []

    def test_an_unreadable_docx_goes_to_conversion(self, objects_dir, monkeypatch):
        monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path: "")
        entry = _entry(objects_dir, "report.docx")
        conversions = _Conversions(pdf_conversion.PENDING)

        plan = text_sidecars([entry], _room(), frozenset(), conversions=conversions)

        assert plan.converting == [entry]
        assert plan.unreadable == []

    def test_a_pdf_is_never_converted(self, objects_dir, monkeypatch):
        monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path: "")
        entry = _entry(objects_dir, "scan.pdf")
        conversions = _Conversions(pdf_conversion.PENDING)

        assert text_sidecars([entry], _room(), frozenset(), conversions=conversions).unreadable == [entry]
        assert conversions.asked == []

    def test_a_blocked_conversion_reads_as_unreadable(self, objects_dir):
        entry = _entry(objects_dir, "old.doc")

        plan = text_sidecars([entry], _room(), frozenset(), conversions=_Conversions(pdf_conversion.BLOCKED))

        assert plan.unreadable == [entry]

    def test_an_unsupported_outcome_keeps_the_old_undeliverable_path(self, objects_dir):
        entry = _entry(objects_dir, "old.doc")

        plan = text_sidecars([entry], _room(), frozenset(), conversions=_Conversions(pdf_conversion.UNSUPPORTED))

        assert plan.failed == [entry]

    def test_a_deferred_outcome_waits_for_a_later_turn(self, objects_dir):
        entry = _entry(objects_dir, "old.doc")

        plan = text_sidecars([entry], _room(), frozenset(), conversions=_Conversions(pdf_conversion.DEFERRED))

        assert plan.deferred == [entry]

    def test_a_ready_conversion_delivers_the_text_of_the_derived_pdf(self, objects_dir, monkeypatch):
        entry = _entry(objects_dir, "old.doc")
        derived = _entry(objects_dir, "old.doc.pdf")
        seen = []
        monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path: seen.append(path) or "converted text")

        plan = text_sidecars(
            [entry], _room(), frozenset(), conversions=_Conversions(ConversionOutcome("ready", derived))
        )

        (sidecar,) = plan.sidecars
        assert seen == [derived.path]
        assert sidecar.source is entry
        assert sidecar.name == "old.doc.pdf.txt"
        note = sandbox_uploads.sidecar_note([sidecar])
        assert "old.doc" in note and "converted to old.doc.pdf" in note

    def test_a_converted_sidecar_never_takes_the_name_of_a_visible_upload(self, objects_dir, monkeypatch):
        entry = _entry(objects_dir, "old.doc")
        derived = _entry(objects_dir, "old.doc.pdf")
        monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path: "converted text")

        plan = text_sidecars(
            [entry],
            _room(),
            frozenset({"old.doc.pdf.txt"}),
            conversions=_Conversions(ConversionOutcome("ready", derived)),
        )

        assert plan.sidecars == []
        assert plan.failed == [entry]

    def test_a_converted_sidecar_never_takes_the_name_of_another_sidecar_from_this_same_call(self, objects_dir):
        other_dir = objects_dir.parent / "other_upload"
        other_dir.mkdir()
        converting_entry = _entry(objects_dir, "old.doc")
        derived = _pdf(objects_dir, "old.doc.pdf", "converted text")
        direct_entry = _pdf(other_dir, "old.doc.pdf", "direct text")

        plan = text_sidecars(
            [converting_entry, direct_entry],
            _room(),
            frozenset(),
            conversions=_Conversions(ConversionOutcome("ready", derived)),
        )

        assert len(plan.sidecars) == 1
        assert len({s.name for s in plan.sidecars}) == len(plan.sidecars)
        assert len(plan.sidecars) + len(plan.failed) == 2

    def test_a_ready_conversion_with_no_text_is_unreadable(self, objects_dir, monkeypatch):
        entry = _entry(objects_dir, "old.doc")
        derived = _entry(objects_dir, "old.doc.pdf")
        monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path: "")

        plan = text_sidecars(
            [entry], _room(), frozenset(), conversions=_Conversions(ConversionOutcome("ready", derived))
        )

        assert plan.unreadable == [entry]

    def test_the_converting_note_promises_a_following_message(self):
        note = sandbox_uploads.converting_note(["old.doc"])

        assert "being converted to PDF" in note and "following message" in note


class TestSettings:
    def test_defaults(self, monkeypatch):
        monkeypatch.setattr(pdf_conversion, "get_value", lambda *keys, default=None: default)

        cfg = pdf_conversion.settings()

        assert cfg.enabled is True
        assert cfg.max_input_bytes == 48 * 1024 * 1024
        assert cfg.timeout_s == 120
        assert cfg.max_output_bytes == 64 * 1024 * 1024
        assert cfg.max_pending_per_user == 3

    def test_values_are_read_on_every_call(self, monkeypatch):
        current = {"timeout_s": 10}
        monkeypatch.setattr(pdf_conversion, "get_value", lambda *keys, default=None: current.get(keys[-1], default))

        assert pdf_conversion.settings().timeout_s == 10
        current["timeout_s"] = 45
        assert pdf_conversion.settings().timeout_s == 45

    def test_a_bad_value_falls_back_to_the_default(self, monkeypatch):
        values = {"timeout_s": "soon", "max_pending_per_user": -2, "max_input_bytes": True}
        monkeypatch.setattr(pdf_conversion, "get_value", lambda *keys, default=None: values.get(keys[-1], default))

        cfg = pdf_conversion.settings()

        assert cfg.timeout_s == 120
        assert cfg.max_pending_per_user == 3
        assert cfg.max_input_bytes == 48 * 1024 * 1024

    def test_enabled_follows_the_switch(self, monkeypatch):
        monkeypatch.setattr(pdf_conversion, "switch_value", lambda name: False)

        assert pdf_conversion.settings().enabled is False

    def test_the_keys_are_declared_in_the_admin_panel(self):
        from app.api.admin import _KNOWN_FIELDS

        fields = _KNOWN_FIELDS["chat"]["pdf_conversion"]["fields"]
        assert set(fields) == {"max_input_bytes", "timeout_s", "max_output_bytes", "max_pending_per_user"}


def test_the_idempotency_key_names_the_exact_file_version():
    assert pdf_conversion.idempotency_key(UPLOAD_ID, 10, 99) == f"chat-pdf:{UPLOAD_ID}:10:99"


def test_the_upload_id_is_read_from_the_by_id_layout_only(objects_dir, tmp_path):
    assert pdf_conversion.upload_id_for(objects_dir / "a.doc") == UPLOAD_ID
    assert pdf_conversion.upload_id_for(tmp_path / "uploads" / "a.doc") is None


class TestSourceChecks:
    def test_a_markup_bomb_is_refused(self, objects_dir, monkeypatch):
        monkeypatch.setattr(convert, "_OOXML_MAX_MARKUP_BYTES", 10)
        entry = _docx(objects_dir, markup=b"<w:document>" + b"a" * 100 + b"</w:document>")

        refusal = pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings())

        assert refusal == ("refused", "markup_too_large")

    def test_a_potx_is_checked_like_a_pptx(self, objects_dir, monkeypatch):
        monkeypatch.setattr(convert, "_OOXML_MAX_MARKUP_BYTES", 10)
        entry = _docx(objects_dir, name="template.potx", markup=b"<p:presentation>" + b"a" * 100)

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) == (
            "refused",
            "markup_too_large",
        )

    def test_a_docx_that_is_not_an_archive_is_refused(self, objects_dir):
        entry = _entry(objects_dir, "fake.docx", b"not a zip")

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) == (
            "refused",
            "invalid_archive",
        )

    @pytest.mark.parametrize("name", ["scan.doc", "scan.ppt", "scan.rtf", "scan.odt", "scan.odp"])
    def test_random_bytes_in_a_legacy_format_are_refused(self, tmp_path, name):
        path = tmp_path / name
        path.write_bytes(bytes(range(256)) * 16)

        assert pdf_conversion.check_source(path, name, pdf_conversion.settings()) == ("refused", "invalid_format")

    @pytest.mark.parametrize(
        "name,payload",
        [
            ("a.doc", bytes.fromhex("d0cf11e0a1b11ae1") + b"x" * 64),
            ("a.doc", b"{\\rtf1 hello}"),
            ("a.doc", b"<html><body>hi</body></html>"),
            ("a.ppt", bytes.fromhex("d0cf11e0a1b11ae1") + b"x" * 64),
            ("a.rtf", b"\xef\xbb\xbf{\\rtf1 hello}"),
            ("a.odt", b"PK\x03\x04" + b"x" * 64),
        ],
    )
    def test_a_recognised_legacy_header_passes(self, tmp_path, name, payload):
        path = tmp_path / name
        path.write_bytes(payload)

        assert pdf_conversion.check_source(path, name, pdf_conversion.settings()) is None

    def test_a_header_after_long_leading_whitespace_still_passes(self, tmp_path):
        path = tmp_path / "padded.doc"
        path.write_bytes(b" " * 200 + b"\r\n" * 20 + b"<html><body>hi</body></html>")

        assert pdf_conversion.check_source(path, "padded.doc", pdf_conversion.settings()) is None

    def test_a_clean_document_passes(self, objects_dir):
        entry = _docx(objects_dir)

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) is None

    def test_a_legacy_binary_is_not_markup_checked(self, objects_dir):
        entry = _entry(objects_dir, "old.doc", bytes.fromhex("d0cf11e0a1b11ae1") + b"binary")

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) is None

    def test_an_oversized_input_is_refused(self, objects_dir, monkeypatch):
        entry = _entry(objects_dir, "old.doc", b"x" * 100)
        cfg = pdf_conversion.PdfConversionSettings(True, 50, 120, 1000, 3)

        assert pdf_conversion.check_source(entry.path, entry.name, cfg) == ("refused", "input_too_large")


class TestResolve:
    def test_a_fresh_document_is_recorded_and_enqueued_with_its_idempotency_key(self, objects_dir, repos):
        entry = _docx(objects_dir)

        outcome = UploadConversions(OWNER, "chat-1").resolve(entry)

        assert outcome.kind == "pending"
        assert repos.conversions.rows[UPLOAD_ID]["status"] == "pending"
        ((kind, payload, key),) = repos.jobs.enqueued
        assert kind == "chat-upload-pdf-convert"
        assert payload == {"upload_id": UPLOAD_ID, "owner_email": OWNER, "chat_id": "chat-1"}
        assert key == f"chat-pdf:{UPLOAD_ID}:{entry.size}:{entry.mtime_ns}"

    def test_a_markup_bomb_is_refused_before_anything_is_enqueued(self, objects_dir, repos, monkeypatch):
        monkeypatch.setattr(convert, "_OOXML_MAX_MARKUP_BYTES", 10)
        entry = _docx(objects_dir, markup=b"<w:document>" + b"a" * 100)

        outcome = UploadConversions(OWNER, "chat-1").resolve(entry)

        assert outcome.kind == "blocked"
        assert repos.conversions.rows[UPLOAD_ID]["status"] == "refused"
        assert repos.jobs.enqueued == []

    def test_a_missing_soffice_is_unavailable_and_enqueues_nothing(self, objects_dir, repos, monkeypatch):
        monkeypatch.setattr(pdf_conversion, "soffice_available", lambda: False)
        entry = _docx(objects_dir)

        outcome = UploadConversions(OWNER, "chat-1").resolve(entry)

        assert outcome.kind == "blocked"
        assert repos.conversions.rows[UPLOAD_ID]["status"] == "unavailable"
        assert repos.conversions.rows[UPLOAD_ID]["error_class"] == "soffice_missing"
        assert repos.jobs.enqueued == []

    def test_an_unavailable_conversion_is_retried_once_soffice_appears(self, objects_dir, repos, monkeypatch):
        monkeypatch.setattr(pdf_conversion, "soffice_available", lambda: False)
        entry = _docx(objects_dir)
        conversions = UploadConversions(OWNER, "chat-1")
        conversions.resolve(entry)
        monkeypatch.setattr(pdf_conversion, "soffice_available", lambda: True)

        assert conversions.resolve(entry).kind == "pending"
        assert len(repos.jobs.enqueued) == 1

    def test_the_per_user_cap_defers_without_recording(self, objects_dir, repos):
        repos.conversions.pending_total = 3
        entry = _docx(objects_dir)

        outcome = UploadConversions(OWNER, "chat-1").resolve(entry)

        assert outcome.kind == "deferred"
        assert repos.conversions.rows == {}
        assert repos.jobs.enqueued == []

    def test_a_disabled_feature_changes_nothing(self, objects_dir, repos, monkeypatch):
        monkeypatch.setattr(pdf_conversion, "switch_value", lambda name: False)

        assert UploadConversions(OWNER, "chat-1").resolve(_docx(objects_dir)).kind == "unsupported"
        assert repos.conversions.rows == {}

    def test_a_legacy_flat_upload_is_unsupported(self, tmp_path, repos):
        flat = tmp_path / "uploads"
        flat.mkdir()

        assert UploadConversions(OWNER, "chat-1").resolve(_docx(flat)).kind == "unsupported"

    def test_a_pending_row_without_a_live_job_fails_instead_of_waiting_forever(self, objects_dir, repos):
        entry = _docx(objects_dir)
        repos.conversions.start(upload_id=UPLOAD_ID, owner_email=OWNER, chat_id="chat-1")

        outcome = UploadConversions(OWNER, "chat-1").resolve(entry)

        assert outcome.kind == "blocked"
        assert repos.conversions.rows[UPLOAD_ID]["status"] == "failed"
        assert repos.conversions.rows[UPLOAD_ID]["error_class"] == "job_lost"
        assert repos.jobs.enqueued == []

    def test_the_status_listing_settles_a_pending_row_whose_job_is_gone(self, objects_dir, repos):
        repos.conversions.start(upload_id=UPLOAD_ID, owner_email=OWNER, chat_id="chat-1")

        statuses = pdf_conversion.conversion_statuses(OWNER, [UPLOAD_ID])

        assert statuses == {UPLOAD_ID: "failed"}
        assert repos.conversions.rows[UPLOAD_ID]["error_class"] == "job_lost"

    def test_a_row_finished_by_the_worker_meanwhile_is_not_marked_lost(self, objects_dir, repos):
        repos.conversions.start(upload_id=UPLOAD_ID, owner_email=OWNER, chat_id="chat-1")
        stale = dict(repos.conversions.rows[UPLOAD_ID])
        repos.conversions.finish(UPLOAD_ID, "ready", derived_name="report.docx.pdf")

        assert pdf_conversion.reconcile_row(repos.conversions, OWNER, stale) is False
        assert repos.conversions.rows[UPLOAD_ID]["status"] == "ready"
        assert repos.conversions.rows[UPLOAD_ID]["derived_name"] == "report.docx.pdf"

    def test_the_status_listing_leaves_a_pending_row_with_a_live_job(self, objects_dir, repos):
        entry = _docx(objects_dir)
        repos.conversions.start(upload_id=UPLOAD_ID, owner_email=OWNER, chat_id="chat-1")
        repos.jobs.live.add(f"chat-pdf:{UPLOAD_ID}:{entry.size}:{entry.mtime_ns}")

        assert pdf_conversion.conversion_statuses(OWNER, [UPLOAD_ID]) == {UPLOAD_ID: "pending"}

    def test_a_pending_row_with_a_live_job_keeps_waiting(self, objects_dir, repos):
        entry = _docx(objects_dir)
        repos.conversions.start(upload_id=UPLOAD_ID, owner_email=OWNER, chat_id="chat-1")
        repos.jobs.live.add(f"chat-pdf:{UPLOAD_ID}:{entry.size}:{entry.mtime_ns}")

        assert UploadConversions(OWNER, "chat-1").resolve(entry).kind == "pending"
        assert repos.conversions.rows[UPLOAD_ID]["status"] == "pending"

    def test_an_abandoned_pending_row_frees_its_slot_for_a_new_upload(self, objects_dir, repos):
        other = "cup_fedcba9876543210"
        repos.conversions.start(upload_id=other, owner_email=OWNER, chat_id="chat-1")
        repos.conversions.pending_total = 2

        outcome = UploadConversions(OWNER, "chat-1").resolve(_docx(objects_dir))

        assert repos.conversions.rows[other]["status"] == "failed"
        assert outcome.kind == "pending"

    def test_a_pending_row_is_re_enqueued_idempotently(self, objects_dir, repos):
        entry = _docx(objects_dir)
        conversions = UploadConversions(OWNER, "chat-1")
        conversions.resolve(entry)
        conversions.resolve(entry)

        keys = {key for _, _, key in repos.jobs.enqueued}
        assert len(repos.jobs.enqueued) == 2 and len(keys) == 1

    def test_a_ready_row_returns_the_derived_pdf(self, objects_dir, repos):
        entry = _docx(objects_dir)
        derived = _entry(objects_dir, "report.docx.pdf")
        repos.conversions.start(upload_id=UPLOAD_ID, owner_email=OWNER, chat_id="chat-1")
        repos.conversions.finish(UPLOAD_ID, "ready", derived_name="report.docx.pdf")

        outcome = UploadConversions(OWNER, "chat-1").resolve(entry)

        assert outcome.kind == "ready"
        assert outcome.derived.path == derived.path

    def test_a_ready_row_whose_pdf_vanished_converts_again(self, objects_dir, repos):
        entry = _docx(objects_dir)
        repos.conversions.start(upload_id=UPLOAD_ID, owner_email=OWNER, chat_id="chat-1")
        repos.conversions.finish(UPLOAD_ID, "ready", derived_name="report.docx.pdf")

        assert UploadConversions(OWNER, "chat-1").resolve(entry).kind == "pending"
        assert len(repos.jobs.enqueued) == 1

    def test_a_failed_row_stays_failed(self, objects_dir, repos):
        entry = _docx(objects_dir)
        repos.conversions.start(upload_id=UPLOAD_ID, owner_email=OWNER, chat_id="chat-1")
        repos.conversions.finish(UPLOAD_ID, "failed", error_class="timeout")

        assert UploadConversions(OWNER, "chat-1").resolve(entry).kind == "blocked"
        assert repos.jobs.enqueued == []

    def test_a_postgres_only_backend_failure_degrades_to_unsupported(self, objects_dir, monkeypatch):
        from src import repositories
        from src.repository_errors import RequiresPostgresBackend

        def _raise():
            raise RequiresPostgresBackend("chat_upload_conversions")

        monkeypatch.setattr(repositories, "chat_upload_conversions_repo", _raise)

        assert UploadConversions(OWNER, "chat-1").resolve(_docx(objects_dir)).kind == "unsupported"


class TestJobHandler:
    @pytest.fixture
    def job(self, objects_dir, repos, monkeypatch):
        from app.worker import kinds_chat_pdf_convert as module

        entry = _docx(objects_dir)
        upload = {"id": UPLOAD_ID, "owner_email": OWNER, "filename": entry.name, "storage": "by_id"}
        uploads = SimpleNamespace(get=lambda upload_id: upload if upload_id == UPLOAD_ID else None)
        monkeypatch.setattr(module, "chat_upload_conversions_repo", lambda: repos.conversions)
        monkeypatch.setattr(module, "chat_uploads_repo", lambda: uploads)
        monkeypatch.setattr(module, "contained_upload_path", lambda email, row: entry.path)
        monkeypatch.setattr(module, "user_uploads_dir", lambda email: objects_dir.parent.parent)
        repos.conversions.start(upload_id=UPLOAD_ID, owner_email=OWNER, chat_id="chat-1")
        outdir = objects_dir.parent / "converted"
        outdir.mkdir()

        def _fake_convert(path, filename, *, timeout=None, isolate_network=False, wait_for_lock=True):
            result = outdir / "report.pdf"
            result.write_bytes(b"%PDF-1.4 fake")
            return result

        monkeypatch.setattr(module, "convert_office_to_pdf", _fake_convert)
        return SimpleNamespace(module=module, entry=entry, repos=repos, outdir=outdir, objects_dir=objects_dir)

    def _payload(self):
        return {"upload_id": UPLOAD_ID, "owner_email": OWNER, "chat_id": "chat-1"}

    def test_a_conversion_writes_the_pdf_beside_the_original(self, job):
        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert result["status"] == "ready"
        assert (job.objects_dir / "report.docx.pdf").read_bytes() == b"%PDF-1.4 fake"
        assert job.entry.path.exists()
        row = job.repos.conversions.rows[UPLOAD_ID]
        assert row["status"] == "ready" and row["derived_name"] == "report.docx.pdf"
        assert not job.outdir.exists()
        assert not list(job.objects_dir.glob(".*.part"))

    def test_the_configured_timeout_reaches_the_converter(self, job, monkeypatch):
        seen = {}

        def _fake_convert(path, filename, *, timeout=None, isolate_network=False, wait_for_lock=True):
            seen["timeout"] = timeout
            result = job.outdir / "report.pdf"
            result.write_bytes(b"%PDF")
            return result

        monkeypatch.setattr(job.module, "convert_office_to_pdf", _fake_convert)
        monkeypatch.setattr(
            pdf_conversion, "get_value", lambda *keys, default=None: 7 if keys[-1] == "timeout_s" else default
        )

        job.module.run_chat_upload_pdf_convert(self._payload())

        assert seen["timeout"] == 7

    def test_the_converter_runs_without_network(self, job, monkeypatch):
        seen = {}

        def _fake_convert(path, filename, *, timeout=None, isolate_network=False, wait_for_lock=True):
            seen["isolate_network"] = isolate_network
            result = job.outdir / "report.pdf"
            result.write_bytes(b"%PDF")
            return result

        monkeypatch.setattr(job.module, "convert_office_to_pdf", _fake_convert)

        job.module.run_chat_upload_pdf_convert(self._payload())

        assert seen == {"isolate_network": True}

    def test_a_converter_failure_is_recorded_not_raised(self, job, monkeypatch):
        def _boom(path, filename, *, timeout=None, isolate_network=False, wait_for_lock=True):
            raise convert.ConversionError(filename, "too slow", error_class=convert.ERROR_CLASS_TIMEOUT)

        monkeypatch.setattr(job.module, "convert_office_to_pdf", _boom)

        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert result["status"] == "failed" and result["error_class"] == "timeout"
        assert job.repos.conversions.rows[UPLOAD_ID]["status"] == "failed"
        assert not (job.objects_dir / "report.docx.pdf").exists()

    def test_an_oversized_output_is_not_kept(self, job, monkeypatch):
        monkeypatch.setattr(
            pdf_conversion, "get_value", lambda *keys, default=None: 4 if keys[-1] == "max_output_bytes" else default
        )

        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert result["error_class"] == "output_too_large"
        assert not (job.objects_dir / "report.docx.pdf").exists()

    def test_a_bomb_is_refused_before_soffice_runs(self, job, monkeypatch):
        monkeypatch.setattr(convert, "_OOXML_MAX_MARKUP_BYTES", 5)
        monkeypatch.setattr(
            job.module, "convert_office_to_pdf", lambda *a, **k: pytest.fail("soffice must not run on a bomb")
        )

        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert result["status"] == "refused"

    def test_an_upload_directory_swapped_for_a_symlink_during_conversion_is_not_written_through(
        self, job, monkeypatch, tmp_path
    ):
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        answers = iter([job.entry.path, elsewhere / "report.docx"])
        monkeypatch.setattr(job.module, "contained_upload_path", lambda email, row: next(answers))

        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert result["error_class"] == "store_failed"
        assert list(elsewhere.iterdir()) == []

    def test_an_upload_directory_moved_out_of_the_upload_tree_is_not_written_to(self, job, monkeypatch, tmp_path):
        monkeypatch.setattr(job.module, "user_uploads_dir", lambda email: tmp_path / "somewhere-else")

        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert result["error_class"] == "store_failed"
        assert not (job.objects_dir / "report.docx.pdf").exists()

    def test_a_symlinked_upload_directory_is_refused_by_the_write_itself(self, job, monkeypatch, tmp_path):
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "report.docx").write_bytes(job.entry.path.read_bytes())
        link = tmp_path / "link"
        link.symlink_to(elsewhere, target_is_directory=True)
        monkeypatch.setattr(job.module, "contained_upload_path", lambda email, row: link / "report.docx")

        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert result["error_class"] == "store_failed"
        assert [p.name for p in elsewhere.iterdir()] == ["report.docx"]

    def test_a_late_worker_does_not_revive_a_row_already_declared_lost(self, job, monkeypatch):
        original = job.module.convert_office_to_pdf

        def _convert_then_lose(path, filename, *, timeout=None, isolate_network=False, wait_for_lock=True):
            result = original(path, filename, timeout=timeout)
            job.repos.conversions.fail_if_pending(UPLOAD_ID, "job_lost")
            return result

        monkeypatch.setattr(job.module, "convert_office_to_pdf", _convert_then_lose)

        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert result["status"] == "skipped"
        assert job.repos.conversions.rows[UPLOAD_ID]["status"] == "failed"
        assert not (job.objects_dir / "report.docx.pdf").exists()

    def test_a_rejected_completion_never_deletes_a_pdf_it_does_not_own(self, job, monkeypatch):
        real_install = job.module._install_derived

        def _install_then_lose(converted, parent, name, root):
            real_install(converted, parent, name, root)
            job.repos.conversions.fail_if_pending(UPLOAD_ID, "job_lost")

        monkeypatch.setattr(job.module, "_install_derived", _install_then_lose)

        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert result["status"] == "superseded"
        assert job.repos.conversions.rows[UPLOAD_ID]["status"] == "failed"
        assert (job.objects_dir / "report.docx.pdf").exists()

    def test_a_rejected_completion_leaves_the_winning_workers_pdf_untouched(self, job, monkeypatch):
        real_install = job.module._install_derived

        def _install_then_lose_to_a_winner(converted, parent, name, root):
            real_install(converted, parent, name, root)
            (parent / name).write_bytes(b"%PDF-winner")
            job.repos.conversions.fail_if_pending(UPLOAD_ID, "job_lost")

        monkeypatch.setattr(job.module, "_install_derived", _install_then_lose_to_a_winner)

        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert result["status"] == "superseded"
        assert (job.objects_dir / "report.docx.pdf").read_bytes() == b"%PDF-winner"

    def test_a_missing_soffice_is_unavailable(self, job, monkeypatch):
        monkeypatch.setattr(pdf_conversion, "soffice_available", lambda: False)

        assert job.module.run_chat_upload_pdf_convert(self._payload())["status"] == "unavailable"

    def test_the_worker_marks_a_blocked_format_unavailable_and_converts_nothing(self, job, monkeypatch):
        monkeypatch.setattr(pdf_conversion, "network_isolation_available", lambda: False)
        monkeypatch.setattr(pdf_conversion, "is_scanned_for_external_references", lambda path, filename: False)
        converted = []
        monkeypatch.setattr(
            job.module, "convert_office_to_pdf", lambda *args, **kwargs: converted.append(args) or job.outdir
        )

        result = job.module.run_chat_upload_pdf_convert(
            {"upload_id": UPLOAD_ID, "owner_email": OWNER, "chat_id": "chat-1"}
        )

        assert result["status"] == "unavailable"
        row = job.repos.conversions.rows[UPLOAD_ID]
        assert row["status"] == "unavailable"
        assert row["error_class"] == "network_isolation_unavailable"
        assert converted == []

    def test_the_worker_still_converts_a_scanned_format(self, job, monkeypatch):
        monkeypatch.setattr(pdf_conversion, "network_isolation_available", lambda: False)
        result = job.module.run_chat_upload_pdf_convert(
            {"upload_id": UPLOAD_ID, "owner_email": OWNER, "chat_id": "chat-1"}
        )

        assert result["status"] == "ready"

    def test_a_busy_libreoffice_hands_the_job_back_instead_of_holding_the_slot(self, job, monkeypatch):
        from app.worker.registry import Deferred

        def _busy(path, filename, *, timeout=None, isolate_network=False, wait_for_lock=True):
            assert wait_for_lock is False
            raise convert.ConversionBusy(filename, "busy")

        monkeypatch.setattr(job.module, "convert_office_to_pdf", _busy)

        result = job.module.run_chat_upload_pdf_convert(self._payload())

        assert isinstance(result, Deferred)
        assert job.repos.conversions.rows[UPLOAD_ID]["status"] == "pending"

    def test_the_configured_timeout_is_capped(self, monkeypatch):
        monkeypatch.setattr(
            pdf_conversion, "get_value", lambda *keys, default=None: 3600 if keys[-1] == "timeout_s" else default
        )

        assert pdf_conversion.settings().timeout_s == pdf_conversion.MAX_TIMEOUT_S

    def test_two_attempts_never_publish_each_others_partial_file(self, tmp_path):
        from app.worker import kinds_chat_pdf_convert as module

        parent = tmp_path / "uploads"
        parent.mkdir()
        first_source = tmp_path / "first.pdf"
        first_source.write_bytes(b"%PDF-first" + b"x" * 4096)
        second_source = tmp_path / "second.pdf"
        second_source.write_bytes(b"%PDF-second" + b"y" * 4096)
        published_during_first = {}
        real_copy = shutil.copyfileobj
        calls = {"n": 0}

        def _copy_then_interleave(src, dst, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                module._install_derived(second_source, parent, "report.docx.pdf", tmp_path)
                published_during_first["content"] = (parent / "report.docx.pdf").read_bytes()
                src.seek(0)
            return real_copy(src, dst, *args, **kwargs)

        original = module.shutil.copyfileobj
        module.shutil.copyfileobj = _copy_then_interleave
        try:
            module._install_derived(first_source, parent, "report.docx.pdf", tmp_path)
        finally:
            module.shutil.copyfileobj = original

        assert published_during_first["content"].startswith(b"%PDF-second")
        assert (parent / "report.docx.pdf").read_bytes() == first_source.read_bytes()
        assert not list(parent.glob(".*.part"))

    def test_a_row_that_is_not_pending_is_skipped(self, job):
        job.repos.conversions.finish(UPLOAD_ID, "failed", error_class="timeout")

        assert job.module.run_chat_upload_pdf_convert(self._payload())["status"] == "skipped"

    def test_another_owners_payload_is_skipped(self, job):
        payload = {**self._payload(), "owner_email": "mallory@example.com"}

        assert job.module.run_chat_upload_pdf_convert(payload)["status"] == "skipped"

    def test_the_job_kind_is_registered_on_the_light_lane(self):
        from app.worker.kinds import LIGHT_LANE, register_all_kinds
        from app.worker.registry import JOB_KINDS

        register_all_kinds()

        assert JOB_KINDS["chat-upload-pdf-convert"].lane == LIGHT_LANE


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is not installed")
def test_a_real_conversion_produces_a_pdf(objects_dir):
    docx = pytest.importorskip("docx")
    path = objects_dir / "real.docx"
    document = docx.Document()
    document.add_paragraph("Quarterly revenue grew twelve percent")
    document.save(path)

    converted = convert.convert_office_to_pdf(path, "real.docx", timeout=120)
    try:
        assert converted.read_bytes().startswith(b"%PDF")
    finally:
        shutil.rmtree(converted.parent, ignore_errors=True)


def _docx_with_relationship(directory: Path, name: str, relationship_type: str, target_mode: str | None) -> UploadEntry:
    mode = f' TargetMode="{target_mode}"' if target_mode else ""
    relationships = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{relationship_type}" '
        f'Target="http://127.0.0.1:8765/probe.png"{mode}/>'
        "</Relationships>"
    )
    path = directory / name
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", b"<w:document/>")
        archive.writestr("word/_rels/document.xml.rels", relationships)
    stat = path.stat()
    return UploadEntry(name=name, path=path, size=stat.st_size, mtime_ns=stat.st_mtime_ns, inode=stat.st_ino)


class TestExternalReferences:
    @pytest.mark.parametrize("relationship_type", ["image", "oleObject", "attachedTemplate", "subDocument"])
    def test_a_document_linking_a_fetched_external_resource_is_refused(self, objects_dir, relationship_type):
        entry = _docx_with_relationship(objects_dir, "linked.docx", relationship_type, "External")

        refusal = pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings())

        assert refusal == ("refused", "external_references")

    def test_an_external_hyperlink_is_allowed_because_nothing_fetches_it(self, objects_dir):
        entry = _docx_with_relationship(objects_dir, "links.docx", "hyperlink", "External")

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) is None

    def test_an_internal_relationship_is_allowed(self, objects_dir):
        entry = _docx_with_relationship(objects_dir, "inside.docx", "image", None)

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) is None

    def test_a_pptx_is_checked_like_a_docx(self, objects_dir):
        entry = _docx_with_relationship(objects_dir, "deck.pptx", "image", "External")

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) == (
            "refused",
            "external_references",
        )

    def test_a_legacy_format_is_not_parsed_as_an_archive(self, objects_dir):
        entry = _entry(objects_dir, "old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"x" * 64)

        convert.refuse_external_references(entry.path, entry.name)

    def test_oversized_relationship_parts_are_refused(self, objects_dir, monkeypatch):
        monkeypatch.setattr(convert, "_RELATIONSHIPS_MEMBER_MAX_BYTES", 10)
        entry = _docx_with_relationship(objects_dir, "big.docx", "hyperlink", "External")

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) == (
            "refused",
            "external_references",
        )


class TestNetworkIsolation:
    @pytest.fixture
    def argv_seen(self, monkeypatch, tmp_path):
        import subprocess

        seen = []

        def _run(argv, **kwargs):
            seen.append(list(argv))
            outdir = Path(argv[argv.index("--outdir") + 1])
            (outdir / "doc.pdf").write_bytes(b"%PDF")
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")

        monkeypatch.setattr(convert.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
        monkeypatch.setattr(convert.subprocess, "run", _run)
        source = tmp_path / "doc.docx"
        source.write_bytes(b"PK")
        return SimpleNamespace(seen=seen, source=source)

    def _convert(self, argv_seen, **kwargs):
        result = convert.convert_office_to_pdf(argv_seen.source, "doc.docx", **kwargs)
        shutil.rmtree(result.parent, ignore_errors=True)
        return argv_seen.seen[-1]

    def test_the_converter_runs_without_network_when_asked_and_available(self, argv_seen, monkeypatch):
        monkeypatch.setattr(convert, "_network_isolation_probe", [True])

        argv = self._convert(argv_seen, isolate_network=True)

        assert argv[:3] == ["unshare", "-rn", "--"]
        assert argv[3] == "soffice"

    def test_the_converter_is_not_wrapped_unless_asked(self, argv_seen, monkeypatch):
        monkeypatch.setattr(convert, "_network_isolation_probe", [True])

        assert self._convert(argv_seen)[0] == "soffice"

    def test_the_converter_still_runs_where_isolation_is_unavailable(self, argv_seen, monkeypatch):
        monkeypatch.setattr(convert, "_network_isolation_probe", [False])

        assert self._convert(argv_seen, isolate_network=True)[0] == "soffice"

    def test_the_probe_is_made_once_and_remembered(self, monkeypatch):
        import subprocess

        calls = []

        def _run(argv, **kwargs):
            calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")

        monkeypatch.setattr(convert, "_network_isolation_probe", [])
        monkeypatch.setattr(convert.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
        monkeypatch.setattr(convert.subprocess, "run", _run)

        assert convert.network_isolation_available() is True
        assert convert.network_isolation_available() is True
        assert calls == [["unshare", "-rn", "--", "true"]]

    def test_a_host_without_unshare_reports_isolation_unavailable(self, monkeypatch):
        monkeypatch.setattr(convert, "_network_isolation_probe", [])
        monkeypatch.setattr(convert.shutil, "which", lambda cmd: None)

        assert convert.network_isolation_available() is False


class TestWithoutNetworkIsolation:
    @pytest.fixture(autouse=True)
    def _no_isolation(self, monkeypatch):
        monkeypatch.setattr(pdf_conversion, "network_isolation_available", lambda: False)

    @pytest.mark.parametrize(
        ("name", "payload"),
        [
            ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"x" * 64),
            ("old.ppt", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"x" * 64),
            ("old.rtf", b"{\\rtf1\\ansi hello}"),
            ("old.odt", b"PK\x03\x04" + b"x" * 64),
            ("old.odp", b"PK\x03\x04" + b"x" * 64),
        ],
    )
    def test_admission_does_not_decide_about_isolation(self, objects_dir, name, payload):
        entry = _entry(objects_dir, name, payload)

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) is None
        assert pdf_conversion.isolation_blocks(entry.path, entry.name) is True

    @pytest.mark.parametrize("name", ["report.docx", "deck.pptx", "template.potx"])
    def test_scanned_formats_are_never_blocked_by_isolation(self, objects_dir, name):
        entry = _docx(objects_dir, name=name)

        assert pdf_conversion.isolation_blocks(entry.path, entry.name) is False

    def test_an_opendocument_package_named_docx_is_not_covered_by_the_scan(self, objects_dir):
        path = objects_dir / "sneaky.docx"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("mimetype", "application/vnd.oasis.opendocument.text")
            archive.writestr("content.xml", "<office:document-content/>")

        assert pdf_conversion.isolation_blocks(path, path.name) is True

    def test_an_ooxml_package_named_doc_is_not_covered_by_the_scan(self, objects_dir):
        entry = _docx(objects_dir, name="sneaky.doc")

        assert pdf_conversion.isolation_blocks(entry.path, entry.name) is True

    def test_a_legacy_upload_is_enqueued_so_a_capable_worker_can_take_it(self, objects_dir, repos):
        entry = _entry(objects_dir, "old.rtf", b"{\\rtf1\\ansi hello}")

        outcome = UploadConversions(OWNER, "chat-1").resolve(entry)

        assert outcome.kind == "pending"
        assert len(repos.jobs.enqueued) == 1

    def test_a_scanned_format_with_an_external_link_is_still_refused_for_the_link(self, objects_dir):
        entry = _docx_with_relationship(objects_dir, "linked.docx", "image", "External")

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) == (
            "refused",
            "external_references",
        )

    def _unavailable_row(self, repos, entry, minutes_ago):
        repos.conversions.rows[UPLOAD_ID] = {
            "upload_id": UPLOAD_ID,
            "owner_email": OWNER,
            "chat_id": "chat-1",
            "status": "unavailable",
            "error_class": "network_isolation_unavailable",
            "derived_name": None,
            "updated_at": datetime.now(UTC) - timedelta(minutes=minutes_ago),
        }

    def test_a_recent_isolation_outcome_is_not_retried_yet(self, objects_dir, repos):
        entry = _docx(objects_dir)
        self._unavailable_row(repos, entry, minutes_ago=1)

        assert UploadConversions(OWNER, "chat-1").resolve(entry).kind == "blocked"
        assert repos.jobs.enqueued == []

    def test_an_old_isolation_outcome_is_retried_so_a_changed_host_takes_effect(self, objects_dir, repos):
        entry = _docx(objects_dir)
        self._unavailable_row(repos, entry, minutes_ago=11)

        assert UploadConversions(OWNER, "chat-1").resolve(entry).kind == "pending"
        assert len(repos.jobs.enqueued) == 1

    def test_a_retry_never_goes_past_the_per_user_cap(self, objects_dir, repos):
        entry = _docx(objects_dir)
        self._unavailable_row(repos, entry, minutes_ago=11)
        repos.conversions.pending_total = 3

        outcome = UploadConversions(OWNER, "chat-1").resolve(entry)

        assert outcome.kind == "deferred"
        assert repos.conversions.rows[UPLOAD_ID]["status"] == "unavailable"
        assert repos.jobs.enqueued == []

    def test_a_retry_frees_the_slot_of_an_abandoned_conversion_first(self, objects_dir, repos):
        entry = _docx(objects_dir)
        self._unavailable_row(repos, entry, minutes_ago=11)
        other = "cup_fedcba9876543210"
        repos.conversions.start(upload_id=other, owner_email=OWNER, chat_id="chat-1")
        repos.conversions.pending_total = 2

        outcome = UploadConversions(OWNER, "chat-1").resolve(entry)

        assert repos.conversions.rows[other]["status"] == "failed"
        assert outcome.kind == "pending"

    def test_a_missing_pdf_is_regenerated_only_inside_the_cap(self, objects_dir, repos):
        entry = _docx(objects_dir)
        repos.conversions.rows[UPLOAD_ID] = {
            "upload_id": UPLOAD_ID,
            "owner_email": OWNER,
            "chat_id": "chat-1",
            "status": "ready",
            "error_class": None,
            "derived_name": "report.docx.pdf",
            "updated_at": datetime.now(UTC) - timedelta(minutes=11),
        }
        repos.conversions.pending_total = 3

        assert UploadConversions(OWNER, "chat-1").resolve(entry).kind == "deferred"
        assert repos.conversions.rows[UPLOAD_ID]["status"] == "ready"

    def test_a_retry_is_due_for_an_old_isolation_outcome_only(self, objects_dir, repos):
        entry = _docx(objects_dir)
        conversions = UploadConversions(OWNER, "chat-1")
        self._unavailable_row(repos, entry, minutes_ago=1)
        assert conversions.retry_due(entry) is False
        self._unavailable_row(repos, entry, minutes_ago=11)
        assert conversions.retry_due(entry) is True

    def test_a_retry_is_due_for_a_missing_soffice_once_it_appears(self, objects_dir, repos, monkeypatch):
        entry = _docx(objects_dir)
        self._unavailable_row(repos, entry, minutes_ago=1)
        repos.conversions.rows[UPLOAD_ID]["error_class"] = "soffice_missing"
        conversions = UploadConversions(OWNER, "chat-1")
        monkeypatch.setattr(pdf_conversion, "soffice_available", lambda: False)
        assert conversions.retry_due(entry) is False
        monkeypatch.setattr(pdf_conversion, "soffice_available", lambda: True)
        assert conversions.retry_due(entry) is True

    def test_no_retry_is_due_without_an_unavailable_row(self, objects_dir, repos):
        entry = _docx(objects_dir)
        conversions = UploadConversions(OWNER, "chat-1")
        assert conversions.retry_due(entry) is False
        repos.conversions.start(upload_id=UPLOAD_ID, owner_email=OWNER, chat_id="chat-1")
        assert conversions.retry_due(entry) is False

    def test_a_missing_soffice_is_reported_as_unavailable_before_anything_else(self, objects_dir, repos, monkeypatch):
        monkeypatch.setattr(pdf_conversion, "soffice_available", lambda: False)
        entry = _entry(objects_dir, "old.rtf", b"{\\rtf1\\ansi hello}")

        outcome = UploadConversions(OWNER, "chat-1").resolve(entry)

        assert outcome.kind == "blocked"
        assert repos.conversions.rows[UPLOAD_ID]["status"] == "unavailable"
        assert repos.conversions.rows[UPLOAD_ID]["error_class"] == "soffice_missing"


class TestArchivesOfAnyExtension:
    def _zip_with_markup(self, directory, name, markup_bytes):
        path = directory / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("content.xml", b"<a>" + b"a" * markup_bytes + b"</a>")
        return path

    @pytest.mark.parametrize("name", ["bomb.odt", "bomb.odp", "bomb.doc", "bomb.ppt"])
    def test_an_archive_that_expands_past_the_limit_is_refused_whatever_its_extension(
        self, objects_dir, monkeypatch, name
    ):
        monkeypatch.setattr(convert, "_OOXML_MAX_MARKUP_BYTES", 100)
        path = self._zip_with_markup(objects_dir, name, 1000)

        assert pdf_conversion.check_source(path, name, pdf_conversion.settings()) == ("refused", "markup_too_large")

    @pytest.mark.parametrize("name", ["small.odt", "small.odp", "small.doc", "small.ppt"])
    def test_a_small_archive_is_still_accepted(self, objects_dir, name):
        path = self._zip_with_markup(objects_dir, name, 10)

        assert pdf_conversion.check_source(path, name, pdf_conversion.settings()) is None

    @pytest.mark.parametrize("name", ["pictures.odt", "pictures.odp"])
    def test_embedded_pictures_are_not_counted_as_markup(self, objects_dir, monkeypatch, name):
        monkeypatch.setattr(convert, "_OOXML_MAX_MARKUP_BYTES", 100)
        path = objects_dir / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("content.xml", b"<a/>")
            archive.writestr("Pictures/photo.bmp", b"\0" * 5000)

        assert pdf_conversion.check_source(path, name, pdf_conversion.settings()) is None

    def test_an_opendocument_archive_named_docx_is_not_treated_as_scanned(self, objects_dir):
        path = objects_dir / "disguised.docx"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("mimetype", b"application/vnd.oasis.opendocument.text")
            archive.writestr("[Content_Types].xml", b"<Types/>")
            archive.writestr("content.xml", b"<a/>")

        assert convert.is_scanned_for_external_references(path, "disguised.docx") is False

    def test_a_legacy_binary_is_not_treated_as_an_archive(self, objects_dir, monkeypatch):
        monkeypatch.setattr(convert, "_OOXML_MAX_MARKUP_BYTES", 1)
        entry = _entry(objects_dir, "old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"x" * 64)

        assert pdf_conversion.check_source(entry.path, entry.name, pdf_conversion.settings()) is None
