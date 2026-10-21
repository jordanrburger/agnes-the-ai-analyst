"""`POST /api/v1/agents/{slug}/schedules/{schedule_id}/runs` — Run now.

Scheduled-agents UX plan, Task 8. The way to test a schedule without waiting
for its next tick, with three deliberate differences from the sweep: it never
moves the cadence (D4), it runs a draft agent's or a disabled schedule (D3),
and its run records who started it so a failure does not light the badge (D5).
Postgres-only (it needs `agent_runs` to record and show the run); the DuckDB
backend answers the typed 501.
"""

from __future__ import annotations

import uuid

import pytest

from src.agent_runs import RUN_REPORT_DIRECTIVE


def _headers(env) -> dict:
    return {"Authorization": f"Bearer {env['analyst_token']}"}


def _seed(env, *, status="ready", enabled=True):
    """An agent and one schedule owned by analyst1 (not an admin — Admin
    short-circuits every check, which would prove nothing about ownership)."""
    from src.repositories import agent_schedules_repo, agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Run Now", slug="run-now", status=status)
    agent_schedules_repo().create(
        id="sch_run", agent_id=agent_id, name="Morning briefing", schedule="daily 06:00", prompt="brief me"
    )
    if not enabled:
        agent_schedules_repo().update("sch_run", enabled=False)
    return agent_id


_URL = "/api/v1/agents/run-now/schedules/sch_run/runs"


def test_duckdb_answers_the_typed_501(seeded_app_both):
    env = seeded_app_both
    if env["backend"] != "duckdb":
        pytest.skip("the Postgres behaviour is asserted below")
    _seed(env)
    r = env["client"].post(_URL, headers=_headers(env))
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


@pytest.fixture
def pg_env(seeded_app_both):
    return seeded_app_both


@pytest.mark.pg_only
def test_it_starts_a_run_and_leaves_the_cadence_alone(pg_env):
    from src.repositories import agent_runs_repo, agent_schedules_repo, jobs_repo

    _seed(pg_env)
    before = agent_schedules_repo().get("sch_run")

    r = pg_env["client"].post(_URL, headers=_headers(pg_env))

    assert r.status_code == 202, r.text
    body = r.json()
    run = agent_runs_repo().get(body["run_id"])
    assert run["trigger_kind"] == "schedule" and run["trigger_ref"] == "sch_run"
    assert run["triggered_by_user_id"] == "analyst1"
    job = jobs_repo().get(body["job_id"])
    assert job["payload_json"]["prompt"].startswith("brief me\n\n")
    assert RUN_REPORT_DIRECTIVE in job["payload_json"]["prompt"]
    assert job["payload_json"]["metadata"]["manual"] is True
    after = agent_schedules_repo().get("sch_run")
    for col in ("last_run_at", "last_status", "last_job_id"):
        assert after[col] == before[col], f"Run now moved the cadence ({col})"


@pytest.mark.pg_only
def test_a_second_press_while_it_runs_is_refused(pg_env):
    _seed(pg_env)
    first = pg_env["client"].post(_URL, headers=_headers(pg_env))
    assert first.status_code == 202, first.text

    again = pg_env["client"].post(_URL, headers=_headers(pg_env))

    assert again.status_code == 409, again.text
    assert again.json()["detail"]["code"] == "run_in_progress"
    assert again.json()["detail"]["run_id"] == first.json()["run_id"]


@pytest.mark.pg_only
def test_two_presses_before_the_run_is_recorded_land_on_one_job(pg_env):
    """The in-flight check reads runs; a press racing another (or following a
    run row that failed to record) cannot see one. The per-schedule job key
    makes the jobs table refuse the second insert while the first job is
    queued or running — whatever second the presses land in (Devin Review
    on #3066)."""
    from src.repositories import agent_runs_repo, jobs_repo

    _seed(pg_env)
    first = pg_env["client"].post(_URL, headers=_headers(pg_env))
    assert first.status_code == 202, first.text
    agent_runs_repo().close_run(first.json()["run_id"], "failed", error_code="lost")
    again = pg_env["client"].post(_URL, headers=_headers(pg_env))
    assert again.status_code == 409, again.text
    assert again.json()["detail"]["code"] == "run_in_progress"
    assert len(jobs_repo().list_by_idempotency_prefix("agent-schedule-manual:sch_run")) == 1


@pytest.mark.pg_only
def test_a_draft_agent_and_a_paused_schedule_can_be_tested(pg_env):
    _seed(pg_env, status="draft", enabled=False)
    r = pg_env["client"].post(_URL, headers=_headers(pg_env))
    assert r.status_code == 202, r.text


