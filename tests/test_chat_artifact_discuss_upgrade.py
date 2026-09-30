"""`/chat?artifact=<ref>` — "Discuss in Agnes" — reaches the SAME
conversation as Ask Agnes when the artifact is askable (#2983).

The reader menu, the detail page's "Incorporate into a new version", the
Ask Agnes refusal page and any saved link all open `/chat?artifact=<ref>`.
When the artifact is askable for this reader (the instance switch, the
artifact's own opt-in, the chat grant) on the Postgres app-state backend,
the chat page answers with a redirect to `…&ask=1`, the adopt-or-create
path of the one bound conversation. Otherwise the page renders as before
and the chat starts today's unbound Discuss conversation.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.test_chat_web_route import _grant_chat_access, _make_app  # noqa: F401  (autouse fixture)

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
    monkeypatch.setattr("app.web.router._bound_artifact_chat_supported", lambda: state["pg"])
    return state


def _get(url: str):
    return TestClient(_make_app(chat_enabled=True)).get(url, follow_redirects=False)


def test_an_askable_artifact_is_upgraded_to_the_bound_conversation(askable):
    r = _get("/chat?artifact=shr_1")
    assert r.status_code == 302
    assert r.headers["location"] == "/chat?artifact=shr_1&ask=1"


def test_the_fold_comment_rides_along(askable):
    r = _get("/chat?artifact=shr_1&comment=cmt_9")
    assert r.status_code == 302
    assert r.headers["location"] == "/chat?artifact=shr_1&comment=cmt_9&ask=1"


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
def test_otherwise_the_page_renders_for_the_unbound_discuss_conversation(askable, change):
    askable.update(change)
    r = _get("/chat?artifact=shr_1")
    assert r.status_code == 200


def test_an_unknown_ref_renders_the_page(askable):
    assert _get("/chat?artifact=nope").status_code == 200


def test_an_explicit_ask_or_a_session_link_is_left_alone(askable):
    assert _get("/chat?artifact=shr_1&ask=1").status_code == 200
    assert _get("/chat?session=abc&artifact=shr_1").status_code == 200
