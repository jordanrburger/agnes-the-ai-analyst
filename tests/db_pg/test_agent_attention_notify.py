"""One notification the first time a schedule starts needing its owner
(scheduled-agents UX plan, Task 12) — never one per repeat, never for a run
someone was watching."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_T0 = datetime(2026, 9, 10, 2, 0, tzinfo=UTC)


@pytest.fixture
def repos(pg_engine_at_head, monkeypatch):
    from src import repositories
    from src.repositories.agent_runs_pg import AgentRunsPgRepository
    from src.repositories.agent_schedules_pg import AgentSchedulesPgRepository
    from src.repositories.agents_pg import AgentsPgRepository

    runs, schedules = AgentRunsPgRepository(pg_engine_at_head), AgentSchedulesPgRepository(pg_engine_at_head)
    AgentsPgRepository(pg_engine_at_head).create(id="ag_1", owner_user_id="u_owner", name="a", slug="a", status="ready")
    schedules.create(id="sch_1", agent_id="ag_1", name="Hourly freshness", schedule="every 1h", prompt="p")
    monkeypatch.setattr(repositories, "agent_runs_repo", lambda: runs)
    monkeypatch.setattr(repositories, "agent_schedules_repo", lambda: schedules)
    sent: list[tuple[str, dict, dict]] = []
    from app import notifications

    monkeypatch.setattr(
        notifications, "publish_notification", lambda user, payload, **kw: sent.append((user, payload, kw))
    )
    return runs, sent


def _fail(runs, rid, hours, **kw):
    from app.services.agent_attention_notify import notify_if_new_problem

    runs.open_run(
        id=rid,
        agent_id="ag_1",
        owner_user_id="u_owner",
        trigger_kind=kw.pop("kind", "schedule"),
        prompt="p",
        trigger_ref=kw.pop("ref", "sch_1"),
        started_at=_T0 + timedelta(hours=hours),
        **kw,
    )
    runs.close_run(rid, "failed", error_code="daily_budget", error_message="The daily budget is used up.\nmore")
    return notify_if_new_problem(runs.get(rid))


def test_the_first_failure_notifies_with_a_way_there(repos):
    runs, sent = repos
    assert _fail(runs, "r1", 1) is True
    [(user, payload, kw)] = sent
    assert kw == {"inbox": False}
    assert user == "u_owner"
    assert payload["title"] == "Hourly freshness"
    assert payload["body"] == "Run failed: daily budget used up"
    assert payload["message"] == "The daily budget is used up."
    assert payload["url"] == "/agents?open=ag_1&run=r1"
    assert payload["event_key"] == "agent_run:r1:attention"
    assert payload["target_type"] == "agent_schedule" and payload["target_id"] == "sch_1"
    assert "The daily budget" not in payload["body"]


def test_a_repeat_of_the_same_problem_does_not(repos):
    runs, sent = repos
    _fail(runs, "r1", 1)
    assert _fail(runs, "r2", 2) is False
    assert len(sent) == 1


def test_after_a_dismiss_the_next_failure_is_news_again(repos):
    runs, sent = repos
    _fail(runs, "r1", 1)
    runs.acknowledge_attention_for_owner("u_owner", "u_owner")
    assert _fail(runs, "r2", 2) is True
    assert len(sent) == 2


def test_a_run_someone_watched_never_notifies(repos):
    runs, sent = repos
    assert _fail(runs, "r_now", 1, triggered_by_user_id="u_owner") is False
    assert _fail(runs, "r_chat", 2, kind="chat", ref=None) is False
    assert sent == []


def test_the_job_close_path_notifies(repos, monkeypatch):
    """End to end through the worker's close, the path a scheduled run ends on."""
    from app.chat.agent_run_close import close_agent_run_for_job

    runs, sent = repos
    runs.open_run(
        id="r_job",
        agent_id="ag_1",
        owner_user_id="u_owner",
        trigger_kind="schedule",
        prompt="p",
        trigger_ref="sch_1",
        job_id="job_9",
        started_at=_T0,
    )
    close_agent_run_for_job({"kind": "agent_response", "id": "job_9", "payload_json": {}}, "failed", error="boom")

    assert runs.get("r_job")["status"] == "failed"
    assert len(sent) == 1 and sent[0][1]["run_id"] == "r_job"


def test_known_error_codes_read_as_plain_words_and_unknown_ones_are_never_shown():
    from app.services.agent_attention_notify import FAILURE_REASONS, _inbox_body

    assert _inbox_body({"status": "failed", "error_code": "turn_idle_timeout"}) == "Run failed: timed out"
    assert _inbox_body({"status": "failed", "error_code": "budget_exhausted"}) == "Run failed: budget used up"
    assert _inbox_body({"status": "failed", "error_code": "never_seen_before"}) == "Run failed"
    assert _inbox_body({"status": "failed", "error_code": None}) == "Run failed"
    assert all("_" not in reason for reason in FAILURE_REASONS.values())


def _open(runs, rid, minutes_ago, **kw):
    runs.open_run(
        id=rid,
        agent_id="ag_1",
        owner_user_id="u_owner",
        trigger_kind="schedule",
        prompt="p",
        trigger_ref="sch_1",
        started_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
        **kw,
    )
    runs.mark_running(rid)


def test_a_run_going_for_over_an_hour_needs_you_until_dismissed(repos):
    runs, _ = repos
    _open(runs, "r1", 90)
    assert runs.count_attention_for_owner("u_owner") == 1
    assert list(runs.stuck_by_schedule("u_owner")) == ["sch_1"]

    assert runs.dismiss_stuck("r1", "u_owner", "u_owner") is True
    assert runs.count_attention_for_owner("u_owner") == 0


def test_a_run_under_an_hour_is_not_stuck(repos):
    runs, _ = repos
    _open(runs, "r1", 30)
    assert runs.count_attention_for_owner("u_owner") == 0


def test_a_dismissed_stuck_run_that_then_fails_still_reaches_you(repos):
    from app.services.agent_attention_notify import notify_if_new_problem

    runs, sent = repos
    _open(runs, "r1", 90)
    runs.dismiss_stuck("r1", "u_owner", "u_owner")
    runs.close_run("r1", "failed", error_code="daily_budget", error_message="budget")
    assert notify_if_new_problem(runs.get("r1")) is True
    assert runs.count_attention_for_owner("u_owner") == 1


def test_only_the_schedules_newest_run_can_be_stuck(repos):
    runs, _ = repos
    _open(runs, "r_old", 180)
    _open(runs, "r_new", 5)
    assert runs.count_attention_for_owner("u_owner") == 0
    assert runs.stuck_by_schedule("u_owner") == {}
