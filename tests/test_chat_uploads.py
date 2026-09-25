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
import os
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
    os.environ["DATA_DIR"] = str(data_dir)

    # Import AFTER setting DATA_DIR so path helpers pick it up.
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
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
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

    def record_upload(self, *, owner_email, chat_id, filename):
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
    os.environ["DATA_DIR"] = str(data_dir)
    from app.api.chat_uploads import router as chat_uploads_router

    app = FastAPI()
    app.include_router(chat_uploads_router)
    return TestClient(app, raise_server_exceptions=False)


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
    from app.chat.workdir import _safe_email_dir

    email_slug = _safe_email_dir(TEST_USER["email"])
    dest = data_dir / "users" / email_slug / "workspace" / "uploads" / "test_data.csv"
    assert dest.exists()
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
    os.environ["DATA_DIR"] = str(data_dir)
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
    os.environ["DATA_DIR"] = str(data_dir)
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
    import os

    os.environ["DATA_DIR"] = str(data_dir)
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
    from app.chat.workdir import _safe_email_dir

    uploaded = data_dir / "users" / _safe_email_dir(TEST_USER["email"]) / "workspace" / "uploads" / "notes.rtf"
    assert uploaded.exists()


def test_typeless_upload_is_checked_by_extension_for_every_kind(client: TestClient) -> None:
    """The fallback is not an rtf special case — it is how the check reads a
    content type that carries no information, for whichever kind was asked
    for."""
    accepted = {
        "document": "report.pdf",
        "image": "chart.png",
        "data": "rows.csv",
    }
    for kind, name in accepted.items():
        resp = client.post(
            "/api/chat/uploads",
            data={"kind": kind, "chat_id": "chat-test"},
            files={"file": (name, io.BytesIO(b"x"), "application/octet-stream")},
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


def test_typeless_rejection_blames_the_extension_not_the_missing_type(client: TestClient) -> None:
    """A refusal has to name a cause the reader can act on.

    ``application/octet-stream`` is the browser saying it does not know, so
    quoting it back sends the reader looking for a content type to change —
    a thing they cannot see and do not control. The extension is the thing
    they CAN change, and the one the accepted list is written in.
    """
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("prog.exe", io.BytesIO(b"MZ"), "application/octet-stream")},
    )
    assert resp.status_code == 415
    detail = resp.json()["detail"]
    assert "prog.exe" in detail
    assert "extension" in detail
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


def test_content_type_rejection_names_reason_and_accepted_list(client: TestClient) -> None:
    """The 415 detail must name the ACTUAL reason and what IS accepted (#2492).

    Before this, a wrong content type, an oversized file, and a bad filename
    all read alike to a caller that only sees the status code — and the raw
    ``detail`` buried the offending MIME type in a wall of other MIME
    strings. It must name the rejected type in plain terms and enumerate
    accepted extensions (not raw ``application/vnd...`` strings) for the
    kind that was requested.
    """
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "document", "chat_id": "chat-test"},
        files={"file": ("prog.exe", io.BytesIO(b"MZ"), "application/x-msdownload")},
    )
    assert resp.status_code == 415
    detail = resp.json()["detail"]
    # Names the actual rejected type.
    assert "application/x-msdownload" in detail
    # Lists what IS accepted, in human terms — an extension, not a bare MIME
    # string nobody types by hand.
    assert "pptx" in detail
    assert "rtf" in detail
    assert "pdf" in detail
    # Never a raw document MIME string leaking into the "accepted" list.
    assert "application/vnd.openxmlformats" not in detail


# ---------------------------------------------------------------------------
# Response shape completeness
# ---------------------------------------------------------------------------


def test_response_includes_hint(client: TestClient) -> None:
    """Response always includes a hint pointing to next steps."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("sample.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "hint" in body, f"expected 'hint' field in response, got: {list(body.keys())}"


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


def test_delivery_warning_present_for_big_engine_upload(client: TestClient) -> None:
    """A file over ``MAX_TURN_UPLOAD_BYTES`` on the engine provider gets a warning.

    Engine provider pinned explicitly, as above — this is the fix's core
    case: a file too big to ride an engine turn used to succeed silently.
    """
    from app.chat.config import ChatConfig
    from app.chat.sandbox_uploads import MAX_TURN_UPLOAD_BYTES

    client.app.state.chat_config = ChatConfig(provider="kai-agent")
    big = b"x" * (MAX_TURN_UPLOAD_BYTES + 1)
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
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
    from app.chat.config import ChatConfig
    from app.chat.sandbox_uploads import MAX_TURN_UPLOAD_BYTES

    client.app.state.chat_config = ChatConfig(provider="docker")
    big = b"x" * (MAX_TURN_UPLOAD_BYTES + 1)
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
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
        def record_upload(self, *, owner_email, chat_id, filename):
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


def test_a_stale_visibility_row_is_cleared_when_reupload_recording_fails(data_dir: Path, monkeypatch) -> None:
    """The disk bytes are already replaced by the time `record_upload` is
    called — a failure there must not leave a PRE-EXISTING row still
    pointing at an earlier chat, which would keep authorizing delivery of
    the NEW file's content to that earlier chat (#2869, round 2)."""
    import src.repositories as repos_module

    class _RepoThatFailsOnReupload:
        def __init__(self):
            self.deleted = []

        def record_upload(self, *, owner_email, chat_id, filename):
            raise RuntimeError("boom")

        def delete_by_filename(self, owner_email, filename):
            self.deleted.append((owner_email, filename))

    repo = _RepoThatFailsOnReupload()
    monkeypatch.setattr(repos_module, "chat_uploads_repo", lambda: repo)
    app = _make_app(data_dir=data_dir)
    client = TestClient(app)

    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-new"},
        files={"file": ("report.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    assert repo.deleted == [(TEST_USER["email"], "report.csv")]


def test_empty_filename_rejected(client: TestClient) -> None:
    """Empty or missing filename is rejected (400 from our guard or 422 from FastAPI validation)."""
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": "chat-test"},
        files={"file": ("", io.BytesIO(b"x"), "text/csv")},
    )
    assert resp.status_code in (400, 422), f"expected 4xx, got {resp.status_code}: {resp.text}"
