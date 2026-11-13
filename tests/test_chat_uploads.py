"""Tests for POST /api/chat/uploads — chat workspace file upload endpoint.

TDD suite: written before the implementation. Covers:
  - Happy path: data file, image, document
  - register_as_table=true: workspace-local table registration
  - Oversize rejection (413)
  - Path-traversal rejection (400)
  - Unauthenticated rejection (401/403)
  - Invalid kind rejection (400)
  - Invalid content type rejection (415)
"""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

TEST_USER = {"id": "user_upload_tester", "email": "upload@test.com", "is_admin": False}


class _AnyChatOwnedByTestUser:
    """Stand-in for ``request.app.state.chat_repo`` — every ``chat_id`` this
    file uploads against resolves as TEST_USER's own chat, whatever id a test
    makes up (``"chat-test"``, ``"chat-1"``, ...). The chat_id-ownership RBAC
    boundary itself (a caller naming someone ELSE's chat_id) is covered by
    ``tests/test_chat_uploads_attach_endpoint.py``; this file exercises
    upload mechanics, not that boundary."""

    def get_session(self, chat_id):
        return SimpleNamespace(user_email=TEST_USER["email"], archived=False)


def _make_app(*, data_dir: Path) -> FastAPI:
    """Minimal FastAPI app with the chat uploads router."""
    from app.api.chat_uploads import require_chat_access
    from app.api.chat_uploads import router as chat_uploads_router

    app = FastAPI()
    app.include_router(chat_uploads_router)
    app.state.chat_repo = _AnyChatOwnedByTestUser()
    # The endpoint is gated by ``require_chat_access`` (ResourceType.CHAT), the
    # same gate as the rest of the chat API. Override it to a fixed test user so
    # these tests exercise the upload logic rather than the RBAC grant check
    # (which has its own coverage).
    app.dependency_overrides[require_chat_access] = lambda: TEST_USER
    return app


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    monkeypatch.setenv("DATA_DIR", str(d))
    return d


class _NoopChatUploadsRepo:
    """A working ``chat_uploads_repo()`` stand-in for this file's tests.

    The real one is Postgres-only; these tests run on the DuckDB test
    backend, where recording visibility would always raise
    ``RequiresPostgresBackend`` and — since that failure now correctly
    surfaces as a ``delivery_warning`` (#2869: it used to
    be silently swallowed) — every upload here would carry one, unrelated to
    whatever each test actually exercises. This file is about upload
    mechanics, not the PG-only visibility table; that failure path has its
    own coverage below and in ``tests/test_sandbox_uploads_visibility.py``.
    """

    def record_upload(self, *, owner_email, chat_id, filename, upload_id=None, storage="flat"):
        return None


@pytest.fixture
def client(data_dir: Path, monkeypatch) -> TestClient:
    import src.repositories as repos_module

    monkeypatch.setattr(repos_module, "chat_uploads_repo", lambda: _NoopChatUploadsRepo())
    app = _make_app(data_dir=data_dir)
    return TestClient(app)


@pytest.fixture
def unauthed_client(data_dir: Path) -> TestClient:
    """Client with no auth override — real dependency."""
    from app.api.chat_uploads import router as chat_uploads_router

    app = FastAPI()
    app.include_router(chat_uploads_router)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _reset_coordination():
    """The routing lease (``app.chat.routing.owner_of``, TEAG-213) rides the
    process-wide coordination-backend singleton — same convention as
    ``tests/test_chat_routing.py``. Reset around every test so one test's
    ``claim_session`` can never leak into another's chat_id."""
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _stored_files(data_dir: Path, name: str) -> list[Path]:
    from app.chat.workdir import _safe_email_dir

    uploads = data_dir / "users" / _safe_email_dir(TEST_USER["email"]) / "workspace" / "uploads"
    return sorted(uploads.glob(f".objects/*/{name}"))


# ---------------------------------------------------------------------------
# Happy path — data file
# ---------------------------------------------------------------------------


