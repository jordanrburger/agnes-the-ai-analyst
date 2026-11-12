"""`/api/v1/agents/{slug}/schedules` owner CRUD + `POST /api/v1/agents/run-due`
sweep (design doc docs/superpowers/specs/2026-08-17-agent-schedules-design.md).

Auth/ownership tests reuse the `env`/`_AuthedClient` pattern from
`tests/test_agent_webhooks_api.py`.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from src.agent_runs import RUN_REPORT_DIRECTIVE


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

    def patch(self, url, **kw):
        kw["headers"] = self._headers(kw.get("headers"))
        return self._client.patch(url, **kw)

    def delete(self, url, **kw):
        kw["headers"] = self._headers(kw.get("headers"))
        return self._client.delete(url, **kw)


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_ADMIN_GROUP, get_system_db
    from src.repositories import agents_repo
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    UserRepository(conn).create(id="admin1", email="admin@test.com", name="Admin")
    admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
    UserGroupMembersRepository(conn).add_member("admin1", admin_gid, source="system_seed")
    conn.close()

    # `status` explicitly: the REPOSITORY defaults it to 'draft' while the
    # create API defaults it to 'ready', and a draft agent's schedules are not
    # dispatched at all (`_dispatch_if_due`) — so an agent made the short way
    # here would be testing the wrong shape. The draft case has its own test.
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Briefing Bot", slug="briefing-bot", status="ready")
    other_agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=other_agent_id, owner_user_id="other1", name="Other's Bot", slug="others-bot", status="ready"
    )

    client = TestClient(shared_app)
    return {
        "client": client,
        "owner_token": create_access_token("owner1", "owner@test.com"),
        "other_token": create_access_token("other1", "other@test.com"),
        "admin_token": create_access_token("admin1", "admin@test.com"),
        "agent_id": agent_id,
        "other_agent_id": other_agent_id,
    }


@pytest.fixture
def owner_client(env):
    return _AuthedClient(env["client"], env["owner_token"])


@pytest.fixture
def other_client(env):
    return _AuthedClient(env["client"], env["other_token"])


@pytest.fixture
def admin_client(env):
    return _AuthedClient(env["client"], env["admin_token"])


_VALID_PAYLOAD = {"name": "morning-briefing", "schedule": "cron 0 7 * * 1-5", "prompt": "invoke the briefing skill"}


def _backdate(schedule_id: str, days: int = 3) -> None:
    """Creation anchors the cadence (last_run_at is stamped at insert), so a
    brand-new row is never immediately due. Tests that need a DUE row push
    its anchor into the past through the public claim primitive."""
    from src.repositories import agent_schedules_repo

    repo = agent_schedules_repo()
    row = repo.get(schedule_id)
    assert row is not None
    past = datetime.now(timezone.utc) - timedelta(days=days)
    assert repo.claim_for_run(schedule_id, row["last_run_at"], past) is True


# ---------------------------------------------------------------------------
# POST — create
# ---------------------------------------------------------------------------


def test_create_schedule_returns_the_row(owner_client):
    resp = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)

    assert resp.status_code == 201
    body = resp.json()
    assert body["name"] == "morning-briefing"
    assert body["schedule"] == "cron 0 7 * * 1-5"
    assert body["prompt"] == "invoke the briefing skill"
    assert body["enabled"] is True
    assert body["last_run_at"] is None
    assert body["last_status"] is None
    assert body["last_job_id"] is None


def test_create_schedule_accepts_enabled_false(owner_client):
    resp = owner_client.post("/api/v1/agents/briefing-bot/schedules", json={**_VALID_PAYLOAD, "enabled": False})
    assert resp.status_code == 201
    assert resp.json()["enabled"] is False


def test_create_schedule_unknown_agent_returns_404(owner_client):
    resp = owner_client.post("/api/v1/agents/nonexistent/schedules", json=_VALID_PAYLOAD)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "agent_not_found"


def test_create_schedule_cross_owner_slug_returns_404(other_client):
    resp = other_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "agent_not_found"


def test_create_schedule_rejects_agent_pat(env):
    """A schedule is a standing config an owner sets up once —
    `require_session_token` rejects an agent PAT the same way it rejects a
    plain PAT (mirrors `app/api/agent_webhooks.py`)."""
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    agent_pat = create_access_token(
        user_id="owner1",
        email="owner@test.com",
        token_id=token_id,
        typ="agent_pat",
        extra_claims={"agent_id": env["agent_id"]},
    )
    access_token_repo().create(
        id=token_id,
        user_id="owner1",
        name="agent-pat",
        token_hash=hashlib.sha256(agent_pat.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=env["agent_id"],
    )
    client = _AuthedClient(env["client"], agent_pat)

    resp = client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)

    assert resp.status_code == 403


def test_create_schedule_rejects_an_interval_longer_than_a_year(owner_client):
    resp = owner_client.post(
        "/api/v1/agents/briefing-bot/schedules", json={**_VALID_PAYLOAD, "schedule": "every 5000000000m"}
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_schedule"


@pytest.mark.parametrize(
    "schedule",
    ["weekly", "every -1m", "daily 25:00", "0 7 * * 1-5", "cron 99 5 7 * *", "every " + "9" * 5000 + "m"],
)
def test_create_schedule_rejects_invalid_schedule_grammar(owner_client, schedule):
    resp = owner_client.post("/api/v1/agents/briefing-bot/schedules", json={**_VALID_PAYLOAD, "schedule": schedule})
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_schedule"
    # Names the known "cron " prefix footgun.
    assert "cron " in resp.json()["detail"]["message"]


def test_create_schedule_rejects_empty_prompt(owner_client):
    resp = owner_client.post("/api/v1/agents/briefing-bot/schedules", json={**_VALID_PAYLOAD, "prompt": "   "})
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_prompt"


@pytest.mark.parametrize(
    "name", ["", "   ", "a" * 65, "line\nbreak", "tab\there", "nul\x00byte", "rev\u202eersed", "zero\u200bwidth"]
)
def test_create_schedule_rejects_invalid_name(owner_client, name):
    resp = owner_client.post("/api/v1/agents/briefing-bot/schedules", json={**_VALID_PAYLOAD, "name": name})
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_name"


@pytest.mark.parametrize(
    "name",
    ["Morning delivery check", "每日营收", "morning-briefing", "Q3 review / finance", "a" * 64, "👩\u200d💻 standup"],
)
def test_a_schedule_is_named_the_way_a_person_calls_it(owner_client, name):
    """Human names are the row's title everywhere; every old slug stays valid."""
    resp = owner_client.post("/api/v1/agents/briefing-bot/schedules", json={**_VALID_PAYLOAD, "name": name})
    assert resp.status_code == 201, resp.text
    assert resp.json()["name"] == name


