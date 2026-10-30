from __future__ import annotations

from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException

from app.api import home_day
from app.api.home_day import backlog_count, parse_issue_detail, parse_issues, parse_meetings
from connectors.mcp.client import ToolCallResult

pytest.importorskip("mcp", reason="mcp SDK not installed")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def home_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "home_dashboard" or real(name))
    home_day._cache._data.clear()


@pytest.fixture
def client(seeded_app, home_on):
    return seeded_app["client"], _auth(seeded_app["analyst_token"])


@pytest.fixture
def connected(monkeypatch):
    source = {"id": "cal", "name": "Google Calendar"}
    monkeypatch.setattr(home_day, "_source_for", lambda user, kind: (source, "connected"))
    monkeypatch.setattr(home_day, "_tool_for", lambda src, kind: {"tool_id": f"cal.{home_day.TOOL[kind]}"})
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "user_may_use_tool", lambda tool, user_id: True)


def _event(**over):
    return {
        "id": "e1",
        "summary": "Agnes Sync",
        "status": "confirmed",
        "eventType": "DEFAULT",
        "htmlLink": "https://calendar.example.com/e1",
        "conferenceUrl": "https://meet.example.com/abc",
        "organizer": {"displayName": "Petr"},
        "start": {"dateTime": "2026-10-23T09:30:00+02:00"},
        "end": {"dateTime": "2026-10-23T10:30:00+02:00"},
        "attendees": [
            {"email": "me@example.com", "self": True, "responseStatus": "accepted"},
            {"email": "a@example.com"},
            {"email": "b@example.com"},
        ],
        **over,
    }


def test_meetings_keep_what_you_attend_in_start_order():
    data = {
        "events": [
            _event(id="late", start={"dateTime": "2026-10-23T15:00:00+02:00"}),
            _event(id="early"),
            _event(id="declined", attendees=[{"self": True, "responseStatus": "declined"}]),
            _event(id="cancelled", status="cancelled"),
            _event(id="where", eventType="WORKING_LOCATION"),
            _event(id="allday", start={"date": "2026-10-23"}, end={"date": "2026-10-24"}),
        ]
    }
    items = parse_meetings(data, ZoneInfo("America/Los_Angeles"))
    assert [i.id for i in items] == ["allday", "early", "late"]
    early = items[1]
    assert early.join_url == "https://meet.example.com/abc"
    assert early.url == "https://calendar.example.com/e1"
    assert early.context == "3 people · Petr"
    assert items[0].all_day is True
    assert items[0].start == "2026-10-23T00:00:00-07:00" and items[0].end == "2026-10-24T00:00:00-07:00"
    assert items[0].join_url is None


def test_meetings_keep_only_web_links_and_any_event_type_casing():
    items = parse_meetings(
        {
            "events": [
                _event(id="ooo", eventType="outOfOffice"),
                _event(
                    id="x",
                    htmlLink="javascript:alert(1)",
                    conferenceUrl=None,
                    conferenceData={"videoEntryPoint": {"uri": "https://meet.example.com/v"}},
                ),
            ]
        }
    )
    assert [(i.id, i.url, i.join_url) for i in items] == [("x", None, "https://meet.example.com/v")]


def test_issues_list_what_is_yours_to_move_and_count_the_backlog():
    data = {
        "issues": [
            {"id": "T-1", "title": "Later", "statusType": "unstarted", "status": "Todo", "priority": 3},
            {"id": "T-2", "title": "Done", "statusType": "completed"},
            {"id": "T-3", "title": "Due", "statusType": "started", "status": "In Progress", "dueDate": "2026-10-24"},
            {"id": "T-4", "title": "Parked", "statusType": "backlog", "priority": 1, "project": {"name": "Home"}},
            {"id": "T-5", "title": "Review", "statusType": "started", "status": "In Review", "updatedAt": "2026-10-20"},
            {"id": "T-6", "title": "Stuck", "statusType": "unstarted", "labels": ["Blocked"], "priority": {"value": 0}},
        ]
    }
    items = parse_issues(data)
    assert [i.id for i in items] == ["T-6", "T-3", "T-1", "T-5", "T-4"]
    assert [i.stage for i in items] == ["blocked", "in_progress", "todo", "in_review", "backlog"]
    assert items[1].status == "in_progress" and items[1].due == "2026-10-24"
    assert items[2].priority == 3 and items[0].priority is None
    assert items[3].updated_at == "2026-10-20" and items[2].context == "T-1"
    assert backlog_count(data) == 1


