"""Tests for the kai-agent engine file proxy (#1611, engine side of the
chat session-files routes).

Drives the real routes in ``app.api.chat_session_files`` with the engine
transport swapped for ``httpx.MockTransport`` — no sockets, no real engine.
The end-to-end pairing against the stub engine lives in
``tests/test_kai_engine_stub_files.py``.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

TEST_USER = {"id": "user_engine_files", "email": "engine-files@test.com", "is_admin": False}
CHAT_ID = "0b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6a"

KAI_CONFIG = SimpleNamespace(provider="kai-agent", kai_agent_url="http://engine.test")


class _FakeChatRepo:
    def __init__(self, sessions: dict[str, str], sandbox_ids: dict[str, str | None] | None = None):
        self._sessions = sessions
        # Defaults to an already-has-a-sandbox placeholder: this module tests
        # the engine proxy itself, so a session must reach the engine unless
        # a test explicitly opts a chat id out with ``None``.
        self._sandbox_ids = sandbox_ids or {}

    def get_session(self, chat_id: str):
        email = self._sessions.get(chat_id)
        if email is None:
            return None
        sandbox_id = self._sandbox_ids.get(chat_id, f"kai-engine:{chat_id}")
        return SimpleNamespace(id=chat_id, user_email=email, sandbox_id=sandbox_id)


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    return d


@pytest.fixture
def minted(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Replace the engine JWT mint (a sync repo write) with a recorder."""
    calls: dict = {"args": []}

    def _fake_mint(user_email: str, session_id: str) -> tuple[str, int]:
        calls["args"].append((user_email, session_id))
        return "test-engine-jwt", 2_000_000_000

    from app.api import kai

    monkeypatch.setattr(kai, "mint_engine_session_token", _fake_mint)
    return calls


def _make_client(
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    handler,
    *,
    chat_id: str = CHAT_ID,
) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(data_dir))

    import app.api.chat_session_files as mod

    monkeypatch.setattr(mod, "_ENGINE_TRANSPORT", httpx.MockTransport(handler))

    app = FastAPI()
    app.include_router(mod.router)
    app.state.chat_repo = _FakeChatRepo({chat_id: TEST_USER["email"]})
    app.state.chat_config = KAI_CONFIG
    app.dependency_overrides[mod.require_chat_access] = lambda: TEST_USER
    return TestClient(app)


def _entries(*items: dict) -> httpx.Response:
    return httpx.Response(200, json={"entries": list(items)})


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


