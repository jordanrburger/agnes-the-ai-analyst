"""`/api/v1/agents/{slug}/runs*` and `/api/v1/agent-runs/attention` on the
DuckDB app-state backend — the contract this side actually owes.

`agent_runs` is Postgres-only (A3 PG-first ratchet, `CLAUDE.md` ->
"Dual-backend discipline"), so what this file pins is the DuckDB half:

* who is refused before the backend is ever consulted (ownership, and a PAT
  where a real session is required);
* the input validation that runs BEFORE the repo, so a typo is a `400` that
  names the accepted values rather than an empty page or a confusing `501`;
* past those, the failure is the typed `501 requires_postgres_backend` —
  never a raw 500, and never a 4xx about something the instance could not
  have evaluated.

The behaviour itself (runs open at dispatch, close once, attention derives
from status + acknowledgement) lives in `tests/db_pg/test_agent_runs_pg.py`,
where a Postgres backend exists to serve it.

Harness follows `tests/test_agent_schedules_api.py`'s `env`/`_AuthedClient`
pattern.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


class _AuthedClient:
    def __init__(self, client: TestClient, token: str):
        self._client = client
        self._token = token

    def _headers(self, headers):
        merged = {"Authorization": f"Bearer {self._token}"}
        if headers:
            merged.update(headers)
        return merged

    def get(self, url, **kw):
        kw["headers"] = self._headers(kw.get("headers"))
        return self._client.get(url, **kw)

    def post(self, url, **kw):
        kw["headers"] = self._headers(kw.get("headers"))
        return self._client.post(url, **kw)


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    # Cloud chat is its own RBAC resource (`require_resource_access(CHAT,
    # "chat")`), and `require_agent_runtime_principal` gates on it — without
    # this every route here answers 403 chat_access_denied before it can
    # reach the validation or the backend these tests are about. Same setup
    # as every other chat-runtime test.
    everyone_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_EVERYONE_GROUP]).fetchone()[0]
    UserGroupMembersRepository(conn).add_member("owner1", everyone_gid, source="system_seed")
    UserGroupMembersRepository(conn).add_member("other1", everyone_gid, source="system_seed")
    ResourceGrantsRepository(conn).create(everyone_gid, "chat", "chat", assigned_by="test")
    conn.close()

    agents_repo().create(id=str(uuid.uuid4()), owner_user_id="owner1", name="Skill Auditor", slug="skill-auditor")
    agents_repo().create(id=str(uuid.uuid4()), owner_user_id="other1", name="Other's Bot", slug="others-bot")

    client = TestClient(shared_app)
    return {
        "client": client,
        "owner_token": create_access_token("owner1", "owner@test.com"),
        "other_token": create_access_token("other1", "other@test.com"),
    }


@pytest.fixture
def owner_client(env):
    return _AuthedClient(env["client"], env["owner_token"])


@pytest.fixture
def other_client(env):
    return _AuthedClient(env["client"], env["other_token"])


_RUNS = "/api/v1/agents/skill-auditor/runs"
_ATTENTION = "/api/v1/agent-runs/attention"
_RECENT = "/api/v1/agent-runs/recent"


def _assert_typed_501(resp) -> None:
    assert resp.status_code == 501, resp.text
    assert resp.json()["error"] == "requires_postgres_backend"


class TestWhoMayReadRuns:
    def test_reading_runs_requires_authentication(self, env):
        assert env["client"].get(_RUNS).status_code == 401
        assert env["client"].get(_ATTENTION).status_code == 401
        assert env["client"].post(f"{_ATTENTION}/acknowledge").status_code == 401
        assert env["client"].get(_RECENT, params={"since": "2026-10-22T00:00:00Z"}).status_code == 401

    def test_another_users_agent_is_not_readable(self, other_client):
        # Refused on ownership, before the backend is consulted at all — so
        # this is a 404 rather than the 501 an owner would get here.
        resp = other_client.get(_RUNS)
        assert resp.status_code == 404, resp.text

    def test_an_unknown_agent_is_a_404(self, owner_client):
        assert owner_client.get("/api/v1/agents/no-such-agent/runs").status_code == 404


class TestValidationHappensBeforeTheBackend:
    """A typo must not read as "nothing happened", and must not need Postgres
    to be diagnosed."""

    def test_an_unknown_status_is_a_400_that_names_the_options(self, owner_client):
        resp = owner_client.get(_RUNS, params={"status": "suceeded"})
        assert resp.status_code == 400, resp.text
        detail = resp.json()["detail"]
        assert detail["code"] == "invalid_status"
        # The hint is the point: it tells the caller what to type instead.
        assert "succeeded" in detail["hint"]

    def test_an_unknown_trigger_kind_is_a_400_that_names_the_options(self, owner_client):
        resp = owner_client.get(_RUNS, params={"trigger_kind": "cron"})
        assert resp.status_code == 400, resp.text
        detail = resp.json()["detail"]
        assert detail["code"] == "invalid_trigger_kind"
        assert "schedule" in detail["hint"]

    def test_a_chat_turns_trigger_kind_is_a_real_filter(self, owner_client):
        """#2594 added `chat` to the closed set. A caller filtering for the
        surface that now writes most of the rows must not be told it typed a
        bad value — past the validation this is the ordinary typed 501."""
        _assert_typed_501(owner_client.get(_RUNS, params={"trigger_kind": "chat"}))

    def test_a_malformed_cursor_is_a_400_not_a_crash(self, owner_client):
        resp = owner_client.get(_RUNS, params={"cursor": "not-base64-at-all!!"})
        assert resp.status_code == 400, resp.text
        assert resp.json()["detail"]["code"] == "invalid_cursor"


class TestTheDuckDbSideFailsClean:
    """Postgres-only, so every route that reaches the repo owes a TYPED 501 —
    the whole reason a PG-only feature is allowed to exist at all."""

    def test_listing_runs(self, owner_client):
        _assert_typed_501(owner_client.get(_RUNS))

    def test_reading_one_run(self, owner_client):
        _assert_typed_501(owner_client.get(f"{_RUNS}/run_whatever"))

    def test_acknowledging_a_run(self, owner_client):
        _assert_typed_501(owner_client.post(f"{_RUNS}/run_whatever/acknowledge"))

    def test_the_attention_feed(self, owner_client):
        _assert_typed_501(owner_client.get(_ATTENTION))

    def test_dismissing_everything_at_once(self, owner_client):
        _assert_typed_501(owner_client.post(f"{_ATTENTION}/acknowledge"))
        _assert_typed_501(owner_client.post(f"{_ATTENTION}/acknowledge", json={"schedule_id": "sch_1"}))

    def test_the_recent_runs_digest(self, owner_client):
        _assert_typed_501(owner_client.get(_RECENT, params={"since": "2026-10-22T00:00:00Z"}))


class TestRecentRunsDigest:
    def test_the_window_start_is_required(self, owner_client):
        assert owner_client.get(_RECENT).status_code == 422

    def test_a_limit_above_the_page_size_is_refused(self, owner_client):
        resp = owner_client.get(_RECENT, params={"since": "2026-10-22T00:00:00Z", "limit": 5000})
        assert resp.status_code == 422


class TestDismissAllIsAPersonsGesture:
    """`POST /agent-runs/attention/acknowledge` clears every notice the owner
    has. Like the per-run acknowledge it has no CLI or MCP surface
    (`_AGENT_RUN_ACK_REASON`), and it goes further on the route itself: an
    interactive session only, so no long-lived token an agent might hold can
    silence its owner's failure notices."""

    def test_the_route_requires_an_interactive_session(self):
        from app.api.agent_runtime import acknowledge_agent_run_attention
        from app.auth.dependencies import require_session_token

        import inspect

        dep = inspect.signature(acknowledge_agent_run_attention).parameters["user"].default
        assert getattr(dep, "dependency", None) is require_session_token

    def test_no_tool_or_command_can_reach_it(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        for rel in ("app/api/mcp/foundation_tools.py", "cli/commands/agent.py"):
            assert "agent-runs/attention/acknowledge" not in (root / rel).read_text(encoding="utf-8"), rel
