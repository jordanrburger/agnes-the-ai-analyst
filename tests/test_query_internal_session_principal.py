"""FIX 3: _run_internal_query must handle SessionPrincipal.

Tests:
- co-session token SELECT * FROM agnes_sessions → 200 with 0 rows (not 500)
"""
from __future__ import annotations

import json
import time

import pytest

from src.db import get_system_db


def _seed_query_co_env(conn):
    """Seed two users + a co-session, return co_session_id."""
    from src.repositories.users import UserRepository
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface

    UserRepository(conn).create(id="qu1", email="qa@q.com", name="A")
    UserRepository(conn).create(id="qu2", email="qb@q.com", name="B")

    repo = ChatRepository(conn)
    s0 = repo.create_session(user_email="qa@q.com", surface=Surface.WEB)
    s1 = repo.fork_session_as_co_session(
        s0.id,
        owner_email="qa@q.com", owner_user_id="qu1",
        invitee_email="qb@q.com", invitee_user_id="qu2",
    )
    return s1.id


@pytest.fixture
def query_co_app(e2e_env, shared_app):
    conn = get_system_db()
    co_id = _seed_query_co_env(conn)
    conn.close()
    from fastapi.testclient import TestClient
    app = shared_app
    client = TestClient(app, raise_server_exceptions=False)
    from app.auth.access import mint_co_session_jwt
    token = mint_co_session_jwt(co_id)
    yield client, token, co_id


def test_query_internal_co_token_returns_200_zero_rows(query_co_app):
    """co-session token SELECT * FROM agnes_sessions → 200 with 0 rows, not 500."""
    client, token, co_id = query_co_app
    r = client.post(
        "/api/query",
        json={"sql": "SELECT * FROM agnes_sessions", "limit": 10},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code != 500, f"Got 500 (crash): {r.text}"
    assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
    data = r.json()
    # Must return 0 rows — empty identity shim → no rows match the filter
    assert data["row_count"] == 0, f"Expected 0 rows, got {data['row_count']}"
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(action="query.internal")
    assert len(entries) == 1
    entry = entries[0]
    assert entry["user_id"] is None
    params = json.loads(entry["params"])
    assert params["principal"] == {
        "kind": "SessionPrincipal",
        "session_id": co_id,
        "agent_id": None,
        "owner_user_id": None,
        "caller_user_id": None,
        "viewer_user_id": None,
    }


@pytest.mark.parametrize("dry_run", [False, True])
def test_query_co_token_is_refused_an_aggregate_ops_table(query_co_app, dry_run):
    client, token, _co_id = query_co_app
    r = client.post(
        "/api/query",
        json={"sql": "SELECT * FROM agnes_ops_llm_daily", "limit": 10, "dry_run": dry_run},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 403, r.text


def test_gate_lets_a_principal_reach_internal_tables_without_a_stack_check(e2e_env, monkeypatch):
    from fastapi import HTTPException

    import app.api.query as query_module
    from app.auth.session_principal import SessionPrincipal

    def refuse(*_args, **_kwargs):
        raise HTTPException(status_code=403, detail="stack check must not run for a principal")

    monkeypatch.setattr(query_module, "require_table_access", refuse)
    principal = SessionPrincipal(
        session_id="s", participant_user_ids=["qu1"], participant_emails=["qa@q.com"], intersection={}
    )
    gate_principal, _rows = query_module._gate_principal(principal, None, [])
    assert gate_principal.internal_readable("agnes_sessions")
    gate_user, _rows = query_module._gate_principal({"id": "qu1", "email": "qa@q.com"}, None, [])
    assert not gate_user.internal_readable("agnes_sessions")


@pytest.mark.parametrize("kind,audit_user_id", [("agent", "qu1"), ("viewer", "qu2")])
def test_sr_m11_internal_query_keeps_audit_identity_and_empty_row_filter(e2e_env, kind, audit_user_id):
    from app.api.query import QueryRequest, _run_internal_query
    from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal
    from connectors.internal.access import execute_internal_query
    from src.repositories import audit_repo, usage_repo

    conn = get_system_db()
    try:
        usage_repo().emit_server_event(event_type="tool.call", user_id="qu1", username="qa", props={})
        usage_repo().emit_server_event(event_type="tool.call", user_id="qu2", username="qb", props={})
        sql = "SELECT user_id FROM agnes_telemetry"
        _columns, own_rows, _truncated = execute_internal_query(
            system_db_path=str(e2e_env["data_dir"] / "state" / "system.duckdb"),
            user={"id": audit_user_id, "email": "qa@q.com" if kind == "agent" else "qb@q.com"},
            is_admin=False,
            sql=sql,
            limit=10,
        )
        assert own_rows == [(audit_user_id,)]
        if kind == "agent":
            principal = AgentPrincipal(
                session_id="s-agent",
                agent_id="a-agent",
                owner_user_id="qu1",
                owner_email="qa@q.com",
                caller_user_id="qu2",
                caller_email="qb@q.com",
                intersection={},
            )
        else:
            principal = DataAppViewerPrincipal(
                slug="example-app",
                app_id="app-1",
                owner_user_id="qu1",
                owner_email="qa@q.com",
                viewer_user_id="qu2",
                viewer_email="qb@q.com",
                intersection={},
                chat_session_id="s-viewer",
            )
        result = _run_internal_query(
            QueryRequest(sql=sql, limit=10),
            principal,
            conn,
            time.monotonic(),
            ["agnes_telemetry"],
        )
        assert result.rows == []
        entries, _ = audit_repo().query(action="query.internal")
        assert len(entries) == 1
        assert entries[0]["user_id"] == audit_user_id
        params = json.loads(entries[0]["params"])
        assert params["is_admin"] is False
        assert params["principal"] == {
            "kind": type(principal).__name__,
            "session_id": "s-agent" if kind == "agent" else "s-viewer",
            "agent_id": "a-agent" if kind == "agent" else None,
            "owner_user_id": "qu1",
            "caller_user_id": "qu2" if kind == "agent" else None,
            "viewer_user_id": "qu2" if kind == "viewer" else None,
        }
    finally:
        conn.close()


def test_sr_m11_sql_gate_replay_counts_hashed_audits_as_unavailable(tmp_path):
    from scripts.dev.sql_gate_replay import replay

    export = tmp_path / "audit.jsonl"
    export.write_text(
        "\n".join(
            json.dumps(row)
            for row in [
                {"params": {"sql_preview": "SELECT 1"}},
                {"params": {"sql_hash": "hash-only"}},
                {"params": {"sql_preview": ""}},
            ]
        )
    )
    assert replay(str(export)) == {
        "replayable": {"parsed": 1},
        "ambiguous_200": {},
        "unavailable": {"sql_preview_missing": 2},
    }
