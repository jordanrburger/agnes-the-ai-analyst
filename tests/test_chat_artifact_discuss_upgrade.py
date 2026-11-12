from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from starlette.requests import Request

from app.web.route_helpers import upgrade_discuss_to_bound

PUB = {"id": "art_1", "share_id": "shr_1", "chat_enabled": True, "title": "Doc"}


@pytest.fixture
def askable(monkeypatch):
    state = {"pub": dict(PUB), "level": "read", "switch": True, "may_chat": True, "pg": True, "artifacts": True}

    def _resolve(ref):
        return state["pub"] if ref in (state["pub"]["id"], state["pub"]["share_id"]) else None

    monkeypatch.setattr("app.artifacts.access.resolve_agent_artifact", _resolve)
    monkeypatch.setattr("app.artifacts.access.agent_read_level", lambda user, pub, ref: state["level"])
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: state["switch"])
    monkeypatch.setattr(
        "app.instance_config.artifacts_config", lambda: {"enabled": state["artifacts"], "host": "reader.example.com"}
    )
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: state["may_chat"])
    monkeypatch.setattr("app.web.route_helpers.bound_artifact_chat_supported", lambda: state["pg"])
    return state


def _upgrade(url: str):
    parts = urlsplit(url)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": parts.path,
            "query_string": parts.query.encode(),
            "headers": [],
            "app": SimpleNamespace(state=SimpleNamespace(chat_config=SimpleNamespace(enabled=True))),
        }
    )
    return upgrade_discuss_to_bound(request, {"id": "u1", "email": "u@example.com"})


def test_an_askable_artifact_is_upgraded_to_the_bound_conversation(askable):
    assert _upgrade("/chat?artifact=shr_1") == "/chat?artifact=shr_1&ask=1"


def test_the_fold_comment_rides_along(askable):
    assert _upgrade("/chat?artifact=shr_1&comment=cmt_9") == "/chat?artifact=shr_1&comment=cmt_9&ask=1"


@pytest.mark.parametrize(
    "change",
    [
        {"switch": False},
        {"may_chat": False},
        {"pg": False},
        {"artifacts": False},
        {"level": None},
        {"pub": {**PUB, "chat_enabled": False}},
    ],
    ids=["switch-off", "no-chat-grant", "duckdb", "artifacts-off", "unreadable", "artifact-not-opted-in"],
)
def test_otherwise_the_unbound_discuss_conversation_is_left_alone(askable, change):
    askable.update(change)
    assert _upgrade("/chat?artifact=shr_1") is None


def test_an_unknown_ref_is_left_alone(askable):
    assert _upgrade("/chat?artifact=nope") is None


def test_an_explicit_ask_or_a_session_link_is_left_alone(askable):
    assert _upgrade("/chat?artifact=shr_1&ask=1") is None
    assert _upgrade("/chat?session=abc&artifact=shr_1") is None
