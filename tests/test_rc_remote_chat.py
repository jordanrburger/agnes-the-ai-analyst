from __future__ import annotations

import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from tests.remote import _chat
from tests.remote._chat import Turn, rate_limit_wait_s, resend_if_rate_limited

FRIENDLY = "You're sending messages too quickly. Wait 1 second and try again."
CAP_S = 30.0


def _limited(**extra) -> Turn:
    return Turn(status=200, terminal={"type": "RUN_ERROR", "code": "rate_limited", "message": FRIENDLY, **extra})


def _finished() -> Turn:
    return Turn(status=200, text="PONG", terminal={"type": "RUN_FINISHED"})


def test_a_named_rate_limited_frame_with_friendly_copy_is_rate_limited() -> None:
    assert _limited().rate_limited is True


@pytest.mark.parametrize(
    "turn",
    [
        Turn(status=429),
        Turn(status=200, terminal={"type": "RUN_ERROR", "message": "engine 429: burst limit"}),
    ],
)
def test_the_older_rate_limit_signals_still_count(turn: Turn) -> None:
    assert turn.rate_limited is True


@pytest.mark.parametrize(
    "terminal",
    [
        {"type": "RUN_FINISHED"},
        {"type": "RUN_ERROR", "code": "engine_error", "message": "the engine failed"},
        {"type": "RUN_ERROR", "code": "cancelled", "message": "cancelled"},
    ],
)
def test_other_terminal_frames_are_not_rate_limited(terminal: dict) -> None:
    assert Turn(status=200, terminal=terminal).rate_limited is False


@pytest.mark.parametrize(
    ("retry_after", "expected"),
    [(1, 1.0), (2.5, 2.5), (0, None), (-3, None), ("1", None), (True, None), (None, None)],
)
def test_retry_after_is_read_only_from_a_positive_number(retry_after, expected) -> None:
    assert _limited(retry_after_seconds=retry_after).retry_after_s == expected


def test_the_wait_follows_the_frame_but_never_passes_the_cap() -> None:
    assert rate_limit_wait_s(_limited(retry_after_seconds=1), CAP_S) == 1.0
    assert rate_limit_wait_s(_limited(retry_after_seconds=600), CAP_S) == CAP_S


def test_without_a_retry_hint_the_wait_is_the_cap() -> None:
    assert rate_limit_wait_s(_limited(), CAP_S) == CAP_S


def test_a_turn_that_was_not_refused_is_not_resent() -> None:
    slept: list[float] = []
    first = _finished()

    def send() -> Turn:
        pytest.fail("a finished turn must not be resent")

    result = resend_if_rate_limited(first, send, CAP_S, slept.append)
    assert result is first
    assert slept == []


def test_a_refused_turn_is_resent_once_after_the_wait() -> None:
    retried = _finished()
    calls: list[str] = []
    slept: list[float] = []

    def send() -> Turn:
        calls.append("send")
        return retried

    result = resend_if_rate_limited(_limited(retry_after_seconds=2), send, CAP_S, slept.append)
    assert result is retried
    assert calls == ["send"] and slept == [2.0]


def test_a_turn_refused_again_is_returned_without_a_second_retry() -> None:
    again = _limited(retry_after_seconds=1)
    calls: list[str] = []

    def send() -> Turn:
        calls.append("send")
        return again

    result = resend_if_rate_limited(_limited(retry_after_seconds=1), send, CAP_S, lambda _s: None)
    assert result is again and result.rate_limited
    assert calls == ["send"]


class _FakeStream:
    def __init__(self, events: list[dict]) -> None:
        self.status_code = 200
        self._lines = [f"data: {json.dumps(e)}" for e in events]

    def iter_lines(self):
        return iter(self._lines)


class _FakeClient:
    events: list[dict] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None

    @contextmanager
    def stream(self, method: str, path: str, **kwargs):
        yield _FakeStream(self.events)


def test_sse_turn_keeps_the_retry_hint_of_the_terminal_frame(monkeypatch) -> None:
    _FakeClient.events = [
        {"type": "RUN_STARTED"},
        {"type": "RUN_ERROR", "code": "rate_limited", "message": FRIENDLY, "retry_after_seconds": 3},
    ]
    monkeypatch.setattr(_chat, "RemoteClient", _FakeClient)
    cfg = SimpleNamespace(base_url="https://instance.example.com", stream_timeout_s=CAP_S)
    turn = _chat.sse_turn(cfg, "token", "session", "hello")
    assert turn.rate_limited and turn.retry_after_s == 3.0