def test_upload_csv_data_file(client: TestClient, data_dir: Path) -> None:
    """CSV uploaded with kind=data lands under uploads/ in user workspace."""
    csv_content = b"id,name\n1,Alice\n2,Bob\n"
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("test_data.csv", io.BytesIO(csv_content), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["workspace_path"].endswith("test_data.csv")
    assert body["filename"] == "test_data.csv"
    assert body["size_bytes"] == len(csv_content)
    assert body["kind"] == "data"
    assert body.get("table_name") is None  # not registered

    # File actually exists on disk
    assert body["workspace_path"] == "uploads/test_data.csv"
    [dest] = _stored_files(data_dir, "test_data.csv")
    assert dest.read_bytes() == csv_content


def test_upload_image(client: TestClient, data_dir: Path) -> None:
    """PNG uploaded with kind=image lands in uploads/."""
    png_content = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10  # minimal fake PNG
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "image", "chat_id": "chat-test"},
        files={"file": ("chart.png", io.BytesIO(png_content), "image/png")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "image"
    assert body["filename"] == "chart.png"


def test_upload_document_pdf(client: TestClient, data_dir: Path) -> None:
    """PDF uploaded with kind=document lands in uploads/."""
    pdf_content = b"%PDF-1.4\n"
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("report.pdf", io.BytesIO(pdf_content), "application/pdf")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "document"
    assert body["filename"] == "report.pdf"


def test_upload_document_pptx(client: TestClient, data_dir: Path) -> None:
    """PPTX uploaded with kind=document lands in uploads/ (#2492).

    ``.pptx`` was missing from the ``document`` content-type allowlist even
    though it is a first-class artifact everywhere else in the product
    (``src/office_preview.py`` renders decks slide by slide, the agent
    profile prompt names ``.pptx`` as a document type) and the ingest
    pipeline already converts it (``src/ingest/convert.py``'s
    ``DOCLING_SUFFIXES``).
    """
    pptx_content = b"PK\x03\x04" + b"\x00" * 16  # minimal fake OOXML zip header
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={
            "file": (
                "deck.pptx",
                io.BytesIO(pptx_content),
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "document"
    assert body["filename"] == "deck.pptx"


@pytest.mark.parametrize("content_type", ["application/rtf", "text/rtf"])
def test_upload_document_rtf(client: TestClient, data_dir: Path, content_type: str) -> None:
    """RTF uploaded with kind=document lands in uploads/ (#2492).

    Both MIME types browsers use for ``.rtf`` (``application/rtf`` and
    ``text/rtf``) are accepted — ``src/corpus_allowlist.py`` already treats
    ``rtf`` as a tier1 (text-extractable) extension for the same reason.
    """
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("notes.rtf", io.BytesIO(b"{\\rtf1 hello}"), content_type)},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "document"
    assert body["filename"] == "notes.rtf"


# ---------------------------------------------------------------------------
# register_as_table
# ---------------------------------------------------------------------------


def test_register_as_table_csv(client: TestClient, data_dir: Path) -> None:
    """CSV + register_as_table=true creates workspace-local extract.duckdb entry."""
    csv_content = b"id,value\n1,100\n2,200\n"
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "register_as_table": "true", "table_name": "my_upload", "chat_id": "chat-test"},
        files={"file": ("sales.csv", io.BytesIO(csv_content), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["table_name"] == "my_upload"
    assert body["registration_error"] is None

    from app.chat.workdir import _safe_email_dir

    email_slug = _safe_email_dir(TEST_USER["email"])
    ws = data_dir / "users" / email_slug / "workspace"
    # extract.duckdb must exist in the workspace uploads extract area
    extract_db = ws / "uploads" / "extract.duckdb"
    assert extract_db.exists(), f"expected extract.duckdb at {extract_db}"


def test_register_as_table_auto_name(client: TestClient, data_dir: Path) -> None:
    """register_as_table=true without a table_name derives name from filename."""
    csv_content = b"x\n1\n2\n"
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "register_as_table": "true", "chat_id": "chat-test"},
        files={"file": ("my_data.csv", io.BytesIO(csv_content), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Should derive "my_data" from filename (stem, sanitized)
    assert body["table_name"] == "my_data"


def test_registered_table_is_queryable_after_rebuild(client: TestClient, data_dir: Path) -> None:
    """End-to-end: a register_as_table upload is queryable via the local
    analytics.duckdb once `agnes pull` rebuilds views — i.e. the hint's
    `agnes query "SELECT * FROM <name>"` promise actually holds in-session."""
    csv_content = b"city,pop\nPrague,1300000\nBrno,380000\n"
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "register_as_table": "true", "table_name": "cities", "chat_id": "chat-test"},
        files={"file": ("cities.csv", io.BytesIO(csv_content), "text/csv")},
    )
    assert resp.status_code == 200, resp.text

    from app.chat.workdir import _safe_email_dir
    from cli.lib.pull import _rebuild_duckdb_views

    ws = data_dir / "users" / _safe_email_dir(TEST_USER["email"]) / "workspace"
    # Rebuild the local analytics DB (no parquets pulled → the uploads extract
    # is the only source). parquet_dir intentionally does not exist.
    _rebuild_duckdb_views(ws, ws / "server" / "parquet")

    import duckdb

    analytics = ws / "user" / "duckdb" / "analytics.duckdb"
    assert analytics.exists(), f"expected analytics.duckdb at {analytics}"
    conn = duckdb.connect(str(analytics), read_only=True)
    try:
        rows = conn.execute('SELECT city, pop FROM "cities" ORDER BY pop DESC').fetchall()
    finally:
        conn.close()
    assert rows == [("Prague", 1300000), ("Brno", 380000)]


def test_register_as_table_replaces_preexisting_view(client: TestClient, data_dir: Path) -> None:
    """A pre-fix extract.duckdb may hold this name as a VIEW. Registering must
    replace it with a TABLE, not 500 with `CatalogException: ... is of type
    View, trying to replace with type Table`."""
    from app.chat.workdir import _safe_email_dir
    from src.duckdb_conn import _open_duckdb

    ws = data_dir / "users" / _safe_email_dir(TEST_USER["email"]) / "workspace"
    uploads = ws / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)
    # Seed a stale VIEW named "cities" (what the old view-based code wrote).
    seed = _open_duckdb(str(uploads / "extract.duckdb"))
    seed.execute("CREATE VIEW cities AS SELECT 1 AS x")
    seed.close()

    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "register_as_table": "true", "table_name": "cities", "chat_id": "chat-test"},
        files={"file": ("cities.csv", io.BytesIO(b"city,pop\nPrague,1300000\n"), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["table_name"] == "cities"


def test_chat_id_must_be_the_callers_own_chat(data_dir: Path, monkeypatch) -> None:
    """A ``chat_id`` naming someone ELSE's chat 404s rather than recording
    the upload against it unchecked — the same RBAC boundary the attach
    endpoint has always enforced (#2869: this endpoint
    took chat_id on faith, and only delivery's own owner-email filter
    happened to catch the mismatch downstream, not this endpoint)."""
    from app.api.chat_uploads import require_chat_access
    from app.api.chat_uploads import router as chat_uploads_router

    class _ChatOwnedBySomeoneElse:
        def get_session(self, chat_id):
            from types import SimpleNamespace

            return SimpleNamespace(user_email="someone-else@test.com", archived=False)

    app = FastAPI()
    app.include_router(chat_uploads_router)
    app.state.chat_repo = _ChatOwnedBySomeoneElse()
    app.dependency_overrides[require_chat_access] = lambda: TEST_USER
    client = TestClient(app)

    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "not-mine"},
        files={"file": ("data.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
    )
    assert resp.status_code == 404, resp.text


def test_chat_id_must_not_be_an_archived_chat(data_dir: Path) -> None:
    """Scoping a file to an archived chat is not a leak (still the caller's
    own chat) but is pointless — no sandbox spawns for it and the sidebar no
    longer shows it — until the owner restores it first (#2869, round 2)."""
    from app.api.chat_uploads import require_chat_access
    from app.api.chat_uploads import router as chat_uploads_router

    class _ArchivedChat:
        def get_session(self, chat_id):
            from types import SimpleNamespace

            return SimpleNamespace(user_email=TEST_USER["email"], archived=True)

    app = FastAPI()
    app.include_router(chat_uploads_router)
    app.state.chat_repo = _ArchivedChat()
    app.dependency_overrides[require_chat_access] = lambda: TEST_USER
    client = TestClient(app)

    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "archived-chat"},
        files={"file": ("data.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
    )
    assert resp.status_code == 404, resp.text


def test_co_session_principal_rejected(data_dir: Path) -> None:
    """A SessionPrincipal (co-drive runner) has no personal workspace and no
    ['email'] — the endpoint must 403, not 500 on the dict subscript."""

    from app.api.chat_uploads import require_chat_access
    from app.api.chat_uploads import router as chat_uploads_router
    from app.auth.session_principal import SessionPrincipal

    app = FastAPI()
    app.include_router(chat_uploads_router)
    principal = SessionPrincipal(
        session_id="s1",
        participant_user_ids=["u1", "u2"],
        participant_emails=["a@test.com", "b@test.com"],
        intersection={},
    )
    app.dependency_overrides[require_chat_access] = lambda: principal
    c = TestClient(app, raise_server_exceptions=False)

    resp = c.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("x.csv", io.BytesIO(b"a\n1\n"), "text/csv")},
    )
    assert resp.status_code == 403, resp.text


