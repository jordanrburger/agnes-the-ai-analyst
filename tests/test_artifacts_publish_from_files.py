"""The two "Publish" actions that turn an existing file into an artifact.

``POST /api/collections/{collection_id}/files/{file_id}/publish`` (the
Library file detail page) and ``POST /api/chat/sessions/{chat_id}/files/
publish`` (the chat Files panel) both read a file's bytes through their
module's existing read path and hand them to the Artifacts service.

The service is Postgres-only (A3), so these tests swap it for a recorder:
what is pinned here is the routing contract -- which bytes reach ``create``
and under which content key, the type gate, and that a DuckDB-backed
instance fails clean with the typed ``501`` when nothing is faked.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.chat.workdir import _safe_email_dir
from tests.test_chat_kai_engine_files import CHAT_ID, TEST_USER, _download_handler, _make_client
from tests.test_chat_session_files import CHAT_ID as LOCAL_CHAT_ID
from tests.test_chat_session_files import TEST_USER as LOCAL_USER
from tests.test_chat_session_files import _make_app


class _RecordingService:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def create(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        return {"id": "pub_1", "title": kwargs["title"], "visibility": kwargs["visibility"]}


@pytest.fixture
def fake_service(monkeypatch: pytest.MonkeyPatch) -> _RecordingService:
    svc = _RecordingService()
    # Both handlers import `_service` from app.api.artifacts at call time.
    monkeypatch.setattr("app.api.artifacts._service", lambda: svc)
    return svc


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _collection_with_file(seeded_app, filename: str, body: bytes, ctype: str) -> tuple[str, str]:
    c = seeded_app["client"]
    r = c.post("/api/collections", json={"name": f"Publish {filename}"}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    r = c.post(
        f"/api/collections/{cid}/files",
        files={"files": (filename, io.BytesIO(body), ctype)},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code in (200, 201), r.text
    return cid, r.json()[0]["file_id"]


# ---------------------------------------------------------------------------
# Library file -> artifact
# ---------------------------------------------------------------------------


def test_collection_markdown_file_publishes_its_bytes(seeded_app, fake_service):
    cid, fid = _collection_with_file(seeded_app, "notes.md", b"# Title\n\nbody", "text/markdown")

    r = seeded_app["client"].post(
        f"/api/collections/{cid}/files/{fid}/publish", json={}, headers=_auth(seeded_app["admin_token"])
    )

    assert r.status_code == 201, r.text
    assert r.json()["id"] == "pub_1"
    [call] = fake_service.calls
    assert call["content"] == {"markdown": "# Title\n\nbody"}
    assert call["title"] == "notes.md"  # defaults to the filename


def test_collection_non_document_file_is_415(seeded_app, fake_service):
    cid, fid = _collection_with_file(seeded_app, "notes.txt", b"plain", "text/plain")

    r = seeded_app["client"].post(
        f"/api/collections/{cid}/files/{fid}/publish", json={}, headers=_auth(seeded_app["admin_token"])
    )

    assert r.status_code == 415, r.text
    assert fake_service.calls == []


def test_collection_publish_answers_artifacts_disabled_while_the_switch_is_off(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    cid, fid = _collection_with_file(seeded_app, "page.html", b"<p>hi</p>", "text/html")

    r = seeded_app["client"].post(
        f"/api/collections/{cid}/files/{fid}/publish", json={}, headers=_auth(seeded_app["admin_token"])
    )

    assert r.status_code == 404, r.text
    assert r.json()["detail"] == {"error": "artifacts_disabled"}


def test_collection_publish_fails_clean_on_duckdb(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    cid, fid = _collection_with_file(seeded_app, "page.html", b"<p>hi</p>", "text/html")

    r = seeded_app["client"].post(
        f"/api/collections/{cid}/files/{fid}/publish", json={}, headers=_auth(seeded_app["admin_token"])
    )

    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


# ---------------------------------------------------------------------------
# Chat session file -> artifact (engine-backed files source)
# ---------------------------------------------------------------------------


@pytest.fixture
def minted(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api import kai

    monkeypatch.setattr(kai, "mint_engine_session_token", lambda email, sid: ("test-engine-jwt", 2_000_000_000))


def test_session_html_file_publishes_engine_bytes(tmp_path: Path, monkeypatch, minted, fake_service):
    client = _make_client(tmp_path, monkeypatch, _download_handler({"outputs/report.html": b"<h1>R</h1>"}))

    r = client.post(
        f"/api/chat/sessions/{CHAT_ID}/files/publish", json={"path": "outputs/report.html", "title": "Report"}
    )

    assert r.status_code == 201, r.text
    [call] = fake_service.calls
    assert call["content"] == {"html": "<h1>R</h1>"}
    assert call["title"] == "Report"
    assert call["actor"] == {"id": TEST_USER["id"]}


def test_session_non_document_file_is_415_without_engine_call(tmp_path: Path, monkeypatch, minted, fake_service):
    def handler(request):
        raise AssertionError("engine must not be called for an unsupported type")

    client = _make_client(tmp_path, monkeypatch, handler)

    r = client.post(f"/api/chat/sessions/{CHAT_ID}/files/publish", json={"path": "data.csv"})

    assert r.status_code == 415, r.text
    assert fake_service.calls == []

def test_session_html_file_publishes_local_bytes(tmp_path: Path, monkeypatch, fake_service):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = tmp_path / "users" / _safe_email_dir(LOCAL_USER["email"]) / "sessions" / LOCAL_CHAT_ID
    (session / "outputs").mkdir(parents=True)
    (session / "outputs" / "report.html").write_bytes(b"<h1>R</h1>")
    client = TestClient(_make_app(data_dir=tmp_path, sandbox_ids={LOCAL_CHAT_ID: f"agnes-chatsbx-{LOCAL_CHAT_ID}"}))

    r = client.post(
        f"/api/chat/sessions/{LOCAL_CHAT_ID}/files/publish", json={"path": "outputs/report.html", "title": "Report"}
    )

    assert r.status_code == 201, r.text
    [call] = fake_service.calls
    assert call["content"] == {"html": "<h1>R</h1>"}
    assert call["title"] == "Report"
    assert call["actor"] == {"id": LOCAL_USER["id"]}


def test_session_non_document_file_is_415(tmp_path: Path, monkeypatch, fake_service):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = tmp_path / "users" / _safe_email_dir(LOCAL_USER["email"]) / "sessions" / LOCAL_CHAT_ID
    session.mkdir(parents=True)
    (session / "data.csv").write_bytes(b"a,b")
    client = TestClient(_make_app(data_dir=tmp_path, sandbox_ids={LOCAL_CHAT_ID: f"agnes-chatsbx-{LOCAL_CHAT_ID}"}))

    r = client.post(f"/api/chat/sessions/{LOCAL_CHAT_ID}/files/publish", json={"path": "data.csv"})

    assert r.status_code == 415, r.text
    assert fake_service.calls == []