def test_a_name_is_trimmed(owner_client):
    resp = owner_client.post(
        "/api/v1/agents/briefing-bot/schedules", json={**_VALID_PAYLOAD, "name": "  Morning briefing  "}
    )
    assert resp.json()["name"] == "Morning briefing"


def test_create_schedule_duplicate_name_returns_409(owner_client):
    owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)
    resp = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "schedule_name_taken"


def test_create_schedule_same_name_different_agent_is_fine(owner_client, other_client):
    resp1 = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)
    resp2 = other_client.post("/api/v1/agents/others-bot/schedules", json=_VALID_PAYLOAD)
    assert resp1.status_code == 201
    assert resp2.status_code == 201


def test_create_schedule_enforces_cap(owner_client):
    for i in range(20):
        resp = owner_client.post(
            "/api/v1/agents/briefing-bot/schedules",
            json={**_VALID_PAYLOAD, "name": f"schedule-{i}"},
        )
        assert resp.status_code == 201
    resp = owner_client.post(
        "/api/v1/agents/briefing-bot/schedules",
        json={**_VALID_PAYLOAD, "name": "schedule-21"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "schedule_limit"


_RESPONSE_FORMAT = {"type": "json_schema", "schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}


def test_create_schedule_without_response_format_defaults_to_none(owner_client):
    resp = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)
    assert resp.status_code == 201
    assert resp.json()["response_format"] is None


def test_create_schedule_with_response_format_is_a_typed_501_on_duckdb(owner_client, duckdb_backend_pinned):
    """`agent_schedules.response_format` is Postgres-only (A3 ratchet): a
    DuckDB-backed instance must refuse it with the typed 501, never accept it
    and drop it — the schedule would run unvalidated while looking configured.
    The PG round-trip half of this contract lives in
    tests/db_pg/test_agent_schedules_contract.py."""
    resp = owner_client.post(
        "/api/v1/agents/briefing-bot/schedules",
        json={**_VALID_PAYLOAD, "response_format": _RESPONSE_FORMAT},
    )
    assert resp.status_code == 501
    body = resp.json()
    assert body["error"] == "requires_postgres_backend"
    assert body["feature"] == "agent_schedules.response_format"
    # Nothing half-configured was left behind.
    assert owner_client.get("/api/v1/agents/briefing-bot/schedules").json()["data"] == []


def test_patch_schedule_with_response_format_is_a_typed_501_and_changes_nothing(owner_client, duckdb_backend_pinned):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    resp = owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{created['id']}",
        json={"prompt": "changed", "response_format": _RESPONSE_FORMAT},
    )
    assert resp.status_code == 501
    assert resp.json()["error"] == "requires_postgres_backend"
    unchanged = owner_client.get("/api/v1/agents/briefing-bot/schedules").json()["data"][0]
    assert unchanged["prompt"] == _VALID_PAYLOAD["prompt"]
    assert unchanged["response_format"] is None


def test_patch_schedule_with_a_null_response_format_is_accepted_on_duckdb(owner_client, duckdb_backend_pinned):
    """An explicit null is a "clear", not a request for structured output — it
    must not trip the Postgres-only refusal."""
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    resp = owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{created['id']}",
        json={"prompt": "changed", "response_format": None},
    )
    assert resp.status_code == 200
    assert resp.json()["prompt"] == "changed"
    assert resp.json()["response_format"] is None


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "json_schema", "schema": {"type": "not-a-type"}},
        {"type": "json_object"},
        {"type": "json_schema"},
        {},
        {"type": "json_schema", "schema": {"properties": {"x": {"$ref": "#/$defs/missing"}}}},
        {"type": "json_schema", "schema": {"type": "string", "pattern": "^(a+)+$"}},
        {
            "type": "json_schema",
            "schema": {"$defs": {"n": {"type": "integer"}}, "properties": {"x": {"$ref": "#/$defs/n"}}},
        },
    ],
)
def test_create_schedule_with_an_unusable_response_format_is_a_400(owner_client, bad):
    """A schedule fires unattended: a format `validate()` can never satisfy would
    spend a paid turn on every tick, so it is refused when saved (Devin Review on
    #2760) — before the backend is consulted, so this holds on DuckDB and PG."""
    resp = owner_client.post(
        "/api/v1/agents/briefing-bot/schedules",
        json={**_VALID_PAYLOAD, "response_format": bad},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_response_format"
    assert owner_client.get("/api/v1/agents/briefing-bot/schedules").json()["data"] == []


def test_patch_schedule_with_an_unusable_response_format_is_a_400_and_changes_nothing(owner_client):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    resp = owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{created['id']}",
        json={"prompt": "changed", "response_format": {"type": "json_schema", "schema": {"type": "not-a-type"}}},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_response_format"
    unchanged = owner_client.get("/api/v1/agents/briefing-bot/schedules").json()["data"][0]
    assert unchanged["prompt"] == _VALID_PAYLOAD["prompt"]


# ---------------------------------------------------------------------------
# GET — list
# ---------------------------------------------------------------------------


def test_list_schedules(owner_client):
    owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)

    resp = owner_client.get("/api/v1/agents/briefing-bot/schedules")

    assert resp.status_code == 200
    body = resp.json()
    assert len(body["data"]) == 1
    assert body["data"][0]["name"] == "morning-briefing"
    assert body["has_more"] is False