def test_register_as_table_requires_data_kind(client: TestClient) -> None:
    """register_as_table=true on a non-data kind is rejected with 400."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "image", "register_as_table": "true", "chat_id": "chat-test"},
        files={"file": ("photo.png", io.BytesIO(b"fake"), "image/png")},
    )
    assert resp.status_code == 400
    body = resp.json()
    assert "register_as_table" in body.get("detail", "")


# ---------------------------------------------------------------------------
# Rejection cases
# ---------------------------------------------------------------------------


def test_oversize_rejected(client: TestClient) -> None:
    """Files exceeding the per-file cap return 413."""
    from app.api.chat_uploads import MAX_CHAT_UPLOAD_BYTES

    # One byte over the cap
    oversized = b"x" * (MAX_CHAT_UPLOAD_BYTES + 1)
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("big.csv", io.BytesIO(oversized), "text/csv")},
    )
    assert resp.status_code == 413


def test_path_traversal_rejected(client: TestClient) -> None:
    """Filenames with directory separators or traversal sequences are rejected."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={
            "file": (
                "../../../etc/passwd",
                io.BytesIO(b"evil"),
                "text/plain",
            )
        },
    )
    assert resp.status_code == 400
    assert "filename" in resp.json().get("detail", "").lower()


def test_dotdot_in_name_rejected(client: TestClient) -> None:
    """Double-dot in filename is rejected."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("some..file.txt", io.BytesIO(b"x"), "text/plain")},
    )
    assert resp.status_code == 400


def test_invalid_kind_rejected(client: TestClient) -> None:
    """Unknown kind value is rejected with 422."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "skill", "chat_id": "chat-test"},
        files={"file": ("foo.csv", io.BytesIO(b"a"), "text/csv")},
    )
    assert resp.status_code == 422


def test_unauthenticated_rejected(unauthed_client: TestClient) -> None:
    """Request without a bearer token is rejected."""
    resp = unauthed_client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("foo.csv", io.BytesIO(b"x"), "text/csv")},
    )
    assert resp.status_code in (401, 403)


