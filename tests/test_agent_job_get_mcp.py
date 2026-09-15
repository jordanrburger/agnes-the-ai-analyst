"""`agent_job_get` MCP tool — the non-admin counterpart to `admin_job_get`.

Root cause this covers (reported by a non-admin caller): the only MCP tool
that could read a background `agent_response` job's status/result was
`admin_job_get`, which (a) requires an admin PAT and (b) hits the
admin-only `GET /api/jobs/{job_id}`. The job's actual OWNER — a non-admin
who kicked off their own `agent_ask` / `POST /responses` call and got a
`202 {"job_id": ...}` degrade — had no MCP way to poll it at all.

`GET /api/v1/jobs/{job_id}` (`app/api/agent_runtime.py::get_agent_job`) was
already correctly owner-scoped (404 for a non-owner — existence is never
leaked, see that route's own docstring); this suite exercises the NEW
`agent_job_get` tool that finally exposes it over MCP, and pins the exact
non-owner behavior (404, not 403 — matching the REST route it proxies)
before and after the fix.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    """Owner + other user, one agent owned by `owner1`, plus an ASGI-mounted
    `httpx.AsyncClient` so a foundation tool's internal self-call lands back
    in this same in-process app (mirrors `tests/test_agent_profiles_mcp_
    parity.py::mcp_env` and `tests/test_agent_responses_api.py::env`)."""
    pytest.importorskip("mcp", reason="mcp package not installed")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    conn.close()

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Support Bot", slug="support-bot")

    app = shared_app
    _RealAsyncClient = httpx.AsyncClient

    def _asgi_async_client(*args, **kwargs):
        return _RealAsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    monkeypatch.setattr(httpx, "AsyncClient", _asgi_async_client)

    import app.api.mcp_http as mcp_mod

    owner_token = create_access_token("owner1", "owner@test.com")
    other_token = create_access_token("other1", "other@test.com")

    def call_tool(name: str, *, as_token: str, **kwargs):
        token = mcp_mod._current_token.set(as_token)
        try:
            fn = getattr(mcp_mod, name)
            return asyncio.run(fn(**kwargs))
        finally:
            mcp_mod._current_token.reset(token)

    return {
        "client": TestClient(app),
        "owner_token": owner_token,
        "other_token": other_token,
        "agent_id": agent_id,
        "call_tool": call_tool,
    }


def _enqueue_background_job(env) -> str:
    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "long-running SharePoint discovery", "background": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    return r.json()["job_id"]


def test_agent_job_get_tool_is_registered():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    assert "agent_job_get" in FOUNDATION_TOOL_NAMES


def test_owner_can_poll_own_background_job(env):
    job_id = _enqueue_background_job(env)

    body = env["call_tool"]("agent_job_get", as_token=env["owner_token"], job_id=job_id)
    assert body["id"] == job_id
    assert body["status"] == "queued"


def test_owner_sees_result_once_job_completes(env):
    job_id = _enqueue_background_job(env)

    from src.repositories import jobs_repo

    claimed = jobs_repo().claim_next(kinds=["agent_response"], worker_id="w1")
    assert claimed["id"] == job_id
    jobs_repo().complete(job_id, "w1", claimed["lease_token"], {"answer": "done answer", "session_id": "s1"})

    body = env["call_tool"]("agent_job_get", as_token=env["owner_token"], job_id=job_id)
    assert body["status"] == "completed"
    assert body["result"]["answer"] == "done answer"


def test_non_owner_non_admin_gets_404_not_the_job(env):
    """Bug report: a caller who is neither the job's owner nor an admin must
    still be refused — this tool is not a backdoor around the REST route's
    ownership check. 404 (not 403), matching `GET /api/v1/jobs/{job_id}`'s
    own existence-hiding posture."""
    job_id = _enqueue_background_job(env)

    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        env["call_tool"]("agent_job_get", as_token=env["other_token"], job_id=job_id)
    assert excinfo.value.response.status_code == 404


def test_unknown_job_id_returns_404(env):
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        env["call_tool"]("agent_job_get", as_token=env["owner_token"], job_id="does-not-exist")
    assert excinfo.value.response.status_code == 404


def test_agent_job_get_does_not_require_admin(env):
    """The actual bug: the ONLY pre-existing job-status MCP tool
    (`admin_job_get`) requires an admin PAT. `agent_job_get` must succeed for
    a plain, non-admin owner — no `require_admin` gate anywhere in its path."""
    job_id = _enqueue_background_job(env)

    # owner1 is not a member of the Admin group anywhere in this fixture.
    body = env["call_tool"]("agent_job_get", as_token=env["owner_token"], job_id=job_id)
    assert body["status"] == "queued"


def test_reading_a_job_writes_a_disclosure_audit_row(env):
    """Devin review finding on this PR: a completed job's `result` is the
    agent's actual answer — the owner's own content, not ops noise — so the
    underlying `GET /api/v1/jobs/{job_id}` route (which `agent_job_get`
    proxies) must be a real, cataloged read action rather than
    `exempt:noise`, and the fallback middleware must actually emit it."""
    job_id = _enqueue_background_job(env)

    env["call_tool"]("agent_job_get", as_token=env["owner_token"], job_id=job_id)

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="agent.job_read", limit=10)
    matches = [r for r in rows if r["resource"] == f"/api/v1/jobs/{{job_id}} job_id={job_id}"]
    assert matches, "GET /api/v1/jobs/{job_id} must audit under agent.job_read, not exempt:noise"
    assert matches[0]["user_id"] == "owner1"


def test_job_read_audited_even_when_a_pat_token_event_fires_first(env):
    """Devin review follow-up: a PAT's own `token.first_use_new_ip` row (MCP
    transport auth records no client IP, so this route's localhost self-call
    always looks like a new IP to a token used over MCP before) must not
    silently swallow `agent.job_read` via AuditFallbackMiddleware's
    zero-counter check. The route now writes its own row instead of relying
    on the fallback, so both actions must land."""
    import hashlib
    import uuid
    from datetime import datetime, timedelta

    from fastapi.testclient import TestClient

    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories.access_tokens import AccessTokenRepository

    job_id = _enqueue_background_job(env)

    conn = get_system_db()
    tid = str(uuid.uuid4())
    pat = create_access_token(
        user_id="owner1", email="owner@test.com", token_id=tid, typ="pat", expires_delta=timedelta(days=90)
    )
    repo = AccessTokenRepository(conn)
    repo.create(
        id=tid,
        user_id="owner1",
        name="ci",
        token_hash=hashlib.sha256(pat.encode()).hexdigest(),
        prefix=tid.replace("-", "")[:8],
        expires_at=datetime.now(UTC) + timedelta(days=90),
    )
    repo.mark_used(tid, ip="1.1.1.1")  # a "prior use" so the next call is a new IP
    conn.close()

    client = TestClient(env["client"].app)
    resp = client.get(
        f"/api/v1/jobs/{job_id}",
        headers={"Authorization": f"Bearer {pat}", "X-Forwarded-For": "2.2.2.2"},
    )
    assert resp.status_code == 200, resp.text

    from src.repositories import audit_repo

    token_rows, _ = audit_repo().query(action="token.first_use_new_ip", limit=10)
    assert any(r["resource"] == f"token:{tid}" for r in token_rows), "test setup: new-IP token event must fire"

    job_rows, _ = audit_repo().query(action="agent.job_read", limit=10)
    assert any(r["resource"] == f"/api/v1/jobs/{{job_id}} job_id={job_id}" for r in job_rows), (
        "agent.job_read must still be written even though token.first_use_new_ip fired first in this request"
    )