def test_garbage_shapes_give_empty_lists():
    assert parse_meetings(None) == [] and parse_meetings({"events": "x"}) == []
    assert parse_issues([1, "a", None]) == []


def test_not_connected_when_no_source(client):
    c, h = client
    r = c.get("/api/me/home/day/meetings", headers=h)
    assert r.status_code == 200 and r.json() == {
        "state": "not_connected",
        "items": [],
        "message": None,
        "more_url": None,
        "backlog_count": None,
    }


def test_reads_through_passthrough_with_todays_window(client, connected):
    c, h = client
    call = AsyncMock(return_value=ToolCallResult(text="", data={"events": [_event()]}, is_error=False))
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=call):
        r = c.get("/api/me/home/day/meetings?tz=Europe/Prague", headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "ready" and r.json()["items"][0]["title"] == "Agnes Sync"
        c.get("/api/me/home/day/meetings?tz=Europe/Prague", headers=h)
    assert call.await_count == 1
    tool_id, body = call.await_args.args[:2]
    assert tool_id == "cal.list_events"
    assert r.json()["more_url"].startswith("https://calendar.google.com/")
    assert body.arguments["timeZone"] == "Europe/Prague"
    assert body.arguments["startTime"].endswith("T00:00:00") and "Z" not in body.arguments["endTime"]


def test_tasks_ask_linear_for_my_issues(client, connected):
    c, h = client
    call = AsyncMock(return_value=ToolCallResult(text="", data={"issues": []}, is_error=False))
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=call):
        assert c.get("/api/me/home/day/tasks", headers=h).json()["state"] == "ready"
    assert call.await_args.args[1].arguments["assignee"] == "me"


@pytest.mark.parametrize(
    "outcome,state",
    [
        pytest.param(HTTPException(status_code=403, detail="sign in"), "expired", id="sign-in-refused"),
        pytest.param(HTTPException(status_code=404, detail="gone"), "unavailable", id="tool-gone"),
        pytest.param(ToolCallResult(text="You have three issues", data=None, is_error=False), "error", id="not-json"),
        pytest.param(HTTPException(status_code=502, detail="boom"), "error", id="upstream-down"),
        pytest.param(ToolCallResult(text="not enrolled", data=None, is_error=True), "error", id="tool-error"),
    ],
)
def test_failures_become_states(client, connected, outcome, state):
    c, h = client
    call = AsyncMock(side_effect=outcome) if isinstance(outcome, Exception) else AsyncMock(return_value=outcome)
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=call):
        body = c.get("/api/me/home/day/meetings?fresh=true", headers=h).json()
    assert body["state"] == state and body["items"] == []
    if state == "error":
        assert body["message"] == "Google Calendar couldn’t be read right now."
        assert "not enrolled" not in body["message"]


def test_unknown_time_zone_is_refused(client):
    c, h = client
    assert c.get("/api/me/home/day/meetings?tz=Mars/Olympus", headers=h).status_code == 422


LINEAR_ISSUE_FIELDS = {
    *("id", "uuid", "title", "description", "projectMilestone", "priority", "estimate", "url", "gitBranchName"),
    *("createdAt", "updatedAt", "archivedAt", "completedAt", "startedAt", "canceledAt", "dueDate", "slaType"),
    *("slaStartedAt", "slaMediumRiskAt", "slaHighRiskAt", "slaBreachesAt", "status", "statusType", "labels"),
    *("triageIntel", "createdBy", "createdById", "assignee", "assigneeId", "delegate", "delegateId", "project"),
    *("projectId", "parentId", "team", "teamId", "cycleId"),
}


