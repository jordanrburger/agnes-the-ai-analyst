from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from tests.source_access import test_session_origin as _origin
from tests.source_access.test_session_origin import _agent_pat, _auth, _grantee_session, _owner_session

env = _origin.env


def _make_private(monkeypatch, session_id: str) -> None:
    from app.api import agent_sessions
    from src.repositories import chat_session_repo

    real = chat_session_repo()

    class _Repo:
        def __getattr__(self, name):
            return getattr(real, name)

        def get_session(self, sid):
            session = real.get_session(sid)
            if session is not None and sid == session_id:
                return dataclasses.replace(session, private_since=datetime.now(UTC))
            return session

    monkeypatch.setattr(agent_sessions, "chat_session_repo", lambda: _Repo())


@pytest.mark.parametrize("suffix", ["", "/artifacts", "/artifacts/art_1"])
def test_the_agent_owner_cannot_read_a_grantees_private_session(env, monkeypatch, suffix):
    session_id, _ = _grantee_session(env, monkeypatch)
    _make_private(monkeypatch, session_id)
    r = env["client"].get(f"/api/v1/sessions/{session_id}{suffix}", headers=_auth(env["owner_token"]))
    assert r.status_code == 404, r.text
    assert r.json()["detail"]["code"] == "session_not_found"


def test_the_agent_pat_cannot_read_a_grantees_private_session(env, monkeypatch):
    session_id, _ = _grantee_session(env, monkeypatch)
    _make_private(monkeypatch, session_id)
    r = env["client"].get(f"/api/v1/sessions/{session_id}", headers=_auth(_agent_pat(env)))
    assert r.status_code == 404, r.text


def test_the_agent_owner_cannot_drive_a_grantees_private_session(env, monkeypatch):
    from app.api import agent_sessions

    session_id, _ = _grantee_session(env, monkeypatch)
    _make_private(monkeypatch, session_id)
    foreign: list[str] = []
    monkeypatch.setattr(agent_sessions, "mark_driven_by_foreign_principal", foreign.append)
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages", json={"input": "hi"}, headers=_auth(env["owner_token"])
    )
    assert r.status_code == 404, r.text
    assert foreign == []


def test_the_starter_still_reads_their_private_session(env, monkeypatch):
    session_id, grantee_token = _grantee_session(env, monkeypatch)
    _make_private(monkeypatch, session_id)
    r = env["client"].get(f"/api/v1/sessions/{session_id}", headers=_auth(grantee_token))
    assert r.status_code == 200, r.text


def test_the_owners_own_agent_pat_reads_the_owners_private_session(env, monkeypatch):
    session_id = _owner_session(env, monkeypatch)
    _make_private(monkeypatch, session_id)
    r = env["client"].get(f"/api/v1/sessions/{session_id}", headers=_auth(_agent_pat(env)))
    assert r.status_code == 200, r.text


def test_a_grantees_session_that_is_not_private_stays_readable_by_the_owner(env, monkeypatch):
    session_id, _ = _grantee_session(env, monkeypatch)
    r = env["client"].get(f"/api/v1/sessions/{session_id}", headers=_auth(env["owner_token"]))
    assert r.status_code == 200, r.text
