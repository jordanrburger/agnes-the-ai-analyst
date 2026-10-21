from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.worker import kinds_session_failure_issues as job
from src.session_analysis.failure_issues import SYSTEM_REPORTER_ID

NOW = datetime.now(UTC).replace(microsecond=0)
MODEL_TEXT = "model-text-7f3e9a"
CFG = {"min_conversations": 3, "min_users": 2, "window_days": 14, "max_sessions_per_update": 25}


@pytest.fixture
def pg_app(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    monkeypatch.setattr(job, "get_session_analysis_failure_issues_config", lambda: dict(CFG))
    monkeypatch.setattr(job, "get_public_url", lambda: "https://agnes.example.com")
    return pg_engine_at_head


def _failure(thread_id, user_id, *, ended, tool="run_query", failure_type="tool_error"):
    from src.repositories import session_facets_repo

    session_facets_repo().upsert(
        {
            "source": "chat",
            "thread_id": thread_id,
            "user_id": user_id,
            "extracted_at": ended,
            "conversation_end": ended,
            "model": "test",
            "prompt_version": 1,
            "task_category": "data-analysis",
            "task_summary": MODEL_TEXT,
            "task_succeeded": False,
            "failure_type": failure_type,
            "failure_detail": MODEL_TEXT,
            "tools_used": [tool, "search"],
            "tool_count_by_name": {tool: 2, "search": 1},
            "tool_error_count": 1,
            "tool_error_count_by_name": {tool: 1},
        }
    )


def _issues():
    from src.repositories import issue_reports_repo

    return issue_reports_repo().list_all(limit=50)


def test_recurring_tool_failure_files_one_evidenced_issue(pg_app):
    for i, user in enumerate(["u1", "u2", "u1"]):
        _failure(f"t{i}", user, ended=NOW - timedelta(days=i + 1))

    assert job.run(now=NOW) == {"status": "ok", "clusters": 1, "filed": 1, "appended": 0}

    [issue] = _issues()
    assert issue["kind"] == "bug"
    assert issue["created_by"] == SYSTEM_REPORTER_ID
    assert issue["source_surface"] == "session_analysis"
    assert issue["context_json"]["session_analysis_cluster"] == "tool_error:run_query"
    assert issue["context_json"]["conversations"] == 3
    assert "https://agnes.example.com/admin/session-analysis?thread=t0&source=chat" in issue["body"]
    assert MODEL_TEXT not in json.dumps(issue, default=str)


def test_threshold_needs_both_conversations_and_distinct_users(pg_app):
    for i in range(3):
        _failure(f"same-user-{i}", "u1", ended=NOW - timedelta(days=1))
    _failure("old", "u2", ended=NOW - timedelta(days=CFG["window_days"] + 1))

    assert job.run(now=NOW)["filed"] == 0

    _failure("second-user", "u2", ended=NOW - timedelta(hours=1))

    assert job.run(now=NOW)["filed"] == 1


def test_later_failures_append_to_the_open_issue_and_recur_after_close(pg_app):
    from src.repositories import issue_reports_repo

    for i, user in enumerate(["u1", "u2", "u3"]):
        _failure(f"t{i}", user, ended=NOW - timedelta(days=3))
    job.run(now=NOW)
    assert job.run(now=NOW) == {"status": "ok", "clusters": 1, "filed": 0, "appended": 0}

    _failure("t-new", "u4", ended=NOW - timedelta(hours=2))
    assert job.run(now=NOW)["appended"] == 1

    [issue] = _issues()
    [comment] = issue_reports_repo().list_comments(issue["id"])
    assert comment["author_kind"] == "reporter"
    assert "thread=t-new" in comment["body"]
    assert "thread=t0" not in comment["body"]

    issue_reports_repo().resolve(issue["id"], resolved_by="admin", resolution_note="fixed")
    assert job.run(now=NOW)["filed"] == 0

    later = datetime.now(UTC) + timedelta(minutes=1)
    for i, user in enumerate(["u1", "u2", "u5"]):
        _failure(f"after-{i}", user, ended=later)
    assert job.run(now=later + timedelta(minutes=1))["filed"] == 1

    issues = _issues()
    assert len(issues) == 2
    fresh = next(row for row in issues if row["id"] != issue["id"])
    assert f"#{issue['number']}" in fresh["body"]
    assert "thread=t0" not in fresh["body"]


def test_capability_gaps_cluster_by_conversation_topic_and_name_no_model_text(pg_app):
    from tests.db_pg._conversation_paths import place

    for i, user in enumerate(["u1", "u2", "u3"]):
        _failure(f"gap{i}", user, ended=NOW - timedelta(days=1), failure_type="capability_gap")
        _failure(f"loose{i}", user, ended=NOW - timedelta(days=1), failure_type="capability_gap")
    topic = place(pg_app, {**{("chat", f"gap{i}"): "Forecasting" for i in range(3)}, ("chat", "loose0"): None})[
        "topics"
    ]["Forecasting"]

    assert job.run(now=NOW)["filed"] == 2

    clusters = {issue["context_json"]["session_analysis_cluster"]: issue for issue in _issues()}
    assert set(clusters) == {f"capability_gap:{topic}", "capability_gap:unplaced"}
    assert all(issue["kind"] == "request" for issue in clusters.values())
    assert "Forecasting" not in json.dumps(list(clusters.values()), default=str)


def test_a_tool_name_that_is_not_an_identifier_is_never_filed(pg_app):
    for i, user in enumerate(["u1", "u2", "u3"]):
        _failure(f"t{i}", user, ended=NOW - timedelta(days=1), tool="acme customer list\n# hello")

    assert job.run(now=NOW)["filed"] == 0
    assert _issues() == []


def test_a_second_overlapping_run_files_nothing(pg_app):
    from src.repositories import session_failure_issues_repo

    for i, user in enumerate(["u1", "u2", "u3"]):
        _failure(f"t{i}", user, ended=NOW - timedelta(days=1))

    with session_failure_issues_repo().exclusive_run() as acquired:
        assert acquired
        assert job.run(now=NOW) == {"status": "skipped", "reason": "already_running"}
    assert _issues() == []


def test_a_report_filed_before_its_link_was_written_is_adopted_not_filed_again(pg_app):
    from src.repositories import issue_reports_repo

    for i, user in enumerate(["u1", "u2", "u3"]):
        _failure(f"t{i}", user, ended=NOW - timedelta(days=1))
    orphan = issue_reports_repo().create(
        title="orphan",
        body=None,
        kind="bug",
        created_by=SYSTEM_REPORTER_ID,
        created_by_email=None,
        source_surface="session_analysis",
        page_url=None,
        context={"session_analysis_cluster": "tool_error:run_query"},
    )

    assert job.run(now=NOW)["filed"] == 0
    assert [row["id"] for row in _issues()] == [orphan["id"]]
