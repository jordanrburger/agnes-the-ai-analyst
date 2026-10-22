from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.pg_only


@pytest.fixture
def pg_env(seeded_app_both):
    if seeded_app_both["backend"] == "duckdb":
        pytest.skip("run outcomes are Postgres-only")
    return seeded_app_both


def _row(env, headers, params=None):
    rows = env["client"].get("/api/v1/agent-schedules", headers=headers, params=params).json()["data"]
    return next(r for r in rows if r["id"] == "sch_ls")


def test_last_success_is_the_newest_succeeded_run_even_after_a_failure(pg_env):
    from src.repositories import agent_runs_repo, agent_schedules_repo, agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Pulse", slug="pulse", status="ready")
    agent_schedules_repo().create(id="sch_ls", agent_id=agent_id, name="Weekly", schedule="daily 02:00", prompt="p")
    runs = agent_runs_repo()
    for run_id, status in (("run_ok_old", "succeeded"), ("run_ok_new", "succeeded"), ("run_bad", "failed")):
        runs.open_run(
            id=run_id,
            agent_id=agent_id,
            owner_user_id="analyst1",
            trigger_kind="schedule",
            prompt="p",
            trigger_ref="sch_ls",
        )
        runs.close_run(run_id, status, summary=f"{run_id} summary")
    headers = {"Authorization": f"Bearer {pg_env['analyst_token']}"}

    plain = _row(pg_env, headers)
    assert plain["last_success"] is None
    assert plain["last_run"]["id"] == "run_bad"

    row = _row(pg_env, headers, {"include_last_success": "true"})
    assert row["last_run"]["id"] == "run_bad"
    assert row["last_success"]["id"] == "run_ok_new"
    assert row["last_success"]["summary"] == "run_ok_new summary"
    assert "prompt" not in row["last_success"]
    assert row["previous_success"]["id"] == "run_ok_old"
    assert plain["previous_success"] is None


def test_last_success_is_empty_for_a_schedule_that_never_succeeded(pg_env):
    from src.repositories import agent_schedules_repo, agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Fresh", slug="fresh", status="ready")
    agent_schedules_repo().create(id="sch_ls", agent_id=agent_id, name="Weekly", schedule="daily 02:00", prompt="p")
    headers = {"Authorization": f"Bearer {pg_env['analyst_token']}"}

    row = _row(pg_env, headers, {"include_last_success": "true"})
    assert row["last_success"] is None
    assert row["previous_success"] is None