def test_list_schedules_cross_owner_returns_404(other_client):
    resp = other_client.get("/api/v1/agents/briefing-bot/schedules")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# PATCH — update
# ---------------------------------------------------------------------------


def test_patch_schedule_updates_fields(owner_client):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()

    resp = owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{created['id']}",
        json={"schedule": "cron 0 9 * * 0,6", "enabled": False},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["schedule"] == "cron 0 9 * * 0,6"
    assert body["enabled"] is False
    assert body["name"] == "morning-briefing"  # untouched


def test_patch_schedule_rejects_explicit_null_enabled(owner_client):
    """An explicitly-sent `"enabled": null` survives exclude_unset; before the
    guard it hit the column's NOT NULL constraint, which the race backstop
    mapped to a misleading 409 schedule_name_taken (Devin Review on #1404)."""
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    resp = owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{created['id']}",
        json={"enabled": None},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_enabled"


def test_patch_schedule_rejects_invalid_schedule(owner_client):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    resp = owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{created['id']}",
        json={"schedule": "weekly"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_schedule"


def test_patch_schedule_rename_to_taken_name_returns_409(owner_client):
    owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)
    other = owner_client.post(
        "/api/v1/agents/briefing-bot/schedules", json={**_VALID_PAYLOAD, "name": "weekend-briefing"}
    ).json()

    resp = owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{other['id']}",
        json={"name": "morning-briefing"},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "schedule_name_taken"


def test_patch_schedule_rename_to_its_own_name_is_fine(owner_client):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    resp = owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{created['id']}",
        json={"name": "morning-briefing"},
    )
    assert resp.status_code == 200


def test_patch_schedule_unknown_id_returns_404(owner_client):
    resp = owner_client.patch("/api/v1/agents/briefing-bot/schedules/does-not-exist", json={"enabled": False})
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "schedule_not_found"


