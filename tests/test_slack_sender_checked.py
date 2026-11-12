from __future__ import annotations

import asyncio

import httpx
import pytest

from services.slack_bot import sender


@pytest.fixture
def slack(monkeypatch):
    seen: list[httpx.Request] = []
    behaviour: dict = {}
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        step = behaviour[request.url.path.rsplit("/", 1)[-1]]
        if isinstance(step, Exception):
            raise step
        return httpx.Response(step[0], json=step[1])

    monkeypatch.setattr(sender, "slack_secret", lambda name: "xoxb-secret-token")
    monkeypatch.setattr(
        sender.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs)
    )
    behaviour["conversations.open"] = (200, {"ok": True, "channel": {"id": "D1"}})
    behaviour["chat.postMessage"] = (200, {"ok": True, "ts": "1.2"})
    return type("Slack", (), {"seen": seen, "behaviour": behaviour})


def _send():
    return asyncio.run(sender.send_dm_checked("U1", "title\nlink"))


def test_a_delivered_message_has_link_previews_off_and_carries_the_message_reference(slack):
    result = _send()

    assert result == sender.SlackSendResult(sender.SENT, ref="D1:1.2")
    posted = next(r for r in slack.seen if r.url.path.endswith("chat.postMessage"))
    body = posted.read().decode()
    assert '"unfurl_links":false' in body.replace(" ", "") and '"unfurl_media":false' in body.replace(" ", "")


def test_slack_refusing_the_message_is_a_rejection_that_never_echoes_the_token(slack):
    slack.behaviour["chat.postMessage"] = (200, {"ok": False, "error": "channel_not_found"})

    result = _send()

    assert result.outcome == sender.REJECTED and result.error == "channel_not_found"
    assert "xoxb" not in repr(result)


def test_an_http_error_without_a_slack_code_is_a_rejection_with_the_status(slack):
    slack.behaviour["chat.postMessage"] = (503, {"unexpected": "page"})

    assert _send() == sender.SlackSendResult(sender.REJECTED, error="http_503")


def test_a_failure_to_open_the_conversation_is_a_rejection_and_sends_nothing(slack):
    slack.behaviour["conversations.open"] = httpx.ReadTimeout("slow")

    result = _send()

    assert result.outcome == sender.REJECTED
    assert not [r for r in slack.seen if r.url.path.endswith("chat.postMessage")]


def test_losing_the_answer_after_posting_is_ambiguous_but_a_refused_connection_is_not(slack):
    slack.behaviour["chat.postMessage"] = httpx.ReadTimeout("slow")
    assert _send().outcome == sender.AMBIGUOUS

    slack.behaviour["chat.postMessage"] = httpx.ConnectError("down")
    assert _send().outcome == sender.REJECTED
