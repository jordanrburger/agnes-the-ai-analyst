from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.worker import kinds_session_failure_issues as job
from src.session_analysis.failure_issues import SYSTEM_REPORTER_ID

NOW = datetime.now(UTC).replace(microsecond=0)
MODEL_TEXT = "model-text-7f3e9a"
KNOWN_TOOLS = frozenset(
    {"run_query", "search", "search_docs", "mcp__agnes__crm_search", "mcp__agnes__crm_update", "unauthorized_tool"}
)
WRITE_TOOLS = frozenset({"mcp__agnes__crm_update"})
CFG = {"min_conversations": 3, "min_users": 2, "window_days": 14, "max_sessions_per_update": 25}


@pytest.fixture
def pg_app(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    monkeypatch.setattr(job, "get_session_analysis_failure_issues_config", lambda: dict(CFG))
    monkeypatch.setattr(job, "get_public_link_base", lambda: "https://agnes.example.com")
    monkeypatch.setattr(job, "known_tool_names", lambda: KNOWN_TOOLS.__contains__)
    monkeypatch.setattr(job, "state_changing_tools", lambda: WRITE_TOOLS.__contains__)
    return pg_engine_at_head


def _failure(
    thread_id, user_id, *, ended, tool="run_query", failure_type="tool_error", signatures=None, also_failed=None
):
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
            "tool_error_count_by_name": {tool: 1, **({also_failed: 1} if also_failed else {})},
            "failure_signatures": signatures or {},
        }
    )


def _threads(issue):
    from src.repositories import session_failure_issues_repo

    return {row["thread_id"] for row in session_failure_issues_repo().conversations_for_issue(issue["id"], 200)}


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
    assert issue["source_surface"] == "session_analysis_signals"
    assert issue["context_json"]["session_analysis_cluster"] == "tool_error:run_query"
    assert issue["context_json"]["conversations"] == 3
    assert _threads(issue) == {"t0", "t1", "t2"}
    assert "t0" not in issue["body"]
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
    assert "1 more conversation" in comment["body"]
    assert "t-new" in _threads(issue)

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
    assert "t0" not in _threads(fresh)


def test_platform_codes_file_by_code_whatever_the_failure_type_and_capability_gaps_do_not(pg_app):
    both = {"not_declared_read_only": ["mcp__agnes__crm_search"], "unattended_denied": ["mcp__agnes__crm_search"]}
    kinds = ["capability_gap", "technical_error", "abrupt_termination"]
    for i, (user, kind) in enumerate(zip(["u1", "u2", "u3"], kinds, strict=True)):
        _failure(f"denied{i}", user, ended=NOW - timedelta(days=1), failure_type=kind, signatures=both)
        _failure(f"gap{i}", user, ended=NOW - timedelta(days=1), failure_type="capability_gap")
        _failure(f"asked{i}", user, ended=NOW - timedelta(days=1), signatures={"source_not_connected": ["crm"]})

    assert job.run(now=NOW)["filed"] == 2

    clusters = {issue["context_json"]["session_analysis_cluster"]: issue for issue in _issues()}
    assert set(clusters) == {"platform:unattended_denied", "tool_error:run_query"}
    platform = clusters["platform:unattended_denied"]
    assert platform["title"] == "Recurring platform failure: unattended_denied"
    assert platform["context_json"]["tools"] == ["mcp__agnes__crm_search"]
    assert platform["context_json"]["other_codes"] == {"not_declared_read_only": 3}
    assert platform["context_json"]["started_by"] == {"person": 3}
    assert not any("gap0" in _threads(issue) for issue in clusters.values())
    assert MODEL_TEXT not in json.dumps(list(clusters.values()), default=str)