def test_patch_schedule_cross_owner_returns_404(owner_client, other_client):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    resp = other_client.patch(
        f"/api/v1/agents/others-bot/schedules/{created['id']}",
        json={"enabled": False},
    )
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "schedule_not_found"


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------


def test_delete_schedule_returns_204(owner_client):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()

    resp = owner_client.delete(f"/api/v1/agents/briefing-bot/schedules/{created['id']}")
    assert resp.status_code == 204

    listed = owner_client.get("/api/v1/agents/briefing-bot/schedules").json()
    assert listed["data"] == []


def test_delete_schedule_unknown_id_returns_404(owner_client):
    resp = owner_client.delete("/api/v1/agents/briefing-bot/schedules/does-not-exist")
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "schedule_not_found"


def test_delete_schedule_cross_owner_returns_404(owner_client, other_client):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()

    resp = other_client.delete(f"/api/v1/agents/others-bot/schedules/{created['id']}")

    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "schedule_not_found"
    still_there = owner_client.get("/api/v1/agents/briefing-bot/schedules").json()
    assert len(still_there["data"]) == 1


# ---------------------------------------------------------------------------
# POST /run-due — the admin/scheduler-driven sweep
# ---------------------------------------------------------------------------


def test_run_due_requires_admin(owner_client):
    resp = owner_client.post("/api/v1/agents/run-due")
    assert resp.status_code == 403


def test_run_due_dispatches_a_due_schedule(env, admin_client, owner_client):
    from src.repositories import jobs_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])

    resp = admin_client.post("/api/v1/agents/run-due")

    assert resp.status_code == 200
    body = resp.json()
    assert body["dispatched"] == [created["id"]]
    assert body["count"] == 1

    row = owner_client.get("/api/v1/agents/briefing-bot/schedules").json()["data"][0]
    assert row["last_status"] == "enqueued"
    assert row["last_job_id"] is not None
    assert row["last_run_at"] is not None

    job = jobs_repo().get(row["last_job_id"])
    assert job is not None
    assert job["kind"] == "agent_response"
    assert job["max_attempts"] == 1
    payload = job["payload_json"]
    assert payload["mode"] == "fresh"
    assert payload["owner_user_id"] == "owner1"
    assert payload["owner_email"] == "owner@test.com"
    assert payload["agent_id"] == env["agent_id"]
    assert payload["prompt"] == f"invoke the briefing skill\n\n{RUN_REPORT_DIRECTIVE}"
    assert job["idempotency_key"].startswith(f"agent-schedule:{created['id']}:")
    # No response_format on this schedule — the enqueued job carries None,
    # not a stale/wrong value.
    assert payload["response_format"] is None


def test_run_due_passes_through_the_schedules_own_response_format(env, owner_client):
    """Pins the Part A fix: dispatch must forward the SCHEDULE ROW's own
    `response_format`, not hardcode `None` (the bug — see
    app/api/agent_schedules.py's `_dispatch_if_due`). `response_format` is
    overridden directly on the row dict rather than round-tripped through
    the (DuckDB, frozen pre-A3) repo, which cannot persist it — see
    tests/db_pg/test_agent_schedules_contract.py for the PG persistence
    half; this test isolates the dispatch code path from that concern."""
    from app.api.agent_schedules import _dispatch_if_due
    from src.repositories import agent_schedules_repo, jobs_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])
    row = dict(agent_schedules_repo().get(created["id"]))
    row["response_format"] = _RESPONSE_FORMAT
    now = datetime.now(timezone.utc)

    assert _dispatch_if_due(row, now) is True

    updated = agent_schedules_repo().get(created["id"])
    job = jobs_repo().get(updated["last_job_id"])
    assert job["payload_json"]["response_format"] == _RESPONSE_FORMAT


def test_run_due_appends_the_schema_directive_to_a_schedules_prompt(env, owner_client):
    """A schedule's `response_format` has to steer the MODEL, not only the
    worker's validator. `_run_agent_response` (app/worker/kinds.py) validates
    the final answer against `payload["response_format"]` and never adds the
    JSON directive itself -- only the enqueuer does (`_create_agent_response_impl`,
    "Prompt-steering (C12)"). Without it a prose answer fails EVERY scheduled
    run with `schema_validation_failed` (Devin Review on #2760)."""
    from app.api.agent_schedules import _dispatch_if_due
    from app.chat.structured_output import schema_directive
    from src.repositories import agent_schedules_repo, jobs_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])
    row = dict(agent_schedules_repo().get(created["id"]))
    row["response_format"] = _RESPONSE_FORMAT

    assert _dispatch_if_due(row, datetime.now(timezone.utc)) is True

    job = jobs_repo().get(agent_schedules_repo().get(created["id"])["last_job_id"])
    payload = job["payload_json"]
    assert payload["prompt"] == (
        f"{_VALID_PAYLOAD['prompt']}\n\n{schema_directive(_RESPONSE_FORMAT, keep_prose=True)}\n\n{RUN_REPORT_DIRECTIVE}"
    )
    assert "JSON" in payload["prompt"]
    # A scheduled run's conversation is read by a person afterwards, so the
    # directive lets the answer stay an answer and closes it with the JSON --
    # it does not ask for the JSON alone.
    assert "```json" in payload["prompt"]
    assert "Respond ONLY" not in payload["prompt"]
    # The schema itself still rides along for the worker's validation.
    assert payload["response_format"] == _RESPONSE_FORMAT