def test_tasks_follow_pages_and_ask_only_for_fields_linear_accepts(client, connected):
    c, h = client
    pages = [
        ToolCallResult(
            text="", data={"issues": [{"id": "T-1", "title": "A"}], "hasNextPage": True, "cursor": "c1"}, is_error=False
        ),
        ToolCallResult(text="", data={"issues": [{"id": "T-2", "title": "B"}], "hasNextPage": False}, is_error=False),
    ]
    call = AsyncMock(side_effect=pages)
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=call):
        body = c.get("/api/me/home/day/tasks", headers=h).json()
    assert [i["id"] for i in body["items"]] == ["T-1", "T-2"]
    first, second = (args.args[1].arguments for args in call.await_args_list)
    assert set(first["fields"]) <= LINEAR_ISSUE_FIELDS and "id" in first["fields"]
    assert "cursor" not in first and second["cursor"] == "c1"


def test_no_time_zone_means_utc_explicitly(client, connected):
    c, h = client
    call = AsyncMock(return_value=ToolCallResult(text="", data={"events": []}, is_error=False))
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=call):
        c.get("/api/me/home/day/meetings", headers=h)
    assert call.await_args.args[1].arguments["timeZone"] == "UTC"


def test_lost_access_is_not_served_from_cache(client, connected, monkeypatch):
    c, h = client
    call = AsyncMock(return_value=ToolCallResult(text="", data={"events": [_event()]}, is_error=False))
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=call):
        assert c.get("/api/me/home/day/meetings", headers=h).json()["state"] == "ready"
        import app.api.mcp_policy as policy

        monkeypatch.setattr(policy, "user_may_use_tool", lambda tool, user_id: False)
        body = c.get("/api/me/home/day/meetings", headers=h).json()
    assert body["state"] == "unavailable" and body["items"] == []


def test_off_when_home_dashboard_is_off(seeded_app):
    r = seeded_app["client"].get("/api/me/home/day/tasks", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 404


def test_real_gates_refuse_a_tool_the_caller_was_not_granted(client, monkeypatch):
    from src.db import get_system_db
    from src.repositories.mcp_sources import MCPSourceRepository
    from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository

    conn = get_system_db()
    MCPSourceRepository(conn).upsert(id="cal", name="calendar", transport="stdio", command="/bin/true", args=[])
    ToolRegistryRepository(conn).upsert(
        tool_id="calendar.list_events",
        source_id="cal",
        original_name="list_events",
        exposed_name="list_events",
        mode=PASSTHROUGH,
    )
    ToolRegistryRepository(conn).add_grant("calendar.list_events", "nobody-group")
    conn.close()
    from src.repositories import mcp_sources_repo

    monkeypatch.setattr(home_day, "_source_for", lambda user, kind: (mcp_sources_repo().get("cal"), "connected"))
    upstream = AsyncMock()
    with patch("app.api.mcp_passthrough.call_tool_async", new=upstream):
        c, h = client
        assert c.get("/api/me/home/day/meetings", headers=h).json()["state"] == "unavailable"
    upstream.assert_not_awaited()


def test_failures_still_link_to_the_tool(client, connected):
    c, h = client
    call = AsyncMock(side_effect=HTTPException(status_code=502, detail="boom"))
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=call):
        assert c.get("/api/me/home/day/tasks", headers=h).json()["more_url"] == "https://linear.app"
        assert (
            c.get("/api/me/home/day/meetings", headers=h).json()["more_url"].startswith("https://calendar.google.com/")
        )


def test_meetings_carry_who_and_the_agenda_as_plain_text():
    event = _event(
        description="Agenda:<br>1. Q4 &amp; churn<p>Notes</p>",
        location="Room 2",
        attendees=[
            {"email": "me@example.com", "self": True},
            {"email": "a@example.com", "displayName": "Ana"},
            {"email": "b@example.com"},
            {"email": "room@example.com", "resource": True},
        ],
    )
    [item] = parse_meetings({"events": [event]})
    assert item.attendees == ["Ana", "b@example.com"]
    assert item.organizer == "Petr" and item.location == "Room 2"
    assert item.description == "Agenda:\n1. Q4 & churn\nNotes"