def test_listing_proxied_from_engine(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.url.path == f"/api/chat/{CHAT_ID}/sandbox/files"
        assert request.headers["authorization"] == "Bearer test-engine-jwt"
        if request.url.params.get("path") == "outputs":
            return _entries({"name": "report.docx", "path": "outputs/report.docx", "type": "file", "size": 10})
        return _entries(
            {"name": "outputs", "path": "outputs", "type": "dir"},
            {"name": "chart.png", "path": "chart.png", "type": "file", "size": 3},
        )

    client = _make_client(data_dir, monkeypatch, handler)
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source"] == "engine"
    assert body["supported"] is True
    assert {(f["path"], f["size_bytes"]) for f in body["files"]} == {
        ("chart.png", 3),
        ("outputs/report.docx", 10),
    }
    assert all(f["modified_at"] is None for f in body["files"])
    assert minted["args"] == [(TEST_USER["email"], CHAT_ID)]
    assert len(seen) == 2  # root + one subdirectory


def test_listing_skips_the_workspace_template(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    """The engine serves this instance's own workspace into its sandbox, and
    its browser filters only DOT-directories — so `.claude` is hidden there
    but `scaffolds/` and `CLAUDE.md` are not. Observed live: the drawer listed
    `scaffolds/nodejs-dashboard/{package.json,index.html,…}` and the user's
    actual document was nowhere in it.

    The host walk already excluded these; the engine path did not, which is
    why the fix for the host surface did not change what that instance showed.
    A scaffolds/ subdirectory must not even be REQUESTED — walking it is what
    produced the rows."""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.params.get("path") or "")
        if request.url.params.get("path") == "outputs":
            return _entries({"name": "report.docx", "path": "outputs/report.docx", "type": "file", "size": 10})
        if request.url.params.get("path") == "scaffolds":
            raise AssertionError("walked into the template scaffold tree")
        return _entries(
            {"name": "outputs", "path": "outputs", "type": "dir"},
            {"name": "scaffolds", "path": "scaffolds", "type": "dir"},
            {"name": "CLAUDE.md", "path": "CLAUDE.md", "type": "file", "size": 25000},
            {"name": "snapshots", "path": "snapshots", "type": "dir"},
        )

    client = _make_client(data_dir, monkeypatch, handler)
    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files").json()
    assert [f["path"] for f in body["files"]] == ["outputs/report.docx"]
    assert "scaffolds" not in requested and "snapshots" not in requested


def test_listing_skips_the_synthesized_semantic_tree(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.params.get("path") or "")
        if request.url.params.get("path") == "outputs":
            return _entries({"name": "report.docx", "path": "outputs/report.docx", "type": "file", "size": 10})
        if request.url.params.get("path") == "semantic":
            raise AssertionError("walked into the synthesized semantic tree")
        return _entries(
            {"name": "outputs", "path": "outputs", "type": "dir"},
            {"name": "semantic", "path": "semantic", "type": "dir"},
        )

    client = _make_client(data_dir, monkeypatch, handler)
    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files").json()
    assert [f["path"] for f in body["files"]] == ["outputs/report.docx"]
    assert "semantic" not in requested


def test_semantic_toplevel_matches_the_archive_prefix() -> None:
    from app.api import kai
    from app.chat.kai_engine_files import SEMANTIC_TOPLEVEL

    assert kai._SEMANTIC_ARC_PREFIX == f"{SEMANTIC_TOPLEVEL}/"


def test_listing_skips_an_operators_own_template_tree(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict, tmp_path: Path
) -> None:
    """The engine sandbox holds the WHOLE template the archive packs, so a
    tree the operator's ``initial_workspace`` ships — one this repo never
    heard of — lands there too. The skip set is derived from that same
    template, so the tree is not even requested; a directory the template
    only reserved (a lone ``.gitkeep``) is, because that is where the turn
    writes."""
    from app.api import kai

    template = tmp_path / "template"
    (template / "data" / "pkg").mkdir(parents=True)
    (template / "data" / "pkg" / "_brief.md").write_text("reference")
    (template / "deliverables").mkdir()
    (template / "deliverables" / ".gitkeep").write_text("")
    monkeypatch.setattr(kai, "_workspace_template_root", lambda: template)
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.params.get("path") or ""
        requested.append(path)
        if path == "data":
            raise AssertionError("walked into the operator's own template tree")
        if path == "deliverables":
            return _entries({"name": "answer.md", "path": "deliverables/answer.md", "type": "file", "size": 10})
        return _entries(
            {"name": "data", "path": "data", "type": "dir"},
            {"name": "deliverables", "path": "deliverables", "type": "dir"},
            {"name": "scaffolds", "path": "scaffolds", "type": "dir"},
        )

    client = _make_client(data_dir, monkeypatch, handler)
    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files").json()
    assert [f["path"] for f in body["files"]] == ["deliverables/answer.md"]
    assert "data" not in requested and "scaffolds" not in requested


def test_listing_never_walks_the_sandbox_uploads_dir(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.params.get("path") or "")
        if request.url.params.get("path") == "uploads":
            raise AssertionError("walked into the sandbox uploads/ directory")
        return _entries(
            {"name": "uploads", "path": "uploads", "type": "dir"},
            {"name": "scaffolds", "path": "scaffolds", "type": "dir"},
        )

    client = _make_client(data_dir, monkeypatch, handler)
    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files").json()
    assert body["files"] == []
    assert "uploads" not in requested


def test_listing_engine_404_degrades_to_unsupported(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    """Unknown chat OR an engine predating the sandbox-files routes: both
    404 the root listing, both must read as supported=false, never a 5xx."""
    client = _make_client(data_dir, monkeypatch, lambda request: httpx.Response(404, json={"error": {}}))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"files": [], "truncated": False, "source": "engine", "supported": False}


def test_listing_engine_400_degrades_to_unsupported_not_a_502(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict, caplog: pytest.LogCaptureFixture
) -> None:
    """A 400 means "this chat cannot be served" (observed live: a session
    minted before the instance's provider switched TO kai-agent — its
    `chat_<hex>` id cannot key the engine's uuid-typed chat table, so the
    engine rejects it before an existence check ever runs, answering 400
    rather than the 404 an unknown-but-well-formed id gets). Same honest
    supported=false a 404 gives, not the outage a raw >=400 used to mean —
    and no traceback, because this is not a failure to warn about."""
    client = _make_client(data_dir, monkeypatch, lambda request: httpx.Response(400, json={"error": {}}))
    with caplog.at_level("WARNING"):
        resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"files": [], "truncated": False, "source": "engine", "supported": False}
    assert not any(r.exc_info for r in caplog.records)


