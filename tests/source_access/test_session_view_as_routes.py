from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from tests.source_access import test_session_origin as _origin
from tests.source_access.test_session_audience_routes import _make_private
from tests.source_access.test_session_origin import _auth, _grantee_session

env = _origin.env

TICKET = SimpleNamespace(viewer_user_id="admin_viewer", target_user_id="viewed")


def _view_as(monkeypatch) -> None:
    from app.auth import view_as

    monkeypatch.setattr(view_as, "active_ticket", lambda: TICKET)


def _private_in(repo, monkeypatch, session_id: str) -> None:
    real = repo.get_session

    def _get(sid):
        session = real(sid)
        if session is not None and sid == session_id:
            return dataclasses.replace(session, private_since=datetime.now(UTC))
        return session

    monkeypatch.setattr(repo, "get_session", _get)


@pytest.fixture
def chat_client():
    from tests.test_chat_api import _make_app

    return TestClient(_make_app(chat_enabled=True))


@pytest.mark.parametrize(
    ("private", "viewing_as", "status"), [(True, True, 404), (True, False, 200), (False, True, 200)]
)
def test_the_transcript_of_a_private_session_is_hidden_under_view_as(
    chat_client, monkeypatch, private, viewing_as, status
):
    created = chat_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = chat_client.app.state.chat_repo
    repo.append_message(session_id=created["id"], role="assistant", content="rows")
    if private:
        _private_in(repo, monkeypatch, created["id"])
    if viewing_as:
        _view_as(monkeypatch)
    r = chat_client.get(f"/api/chat/sessions/{created['id']}/messages")
    assert r.status_code == status, r.text
    paged = chat_client.get(f"/api/chat/sessions/{created['id']}/messages", params={"limit": 5})
    assert paged.status_code == status, paged.text


def test_the_files_of_a_private_session_are_hidden_under_view_as(monkeypatch):
    from app.api.chat_session_files import _owned_session_and_row_or_404

    session = SimpleNamespace(user_email="s@x.com", private_since=datetime.now(UTC))
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(chat_repo=SimpleNamespace(get_session=lambda sid: session))),
        state=SimpleNamespace(),
    )
    user = {"id": "u_s", "email": "s@x.com"}
    assert _owned_session_and_row_or_404(request, "chat_" + "a" * 32, user)[1] is session
    _view_as(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        _owned_session_and_row_or_404(request, "chat_" + "a" * 32, user)
    assert exc.value.status_code == 404


@pytest.mark.parametrize("suffix", ["", "/artifacts"])
def test_the_starters_private_agent_session_is_hidden_under_view_as(env, monkeypatch, suffix):
    session_id, grantee_token = _grantee_session(env, monkeypatch)
    _make_private(monkeypatch, session_id)
    assert env["client"].get(f"/api/v1/sessions/{session_id}{suffix}", headers=_auth(grantee_token)).status_code == 200
    _view_as(monkeypatch)
    r = env["client"].get(f"/api/v1/sessions/{session_id}{suffix}", headers=_auth(grantee_token))
    assert r.status_code == 404, r.text
    assert r.json()["detail"]["code"] == "session_not_found"


def test_a_session_that_is_not_private_stays_readable_under_view_as(env, monkeypatch):
    session_id, grantee_token = _grantee_session(env, monkeypatch)
    _view_as(monkeypatch)
    r = env["client"].get(f"/api/v1/sessions/{session_id}", headers=_auth(grantee_token))
    assert r.status_code == 200, r.text


def _private_in_lists(repo, monkeypatch, session_id: str) -> None:
    real = repo.list_sessions

    def _list(*args, **kwargs):
        return [
            dataclasses.replace(s, private_since=datetime.now(UTC)) if s.id == session_id else s
            for s in real(*args, **kwargs)
        ]

    monkeypatch.setattr(repo, "list_sessions", _list)


@pytest.mark.parametrize("params", [{}, {"limit": 5}, {"all": "true"}])
@pytest.mark.parametrize(("viewing_as", "listed"), [(True, False), (False, True)])
def test_a_private_session_is_not_listed_under_view_as(chat_client, monkeypatch, params, viewing_as, listed):
    repo = chat_client.app.state.chat_repo
    private = chat_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo.append_message(session_id=private["id"], role="user", content="Which region sells more?")
    shared = chat_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo.append_message(session_id=shared["id"], role="user", content="Why did MRR dip?")
    _private_in_lists(repo, monkeypatch, private["id"])
    if viewing_as:
        _view_as(monkeypatch)
    r = chat_client.get("/api/chat/sessions", params=params)
    assert r.status_code == 200, r.text
    body = r.json()
    ids = {row["id"] for row in (body["sessions"] if isinstance(body, dict) else body)}
    assert shared["id"] in ids
    assert (private["id"] in ids) is listed