def test_an_issue_marked_blocked_by_status_or_label_reads_blocked():
    items = parse_issues(
        {
            "issues": [
                {"id": "A-1", "title": "One", "status": "Blocked", "statusType": "started"},
                {"id": "A-2", "title": "Two", "statusType": "unstarted", "labels": [{"name": "Blocked"}]},
                {"id": "A-3", "title": "Three", "statusType": "started", "labels": ["Bug"], "description": "Why"},
            ]
        }
    )
    assert [i.status for i in items] == ["blocked", "blocked", "in_progress"]
    assert items[2].labels == ["Bug"] and items[2].description == "Why"
    assert items[0].status_name == "Blocked"


def test_markdown_and_comparisons_survive_the_tag_strip():
    [item] = parse_issues(
        {"issues": [{"id": "A-1", "title": "t", "description": "See <https://example.com/x> when a < b, c > d"}]}
    )
    assert item.description == "See <https://example.com/x> when a < b, c > d"


def test_a_label_that_only_mentions_blocked_is_not_blocked():
    [item] = parse_issues({"issues": [{"id": "A-1", "title": "t", "statusType": "unstarted", "labels": ["Not blocked"]}]})
    assert item.status == "todo"


ISSUE = {
    "id": "TEAG-369",
    "title": "Manage who can use an agent",
    "description": 'Follows <pull-request id="x" href="https://linear.app/r">keboola/agnes#3477</pull-request>.\n\n\n\n**Problem.** Text',
    "url": "https://linear.app/keboola/issue/TEAG-369/manage",
    "attachments": [{"title": "Access: show waiting shares", "url": "https://github.com/keboola/agnes/pull/3886"}, {"x": 1}],
    "stateHistory": [
        {"state": {"name": "Backlog"}, "startedAt": "2026-10-07T11:09:41Z", "endedAt": "2026-10-09T07:40:51Z"},
        {"state": {"name": "In Progress"}, "startedAt": "2026-10-09T07:40:51Z", "endedAt": None},
    ],
    "parentId": "TEAG-292",
    "relations": {"blocks": [], "blockedBy": [{"identifier": "TEAG-300", "title": "Grant API", "status": "Todo"}]},
}


def test_an_issue_in_depth_reads_like_linear():
    comments = {
        "comments": [
            {"body": "Older", "createdAt": "2026-10-20T10:00:00Z", "author": {"name": "Petr"}},
            {"body": "  ", "createdAt": "2026-10-23T10:00:00Z"},
            {"body": "Newest **one**", "createdAt": "2026-10-22T10:00:00Z", "author": {"name": "Ana"}},
        ]
    }
    detail = parse_issue_detail(ISSUE, comments)
    assert detail.description == "Follows keboola/agnes#3477.\n\n**Problem.** Text"
    assert detail.status_since == "2026-10-09T07:40:51Z"
    assert detail.parent and detail.parent.key == "TEAG-292"
    assert detail.parent.url == "https://linear.app/keboola/issue/TEAG-292"
    assert [(b.key, b.status) for b in detail.blocked_by] == [("TEAG-300", "Todo")]
    assert [link.title for link in detail.links] == ["Access: show waiting shares"]
    assert [(c.author, c.body) for c in detail.comments] == [("Ana", "Newest **one**"), ("Petr", "Older")]
    assert detail.comment_count == 2


def test_an_issue_without_readable_comments_says_so():
    detail = parse_issue_detail(ISSUE, None)
    assert detail.comments == [] and detail.comment_count is None


def test_issue_detail_reads_through_the_connection(client, connected, monkeypatch):
    c, h = client
    monkeypatch.setattr(home_day, "_named_tool", lambda source, name, user: {"tool_id": f"lin.{name}"})
    answers = {
        "lin.get_issue": ToolCallResult(text="", data=ISSUE, is_error=False),
        "lin.list_comments": ToolCallResult(text="", data={"comments": []}, is_error=False),
    }
    call = AsyncMock(side_effect=lambda tool_id, body, request, user: answers[tool_id])
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=call):
        body = c.get("/api/me/home/day/tasks/teag-369?fresh=true", headers=h).json()
    assert body["state"] == "ready" and body["comment_count"] == 0
    assert call.await_args_list[0].args[1].arguments == {"id": "TEAG-369", "includeRelations": True}
    assert c.get("/api/me/home/day/tasks/not a key", headers=h).status_code == 422


