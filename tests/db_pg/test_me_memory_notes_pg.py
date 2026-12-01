from __future__ import annotations

import hashlib
import uuid

import pytest

pytestmark = [pytest.mark.pg, pytest.mark.pg_only]

ADMIN = {"id": "admin1", "email": "admin@test.com"}


def _mint_pat(
    user: dict, *, surface: str = "stack", typ: str = "pat", agent_id: str | None = None, scope: str | None = None
) -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    extra = {k: v for k, v in {"agent_id": agent_id, "scope": scope}.items() if v}
    jwt_token = create_access_token(
        user_id=user["id"], email=user["email"], token_id=token_id, typ=typ, extra_claims=extra or None
    )
    access_token_repo().create(
        id=token_id,
        user_id=user["id"],
        name="laptop",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface=surface,
        **({"agent_id": agent_id} if agent_id else {}),
    )
    return jwt_token


@pytest.fixture
def laptop(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("personal memory notes are Postgres-only")
    import app.chat.user_memory as um
    from src.corporate_memory import explicit_capture

    monkeypatch.setattr(um, "chat_user_memory_available", lambda: True)
    monkeypatch.setattr(explicit_capture, "_enqueue", lambda: True)
    pat = _mint_pat(ADMIN)
    return {"client": seeded_app_both["client"], "headers": {"Authorization": f"Bearer {pat}"}, "pat": pat, "um": um}


def test_a_laptop_token_saves_an_active_note_with_its_session_and_takes_it_back(laptop):
    client, headers = laptop["client"], laptop["headers"]
    body = {"content": "Report volumes in litres.", "client": "claude_code", "client_session_id": "sess-1"}
    created = client.post("/api/me/memory/notes", json=body, headers=headers)
    assert created.status_code == 201, created.text
    note = created.json()
    assert (note["status"], note["scope"], note["client"], note["client_session_id"]) == (
        "active",
        "personal",
        "claude_code",
        "sess-1",
    )

    listed = client.get("/api/me/memory/notes", params={"status": "active"}, headers=headers)
    assert listed.status_code == 200, listed.text
    rows = {row["id"]: row for row in listed.json()["data"]}
    assert rows[note["id"]]["client_session_id"] == "sess-1" and rows[note["id"]]["source_session_id"] is None

    assert client.post("/api/me/memory/notes", json={**body, "client": "vim"}, headers=headers).status_code == 422
    half = client.post("/api/me/memory/notes", json={"content": "x", "client": "codex"}, headers=headers)
    assert (half.status_code, half.json()["detail"]["code"]) == (400, "invalid_client_session_id")

    assert client.delete(f"/api/me/memory/notes/{note['id']}", headers=headers).status_code == 204
    archived = client.get("/api/me/memory/notes", params={"status": "archived"}, headers=headers).json()["data"]
    first_removal = {row["id"]: row["archived_at"] for row in archived}[note["id"]]
    assert client.delete(f"/api/me/memory/notes/{note['id']}", headers=headers).status_code == 204
    archived = client.get("/api/me/memory/notes", params={"status": "archived"}, headers=headers).json()["data"]
    assert {row["id"]: row["archived_at"] for row in archived}[note["id"]] == first_removal


def test_remember_over_a_personal_token_writes_the_same_notebook_and_an_agent_token_cannot(laptop):
    from src.repositories import agents_repo
    from tests._notebook import note

    um = laptop["um"]
    assert um.caller_may_remember(f"Bearer {laptop['pat']}") is True
    result = um.remember_from_chat(
        f"Bearer {laptop['pat']}", content="Answer in Czech.", client="codex", client_session_id="thread-7"
    )
    assert result["ok"] is True and result["status"] == "active"
    assert "agnes memory notes remove" in result["message"]
    row = note(agents_repo().get_or_create_default("admin1"), result["id"])
    assert (row["client"], row["client_session_id"], row["source_session_id"]) == ("codex", "thread-7", None)
    assert row["agent_id"] == agents_repo().get_or_create_default("admin1")["id"]

    typo = um.remember_from_chat(
        f"Bearer {laptop['pat']}", content="Our fiscal year starts in July.", scope="organizatoin"
    )
    assert (typo["ok"], typo["code"]) == (False, "invalid_scope")

    agent_pat = _mint_pat(ADMIN, typ="agent_pat", agent_id=row["agent_id"])
    assert um.remember_from_chat(f"Bearer {agent_pat}", content="x") == {"ok": False, "code": "not_a_chat_session"}
    assert um.caller_may_remember(f"Bearer {agent_pat}") is False
    scoped_pat = _mint_pat(ADMIN, scope="telemetry")
    assert um.remember_from_chat(f"Bearer {scoped_pat}", content="x") == {"ok": False, "code": "not_a_chat_session"}
    scoped = laptop["client"].post(
        "/api/me/memory/notes", json={"content": "x"}, headers={"Authorization": f"Bearer {scoped_pat}"}
    )
    assert scoped.status_code in (401, 403), scoped.text

    um.set_personal_mode("admin1", "off")
    refused = laptop["client"].post("/api/me/memory/notes", json={"content": "x"}, headers=laptop["headers"])
    assert (refused.status_code, refused.json()["detail"]["code"]) == (403, "memory_writes_disabled")

    from app.auth.jwt import create_access_token

    sandbox = create_access_token("admin1", "admin@test.com", extra_claims={"scope": "chat", "chat_session_id": "s1"})
    from tests.helpers.auth import mint_mcp_oauth_token

    connector = mint_mcp_oauth_token("admin1", "admin@test.com")
    for token in (sandbox, connector):
        headers = {"Authorization": f"Bearer {token}"}
        blocked = laptop["client"].post("/api/me/memory/notes", json={"content": "x"}, headers=headers)
        assert (blocked.status_code, blocked.json()["detail"]["code"]) == (403, "sandbox_credential_not_allowed")
        assert laptop["client"].get("/api/me/memory/notes", headers=headers).status_code == 403


def test_suggesting_for_everyone_waits_for_organisation_capture(laptop, monkeypatch):
    import sqlalchemy as sa

    import app.api.agent_memory as am
    from src.corporate_memory import explicit_capture
    from src.db_pg import get_engine

    client, headers = laptop["client"], laptop["headers"]
    body = {"content": "Our fiscal year starts in July.", "scope": "organization"}

    monkeypatch.setattr(explicit_capture, "organization_capture_available", lambda: False)
    refused = client.post("/api/me/memory/notes", json=body, headers=headers)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (501, "organization_scope_unavailable")

    monkeypatch.setattr(explicit_capture, "organization_capture_available", lambda: True)
    monkeypatch.setattr(am, "organization_capture_available", lambda: True)
    suggested = client.post("/api/me/memory/notes", json=body, headers=headers)
    assert suggested.status_code == 201, suggested.text
    assert suggested.json()["status"] == "suggested" and suggested.json()["signal_id"]
    with get_engine().connect() as conn:
        signals = conn.execute(sa.text("SELECT id, confirmed_by_user, evidence_quote FROM memory_signals")).fetchall()
    assert [(s.id, s.confirmed_by_user, s.evidence_quote) for s in signals] == [
        (suggested.json()["signal_id"], True, body["content"])
    ]
    taken_back = client.delete(f"/api/me/memory/notes/{suggested.json()['id']}", headers=headers)
    assert (taken_back.status_code, taken_back.json()["detail"]["code"]) == (409, "memory_suggested")
