"""Bridges `POST /api/v1/agents/{slug}/responses`'s `202` background-job
degrade back to a run a non-admin caller can actually resolve (#2493).

The gap: `agent_ask` (MCP) is sync-only, and past `timeout_s` the server
degrades to a background job, replying with `{"job_id": ...}` and no
`answer`. The existing non-admin `agent_run_get` tool IS keyed on `run_id`,
not `job_id`, and nothing bridged the two — so the 202 handed back an
identifier with no non-admin surface keyed on it.

Fix: the run row (`agent_runs`) is already opened BEFORE dispatch on both
202 paths (`_open_response_run`, called before either `jobs_repo().enqueue`
branch) — so `run_id` is threaded into the 202 body alongside `job_id`, and
`agent_run_get` / `GET /api/v1/agents/{slug}/runs/{run_id}` (already
owner-or-runnable-grantee scoped) resolves it.

Scope note: this is the RUN handle, not the answer path. An `agent_response`
run closes with a capped `summary` and a null `outcome_json`
(`app/chat/agent_run_close.py::close_agent_run_for_job`), so the full result
is read through the owner-scoped `GET /api/v1/jobs/{job_id}` — MCP
`agent_job_get`, covered by `tests/test_agent_job_get_mcp.py`. The two
surfaces answer different questions and this file only covers the first.

`agent_runs` is Postgres-only (A3 ratchet, `CLAUDE.md` -> "Dual-backend
discipline"), so this is necessarily a PG-only test — the DuckDB backend
simply omits `run_id` from the body (see the DuckDB-side assertion in
`tests/test_agent_responses_api.py`), fails clean, never crashes.

RBAC is the point of this file: a second user with NO grant on the agent
must get the SAME 404 every other run-scoped route gives an unrelated
caller today — proven by actually driving the request AS that second user,
not merely asserting the owner succeeds (a same-owner-only test proves
nothing about the boundary).
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def pg_bridge_env(tmp_path, monkeypatch, pg_engine_with_schema):
    """Seed a PG-backed app: an owner, an unrelated second user (a member of
    `Everyone`, so chat-enabled, but with NO grant on the owner's agent), and
    an agent only the owner may run.

    Takes ``pg_engine_with_schema`` — MODULE-scoped, so `alembic upgrade head`
    runs once for this file rather than once per test (the conftest fixture's
    own docstring puts that at ~3-5 s per test), with the autouse
    ``_truncate_pg_user_tables`` clearing rows between tests so each one still
    seeds from empty. An earlier version of this file ran alembic itself
    against the per-test ``pg_engine``, which is the waste Devin flagged.

    The per-test ``create_app()`` stays: the Postgres backend has to be
    selected through ``AGNES_DB_URL`` BEFORE the app is constructed, which is
    the same reason ``db_pg/conftest.py::seeded_app_both`` is in
    ``tests/test_shared_app_contract.py``'s ``ALLOWED``. This fixture is
    listed there too — as a fixture rather than the plain helper it used to
    be, so the contract guard can actually see it (it only inspects
    ``@pytest.fixture`` functions, so a helper bypassed the convention
    invisibly).
    """
    pg_engine = pg_engine_with_schema

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    for sub in ("extracts", "analytics", "state", "notifications"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)

    from src import db_pg

    db_pg.dispose()

    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(pg_engine)

    from app.auth.jwt import create_access_token
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")

    everyone_gid = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    user_group_members_repo().add_member("owner1", everyone_gid, source="system_seed")
    user_group_members_repo().add_member("stranger1", everyone_gid, source="system_seed")
    resource_grants_repo().create(everyone_gid, "chat", "chat", assigned_by="test")

    agent_id = "ag_bridge_2493"
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Bridge Agent", slug="bridge-agent")

    from fastapi.testclient import TestClient

    from app.main import create_app

    client = TestClient(create_app())
    return {
        "client": client,
        "owner_token": create_access_token("owner1", "owner@test.com"),
        "stranger_token": create_access_token("stranger1", "stranger@test.com"),
        "agent_id": agent_id,
    }


def _patch_run_one_shot_timeout(monkeypatch):
    """Force the sync leg to time out with nothing collected — the genuine
    202-degrade case (mirrors `tests/test_agent_responses_api.py`'s
    `_patch_run_one_shot`, `timed_out=True, answer=""`)."""

    async def _fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        return {"chat_id": "chat-bridge-1", "answer": "", "timed_out": True}

    from app.api import agent_runtime

    monkeypatch.setattr(agent_runtime, "run_one_shot", _fake_run_one_shot)
    monkeypatch.setattr(agent_runtime, "get_current_chat_manager", lambda: object())


def test_sync_timeout_degrade_returns_a_run_id_the_owner_can_resolve(pg_bridge_env, monkeypatch):
    env = pg_bridge_env
    _patch_run_one_shot_timeout(monkeypatch)

    r = env["client"].post(
        "/api/v1/agents/bridge-agent/responses",
        json={"input": "slow one"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body.get("job_id")
    run_id = body.get("run_id")
    assert run_id, f"202 degrade body carries no run_id for a non-admin caller to resolve: {body}"

    run_get = env["client"].get(
        f"/api/v1/agents/bridge-agent/runs/{run_id}",
        headers=_auth(env["owner_token"]),
    )
    assert run_get.status_code == 200, run_get.text
    assert run_get.json()["id"] == run_id
    assert run_get.json()["job_id"] == body["job_id"]


def test_background_true_enqueue_also_returns_a_run_id(pg_bridge_env):
    env = pg_bridge_env

    r = env["client"].post(
        "/api/v1/agents/bridge-agent/responses",
        json={"input": "do this later", "background": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202, r.text
    assert r.json().get("run_id")


def test_a_second_user_with_no_grant_on_the_agent_cannot_resolve_someone_elses_run(pg_bridge_env, monkeypatch):
    """The RBAC boundary the fix must not widen: an unrelated caller gets
    the SAME 404 every other run-scoped route gives a non-owner/non-grantee
    today — never the run, never even a distinguishable "exists but
    forbidden" signal."""
    env = pg_bridge_env
    _patch_run_one_shot_timeout(monkeypatch)

    r = env["client"].post(
        "/api/v1/agents/bridge-agent/responses",
        json={"input": "slow one"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]

    # The stranger doesn't even know this run_id maps to a real agent from
    # their side — but even naming it directly must 404, not leak that it
    # exists under someone else's agent.
    stranger_get = env["client"].get(
        f"/api/v1/agents/bridge-agent/runs/{run_id}",
        headers=_auth(env["stranger_token"]),
    )
    assert stranger_get.status_code == 404, stranger_get.text

    # Sanity: the SAME call as the owner still works — proves the 404 above
    # is the RBAC boundary, not a broken run_id.
    owner_get = env["client"].get(
        f"/api/v1/agents/bridge-agent/runs/{run_id}",
        headers=_auth(env["owner_token"]),
    )
    assert owner_get.status_code == 200, owner_get.text


def _durable_on(monkeypatch):
    from app.chat import agent_jobs

    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: True)


def _binding(job_id):
    from app.chat import agent_jobs

    return agent_jobs.protocol().get_binding(job_id)


def _settle_when_created(status, *, result=None, error=None, delay_s=0.2):
    import threading
    import time

    from app.chat import agent_jobs
    from src.repositories import jobs_repo

    def _settle():
        for _ in range(100):
            rows = [j for j in jobs_repo().list(kind="agent_run", limit=10) if j["status"] == "queued"]
            if rows:
                time.sleep(delay_s)
                agent_jobs.finalize_job(jobs_repo().get(rows[0]["id"]), None, status, result=result, error=error)
                return
            time.sleep(0.05)

    thread = threading.Thread(target=_settle, daemon=True)
    thread.start()
    return thread


def test_durable_background_creates_one_agent_run_job_with_its_binding_and_run(pg_bridge_env, monkeypatch):
    env = pg_bridge_env
    _durable_on(monkeypatch)

    r = env["client"].post(
        "/api/v1/agents/bridge-agent/responses",
        json={"input": "do this later", "background": True},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 202, r.text
    body = r.json()
    from src.repositories import agent_runs_repo, jobs_repo

    assert jobs_repo().get(body["job_id"])["kind"] == "agent_run"
    binding = _binding(body["job_id"])
    assert (binding["state"], binding["run_id"]) == ("not_started", body["run_id"])
    assert agent_runs_repo().get(body["run_id"])["job_id"] == body["job_id"]


def test_switch_off_keeps_the_legacy_agent_response_job(pg_bridge_env):
    env = pg_bridge_env

    r = env["client"].post(
        "/api/v1/agents/bridge-agent/responses",
        json={"input": "do this later", "background": True},
        headers=_auth(env["owner_token"]),
    )

    from src.repositories import jobs_repo

    job_id = r.json()["job_id"]
    assert jobs_repo().get(job_id)["kind"] == "agent_response"
    assert _binding(job_id) is None


def test_durable_sync_returns_the_answer_when_the_job_finishes_in_time(pg_bridge_env, monkeypatch):
    env = pg_bridge_env
    _durable_on(monkeypatch)
    thread = _settle_when_created(
        "done", result={"answer": "forty-two", "session_id": "chat_d", "usage": {"input": 1}, "timed_out": False}
    )

    r = env["client"].post(
        "/api/v1/agents/bridge-agent/responses",
        json={"input": "quick one", "timeout_s": 10},
        headers=_auth(env["owner_token"]),
    )
    thread.join(timeout=5)

    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["answer"], body["session_id"], body["usage"]) == ("forty-two", "chat_d", {"input": 1})
    assert body["agent_config_hash"]


def test_durable_sync_returns_202_for_the_same_job_when_the_wait_runs_out(pg_bridge_env, monkeypatch):
    env = pg_bridge_env
    _durable_on(monkeypatch)

    r = env["client"].post(
        "/api/v1/agents/bridge-agent/responses",
        json={"input": "slow one", "timeout_s": 1},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 202, r.text
    body = r.json()
    from app.chat import agent_jobs
    from src.repositories import agent_runs_repo, jobs_repo

    job = jobs_repo().get(body["job_id"])
    assert job["kind"] == "agent_run"
    assert len(jobs_repo().list(kind="agent_run", limit=10)) == 1
    assert agent_jobs.finalize_job(job, None, "done", result={"answer": "late", "session_id": "c", "usage": {}})
    assert agent_runs_repo().get(body["run_id"])["status"] == "succeeded"
    got = env["client"].get(f"/api/v1/jobs/{body['job_id']}", headers=_auth(env["owner_token"]))
    assert got.json()["result"]["answer"] == "late"


def test_durable_sync_maps_a_schema_failure_to_its_422(pg_bridge_env, monkeypatch):
    import json as _json

    env = pg_bridge_env
    _durable_on(monkeypatch)
    failure = {"code": "schema_validation_failed", "message": "bad", "session_id": "c", "usage": {}, "raw_answer": "x"}
    thread = _settle_when_created("failed", error=f"schema_validation_failed: {_json.dumps(failure)}")

    r = env["client"].post(
        "/api/v1/agents/bridge-agent/responses",
        json={"input": "q", "timeout_s": 10},
        headers=_auth(env["owner_token"]),
    )
    thread.join(timeout=5)

    assert r.status_code == 422, r.text
    assert (r.json()["code"], r.json()["raw_answer"]) == ("schema_validation_failed", "x")