def test_run_due_records_the_authored_prompt_not_the_directive(env, owner_client, monkeypatch):
    """The directive is transport, not authorship: `agent_runs.prompt` keeps
    the text a person wrote on the schedule, exactly as the direct path
    records `body.input` (not the directive-suffixed input) -- so the run
    history reads as what was asked, not as a wall of JSON Schema."""
    import app.api.agent_schedules as schedules_module
    from app.api.agent_schedules import _dispatch_if_due
    from src.repositories import agent_schedules_repo

    opened: list[dict] = []
    sent: list[dict] = []

    def _create_legacy_job(payload, *, run, **_kw):
        opened.append(run)
        sent.append(payload)
        return {"id": "job_1", "run_id": run["id"], "deduped": False}

    monkeypatch.setattr(schedules_module, "use_pg", lambda: True)
    monkeypatch.setattr(schedules_module.agent_jobs, "create_legacy_job", _create_legacy_job)

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])
    row = dict(agent_schedules_repo().get(created["id"]))
    row["response_format"] = _RESPONSE_FORMAT

    assert _dispatch_if_due(row, datetime.now(timezone.utc)) is True

    assert len(opened) == 1
    assert opened[0]["prompt"] == _VALID_PAYLOAD["prompt"]
    assert "JSON Schema" not in opened[0]["prompt"]
    assert "JSON Schema" in sent[0]["prompt"]


def test_run_due_skips_disabled_schedule(admin_client, owner_client):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])
    disabled = owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{created['id']}", json={"enabled": False}
    )
    assert disabled.status_code == 200

    resp = admin_client.post("/api/v1/agents/run-due")

    assert resp.status_code == 200
    assert resp.json()["dispatched"] == []


def test_run_due_skips_not_yet_due_schedule(admin_client, owner_client):
    from src.repositories import agent_schedules_repo

    created = owner_client.post(
        "/api/v1/agents/briefing-bot/schedules", json={**_VALID_PAYLOAD, "schedule": "every 1h"}
    ).json()
    # Creation stamps last_run_at, so a just-created hourly row is
    # inherently "just ran" — not due again for another hour.
    assert agent_schedules_repo().get(created["id"])["last_run_at"] is not None

    resp = admin_client.post("/api/v1/agents/run-due")

    assert resp.status_code == 200
    assert resp.json()["dispatched"] == []


def test_run_due_skips_schedule_for_soft_deleted_agent(env, admin_client, owner_client):
    from src.repositories import agents_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])  # due — the skip must be the soft-deleted agent
    agents_repo().soft_delete(env["agent_id"])

    resp = admin_client.post("/api/v1/agents/run-due")

    assert resp.status_code == 200
    assert resp.json()["dispatched"] == []
    assert created["id"] not in resp.json()["dispatched"]


def test_run_due_skips_a_draft_agents_schedule(env, admin_client, owner_client):
    """A draft is unfinished by its author's own say-so, and `status` is a
    toggle both ways — an agent that was Ready and carried schedules can be
    switched back. Running it anyway is the one place the label turns into an
    action nobody watched: an unattended run, every cadence tick, of a
    configuration its owner has said isn't done."""
    from src.repositories import agents_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])  # due — the skip must be the draft status
    agents_repo().update(env["agent_id"], status="draft")

    resp = admin_client.post("/api/v1/agents/run-due")

    assert resp.status_code == 200
    assert resp.json()["dispatched"] == []


def test_a_skipped_draft_does_not_consume_its_tick(env, admin_client, owner_client):
    """The schedule must resume on its own the moment the agent is marked
    Ready. Claiming the tick would have advanced `last_run_at` to a time
    nothing ran at, so "last run" would be a fiction and the catch-up would be
    silently skipped."""
    from src.repositories import agent_schedules_repo, agents_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])
    agents_repo().update(env["agent_id"], status="draft")
    before = agent_schedules_repo().get(created["id"])

    admin_client.post("/api/v1/agents/run-due")
    after = agent_schedules_repo().get(created["id"])
    assert after["last_run_at"] == before["last_run_at"]
    assert after["last_status"] == before["last_status"]

    agents_repo().update(env["agent_id"], status="ready")
    assert admin_client.post("/api/v1/agents/run-due").json()["dispatched"] == [created["id"]]


