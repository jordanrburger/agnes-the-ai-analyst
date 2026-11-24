from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.db_pg._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

NOW = datetime.now(UTC).replace(microsecond=0)
QUERY = "mcp__agnes__query"


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from app.worker import kinds_session_data_requests as job

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    from src.repositories import users_repo

    users_repo().create(id="analyst2", email="analyst2@test.com", name="Second Analyst")
    return client, admin_token, job


def _gap(thread_id, user_id, label, *, tools=(QUERY,), errors=None, signatures=None, hours=2):
    from src.repositories import session_facets_repo

    ended = NOW - timedelta(hours=hours)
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
            "task_label": label,
            "task_summary": f"The user wanted {label}.",
            "task_succeeded": False,
            "failure_type": "capability_gap",
            "tools_used": list(tools),
            "tool_error_count_by_name": errors or {},
            "failure_signatures": signatures or {},
        }
    )


def _assistant_report(user_id, what, session_id):
    from src.repositories import cant_answer_reports_repo
    from src.repositories.cant_answer_reports_pg import normalise_key

    return cant_answer_reports_repo().file(
        {
            "user_id": user_id,
            "agent_id": None,
            "credential": "session",
            "surface": "chat",
            "session_kind": "chat",
            "session_id": session_id,
            "missing": "data",
            "question": f"Where is {what}?",
            "question_key": normalise_key(f"Where is {what}?"),
            "what": what,
            "request_key": normalise_key(what),
            "table_ids": [],
            "sources": [],
        },
        since=NOW - timedelta(hours=1),
        per_hour=20,
        per_session=3,
    )


def _waiting() -> set[str]:
    from src.repositories import admin_queue_items_repo

    return admin_queue_items_repo().waiting_ids("data_requests")


def test_data_gaps_join_or_open_requests_once_and_reach_the_inbox_at_the_bar(env, monkeypatch):
    _client, _admin, job = env
    from src.repositories import cant_answer_reports_repo

    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "false")
    assert job.run(now=NOW) == {"status": "skipped", "reason": "disabled"}
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    asked = _assistant_report("analyst2", "daily refunds by country", "person-chat")
    _gap("found-join", "analyst1", "Daily refunds by country")
    _gap("found-new", "analyst1", "headcount by cost center")
    _gap("already-filed", "analyst2", "warehouse edition")
    _assistant_report("analyst2", "warehouse edition", "already-filed")
    _gap("not-connected", "analyst1", "crm pipeline", signatures={"source_not_connected": ["crm"]})
    _gap("no-data-tool", "analyst1", "whatsapp alerts", tools=("Bash",))
    _gap("query-failed", "analyst1", "plan vs actuals", errors={QUERY: 1})

    result = job.run(now=NOW)

    assert result["opened"] == 1
    assert result["joined"] == 1
    assert result["already_reported"] == 1
    assert result["platform_code"] == 1
    assert result["no_data_tool"] == 1
    assert result["data_tool_errored"] == 1

    repo = cant_answer_reports_repo()
    joined = repo.get_request(asked["destination_id"])
    assert (joined["people"], joined["asked"], joined["found"]) == (2, 1, 1)
    assert [r["user_id"] for r in repo.reporters_of(joined["id"])] == ["analyst2"]
    assert repo.reports_of_user("analyst1", limit=10, offset=0) == ([], False)

    new_request = next(
        row for row in repo.list_requests(state="open", limit=10, offset=0)[0] if row["found"] and not row["asked"]
    )
    assert joined["id"] in _waiting()
    assert new_request["id"] not in _waiting()

    again = job.run(now=NOW)
    assert (again.get("opened", 0), again.get("joined", 0), again["already_reported"]) == (0, 0, 3)

    _gap("found-second", "analyst2", "Headcount by cost center", hours=1)
    assert job.run(now=NOW)["joined"] == 1
    assert new_request["id"] in _waiting()


def test_only_transcript_readers_see_who_and_the_conversation(env, monkeypatch):
    client, admin_token, job = env
    _gap("found-only", "analyst1", "daily refunds by country")
    job.run(now=NOW)
    from src.repositories import cant_answer_reports_repo

    [request], _more = cant_answer_reports_repo().list_requests(state="open", limit=10, offset=0)
    url = f"/api/admin/data-requests/{request['id']}"
    headers = {"Authorization": f"Bearer {admin_token}"}

    monkeypatch.setattr("app.auth.super_admin.can_read_transcripts", lambda *_a, **_k: False)
    [hidden] = client.get(url, headers=headers).json()["request_reports"]
    assert hidden["found_by_session_analysis"] is True
    assert (hidden["reporter"], hidden["user_id"], hidden["conversation_url"]) == (None, None, None)

    monkeypatch.setattr("app.auth.super_admin.can_read_transcripts", lambda *_a, **_k: True)
    [shown] = client.get(url, headers=headers).json()["request_reports"]
    assert shown["user_id"] == "analyst1"
    assert shown["conversation_url"] == "/admin/session-analysis?thread=found-only&source=chat"


