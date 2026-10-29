"""One schedule, one outcome, on both schedule listings (scheduled-agents UX
plan, Task 10). The builder reads `GET /api/v1/agents/{slug}/schedules`; the
Schedules tab reads the owner-wide assembly behind
`GET /api/v1/agent-schedules`. They used to disagree — the builder said
"Queued" while the tab said "Failed". Both now come from one assembly."""

from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.pg_only


@pytest.fixture
def pg_env(seeded_app_both):
    if seeded_app_both["backend"] == "duckdb":
        pytest.skip("run outcomes are Postgres-only")
    return seeded_app_both


def test_the_builder_and_the_schedules_tab_report_the_same_outcome(pg_env):
    from src.repositories import agent_runs_repo, agent_schedules_repo, agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Parity", slug="parity", status="ready")
    agent_schedules_repo().create(id="sch_p", agent_id=agent_id, name="Nightly", schedule="daily 02:00", prompt="p")
    agent_runs_repo().open_run(
        id="run_p",
        agent_id=agent_id,
        owner_user_id="analyst1",
        trigger_kind="schedule",
        prompt="p",
        trigger_ref="sch_p",
    )
    agent_runs_repo().close_run("run_p", "failed", error_code="boom", error_message="it broke")
    headers = {"Authorization": f"Bearer {pg_env['analyst_token']}"}

    mine = pg_env["client"].get("/api/v1/agents/parity/schedules", headers=headers).json()["data"][0]
    tab = next(
        r for r in pg_env["client"].get("/api/v1/agent-schedules", headers=headers).json()["data"] if r["id"] == "sch_p"
    )

    for key in ("last_run", "attention_count", "run_count", "schedule_label"):
        assert mine[key] == tab[key], key
    assert mine["last_run"]["status"] == "failed"
    assert mine["attention_count"] == 1