def test_run_due_atomic_claim_under_a_concurrent_sweep(env, owner_client):
    """Two sweep ticks racing on the SAME stale snapshot of a row must not
    both dispatch it — only the first claim wins."""
    from app.api.agent_schedules import _dispatch_if_due
    from src.repositories import agent_schedules_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])
    row = agent_schedules_repo().get(created["id"])
    now = datetime.now(timezone.utc)

    first = _dispatch_if_due(dict(row), now)
    second = _dispatch_if_due(dict(row), now)

    assert first is True
    assert second is False


def test_a_failed_enqueue_does_not_report_a_last_run(env, admin_client, owner_client, monkeypatch):
    from app.api import agent_schedules

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])

    def _refuse(*args, **kwargs):
        raise RuntimeError("queue down")

    monkeypatch.setattr(agent_schedules, "_enqueue_schedule_job", _refuse)

    assert admin_client.post("/api/v1/agents/run-due").json()["dispatched"] == [created["id"]]

    row = owner_client.get("/api/v1/agents/briefing-bot/schedules").json()["data"][0]
    assert row["last_status"] == "failed_enqueue"
    assert row["last_run_at"] is None


def test_run_due_one_bad_row_does_not_abort_the_sweep(env, admin_client, owner_client, monkeypatch):
    """A per-row exception is logged and skipped — the sweep must keep
    going and still dispatch every other due row."""
    from src.repositories import agents_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])

    real_get_by_id = agents_repo().__class__.get_by_id
    calls = {"n": 0}

    def _boom(self, agent_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return real_get_by_id(self, agent_id)

    monkeypatch.setattr(agents_repo().__class__, "get_by_id", _boom)

    resp = admin_client.post("/api/v1/agents/run-due")

    assert resp.status_code == 200
    # The sweep survived the exception — it just didn't dispatch anything
    # this tick (only one row existed, and it hit the boom).
    assert created["id"] not in resp.json()["dispatched"]


def test_agent_delete_cascades_schedules(env, owner_client):
    """Schedules die with the agent — the delete cascade must clear
    agent_schedules rows, not leave them orphaned behind the run-due sweep's
    soft-deleted-agent skip."""
    from src.repositories import agent_schedules_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    assert agent_schedules_repo().list_for_agent(env["agent_id"]), "precondition: schedule row exists"

    resp = owner_client.delete(f"/api/v1/agents/{env['agent_id']}")
    assert resp.status_code == 204

    assert agent_schedules_repo().list_for_agent(env["agent_id"]) == []
    assert agent_schedules_repo().get(created["id"]) is None


def test_run_due_does_not_stack_jobs_while_previous_run_is_queued(env, admin_client, owner_client):
    """On a topology where no worker claims agent_response jobs, the sweep
    must not enqueue a fresh job every cadence hit — one queued job per
    schedule is the ceiling; further due ticks record 'backlogged'."""
    from src.repositories import jobs_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])

    assert admin_client.post("/api/v1/agents/run-due").json()["dispatched"] == [created["id"]]
    row = owner_client.get("/api/v1/agents/briefing-bot/schedules").json()["data"][0]
    first_job_id = row["last_job_id"]
    assert jobs_repo().get(first_job_id)["status"] == "queued"  # no worker in tests

    # Due again, previous job still queued → backlogged, no second job.
    _backdate(created["id"])
    resp = admin_client.post("/api/v1/agents/run-due")
    assert resp.json()["dispatched"] == [created["id"]]  # tick consumed
    row = owner_client.get("/api/v1/agents/briefing-bot/schedules").json()["data"][0]
    assert row["last_status"] == "backlogged"
    assert row["last_job_id"] == first_job_id


