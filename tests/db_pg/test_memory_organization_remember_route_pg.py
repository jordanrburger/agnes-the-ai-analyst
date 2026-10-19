from __future__ import annotations

import json
import uuid

import pytest
import sqlalchemy as sa

pytestmark = [pytest.mark.pg, pytest.mark.pg_only]

FACT = "Our fiscal year starts in July."


@pytest.fixture
def remember_env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("suggesting a fact for everyone is Postgres-only")
    import app.api.agent_memory as am
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo

    monkeypatch.setattr(am, "organization_capture_available", lambda: True)
    monkeypatch.setattr(am, "enqueue_direct_improvement", lambda: True)
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id, owner_user_id="admin1", name="Support Bot", slug="support-bot", memory_write_mode="propose"
    )
    session = chat_session_repo().create_session(user_email="admin@test.com", surface=Surface.API, agent_id=agent_id)
    return seeded_app_both, session.id


def test_an_organization_remember_over_rest_queues_one_unconfirmed_signal_and_audits_it(remember_env):
    from src.db_pg import get_engine

    env, session_id = remember_env
    resp = env["client"].post(
        f"/api/v1/sessions/{session_id}/memories",
        json={"content": FACT, "scope": "organization"},
        headers={"Authorization": f"Bearer {env['admin_token']}"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "queued_for_review" and body["id"]
    with get_engine().connect() as conn:
        signals = conn.execute(
            sa.text("SELECT id, thread_id, user_id, confirmed_by_user, origin FROM memory_signals")
        ).fetchall()
        audit = conn.execute(
            sa.text("SELECT result, params FROM audit_log WHERE action = 'agent.memory.write'")
        ).fetchall()
        notes = conn.execute(sa.text("SELECT count(*) FROM memory_items WHERE provenance = 'note'")).scalar()
    assert len(signals) == 1
    signal = signals[0]
    assert signal.id == body["id"]
    assert (signal.thread_id, signal.user_id, signal.origin) == (session_id, "admin1", "explicit_capture")
    assert signal.confirmed_by_user is False
    assert notes == 0
    assert len(audit) == 1
    assert audit[0].result == "success:queued_for_review"
    params = audit[0].params if isinstance(audit[0].params, dict) else json.loads(audit[0].params)
    assert params["scope"] == "organization"
    assert params["signal_id"] == signal.id
    assert FACT not in str(params)