def test_a_refused_write_is_by_design_and_a_gated_lookup_still_files(pg_app):
    def refused(tool):
        return {"not_declared_read_only": [tool], "unattended_denied": [tool]}

    write, lookup = "mcp__agnes__crm_update", "mcp__agnes__crm_search"
    for i, user in enumerate(["u1", "u2", "u3"]):
        _failure(f"write{i}", user, ended=NOW - timedelta(days=1), tool=write, signatures=refused(write))
        _failure(f"lookup{i}", user, ended=NOW - timedelta(days=1), tool=lookup, signatures=refused(lookup))

    assert job.run(now=NOW)["filed"] == 1

    (issue,) = _issues()
    assert issue["context_json"]["session_analysis_cluster"] == "platform:unattended_denied"
    assert issue["context_json"]["tools"] == [lookup]
    assert not any(f"write{i}" in _threads(issue) for i in range(3))


def test_a_conversation_already_in_an_open_report_is_not_attached_to_another(pg_app):
    from src.repositories import issue_reports_repo

    for i, user in enumerate(["u1", "u2", "u3"]):
        _failure(f"t{i}", user, ended=NOW - timedelta(days=2))
    job.run(now=NOW)
    for i, user in enumerate(["u1", "u2", "u3"]):
        _failure(f"t{i}", user, ended=NOW - timedelta(days=2), signatures={"unpaired_tool_call": ["unauthorized_tool"]})
        _failure(f"p{i}", user, ended=NOW - timedelta(days=1), signatures={"unpaired_tool_call": ["unauthorized_tool"]})

    assert job.run(now=NOW)["filed"] == 1

    platform = next(i for i in _issues() if i["context_json"]["failure_type"] == "platform")
    assert platform["context_json"]["conversations"] == 3
    assert "t0" not in _threads(platform)
    [tool_issue] = [i for i in _issues() if i["context_json"]["failure_type"] == "tool_error"]
    assert issue_reports_repo().list_comments(tool_issue["id"]) == []


def test_a_tool_name_agnes_does_not_know_never_reaches_a_report(pg_app):
    for i, user in enumerate(["u1", "u2", "u3"]):
        _failure(f"t{i}", user, ended=NOW - timedelta(days=1), tool="acme_customer_list")
        _failure(
            f"p{i}",
            user,
            ended=NOW - timedelta(days=1),
            tool="acme_customer_list",
            signatures={"unpaired_tool_call": ["acme_customer_list"]},
        )

    assert job.run(now=NOW)["filed"] == 2

    issues = _issues()
    clusters = {issue["context_json"]["session_analysis_cluster"] for issue in issues}
    assert clusters == {"tool_error:unregistered_tool", "platform:unpaired_tool_call"}
    assert "acme_customer_list" not in json.dumps(issues, default=str)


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
        _failure(f"t{i}", user, ended=NOW - timedelta(days=1), also_failed="search_docs")
    orphan = issue_reports_repo().create(
        title="orphan",
        body=None,
        kind="bug",
        created_by=SYSTEM_REPORTER_ID,
        created_by_email=None,
        source_surface="session_analysis_signals",
        page_url=None,
        context={"session_analysis_cluster": "tool_error:run_query"},
    )

    assert job.run(now=NOW)["filed"] == 0
    assert [row["id"] for row in _issues()] == [orphan["id"]]


def test_a_report_filed_with_links_before_this_change_is_frozen(pg_app):
    from src.repositories import issue_reports_repo, session_failure_issues_repo

    old = issue_reports_repo().create(
        title="Recurring tool failure: run_query",
        body="links",
        kind="bug",
        created_by=SYSTEM_REPORTER_ID,
        created_by_email=None,
        source_surface="session_analysis",
        page_url=None,
        context={"session_analysis_cluster": "tool_error:run_query"},
    )
    session_failure_issues_repo().link(
        cluster_key="tool_error:run_query",
        failure_type="tool_error",
        subject="run_query",
        issue_id=old["id"],
        attached={"chat:t0": (NOW - timedelta(days=2)).isoformat()},
        now=NOW,
    )
    for i, user in enumerate(["u1", "u2", "u3"]):
        _failure(f"t{i}", user, ended=NOW - timedelta(days=2))

    assert job.run(now=NOW)["filed"] == 1

    fresh = next(issue for issue in _issues() if issue["id"] != old["id"])
    assert fresh["source_surface"] == "session_analysis_signals"
    assert _threads(fresh) == {"t0", "t1", "t2"}
    assert issue_reports_repo().list_comments(old["id"]) == []