class TestTheOwnerWideListing:
    """`GET /api/v1/agent-schedules` — every schedule you own, across agents.

    The read behind the activity view. The per-agent route above answers "what
    has THIS agent got scheduled"; this answers "what have I got scheduled",
    which is the question someone actually arrives with and which no
    per-agent route can answer without being called once per agent.

    Not under `/api/v1/agents/…`: that prefix declares `GET /{agent_id}` and is
    registered first, so `/agents/schedules` resolves as `agent_id="schedules"`
    and 404s. Same reason `/agent-runs/attention` lives where it does.
    """

    def test_it_spans_agents_and_stops_at_the_owner(self, owner_client, other_client, env):
        a = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)
        assert a.status_code == 201, a.text
        b = other_client.post(
            "/api/v1/agents/others-bot/schedules",
            json={**_VALID_PAYLOAD, "name": "theirs"},
        )
        assert b.status_code == 201, b.text

        mine = owner_client.get("/api/v1/agent-schedules")
        assert mine.status_code == 200, mine.text
        names = {r["name"] for r in mine.json()["data"]}
        assert names == {"morning-briefing"}, "another owner's schedule leaked into the listing"

    def test_each_row_names_the_agent_it_belongs_to(self, owner_client, env):
        owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)

        row = owner_client.get("/api/v1/agent-schedules").json()["data"][0]

        assert row["agent_name"] == "Briefing Bot"
        assert row["agent_slug"] == "briefing-bot"
        assert row["agent_id"] == env["agent_id"]

    def test_it_says_when_the_schedule_next_runs(self, owner_client, env):
        """The column the whole view exists for. `cron` resolves since the
        scheduler gained a forward walk — and `cron` is what the builder's own
        placeholder suggests, so it is the common case, not an edge one."""
        owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)

        row = owner_client.get("/api/v1/agent-schedules").json()["data"][0]

        assert row["next_run_at"] is not None
        assert datetime.fromisoformat(row["next_run_at"]) > datetime.now(timezone.utc)

    def test_a_paused_schedule_has_no_next_run(self, owner_client, env):
        """None by construction, not because the estimator declined: a paused
        schedule HAS no next run, and printing one would be a promise nothing
        intends to keep."""
        created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)
        sid = created.json()["id"]
        owner_client.patch(f"/api/v1/agents/briefing-bot/schedules/{sid}", json={"enabled": False})

        row = owner_client.get("/api/v1/agent-schedules").json()["data"][0]

        assert row["enabled"] is False
        assert row["next_run_at"] is None

    def test_dispatch_status_is_named_as_dispatch_not_as_outcome(self, owner_client, env):
        """`agent_schedules.last_status` is `enqueued`/`backlogged`/
        `failed_enqueue` — whether Agnes managed to QUEUE a job, never whether
        the agent succeeded. The builder calls it "Last fired", which reads as
        an outcome; on the wire it says what it is."""
        owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)

        row = owner_client.get("/api/v1/agent-schedules").json()["data"][0]

        assert "last_dispatch_status" in row
        assert "last_status" not in row, "the ambiguous name must not reach a client"

    def test_it_reports_whether_outcomes_are_available_at_all(self, owner_client):
        """`agent_runs` is Postgres-only. On the frozen DuckDB backend the
        schedules are still real and still firing, so the listing is served
        without outcomes rather than failing — and says which case it is, so a
        client can tell "nothing has run" from "we cannot see what ran"."""
        body = owner_client.get("/api/v1/agent-schedules").json()

        assert "runs_available" in body
        assert all(r["last_run"] is None for r in body["data"])

    def test_it_refuses_an_unauthenticated_caller(self, env):
        resp = env["client"].get("/api/v1/agent-schedules")
        assert resp.status_code in (401, 403)

    def test_it_refuses_an_agent_pat(self, owner_client, env):
        """A listing that spans its owner's WHOLE stack is not an agent's to
        read, so its own credential must not reach it.

        The previous version of this test presented no PAT at all — it asserted
        what the unauthenticated case above already does, so a later widening
        of `_AGENT_PAT_ALLOWED_PREFIXES` would have landed silently.
        """
        # A PAT is only issuable for a fully scoped agent (`agent_not_selected_
        # mode`), which is the point: the credential is meant to be narrow.
        from src.repositories import agents_repo

        agents_repo().update(
            env["agent_id"],
            plugins_mode="selected",
            connections_mode="selected",
            tables_mode="selected",
            memory_mode="selected",
        )
        minted = owner_client.post(f"/api/v1/agents/{env['agent_id']}/tokens", json={"name": "t"})
        assert minted.status_code in (200, 201), minted.text
        token = minted.json().get("token") or minted.json().get("pat")
        assert token, f"no token in {minted.json()}"

        resp = env["client"].get("/api/v1/agent-schedules", headers={"Authorization": f"Bearer {token}"})

        assert resp.status_code in (401, 403), "an agent PAT reached its owner's whole schedule listing"


# ---------------------------------------------------------------------------
# PATCH — a cadence edit never fires a catch-up run (scheduled-agents UX
# plan, Task 6). `is_table_due` measures from `last_run_at`, so an edit that
# made an old anchor look like a missed slot used to run on the next sweep.
# ---------------------------------------------------------------------------