def test_issue_detail_without_get_issue_is_unavailable(client, connected, monkeypatch):
    c, h = client
    monkeypatch.setattr(home_day, "_named_tool", lambda source, name, user: None)
    assert c.get("/api/me/home/day/tasks/TEAG-1?fresh=true", headers=h).json()["state"] == "unavailable"


def test_issue_detail_survives_comments_that_cannot_be_read(client, connected, monkeypatch):
    c, h = client
    monkeypatch.setattr(home_day, "_named_tool", lambda source, name, user: {"tool_id": f"lin.{name}"})

    async def answer(tool_id, body, request, user):
        if tool_id == "lin.list_comments":
            raise HTTPException(status_code=502, detail="upstream")
        return ToolCallResult(text="", data=ISSUE, is_error=False)

    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=answer):
        body = c.get("/api/me/home/day/tasks/TEAG-369?fresh=true", headers=h).json()
    assert body["state"] == "ready" and body["comment_count"] is None and body["links"]


def test_issue_text_keeps_autolinks_code_and_comparisons():
    detail = parse_issue_detail(
        {"description": "See <https://example.com/x> and `<div>` when a <b and c> d, List<string>"}, None
    )
    assert detail.description == "See <https://example.com/x> and `<div>` when a <b and c> d, List<string>"


def test_issue_detail_follows_a_disconnect_past_the_cache(client, connected, monkeypatch):
    c, h = client
    home_day._issue_cache.set("x", None)
    monkeypatch.setattr(home_day, "_named_tool", lambda source, name, user: {"tool_id": f"lin.{name}"})
    call = AsyncMock(return_value=ToolCallResult(text="", data=ISSUE, is_error=False))
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=call):
        assert c.get("/api/me/home/day/tasks/TEAG-369", headers=h).json()["state"] == "ready"
    monkeypatch.setattr(home_day, "_source_for", lambda user, kind: (None, "not_connected"))
    assert c.get("/api/me/home/day/tasks/TEAG-369", headers=h).json()["state"] == "not_connected"
    assert c.get("/api/me/home/day/tasks/TEAG-1%0A", headers=h).status_code == 422


def test_a_blocked_backlog_issue_stays_parked():
    data = {"issues": [{"id": "P-1", "title": "Parked", "statusType": "backlog", "labels": ["Blocked"]}]}
    assert [i.stage for i in parse_issues(data)] == ["backlog"] and backlog_count(data) == 1


def test_comments_beyond_one_page_are_flagged():
    detail = parse_issue_detail(ISSUE, {"comments": [{"body": "x"}], "hasNextPage": True, "cursor": "c"})
    assert detail.comment_count == 1 and detail.more_comments is True


def test_issue_detail_follows_a_revoked_grant_past_the_cache(client, connected, monkeypatch):
    c, h = client
    monkeypatch.setattr(home_day, "_named_tool", lambda source, name, user: {"tool_id": f"lin.{name}"})
    call = AsyncMock(return_value=ToolCallResult(text="", data=ISSUE, is_error=False))
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=call):
        assert c.get("/api/me/home/day/tasks/TEAG-369", headers=h).json()["state"] == "ready"
    monkeypatch.setattr(home_day, "_named_tool", lambda source, name, user: None)
    assert c.get("/api/me/home/day/tasks/TEAG-369", headers=h).json()["state"] == "unavailable"


def test_a_caller_without_reach_or_grant_gets_neither_list_nor_issue(client, monkeypatch):
    import app.api.mcp_policy as policy
    from app.auth import elevation

    c, h = client
    source = {"id": "lin", "name": "Linear"}
    monkeypatch.setattr(home_day, "_source_for", lambda user, kind: (source, "connected"))
    monkeypatch.setattr(home_day, "_tool_for", lambda src, kind: {"tool_id": "lin.list_issues"})
    monkeypatch.setattr(elevation, "admin_reach", lambda subject, conn=None, **kw: False)
    monkeypatch.setattr(policy, "user_may_use_tool", lambda tool, user_id: False)
    assert c.get("/api/me/home/day/tasks?fresh=true", headers=h).json()["state"] == "unavailable"
    assert c.get("/api/me/home/day/tasks/TEAG-1?fresh=true", headers=h).json()["state"] == "unavailable"