@pytest.mark.pg_only
def test_its_failure_does_not_light_the_badge(pg_env):
    from src.repositories import agent_runs_repo

    _seed(pg_env)
    run_id = pg_env["client"].post(_URL, headers=_headers(pg_env)).json()["run_id"]
    agent_runs_repo().close_run(run_id, "failed", error_code="boom")

    r = pg_env["client"].get("/api/v1/agent-runs/attention", headers=_headers(pg_env))
    assert r.json()["count"] == 0


@pytest.mark.pg_only
def test_another_owners_schedule_is_a_404(pg_env):
    from src.repositories import agent_schedules_repo, agents_repo

    other = str(uuid.uuid4())
    agents_repo().create(id=other, owner_user_id="admin1", name="Theirs", slug="theirs", status="ready")
    agent_schedules_repo().create(id="sch_theirs", agent_id=other, name="x", schedule="daily 06:00", prompt="p")

    r = pg_env["client"].post("/api/v1/agents/theirs/schedules/sch_theirs/runs", headers=_headers(pg_env))

    assert r.status_code == 404, r.text


@pytest.mark.pg_only
def test_the_sweep_s_runs_record_nobody(pg_env):
    """D5 rests on this: the sweep opens its runs with NO
    `triggered_by_user_id`, so only a person's Run now is left out of the
    badge. Pinned so a future change to the sweep cannot quietly mute it."""
    from datetime import UTC, datetime, timedelta

    from src.repositories import agent_runs_repo, agent_schedules_repo

    _seed(pg_env)
    repo = agent_schedules_repo()
    repo.update("sch_run", schedule="every 1h")
    row = repo.get("sch_run")
    assert repo.claim_for_run("sch_run", row["last_run_at"], datetime.now(UTC) - timedelta(days=3))
    r = pg_env["client"].post("/api/v1/agents/run-due", headers={"Authorization": f"Bearer {pg_env['admin_token']}"})
    assert r.status_code == 200, r.text
    latest = agent_runs_repo().latest_for_trigger("schedule", "sch_run")
    assert latest is not None and latest["triggered_by_user_id"] is None


def _durable_on(monkeypatch):
    from app.chat import agent_jobs

    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: True)


@pytest.mark.pg_only
def test_durable_run_now_creates_the_job_its_binding_and_its_run_together(pg_env, monkeypatch):
    from app.chat import agent_jobs
    from src.repositories import agent_runs_repo, jobs_repo

    _durable_on(monkeypatch)
    _seed(pg_env)

    first = pg_env["client"].post(_URL, headers=_headers(pg_env))
    again = pg_env["client"].post(_URL, headers=_headers(pg_env))

    assert first.status_code == 202, first.text
    body = first.json()
    assert jobs_repo().get(body["job_id"])["kind"] == "agent_run"
    binding = agent_jobs.protocol().get_binding(body["job_id"])
    assert (binding["state"], binding["run_id"]) == ("not_started", body["run_id"])
    run = agent_runs_repo().get(body["run_id"])
    assert (run["job_id"], run["triggered_by_user_id"], run["trigger_ref"]) == (body["job_id"], "analyst1", "sch_run")
    assert again.status_code == 409
    assert again.json()["detail"]["run_id"] == body["run_id"]


@pytest.mark.pg_only
def test_durable_sweep_records_one_run_bound_to_its_job(pg_env, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.chat import agent_jobs
    from src.repositories import agent_runs_repo, agent_schedules_repo, jobs_repo

    _durable_on(monkeypatch)
    _seed(pg_env)
    repo = agent_schedules_repo()
    repo.update("sch_run", schedule="every 1h")
    row = repo.get("sch_run")
    assert repo.claim_for_run("sch_run", row["last_run_at"], datetime.now(UTC) - timedelta(days=3))

    r = pg_env["client"].post("/api/v1/agents/run-due", headers={"Authorization": f"Bearer {pg_env['admin_token']}"})

    assert r.status_code == 200, r.text
    job_id = repo.get("sch_run")["last_job_id"]
    assert jobs_repo().get(job_id)["kind"] == "agent_run"
    run = agent_runs_repo().get_by_job_id(job_id)
    assert run["triggered_by_user_id"] is None
    assert agent_jobs.protocol().get_binding(job_id)["run_id"] == run["id"]
    assert len(agent_runs_repo().list_for_agent(run["agent_id"], limit=10)) == 1