def _anchor(schedule_id: str, at: datetime) -> None:
    from src.repositories import agent_schedules_repo

    repo = agent_schedules_repo()
    row = repo.get(schedule_id)
    assert row is not None
    assert repo.claim_for_run(schedule_id, row["last_run_at"], at) is True


def _stored_anchor(schedule_id: str):
    from src.repositories import agent_schedules_repo

    return agent_schedules_repo().get(schedule_id)["last_run_at"]


def _is_due_now(schedule_id: str) -> bool:
    from src.repositories import agent_schedules_repo
    from src.scheduler import is_table_due

    row = agent_schedules_repo().get(schedule_id)
    last = row["last_run_at"]
    last_iso = last.isoformat() if hasattr(last, "isoformat") else last
    return is_table_due(row["schedule"], last_iso, now=datetime.now(timezone.utc))


def test_a_cadence_edit_does_not_fire_a_catch_up_run(owner_client):
    now = datetime.now(timezone.utc)
    if now.hour < 2:
        pytest.skip("the premise needs a slot earlier TODAY (UTC); rerun after 02:00 UTC")
    created = owner_client.post(
        "/api/v1/agents/briefing-bot/schedules", json={**_VALID_PAYLOAD, "schedule": "every 12h"}
    ).json()
    _anchor(created["id"], now - timedelta(hours=2))
    earlier_today = (now - timedelta(hours=1)).strftime("%H:%M")
    new_cadence = f"daily {earlier_today}"
    # The premise: with the OLD anchor, the new cadence's slot an hour ago
    # reads as missed, so the next sweep would run it at once.
    from src.scheduler import is_table_due

    assert is_table_due(new_cadence, (now - timedelta(hours=2)).isoformat(), now=now) is True

    resp = owner_client.patch(f"/api/v1/agents/briefing-bot/schedules/{created['id']}", json={"schedule": new_cadence})

    assert resp.status_code == 200, resp.text
    assert _is_due_now(created["id"]) is False, "the edit fired a run nobody asked for"


def test_editing_only_the_prompt_keeps_the_anchor(owner_client):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    past = datetime.now(timezone.utc) - timedelta(hours=5)
    _anchor(created["id"], past)
    before = _stored_anchor(created["id"])

    owner_client.patch(f"/api/v1/agents/briefing-bot/schedules/{created['id']}", json={"prompt": "new words"})

    after = _stored_anchor(created["id"])
    assert after == before, "a prompt edit must not delay the next run"


def test_re_sending_the_same_cadence_keeps_the_anchor(owner_client):
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _anchor(created["id"], datetime.now(timezone.utc) - timedelta(hours=5))
    before = _stored_anchor(created["id"])

    owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{created['id']}", json={"schedule": _VALID_PAYLOAD["schedule"]}
    )

    after = _stored_anchor(created["id"])
    assert after == before


def test_an_edit_keeps_the_schedule_s_identity(owner_client):
    """Runs belong to a schedule by id. Editing, unlike the old delete-and-
    recreate workaround, keeps the id, so the history stays attached."""
    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    resp = owner_client.patch(
        f"/api/v1/agents/briefing-bot/schedules/{created['id']}",
        json={"name": "evening-briefing", "schedule": "daily 18:00", "prompt": "evening"},
    )
    assert resp.json()["id"] == created["id"]


def test_the_sweep_s_job_is_exactly_this(env, admin_client, owner_client):
    """The WHOLE enqueued payload, pinned — so extracting the enqueue tail for
    Run now (scheduled-agents UX plan, Task 8) provably changed nothing the
    sweep sends."""
    from src.repositories import jobs_repo

    created = owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD).json()
    _backdate(created["id"])
    admin_client.post("/api/v1/agents/run-due")
    row = owner_client.get("/api/v1/agents/briefing-bot/schedules").json()["data"][0]
    job = jobs_repo().get(row["last_job_id"])

    assert job["payload_json"] == {
        "mode": "fresh",
        "owner_user_id": "owner1",
        "owner_email": "owner@test.com",
        "agent_id": env["agent_id"],
        "prompt": f"invoke the briefing skill\n\n{RUN_REPORT_DIRECTIVE}",
        "metadata": {"trigger": "agent_schedule", "schedule_id": created["id"], "schedule_name": "morning-briefing"},
        "response_format": None,
        "origin": "schedule",
    }


def test_the_per_agent_list_says_whether_runs_are_recorded(owner_client):
    """The builder hides Run now where it would always 501 (Devin Review on
    #3066); these web tests run on the DuckDB backend, which records none."""
    owner_client.post("/api/v1/agents/briefing-bot/schedules", json=_VALID_PAYLOAD)
    body = owner_client.get("/api/v1/agents/briefing-bot/schedules").json()
    assert body["runs_available"] is False