@pytest.mark.parametrize("body", [b"", b"not json", b"<html>gateway</html>"])
def test_listing_engine_malformed_body_maps_to_502(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict, body: bytes
) -> None:
    """A 200 whose body is empty or not JSON is an engine fault, not a
    caller error — 502, never an unhandled 500 (Devin review on #1628)."""
    client = _make_client(data_dir, monkeypatch, lambda request: httpx.Response(200, content=body))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 502
    assert resp.json()["detail"]["kind"] == "engine_files_unavailable"


def test_listing_engine_unavailable_with_only_an_upload_still_502s(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    """An upload is an input, not a harvested deliverable: with no outputs
    to fall back on, a real engine outage must still 502 even when the
    session has an unrelated upload."""
    import app.api.chat_session_files as mod

    monkeypatch.setattr(
        mod,
        "_chat_upload_entries",
        lambda email, chat_id: [{"path": "uploads/input.csv", "name": "input.csv", "size_bytes": 3}],
    )
    client = _make_client(data_dir, monkeypatch, lambda request: httpx.Response(500))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 502
    assert resp.json()["detail"]["kind"] == "engine_files_unavailable"


def test_an_instance_without_an_engine_still_lists_the_uploads(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    import app.api.chat_session_files as mod
    from app.api import kai

    def _not_configured(user_email: str, session_id: str) -> tuple[str, int]:
        raise HTTPException(status_code=503, detail="kai_integration_not_configured")

    monkeypatch.setattr(kai, "mint_engine_session_token", _not_configured)
    monkeypatch.setattr(
        mod,
        "_chat_upload_entries",
        lambda email, chat_id: [{"path": "uploads/input.csv", "name": "input.csv", "size_bytes": 3}],
    )
    client = _make_client(data_dir, monkeypatch, lambda request: httpx.Response(500))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["supported"] is True
    assert [f["path"] for f in body["files"]] == ["uploads/input.csv"]


@pytest.mark.parametrize("status", [500, 502, 503])
def test_listing_engine_5xx_maps_to_502(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict, status: int
) -> None:
    client = _make_client(data_dir, monkeypatch, lambda request: httpx.Response(status))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 502
    assert resp.json()["detail"]["kind"] == "engine_files_unavailable"


def test_listing_engine_unreachable_maps_to_502(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = _make_client(data_dir, monkeypatch, handler)
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 502


def test_listing_failure_traceback_logged_once_per_session_not_every_poll(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict, caplog: pytest.LogCaptureFixture
) -> None:
    """The Files panel polls a live session every few seconds; a genuine
    engine outage that lasts minutes used to write one full traceback PER
    POLL — observed live as 8 and 3 identical tracebacks across two sessions
    in one evening, for a call chain that never changes. Only the first
    occurrence for a given chat id needs the traceback; later polls of the
    SAME outage still warn, just without repeating it."""
    poll_chat_id = "9c111111-2222-3333-4444-555555555555"
    client = _make_client(data_dir, monkeypatch, lambda request: httpx.Response(500), chat_id=poll_chat_id)
    with caplog.at_level("WARNING"):
        first = client.get(f"/api/chat/sessions/{poll_chat_id}/files")
        second = client.get(f"/api/chat/sessions/{poll_chat_id}/files")
    assert first.status_code == 502
    assert second.status_code == 502
    listing_records = [r for r in caplog.records if "engine listing unavailable" in r.message]
    assert len(listing_records) == 2
    assert listing_records[0].exc_info
    assert not listing_records[1].exc_info
    assert "repeat poll" in listing_records[1].message


@pytest.mark.parametrize("status", [401, 403])
def test_listing_engine_auth_rejection_is_502_not_empty(
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    minted: dict,
    status: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A JWT-contract misconfiguration must surface as an error, not as
    "this conversation has no files"."""
    client = _make_client(data_dir, monkeypatch, lambda request: httpx.Response(status))
    with caplog.at_level("ERROR"):
        resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 502
    assert any("rejected the host session JWT" in r.message for r in caplog.records)


def test_engine_listing_paths_revalidated(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    """Entries whose paths fail the same validation the download route
    enforces are dropped, not served."""

    def handler(request: httpx.Request) -> httpx.Response:
        return _entries(
            {"name": "passwd", "path": "../../etc/passwd", "type": "file", "size": 1},
            {"name": "ok.txt", "path": "ok.txt", "type": "file", "size": 2},
            {"name": "abs", "path": "/etc/shadow", "type": "file", "size": 3},
        )

    client = _make_client(data_dir, monkeypatch, handler)
    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files").json()
    assert [f["path"] for f in body["files"]] == ["ok.txt"]


def test_engine_listing_bounded_and_flagged_truncated(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    """A pathological (cyclic/enormous) engine tree stops at the request cap
    and reports truncated instead of walking forever."""

    def handler(request: httpx.Request) -> httpx.Response:
        d = request.url.params.get("path", "")
        nxt = f"{d}/deeper" if d else "deeper"
        return _entries(
            {"name": "deeper", "path": nxt, "type": "dir"},
            {"name": "f.txt", "path": f"{nxt}.f.txt", "type": "file", "size": 1},
        )

    client = _make_client(data_dir, monkeypatch, handler)
    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files").json()
    assert body["truncated"] is True
    assert body["supported"] is True


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------


def _download_handler(files: dict[str, bytes]):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/api/chat/{CHAT_ID}/sandbox/file/download"
        blob = files.get(request.url.params.get("path", ""))
        if blob is None:
            return httpx.Response(404, json={"error": {}})
        # The engine's own headers are advisory; the proxy must ignore them.
        return httpx.Response(200, content=blob, headers={"content-type": "text/html"})

    return handler


def test_download_streams_with_host_identical_headers(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    client = _make_client(data_dir, monkeypatch, _download_handler({"outputs/deck.pptx": b"pptx-bytes"}))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "outputs/deck.pptx"})
    assert resp.status_code == 200
    assert resp.content == b"pptx-bytes"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-disposition"] == 'attachment; filename="deck.pptx"'
    assert resp.headers["cache-control"] == "private, no-store"


def test_download_active_content_pinned_to_octet_stream(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    """page.html must come back non-renderable even though the engine said
    text/html — the media type is derived from the filename and pinned."""
    client = _make_client(data_dir, monkeypatch, _download_handler({"page.html": b"<script>alert(1)</script>"}))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "page.html"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/octet-stream")


def test_download_unknown_path_404(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    client = _make_client(data_dir, monkeypatch, _download_handler({}))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "nope.txt"})
    assert resp.status_code == 404


def test_download_engine_400_is_a_404_not_a_502(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    """Same id-cannot-be-served signal as the listing (see
    test_listing_engine_400_degrades_to_unsupported_not_a_502) — the
    download route has no harvested fallback to offer here, so the honest
    answer is the same 404 an unknown path gets, not an outage."""
    client = _make_client(data_dir, monkeypatch, lambda request: httpx.Response(400))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "report.docx"})
    assert resp.status_code == 404


def test_download_traversal_rejected_before_engine_call(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("engine must not be called for an invalid path")

    client = _make_client(data_dir, monkeypatch, handler)
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "../secret"})
    assert resp.status_code == 400
    assert minted["args"] == []


def test_download_content_length_over_cap_413(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    import app.api.chat_session_files as mod

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x", headers={"content-length": str(mod._MAX_PROXY_DOWNLOAD_BYTES + 1)})

    client = _make_client(data_dir, monkeypatch, handler)
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "huge.bin"})
    assert resp.status_code == 413


# ---------------------------------------------------------------------------
# Save to Library
# ---------------------------------------------------------------------------


def test_save_artefact_proxies_engine_bytes(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    import app.api.chat_session_files as mod  # noqa: F401 — patched below via corpus_ingest

    captured: dict = {}

    def _fake_create(*, owner_id: str, filename: str, data: bytes):
        captured.update(owner_id=owner_id, filename=filename, data=data)
        return {"file_id": "f1", "collection": {"slug": "sess-notes"}}

    from app import corpus_ingest

    monkeypatch.setattr(corpus_ingest, "create_single_file_artefact", _fake_create)
    monkeypatch.setattr("src.ingest.runner.ingest_file", lambda file_id: None)

    client = _make_client(data_dir, monkeypatch, _download_handler({"outputs/notes.md": b"# engine notes"}))
    resp = client.post(f"/api/chat/sessions/{CHAT_ID}/files/save-artefact", json={"path": "outputs/notes.md"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"artefact_slug": "sess-notes", "library_url": "/library/sess-notes"}
    assert captured == {"owner_id": TEST_USER["id"], "filename": "notes.md", "data": b"# engine notes"}


def test_save_artefact_unknown_engine_path_404(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    client = _make_client(data_dir, monkeypatch, _download_handler({}))
    resp = client.post(f"/api/chat/sessions/{CHAT_ID}/files/save-artefact", json={"path": "missing.md"})
    assert resp.status_code == 404


def test_save_artefact_bad_extension_415_without_engine_call(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("engine must not be called for an unsupported type")

    client = _make_client(data_dir, monkeypatch, handler)
    resp = client.post(f"/api/chat/sessions/{CHAT_ID}/files/save-artefact", json={"path": "blob.xyz"})
    assert resp.status_code == 415
    assert minted["args"] == []


def test_save_artefact_over_cap_413(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    from src.corpus_allowlist import MAX_UPLOAD_BYTES

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (MAX_UPLOAD_BYTES + 1))

    client = _make_client(data_dir, monkeypatch, handler)
    resp = client.post(f"/api/chat/sessions/{CHAT_ID}/files/save-artefact", json={"path": "big.md"})
    assert resp.status_code == 413


# ---------------------------------------------------------------------------
# Misconfiguration
# ---------------------------------------------------------------------------


def test_kai_provider_without_engine_url_is_502(data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict) -> None:
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    import app.api.chat_session_files as mod

    app = FastAPI()
    app.include_router(mod.router)
    app.state.chat_repo = _FakeChatRepo({CHAT_ID: TEST_USER["email"]})
    app.state.chat_config = SimpleNamespace(provider="kai-agent", kai_agent_url="")
    app.dependency_overrides[mod.require_chat_access] = lambda: TEST_USER
    resp = TestClient(app).get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 502


def test_source_guard_engine_calls_only_after_validation() -> None:
    """Source-text guard, engine edition: the download/save bodies validate
    the path before any engine helper call, and the mint only ever runs
    off-loop (asyncio.to_thread).

    download_session_file no longer branches on _files_source itself (TEAG-234
    extracted that into the shared download_file_for_chat, reused by the
    agent-job download route too) — it now validates, then delegates. The
    guard follows the split: validation precedes the delegate call in
    download_session_file, and the engine branch is still there, in the
    function it delegates to.
    """
    src = (Path(__file__).parent.parent / "app" / "api" / "chat_session_files.py").read_text()
    assert "asyncio.to_thread(mint_engine_session_token" in src

    def _body_of(fn: str) -> str:
        body = src[src.index(fn) :]
        nxt = body.find("\nasync def")
        return body[: nxt if nxt != -1 else len(body)]

    download_body = _body_of("async def download_session_file")
    validate_at = download_body.index("_validate_rel_path")
    delegate_at = download_body.index("download_file_for_chat")
    assert validate_at < delegate_at, (
        "download_session_file: path validation must precede the download_file_for_chat delegate"
    )
    assert "_files_source" in _body_of("async def download_file_for_chat")

    save_body = _body_of("async def save_session_file_as_artefact")
    validate_at = save_body.index("_validate_rel_path")
    engine_at = save_body.index("_files_source")
    assert validate_at < engine_at, "save_session_file_as_artefact: path validation must precede the engine branch"


@pytest.mark.anyio
async def test_mid_stream_cap_abort_closes_the_engine_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """A cap hit mid-stream raises while Starlette's cleanup BackgroundTask
    never runs (it only fires after a normal finish) — the iterator itself
    must close the upstream response + client, or the httpx connection leaks
    (Devin review on #1628)."""
    from app.chat.kai_engine_files import EngineFileTooLarge, open_engine_download

    async def _body():
        yield b"x" * 70_000
        yield b"x" * 70_000

    # Streamed body => no Content-Length, so the preflight cannot refuse it.
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=_body()))
    opened = await open_engine_download(
        base_url="http://engine.test",
        chat_id=CHAT_ID,
        path="huge.bin",
        token="jwt",
        max_bytes=100_000,
        transport=transport,
    )
    assert opened is not None
    iterator, handle = opened
    with pytest.raises(EngineFileTooLarge):
        async for _ in iterator:
            pass
    assert handle._client.is_closed


# ---------------------------------------------------------------------------
# Preview / raw over the engine sandbox
#
# The default provider IS kai-agent, so a preview that only worked on the host
# branch would be a preview no production instance ever renders.
# ---------------------------------------------------------------------------


def _deck_bytes() -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "ppt/slides/slide1.xml",
            '<?xml version="1.0"?><p:sld xmlns:p="p" xmlns:a="a">'
            "<a:p><a:r><a:t>Rapid vs Full</a:t></a:r></a:p>"
            "<a:p><a:r><a:t>Side-by-side comparison</a:t></a:r></a:p></p:sld>",
        )
    return buf.getvalue()


def test_preview_reads_a_deck_out_of_the_engine_sandbox(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    client = _make_client(data_dir, monkeypatch, _download_handler({"outputs/deck.pptx": _deck_bytes()}))
    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files/preview", params={"path": "outputs/deck.pptx"}).json()
    assert body["kind"] == "slides"
    assert body["slides"][0]["title"] == "Rapid vs Full"
    assert body["slides"][0]["lines"] == ["Side-by-side comparison"]


def test_preview_over_the_engine_declines_a_file_past_the_glance_ceiling(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    """`fetch_engine_file_bytes` raises past its cap; the preview turns that
    into "download it", never a 5xx — the row's download button still works."""
    import app.api.chat_session_files as mod

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"x",
            headers={"content-length": str(mod._PREVIEW_MAX_BYTES + 1)},
        )

    client = _make_client(data_dir, monkeypatch, handler)
    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files/preview", params={"path": "big.md"}).json()
    assert body["kind"] == "none"
    assert "download" in body["reason"].lower()


def test_preview_does_not_call_the_engine_for_an_image(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    """An image is drawn by the browser from …/raw, so describing it must
    cost no engine round-trip and no JWT mint."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("engine must not be called to describe an image")

    client = _make_client(data_dir, monkeypatch, handler)
    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files/preview", params={"path": "chart.png"}).json()
    assert body["kind"] == "image"
    assert minted["args"] == []


def test_raw_streams_engine_bytes_inline_with_the_pinned_media_type(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    client = _make_client(data_dir, monkeypatch, _download_handler({"chart.png": b"\x89PNG\r\n\x1a\n"}))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/raw", params={"path": "chart.png"})
    assert resp.status_code == 200
    # The engine's handler claims text/html; the map wins, as on download.
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["content-disposition"].startswith("inline")
    assert resp.headers["x-frame-options"] == "SAMEORIGIN"


def test_raw_over_the_engine_refuses_active_content_before_any_call(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("engine must not be called for a non-viewable type")

    client = _make_client(data_dir, monkeypatch, handler)
    assert client.get(f"/api/chat/sessions/{CHAT_ID}/files/raw", params={"path": "page.html"}).status_code == 415
    assert minted["args"] == []


@pytest.mark.anyio
async def test_a_child_directory_400_is_not_swallowed() -> None:
    """A 400 on the ROOT means "no files channel for this chat" — that is the
    malformed-id case this module handles. A 400 on a child cannot mean that:
    the same chat id already passed the root. Swallowing it would drop that
    directory's files from an answer that still reports itself complete."""

    from app.chat.kai_engine_files import EngineFilesUnavailable, fetch_engine_listing

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("path"):
            return httpx.Response(400, json={"error": "bad path"})
        return httpx.Response(
            200,
            json={"entries": [{"name": "reports", "type": "dir", "path": "reports"}]},
        )

    with pytest.raises(EngineFilesUnavailable):
        await fetch_engine_listing(
            base_url="http://engine",
            chat_id="11111111-1111-1111-1111-111111111111",
            token="jwt",
            max_files=100,
            transport=httpx.MockTransport(handler),
        )


@pytest.mark.anyio
async def test_an_outputs_subfolder_is_never_walked_or_counted_as_truncation() -> None:
    from app.chat.kai_engine_files import fetch_engine_listing

    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.params.get("path") or ""
        requested.append(path)
        if path == "":
            return httpx.Response(200, json={"entries": [{"name": "outputs", "type": "dir", "path": "outputs"}]})
        if path == "outputs":
            return httpx.Response(
                200,
                json={
                    "entries": [
                        {"name": "summary.docx", "type": "file", "path": "outputs/summary.docx", "size": 4},
                        {"name": "site", "type": "dir", "path": "outputs/site"},
                    ]
                },
            )
        return httpx.Response(500)

    listing = await fetch_engine_listing(
        base_url="http://engine",
        chat_id="11111111-1111-1111-1111-111111111111",
        token="jwt",
        max_files=100,
        transport=httpx.MockTransport(handler),
    )

    assert listing is not None
    files, truncated = listing
    assert [f["path"] for f in files] == ["outputs/summary.docx"]
    assert truncated is False
    assert "outputs/site" not in requested


def test_engine_file_routes_use_the_alias_for_a_docker_born_conversation(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, minted: dict
) -> None:
    """The Files panel of a ``chat_<hex>`` conversation continued on the engine
    asks the engine under the same uuid alias the turns use."""
    from app.chat.runtime_handoff import engine_chat_key

    chat_id = "chat_ab12cd34ef56"
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return _entries({"name": "outputs", "path": "outputs", "type": "dir"})

    client = _make_client(data_dir, monkeypatch, handler, chat_id=chat_id)
    r = client.get(f"/api/chat/sessions/{chat_id}/files")
    assert r.status_code == 200, r.text
    assert seen and all(p.startswith(f"/api/chat/{engine_chat_key(chat_id)}/sandbox/") for p in seen)
    assert minted["args"] and all(args[1] == chat_id for args in minted["args"])