def test_private_conversations_take_their_reports_and_decided_requests_stay_decided(env):
    _client, _admin, job = env
    from app.services.admin_queue_notify import JOB_KIND
    from app.services.memory_queue_counts import cached_count
    from src.repositories import jobs_repo
    from src.repositories import cant_answer_reports_repo, session_facets_repo
    from src.session_purge import CHAT_SOURCE, purge_session_analysis, withdraw_held_signals

    _gap("hosted-profile", "analyst1", "churn by plan", tools=("mcp__agnes_server-work__catalog",))
    _gap("joins-later", "analyst2", "churn by plan", hours=1)
    assert job.run(now=NOW)["opened"] == 1
    repo = cant_answer_reports_repo()
    [request], _more = repo.list_requests(state="open", limit=10, offset=0)
    assert request["id"] in _waiting()
    for queued in jobs_repo().list(status="queued", kind=JOB_KIND):
        jobs_repo().cancel(queued["id"])
    cached_count("data_requests", lambda: 1)

    assert withdraw_held_signals(["hosted-profile"], CHAT_SOURCE).data_request_reports == 1
    assert request["id"] not in _waiting()
    assert cached_count("data_requests", lambda: 0) == 0
    assert jobs_repo().list(status="queued", kind=JOB_KIND)
    session_facets_repo().delete_threads([(CHAT_SOURCE, "hosted-profile")])
    assert repo.get_request(request["id"])["found"] == 1
    assert purge_session_analysis(["joins-later"], CHAT_SOURCE).data_request_reports == 1
    assert repo.get_request(request["id"]) is None

    _gap("declined-then-private", "analyst1", "margin by region", hours=4)
    assert job.run(now=NOW)["opened"] == 1
    [declined], _more = repo.list_requests(state="open", limit=10, offset=0)
    repo.resolve(declined["id"], resolution="declined", actor="admin", note="no", added_table_ids=[], duplicate_of=None)
    _gap("before-decision", "analyst2", "margin by region", hours=3)
    purge_session_analysis(["declined-then-private"], CHAT_SOURCE)
    kept = repo.get_request(declined["id"])
    assert (kept["state"], kept["what"]) == ("declined", "Removed with a private conversation")
    assert job.run(now=NOW)["decided_since"] == 1

    _gap("found-duplicate", "analyst1", "seats by tier", hours=2)
    job.run(now=NOW)
    asked = _assistant_report("analyst2", "seat counts by tier", "person-chat")
    [duplicate] = [r for r in repo.list_requests(state="open", limit=10, offset=0)[0] if r["what"] == "seats by tier"]
    repo.resolve(
        duplicate["id"],
        resolution="duplicate",
        actor="admin",
        note=None,
        added_table_ids=[],
        duplicate_of=asked["destination_id"],
    )
    purge_session_analysis(["found-duplicate"], CHAT_SOURCE)
    assert repo.get_request(duplicate["id"])["what"] == "Removed with a private conversation"
    assert repo.get_request(asked["destination_id"])["people"] == 1

    from src.repositories import users_repo

    users_repo().create(id="analyst3", email="analyst3@test.com", name="Third Analyst")
    _gap("opener-deleted", "analyst3", "fleet uptime", hours=2)
    _gap("last-left", "analyst2", "fleet uptime", hours=1)
    job.run(now=NOW)
    [orphaned] = [r for r in repo.list_requests(state="open", limit=10, offset=0)[0] if r["what"] == "fleet uptime"]
    users_repo().delete("analyst3")
    purge_session_analysis(["last-left"], CHAT_SOURCE)
    assert repo.get_request(orphaned["id"]) is None


def test_filing_rechecks_that_the_conversation_is_still_visible(env):
    _client, _admin, job = env
    from src.repositories import cant_answer_reports_repo, session_facets_repo

    _gap("gone-before-filing", "analyst1", "returns by store")
    row = next(r for r in session_facets_repo().data_gap_candidates(NOW - timedelta(days=7)))
    session_facets_repo().delete_threads([("chat", "gone-before-filing")])
    outcome, filed = cant_answer_reports_repo().file_found(
        job.report_for(row),
        ended_at=row["ended_at"],
        day_since=NOW - timedelta(days=1),
        per_day=50,
        user_since=NOW - timedelta(days=7),
        per_user=3,
    )
    assert (outcome, filed) == ("private", None)