def test_unsupported_content_type_rejected(client: TestClient) -> None:
    """Content types not on the allow-list return 415."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("prog.exe", io.BytesIO(b"MZ"), "application/octet-stream")},
    )
    assert resp.status_code == 415


@pytest.mark.parametrize(
    "content_type",
    [
        # What a browser attaches for an extension its OS registry does not
        # know. It is not a claim about the file — it is the absence of one.
        "application/octet-stream",
        # Some clients send nothing at all, which used to skip the check
        # entirely rather than fall back to anything.
        "",
        # A legacy type that is on no allowlist anywhere, and still a .rtf.
        "application/x-rtf",
    ],
)
def test_upload_rtf_whose_type_the_machine_does_not_know(client: TestClient, data_dir: Path, content_type: str) -> None:
    """A `.rtf` uploads on every machine, not just the ones that register it.

    #2592: the allowlist was written in content types, but a browser reads
    the type it declares out of the OS registry — so this was an OS-registry
    check, and the SAME file uploaded for one user and 415'd for the next
    with no difference either of them could see. The extension is what the
    product promises and what the refusal message already spoke; it now
    decides when the content type says nothing useful.
    """
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("notes.rtf", io.BytesIO(b"{\\rtf1 hello}"), content_type)},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["filename"] == "notes.rtf"
    # Really on disk, not merely blessed by the validator.
    assert len(_stored_files(data_dir, "notes.rtf")) == 1


def test_typeless_upload_is_checked_by_extension_for_every_kind(client: TestClient) -> None:
    """The fallback is not an rtf special case — it is how the check reads a
    content type that carries no information, for whichever kind was asked
    for."""
    # Real leading bytes for the two kinds TEAG-213 now sniffs (pdf, png) —
    # content sniffing runs after this extension/content-type fallback and
    # would otherwise reject these on the merits of their placeholder bytes,
    # which is not what this test is about.
    accepted = {
        "document": ("report.pdf", b"%PDF-1.4\n"),
        "image": ("chart.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 10),
        "data": ("rows.csv", b"x"),
    }
    for kind, (name, content) in accepted.items():
        resp = client.post(
            "/api/chat/uploads",
            data={"kind": kind, "chat_id": "chat-test"},
            files={"file": (name, io.BytesIO(content), "application/octet-stream")},
        )
        assert resp.status_code == 200, f"{kind}/{name}: {resp.text}"
    # …and a document kind still refuses a spreadsheet, on the same reading.
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("rows.csv", io.BytesIO(b"a\n1\n"), "application/octet-stream")},
    )
    assert resp.status_code == 415, resp.text
    # kind='data' answers the same way, which it did NOT before: it lists
    # ``application/octet-stream`` so a binary parquet can be uploaded, and
    # honouring that meant any typeless file uploaded as data with its
    # extension unread (Devin Review on #2604).
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("prog.exe", io.BytesIO(b"MZ"), "application/octet-stream")},
    )
    assert resp.status_code == 415, resp.text
    # The upload that allowlist entry exists for is untouched.
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("rows.parquet", io.BytesIO(b"PAR1"), "application/octet-stream")},
    )
    assert resp.status_code == 200, resp.text


def test_typeless_rejection_is_plain_language_not_a_stack_trace(client: TestClient) -> None:
    r"""A refusal has to read like something a person wrote (TEAG-213), not
    ``kind='document'`` / "rename the file". The client already prefixes the
    toast with the filename (``chat.js``'s ``showToast(\`${item.uploadName}:
    ${msg}\`, ...)``), so the server's own message no longer needs to repeat
    it — but it must still say what IS accepted, and never expose the
    browser's opaque, uninformative content type as if it were the reason.
    """
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("prog.exe", io.BytesIO(b"MZ"), "application/octet-stream")},
    )
    assert resp.status_code == 415
    detail = resp.json()["detail"]
    # No internal wording.
    assert "kind=" not in detail
    assert "rename" not in detail.lower()
    # The type the browser could not identify is not offered as the reason.
    assert "application/octet-stream" not in detail
    # Still says what IS accepted, in extensions.
    assert "rtf" in detail and "pdf" in detail


def test_missing_content_type_is_no_longer_a_way_past_the_check(client: TestClient) -> None:
    """A client that declares no content type used to skip validation
    outright — ``if ct and ct not in allowed`` never fired — so any file at
    all was accepted for any kind. The extension now answers instead."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("prog.exe", io.BytesIO(b"MZ"), "")},
    )
    assert resp.status_code == 415, resp.text


def test_content_type_rejection_never_leaks_the_raw_mime_string(client: TestClient) -> None:
    """The 415 detail must read in plain terms and enumerate accepted
    extensions (#2492, TEAG-213) — never a raw MIME string, whether the
    browser's own claimed type (the wrong-format case) or the type on the
    accepted list (nobody types ``application/vnd.openxmlformats...`` by
    hand).
    """
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("prog.exe", io.BytesIO(b"MZ"), "application/x-msdownload")},
    )
    assert resp.status_code == 415
    detail = resp.json()["detail"]
    # The browser's own claimed type is never quoted back as the reason.
    assert "application/x-msdownload" not in detail
    # Lists what IS accepted, in human terms — an extension, not a bare MIME
    # string nobody types by hand.
    assert "pptx" in detail
    assert "rtf" in detail
    assert "pdf" in detail
    # Never a raw document MIME string leaking into the "accepted" list.
    assert "application/vnd.openxmlformats" not in detail


def test_known_unsupported_shape_gets_a_plain_english_name(client: TestClient) -> None:
    """A recognized-but-unsupported shape (TEAG-213: an iPhone HEIC photo)
    gets a specific, plain-English rejection — not the raw extension, not
    ``kind=image``."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "image", "chat_id": "chat-test"},
        files={"file": ("IMG_4821.heic", io.BytesIO(b"not a real heic but non-empty"), "image/heic")},
    )
    assert resp.status_code == 415
    detail = resp.json()["detail"]
    assert "HEIC" in detail
    assert "kind=" not in detail
    assert "rename" not in detail.lower()


# ---------------------------------------------------------------------------
# Response shape completeness
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# delivery_warning (mid-conversation upload ceiling — TEAG-95)
# ---------------------------------------------------------------------------


def test_delivery_warning_absent_for_small_engine_upload(client: TestClient) -> None:
    """A file under the per-turn ceiling never gets a ``delivery_warning``.

    The default test app has no ``chat_config`` on ``app.state``, so the
    endpoint falls back to ``load_chat_config`` on a data dir with no
    ``instance.yaml``; the engine provider is pinned explicitly so the ambient
    ``AGNES_CHAT_PROVIDER`` cannot decide the outcome. The size check alone
    must still gate the warning.
    """
    from app.chat.config import ChatConfig

    client.app.state.chat_config = ChatConfig(provider="kai-agent")
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("small.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json().get("delivery_warning") is None


def test_delivery_warning_present_for_big_engine_upload_on_a_live_chat(client: TestClient) -> None:
    """A file over ``MAX_TURN_UPLOAD_BYTES``, on the engine provider, for a
    ``chat_id`` that actually has a live sandbox right now, gets a warning.

    Engine provider pinned explicitly, as above — this is the fix's core
    case: a file too big to ride an engine turn used to succeed silently.
    TEAG-213 additionally requires a REAL live sandbox for this exact
    chat_id, claimed here via the same routing lease ``ChatManager`` uses —
    not merely "some chat_id was sent".
    """
    from app.chat import routing
    from app.chat.config import ChatConfig
    from app.chat.sandbox_uploads import MAX_TURN_UPLOAD_BYTES

    client.app.state.chat_config = ChatConfig(provider="kai-agent")
    chat_id = "chat-teag213-live"
    assert routing.claim_session(chat_id, "gw-test", ttl_s=60) is True
    big = b"x" * (MAX_TURN_UPLOAD_BYTES + 1)
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": chat_id},
        files={"file": ("big.csv", io.BytesIO(big), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body.get("delivery_warning"), f"expected a delivery_warning, got: {body}"
    assert str(MAX_TURN_UPLOAD_BYTES // 1024) in body["delivery_warning"]
    # The existing next-step hint is unaffected by the new field.
    assert body.get("hint")


def test_delivery_warning_absent_on_docker_provider(client: TestClient) -> None:
    """The docker provider bind-mounts uploads live, so no ceiling applies."""
    from app.chat import routing
    from app.chat.config import ChatConfig
    from app.chat.sandbox_uploads import MAX_TURN_UPLOAD_BYTES

    client.app.state.chat_config = ChatConfig(provider="docker")
    chat_id = "chat-teag213-docker"
    routing.claim_session(chat_id, "gw-test", ttl_s=60)
    big = b"x" * (MAX_TURN_UPLOAD_BYTES + 1)
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": chat_id},
        files={"file": ("big.csv", io.BytesIO(big), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json().get("delivery_warning") is None


def test_delivery_warning_absent_on_a_brand_new_chat(client: TestClient) -> None:
    """TEAG-213: the bug this fixes. A brand-new, never-opened chat has no
    live sandbox to warn about yet — even though TEAG-212 now requires the
    client to always send a real ``chat_id`` (created up front, before the
    first turn), that id has claimed no routing lease, so a big upload on
    the engine provider must NOT warn about a running conversation that
    doesn't exist.
    """
    from app.chat.config import ChatConfig
    from app.chat.sandbox_uploads import MAX_TURN_UPLOAD_BYTES

    client.app.state.chat_config = ChatConfig(provider="kai-agent")
    big = b"x" * (MAX_TURN_UPLOAD_BYTES + 1)
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-teag213-brand-new"},
        files={"file": ("big.csv", io.BytesIO(big), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json().get("delivery_warning") is None


def test_delivery_warning_absent_for_chat_with_no_live_sandbox(client: TestClient) -> None:
    """A ``chat_id`` that exists (has history) but has no sandbox live right
    now must not warn either: the next turn just spawns a fresh sandbox,
    which pulls the whole workspace tarball, so a big file is fine — "has
    this chat started" is not the same question as "is a sandbox live for it
    right now"."""
    from app.chat.config import ChatConfig
    from app.chat.persistence import ChatRepository
    from app.chat.sandbox_uploads import MAX_TURN_UPLOAD_BYTES
    from app.chat.types import Surface
    from src.db import get_system_db

    repo = ChatRepository(get_system_db())
    chat = repo.create_session(user_email=TEST_USER["email"], surface=Surface.WEB)
    repo.append_message(session_id=chat.id, role="user", content="hello")
    repo.append_message(session_id=chat.id, role="assistant", content="hi")
    client.app.state.chat_repo = repo
    client.app.state.chat_config = ChatConfig(provider="kai-agent")
    big = b"x" * (MAX_TURN_UPLOAD_BYTES + 1)
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": chat.id},
        files={"file": ("big.csv", io.BytesIO(big), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json().get("delivery_warning") is None


def test_visibility_recording_failure_surfaces_as_a_delivery_warning(data_dir: Path, monkeypatch) -> None:
    """A file lands fine either way, so this still returns 200 — but a
    failure to record which chat owns it (e.g. RequiresPostgresBackend on a
    DuckDB-backed instance) used to be swallowed into a mere log line while
    the response claimed full success, leaving an upload no chat sandbox
    could ever deliver (#2869). It must say so, the same
    way an oversized file's delivery already does."""
    import src.repositories as repos_module

    class _RepoThatCannotRecord:
        def record_upload(self, *, owner_email, chat_id, filename, upload_id=None, storage="flat"):
            raise RuntimeError("boom")

    monkeypatch.setattr(repos_module, "chat_uploads_repo", lambda: _RepoThatCannotRecord())
    app = _make_app(data_dir=data_dir)
    client = TestClient(app)

    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("small.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["filename"] == "small.csv"  # the file still landed
    assert body.get("delivery_warning"), f"expected a delivery_warning, got: {body}"
    assert "not reach any chat sandbox" in body["delivery_warning"]


def test_a_failed_visibility_record_leaves_no_orphan_bytes(data_dir: Path, monkeypatch) -> None:
    import src.repositories as repos_module

    class _RepoThatFailsToRecord:
        def record_upload(self, *, owner_email, chat_id, filename, upload_id=None, storage="flat"):
            raise RuntimeError("boom")

    monkeypatch.setattr(repos_module, "chat_uploads_repo", lambda: _RepoThatFailsToRecord())
    client = TestClient(_make_app(data_dir=data_dir))

    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-new"},
        files={"file": ("report.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["delivery_warning"]
    assert _stored_files(data_dir, "report.csv") == []


def test_empty_filename_rejected(client: TestClient) -> None:
    """Empty or missing filename is rejected (400 from our guard or 422 from FastAPI validation)."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("", io.BytesIO(b"x"), "text/csv")},
    )
    assert resp.status_code in (400, 422), f"expected 4xx, got {resp.status_code}: {resp.text}"


# ---------------------------------------------------------------------------
# Content sniffing — "rename the file" no longer bypasses the check (TEAG-213)
# ---------------------------------------------------------------------------


def test_empty_file_content_rejected(client: TestClient) -> None:
    """A 0-byte file is rejected outright, for any kind — before this, an
    empty ``.rtf`` sailed straight through."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("notes.rtf", io.BytesIO(b""), "application/rtf")},
    )
    assert resp.status_code == 415, resp.text
    assert "empty" in resp.json()["detail"].lower()


def test_heic_renamed_to_jpg_is_still_rejected(client: TestClient, data_dir: Path) -> None:
    """The exact TEAG-213 bypass: a HEIC photo renamed to ``.jpg`` used to be
    accepted because the check only ever read the extension. The real bytes
    (an ISO-BMFF ``ftyp`` box with a HEIC brand) don't match a JPEG's magic
    bytes, so this must now be refused — and the message should still name
    what it actually is."""
    heic_bytes = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 16
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "image", "chat_id": "chat-test"},
        files={"file": ("vacation.jpg", io.BytesIO(heic_bytes), "image/jpeg")},
    )
    assert resp.status_code == 415, resp.text
    detail = resp.json()["detail"]
    assert "HEIC" in detail
    # Never accepted onto disk.
    assert _stored_files(data_dir, "vacation.jpg") == []


def test_exe_renamed_to_pdf_is_still_rejected(client: TestClient) -> None:
    """The second TEAG-213 bypass: a Windows executable (``MZ`` header)
    renamed to ``.pdf`` must fail the PDF signature check, not just sail
    through on its extension."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("invoice.pdf", io.BytesIO(b"MZ" + b"\x00" * 30), "application/pdf")},
    )
    assert resp.status_code == 415, resp.text


def test_real_pdf_content_is_accepted(client: TestClient) -> None:
    """The sniff is a check, not a tax: a real PDF still uploads fine."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("report.pdf", io.BytesIO(b"%PDF-1.7\n%..."), "application/pdf")},
    )
    assert resp.status_code == 200, resp.text


def test_svg_content_is_sniffed(client: TestClient) -> None:
    """SVG is XML text, not a binary signature — a renamed non-SVG file must
    still be caught, and a real SVG must still upload."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "image", "chat_id": "chat-test"},
        files={"file": ("bad.svg", io.BytesIO(b"MZ" + b"\x00" * 30), "image/svg+xml")},
    )
    assert resp.status_code == 415, resp.text

    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "image", "chat_id": "chat-test"},
        files={"file": ("icon.svg", io.BytesIO(b'<?xml version="1.0"?><svg xmlns="x"></svg>'), "image/svg+xml")},
    )
    assert resp.status_code == 200, resp.text


def test_unrecognized_content_mismatch_does_not_imply_pdf_is_unsupported(client: TestClient) -> None:
    """Devin Review: for unrecognized bytes (not one of the named impostors)
    claiming a sniffable extension, the message must not fall through to the
    generic "can't read this kind of file yet. Supported for documents: ...,
    pdf, ..." wording — naming `pdf` as accepted right next to a refused
    `.pdf` reads as a contradiction. It should say the content doesn't match,
    not that the format is unsupported."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("weird.pdf", io.BytesIO(b"just some random junk, not any known signature"), "application/pdf")},
    )
    assert resp.status_code == 415, resp.text
    detail = resp.json()["detail"]
    assert "can't read this kind of file yet" not in detail
    assert "don't look like a valid pdf" in detail.lower()


def test_docx_content_is_not_sniffed(client: TestClient) -> None:
    """Sniffing is deliberately scoped to images and PDF (TEAG-213) — a DOCX
    (or PPTX/RTF/DOC) is validated by extension/content-type alone, as
    before, so placeholder bytes in an otherwise-valid upload still pass."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={
            "file": (
                "brief.docx",
                io.BytesIO(b"not a real docx but non-empty"),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert resp.status_code == 200, resp.text


def _apostrophe_uploads_dir(tmp_path: Path) -> Path:
    d = tmp_path / "o'brien" / "uploads"
    d.mkdir(parents=True)
    return d


def _registered_rows(uploads_dir: Path, table_name: str):
    from src.duckdb_conn import _open_duckdb
    from src.sql_ident import quote_ident

    conn = _open_duckdb(str(uploads_dir / "extract.duckdb"))
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {quote_ident(table_name)}").fetchone()[0]
    finally:
        conn.close()


def _table_exists(uploads_dir: Path, table_name: str) -> bool:
    if not (uploads_dir / "extract.duckdb").exists():
        return False
    from src.duckdb_conn import _open_duckdb

    conn = _open_duckdb(str(uploads_dir / "extract.duckdb"))
    try:
        return bool(
            conn.execute("SELECT COUNT(*) FROM duckdb_tables() WHERE table_name = ?", [table_name]).fetchone()[0]
        )
    finally:
        conn.close()


def test_register_csv_under_a_path_with_an_apostrophe(tmp_path: Path) -> None:
    from app.api.chat_uploads import _register_workspace_table

    uploads = _apostrophe_uploads_dir(tmp_path)
    f = uploads / "cities.csv"
    f.write_text("city,pop\nPrague,1300000\nBrno,380000\n")
    _register_workspace_table(uploads, f, "cities")
    assert _registered_rows(uploads, "cities") == 2


def test_register_csv_keeps_whole_numbers_beyond_bigint_exact(tmp_path: Path) -> None:
    from app.api.chat_uploads import _register_workspace_table
    from src.duckdb_conn import _open_duckdb

    uploads = _apostrophe_uploads_dir(tmp_path)
    f = uploads / "ids.csv"
    f.write_text("a,big\n1,1234567890123456789\n2,9007199254740993\n3,18446744073709551615\n")
    _register_workspace_table(uploads, f, "ids")
    conn = _open_duckdb(str(uploads / "extract.duckdb"))
    try:
        assert conn.execute("SELECT typeof(big) FROM ids LIMIT 1").fetchone()[0] == "DECIMAL(38,0)"
        assert conn.execute("SELECT big::VARCHAR FROM ids ORDER BY a").fetchall() == [
            ("1234567890123456789",),
            ("9007199254740993",),
            ("18446744073709551615",),
        ]
    finally:
        conn.close()


def test_register_parquet_under_a_path_with_an_apostrophe(tmp_path: Path) -> None:
    from app.api.chat_uploads import _register_workspace_table
    from src.duckdb_conn import _open_duckdb

    uploads = _apostrophe_uploads_dir(tmp_path)
    f = uploads / "nums.parquet"
    conn = _open_duckdb(":memory:")
    try:
        conn.execute("COPY (SELECT range AS n FROM range(3)) TO ? (FORMAT parquet)", [str(f)])
    finally:
        conn.close()
    _register_workspace_table(uploads, f, "nums")
    assert _registered_rows(uploads, "nums") == 3


def test_register_xlsx_under_a_path_with_an_apostrophe(tmp_path: Path) -> None:
    from app.api.chat_uploads import _register_workspace_table
    from src.duckdb_conn import _open_duckdb

    uploads = _apostrophe_uploads_dir(tmp_path)
    f = uploads / "sheet.xlsx"
    conn = _open_duckdb(":memory:")
    try:
        try:
            conn.execute("INSTALL excel; LOAD excel;")
        except Exception:
            pytest.skip("DuckDB excel extension unavailable")
        conn.execute("COPY (SELECT 1 AS a UNION ALL SELECT 2) TO ? (FORMAT xlsx, HEADER true)", [str(f)])
    finally:
        conn.close()
    _register_workspace_table(uploads, f, "sheet")
    assert _registered_rows(uploads, "sheet") == 2


def test_register_refuses_a_symlink_that_leaves_the_uploads_dir(tmp_path: Path) -> None:
    from fastapi import HTTPException

    from app.api.chat_uploads import _register_workspace_table

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    outside = tmp_path / "secret.csv"
    outside.write_text("k,v\na,b\n")
    link = uploads / "innocent.csv"
    link.symlink_to(outside)
    with pytest.raises(HTTPException) as exc:
        _register_workspace_table(uploads, link, "innocent")
    assert exc.value.status_code == 400
    assert str(outside) not in str(exc.value.detail)
    assert not _table_exists(uploads, "innocent")


@pytest.mark.parametrize(
    "target",
    ["outside", "s3://bucket/x.csv", "http://127.0.0.1/x.csv", "https://example.com/x.parquet"],
)
def test_register_refuses_anything_but_a_local_file_inside_the_uploads_dir(
    tmp_path: Path, monkeypatch, target: str
) -> None:
    from fastapi import HTTPException

    import app.api.chat_uploads as mod

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    if target == "outside":
        path = tmp_path / "elsewhere.csv"
        path.write_text("k\n1\n")
    else:
        path = Path(target)
    opened = []

    def _refuse_to_open(*args, **kwargs):
        opened.append(args)
        raise AssertionError("DuckDB was opened")

    monkeypatch.setattr("src.duckdb_conn._open_duckdb", _refuse_to_open)
    with pytest.raises(HTTPException) as exc:
        mod._register_workspace_table(uploads, path, "t")
    assert exc.value.status_code == 400
    assert opened == []


def test_registering_the_same_table_name_again_replaces_the_table(tmp_path: Path) -> None:
    from app.api.chat_uploads import _register_workspace_table

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    f = uploads / "cities.csv"
    f.write_text("city\nPrague\nBrno\n")
    _register_workspace_table(uploads, f, "cities")
    f.write_text("city\nPrague\nBrno\nOstrava\n")
    _register_workspace_table(uploads, f, "cities")
    assert _registered_rows(uploads, "cities") == 3


def test_a_refused_registration_keeps_the_upload_and_reports_the_error(
    client: TestClient, data_dir: Path, monkeypatch
) -> None:
    from fastapi import HTTPException

    import app.api.chat_uploads as mod

    def _refuse(uploads_dir, file_path):
        raise HTTPException(status_code=400, detail="The uploaded file is not in this workspace's uploads folder.")

    monkeypatch.setattr(mod, "_contained_upload_file", _refuse)
    resp = client.post(
        "/api/chat/uploads",
        files={"file": ("cities.csv", io.BytesIO(b"city\nPrague\n"), "text/csv")},
        data={"kind": "data", "register_as_table": "true", "table_name": "cities", "chat_id": "chat-test"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["table_name"] is None
    assert "The uploaded file is not in this workspace's uploads folder." in body["hint"]
    assert str(data_dir) not in body["hint"]
    assert any(data_dir.rglob("cities.csv"))


def test_a_failed_replacement_keeps_the_previous_table(tmp_path: Path) -> None:
    from app.api.chat_uploads import UnreadableUpload, _register_workspace_table

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    good = uploads / "cities.csv"
    good.write_text("city\nPrague\nBrno\n")
    _register_workspace_table(uploads, good, "cities")
    broken = uploads / "cities.parquet"
    broken.write_bytes(b"PAR1" + b"\x00" * 64)
    with pytest.raises(UnreadableUpload):
        _register_workspace_table(uploads, broken, "cities")
    assert _registered_rows(uploads, "cities") == 2
    from src.duckdb_conn import _open_duckdb

    conn = _open_duckdb(str(uploads / "extract.duckdb"))
    try:
        meta = conn.execute("SELECT rows, description FROM _meta WHERE table_name = 'cities'").fetchall()
    finally:
        conn.close()
    assert meta == [(2, "Uploaded file: cities.csv")]


def test_delivery_warning_for_a_big_document_says_its_text_will_be_passed(client: TestClient) -> None:
    from app.chat import routing
    from app.chat.config import ChatConfig
    from app.chat.sandbox_uploads import MAX_TURN_UPLOAD_BYTES

    client.app.state.chat_config = ChatConfig(provider="kai-agent")
    chat_id = "chat-big-document-live"
    assert routing.claim_session(chat_id, "gw-test", ttl_s=60) is True
    big = b"%PDF-1.4\n" + b"x" * (MAX_TURN_UPLOAD_BYTES + 1)
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": chat_id},
        files={"file": ("cim.pdf", io.BytesIO(big), "application/pdf")},
    )
    assert resp.status_code == 200, resp.text
    warning = resp.json().get("delivery_warning")
    assert warning and "extracted text" in warning
    assert "start a new conversation" not in warning


XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _uploaded_files(data_dir: Path) -> list[str]:
    from app.chat.workdir import _safe_email_dir

    uploads = data_dir / "users" / _safe_email_dir(TEST_USER["email"]) / "workspace" / "uploads"
    return sorted(p.name for p in uploads.rglob("*") if p.is_file()) if uploads.exists() else []


def _post_register(client: TestClient, name: str, content: bytes, content_type: str):
    return client.post(
        "/api/chat/uploads",
        data={"kind": "data", "register_as_table": "true", "chat_id": "chat-test"},
        files={"file": (name, io.BytesIO(content), content_type)},
    )


def test_register_late_text_workbook_returns_a_table_with_every_row(
    client: TestClient, data_dir: Path, tmp_path: Path
) -> None:
    import duckdb

    from app.chat.workdir import _safe_email_dir
    from tests.spreadsheet_fixtures import LATE_TEXT_ROWS, write_late_text_workbook

    book = write_late_text_workbook(tmp_path / "operations.xlsx")
    resp = _post_register(client, "operations.xlsx", book.read_bytes(), XLSX_TYPE)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["table_name"] == "operations"
    assert "as text" in body["hint"]
    extract = data_dir / "users" / _safe_email_dir(TEST_USER["email"]) / "workspace" / "uploads" / "extract.duckdb"
    conn = duckdb.connect(str(extract), read_only=True)
    try:
        assert conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0] == LATE_TEXT_ROWS
    finally:
        conn.close()


def test_register_plain_workbook_has_no_text_note(client: TestClient, tmp_path: Path) -> None:
    from tests.spreadsheet_fixtures import write_plain_workbook

    book = write_plain_workbook(tmp_path / "plain.xlsx")
    resp = _post_register(client, "plain.xlsx", book.read_bytes(), XLSX_TYPE)

    assert resp.status_code == 200, resp.text
    assert "as text" not in resp.json()["hint"]


def test_register_legacy_xls_is_refused_with_a_plain_4xx(client: TestClient) -> None:
    from src.ingest.spreadsheet import LEGACY_XLS_REFUSAL
    from tests.spreadsheet_fixtures import LEGACY_XLS_MAGIC

    resp = _post_register(client, "targets.xls", LEGACY_XLS_MAGIC + b"\x00" * 512, "application/vnd.ms-excel")

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == LEGACY_XLS_REFUSAL


def test_legacy_xls_without_register_as_table_is_still_accepted(client: TestClient) -> None:
    from tests.spreadsheet_fixtures import LEGACY_XLS_MAGIC

    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("targets.xls", io.BytesIO(LEGACY_XLS_MAGIC + b"\x00" * 512), "application/vnd.ms-excel")},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["table_name"] is None


def test_register_unreadable_xlsx_keeps_the_upload_and_names_the_failure(client: TestClient, data_dir: Path) -> None:
    resp = _post_register(client, "broken.xlsx", b"this is not a zip archive at all", XLSX_TYPE)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["table_name"] is None
    assert body["registration_error"]
    assert body["workspace_path"].endswith("broken.xlsx")
    assert "registering it as a table failed" in body["hint"]
    assert "Failed to open zip" not in body["hint"]
    assert ".xlsx" in body["hint"]
    assert "broken.xlsx" in _uploaded_files(data_dir)


def test_register_malformed_parquet_keeps_the_upload_and_names_the_failure(client: TestClient, data_dir: Path) -> None:
    resp = _post_register(client, "broken.parquet", b"PAR1 definitely not parquet", "application/octet-stream")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["table_name"] is None
    assert "registering it as a table failed" in body["hint"]
    assert "broken.parquet" in body["hint"]
    assert "broken.parquet" in _uploaded_files(data_dir)


def test_register_unreadable_keeps_the_previous_table(client: TestClient, data_dir: Path) -> None:
    import duckdb

    from app.chat.workdir import _safe_email_dir

    first = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "register_as_table": "true", "table_name": "sheet", "chat_id": "chat-test"},
        files={"file": ("first.csv", io.BytesIO(b"a\n1\n2\n"), "text/csv")},
    )
    assert first.status_code == 200, first.text
    second = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "register_as_table": "true", "table_name": "sheet", "chat_id": "chat-test"},
        files={"file": ("second.xlsx", io.BytesIO(b"not a zip"), XLSX_TYPE)},
    )
    assert second.status_code == 200, second.text
    assert second.json()["table_name"] is None

    extract = data_dir / "users" / _safe_email_dir(TEST_USER["email"]) / "workspace" / "uploads" / "extract.duckdb"
    conn = duckdb.connect(str(extract), read_only=True)
    try:
        assert conn.execute("SELECT COUNT(*) FROM sheet").fetchone()[0] == 2
    finally:
        conn.close()


def test_an_upload_answers_with_the_id_it_was_recorded_under(data_dir: Path, monkeypatch) -> None:
    import src.repositories as repos_module

    seen: dict = {}

    class _RecordingRepo:
        def record_upload(self, *, owner_email, chat_id, filename, upload_id=None, storage="flat"):
            seen["id"] = upload_id
            return {"id": upload_id, "filename": filename}

    monkeypatch.setattr(repos_module, "chat_uploads_repo", lambda: _RecordingRepo())
    client = TestClient(_make_app(data_dir=data_dir))

    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("small.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
    )

    assert resp.status_code == 200, resp.text
    assert seen["id"]
    assert resp.json()["upload_id"] == seen["id"]


def test_an_upload_that_was_not_recorded_answers_without_an_id(client: TestClient) -> None:
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("small.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["upload_id"] is None


@pytest.mark.parametrize("filename", ["data.txt", "data.json"])
def test_sr_l03_register_refuses_non_tabular_extension(client: TestClient, data_dir: Path, filename: str) -> None:
    resp = _post_register(client, filename, b"name,value\na,1\n", "text/plain")
    assert resp.status_code == 422, resp.text
    assert _uploaded_files(data_dir) == []


def test_sr_l03_register_accepts_uppercase_csv(client: TestClient) -> None:
    resp = _post_register(client, "DATA.CSV", b"name,value\na,1\n", "text/csv")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["registration_error"] is None
    assert body["table_name"] == "DATA"
