from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from app.api import home_brief, home_day
from connectors.mcp.client import ToolCallResult

pytest.importorskip("mcp", reason="mcp SDK not installed")


@pytest.fixture
def client(seeded_app, monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "home_dashboard" or real(name))
    home_day._cache._data.clear()
    home_brief._briefs._data.clear()
    monkeypatch.setattr(home_brief, "_rate_limit", lambda uid: None)
    source = {"id": "src", "name": "Source"}
    monkeypatch.setattr(home_day, "_source_for", lambda user, kind: (source, "connected"))
    monkeypatch.setattr(home_day, "_tool_for", lambda src, kind: {"tool_id": f"src.{home_day.TOOL[kind]}"})
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "user_may_use_tool", lambda tool, user_id: True)
    return seeded_app["client"], {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


def _at(hours: float) -> str:
    return (datetime.now().astimezone() + timedelta(hours=hours)).isoformat(timespec="seconds")


MEETING = {
    "id": "sync",
    "summary": "Agnes Sync",
    "description": "1. TEAG-641 status<br>2. Q4 numbers",
    "start": {"dateTime": _at(1)},
    "end": {"dateTime": _at(2)},
    "attendees": [{"email": "me@example.com", "self": True}, {"email": "ana@example.com", "displayName": "Ana"}],
}
PREVIOUS = {**MEETING, "id": "sync-last", "description": "Ana to ship TEAG-641", "start": {"dateTime": _at(-168)}}
ISSUE = {"id": "TEAG-641", "title": "Home lists meetings", "statusType": "started", "url": "https://tracker/641"}


class _Fake:
    def __init__(self, answer):
        self.answer = answer
        self.prompts: list[str] = []

    def extract_json(self, *, prompt, **_kw):
        self.prompts.append(prompt)
        return self.answer


async def _upstream(tool_id, body, request, user):
    if tool_id.endswith("list_issues"):
        return ToolCallResult(text="", data={"issues": [ISSUE]}, is_error=False)
    past = "fullText" in body.arguments
    return ToolCallResult(text="", data={"events": [PREVIOUS] if past else [MEETING]}, is_error=False)


def test_a_meeting_brief_cites_its_sources_and_is_kept_for_the_day(client, monkeypatch):
    c, h = client
    fake = _Fake(
        {
            "nothing_new": False,
            "bullets": [
                {
                    "text": "Ana said last time she would ship TEAG-641; it is still in progress.",
                    "sources": ["previous", "issue:TEAG-641"],
                },
                {"text": "An invented claim.", "sources": ["made-up"]},
            ],
        }
    )
    monkeypatch.setattr(home_brief, "_extractor", lambda: fake)
    numbers = [{"label": "New MRR", "value": "1.63M", "change": "-5.6%"}]
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=_upstream):
        r = c.post("/api/me/home/day/brief", headers=h, json={"kind": "meeting", "id": "sync", "numbers": numbers})
        again = c.post("/api/me/home/day/brief", headers=h, json={"kind": "meeting", "id": "sync", "numbers": numbers})
    body = r.json()
    assert r.status_code == 200 and body["state"] == "ready"
    assert [b["sources"] for b in body["bullets"]] == [["previous", "issue:TEAG-641"]]
    assert {s["id"] for s in body["sources"]} == {"previous", "issue:TEAG-641"}
    assert body["prepared_at"] and again.json() == body
    assert len(fake.prompts) == 1
    assert "Ana to ship TEAG-641" in fake.prompts[0] and "1.63M" in fake.prompts[0]


def test_nothing_beyond_the_item_says_nothing_new(client, monkeypatch):
    c, h = client
    monkeypatch.setattr(home_brief, "_extractor", lambda: _Fake({"nothing_new": True, "bullets": []}))
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=_upstream):
        body = c.post("/api/me/home/day/brief", headers=h, json={"kind": "issue", "id": "TEAG-641"}).json()
    assert body["state"] == "ready" and body["nothing_new"] is True and body["bullets"] == []


def test_an_item_not_on_todays_list_is_not_briefed(client, monkeypatch):
    c, h = client
    fake = _Fake({"nothing_new": True, "bullets": []})
    monkeypatch.setattr(home_brief, "_extractor", lambda: fake)
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=_upstream):
        body = c.post("/api/me/home/day/brief", headers=h, json={"kind": "issue", "id": "OTHER-1"}).json()
    assert body["state"] == "not_found" and fake.prompts == []


def test_no_server_model_says_so(client, monkeypatch):
    c, h = client

    def missing():
        raise ValueError("no model")

    monkeypatch.setattr(home_brief, "_extractor", missing)
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=_upstream):
        body = c.post("/api/me/home/day/brief", headers=h, json={"kind": "meeting", "id": "sync"}).json()
    assert body["state"] == "not_configured"


def test_refresh_writes_a_new_brief_and_a_model_failure_says_so(client, monkeypatch):
    from connectors.llm.exceptions import LLMError

    c, h = client
    fake = _Fake({"nothing_new": False, "bullets": [{"text": "Still open.", "sources": ["item"]}]})
    monkeypatch.setattr(home_brief, "_extractor", lambda: fake)
    with patch("app.api.mcp_passthrough.invoke_passthrough_tool", new=_upstream):
        c.post("/api/me/home/day/brief", headers=h, json={"kind": "issue", "id": "TEAG-641"})
        c.post("/api/me/home/day/brief", headers=h, json={"kind": "issue", "id": "TEAG-641", "fresh": True})
        assert len(fake.prompts) == 2

        def broken(**_kw):
            raise LLMError("down")

        fake.extract_json = broken
        body = c.post(
            "/api/me/home/day/brief", headers=h, json={"kind": "issue", "id": "TEAG-641", "fresh": True}
        ).json()
    assert body["state"] == "error" and body["bullets"] == []
