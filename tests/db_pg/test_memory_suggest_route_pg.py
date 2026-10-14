from __future__ import annotations

import json
import uuid

import pytest
import sqlalchemy as sa

pytestmark = [pytest.mark.pg, pytest.mark.pg_only]

NOTE_TEXT = "Our fiscal year starts in July."


@pytest.fixture
def suggest_env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("suggesting a note for everyone is Postgres-only")
    from src.corporate_memory import explicit_capture
    from src.repositories import agent_memories_repo, agents_repo

    monkeypatch.setattr(explicit_capture, "organization_capture_available", lambda: True)
    monkeypatch.setattr(explicit_capture, "_enqueue", lambda: True)
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="admin1", name="Support Bot", slug="support-bot")
    memory_id = str(uuid.uuid4())
    agent_memories_repo().create(
        id=memory_id,
        agent_id=agent_id,
        owner_user_id="admin1",
        content=NOTE_TEXT,
        source_session_id="s1",
        status="pending",
    )
    return seeded_app_both, agent_id, memory_id


def test_patching_suggest_writes_one_confirmed_signal_and_one_audit_row(suggest_env):
    from src.db_pg import get_engine

    env, agent_id, memory_id = suggest_env
    resp = env["client"].patch(
        f"/api/v1/agents/{agent_id}/memories/{memory_id}",
        json={"action": "suggest"},
        headers={"Authorization": f"Bearer {env['admin_token']}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "suggested"
    with get_engine().connect() as conn:
        signals = conn.execute(sa.text("SELECT id, user_id, confirmed_by_user FROM memory_signals")).fetchall()
        audit = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'agent.memory.suggest'")
        ).fetchall()
    assert len(signals) == 1
    assert signals[0].confirmed_by_user is True and signals[0].user_id == "admin1"
    assert len(audit) == 1
    params = audit[0].params if isinstance(audit[0].params, dict) else json.loads(audit[0].params)
    assert params["signal_id"] == signals[0].id
    assert NOTE_TEXT not in str(params)
