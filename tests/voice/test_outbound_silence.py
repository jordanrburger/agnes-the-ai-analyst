from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.voice import session as session_module
from src.voice.provider import InputTranscript
from src.voice.session import VoiceSession


class Harness:
    def __init__(self, monkeypatch, auto_complete=True):
        self.auto_complete = auto_complete
        self.now = 0.0
        self.sent: list[str] = []
        real_sleep = asyncio.sleep

        async def fake_sleep(seconds):
            self.now += seconds
            await real_sleep(0)

        self._real_sleep = real_sleep
        monkeypatch.setattr(session_module, "call_clock", lambda: self.now)
        monkeypatch.setattr(session_module.asyncio, "sleep", fake_sleep)
        s = VoiceSession.__new__(VoiceSession)
        s.language = "cs"
        s.call_id = "c1"
        s._caller_heard = False
        s._opening_reply_pending = False
        s._done = asyncio.Event()
        s._turn_completed = asyncio.Event()
        s._pending_marks = set()
        s._outcome = None
        s._hangup_task = None
        s._agent_spoke = False
        s._exchanges = 0
        s.transport = SimpleNamespace(played_marks=lambda: set())
        s._session = SimpleNamespace(send_text_turn=self.send)
        self.session = s

    async def tick(self, seconds=0.5):
        self.now += seconds
        await self._real_sleep(0)

    async def send(self, text):
        self.sent.append(text)
        if self.auto_complete:
            self.session._turn_completed.set()


@pytest.fixture
def harness(monkeypatch):
    return Harness(monkeypatch)


def test_the_goodbye_window_opens_when_the_repeat_has_finished_playing_and_a_late_answer_cancels_it(monkeypatch):
    h = Harness(monkeypatch, auto_complete=False)
    h.session._turn = session_module._Turn()
    h.session._hanging_up = False

    async def scenario():
        task = asyncio.create_task(h.session._watch_silence())
        while not h.sent:
            await h.tick()
        while h.now < 13.8:
            await h.tick()
        h.session._turn_completed.set()
        while h.now < 14.1:
            await h.tick()
        await h.session._on_event(InputTranscript("Ano"))
        await task

    asyncio.run(scenario())
    assert len(h.sent) == 1 and h.session.outcome is None


def test_a_caller_who_speaks_while_the_goodbye_plays_is_not_hung_up_on(monkeypatch):
    h = Harness(monkeypatch)
    h.session._caller_heard = False

    async def speak(text):
        h.sent.append(text)
        h.session._turn_completed.set()
        h.session._caller_heard = True

    h.session._session = SimpleNamespace(send_text_turn=speak)
    asyncio.run(h.session._silence_goodbye())
    assert h.session.outcome is None


def test_nobody_answering_the_check_question_gets_one_repeat_then_a_goodbye_and_the_call_ends(harness):
    asyncio.run(harness.session._watch_silence())
    assert len(harness.sent) == 2
    assert "Jste tam? Hodí se vám teď krátce mluvit?" in harness.sent[0]
    assert "Na shledanou" in harness.sent[1]
    assert harness.session.outcome == ("ended", "silence")
    assert 6.0 <= harness.now


def test_a_callee_who_answers_in_time_is_never_prompted_or_hung_up_on(harness):
    async def scenario():
        task = asyncio.create_task(harness.session._watch_silence())
        await harness.tick(2.0)
        await harness.session._on_event(InputTranscript("Ano, hodí"))
        await task

    harness.session._turn = session_module._Turn()
    harness.session._hanging_up = False
    asyncio.run(scenario())
    assert harness.sent == [] and harness.session.outcome is None


def test_a_callee_who_answers_after_the_repeat_is_not_hung_up_on(harness):
    async def scenario():
        task = asyncio.create_task(harness.session._watch_silence())
        while not harness.sent:
            await harness.tick()
        await harness.session._on_event(InputTranscript("Haló?"))
        await task

    harness.session._turn = session_module._Turn()
    harness.session._hanging_up = False
    asyncio.run(scenario())
    assert len(harness.sent) == 1 and harness.session.outcome is None


def test_what_the_person_said_before_the_stream_reaches_the_model_and_an_answer_ends_the_silence_watch(monkeypatch):
    h = Harness(monkeypatch)
    s = h.session
    s._heard, s._answer = "Nechci mluvit", ""
    asyncio.run(s._announce_opening_facts())
    assert len(h.sent) == 1 and "Nechci mluvit" in h.sent[0] and "refusal" in h.sent[0]
    assert s._caller_heard is False
    s._heard, s._answer = "", "Ne, nemám čas"
    asyncio.run(s._announce_opening_facts())
    assert "Ne, nemám čas" in h.sent[1] and "if it is a no" in h.sent[1].lower() and s._caller_heard is True
    s._heard, s._answer = "", ""
    asyncio.run(s._announce_opening_facts())
    assert len(h.sent) == 2


def test_a_refusal_heard_before_the_stream_is_not_followed_by_a_repeat_while_the_model_answers_it(monkeypatch):
    h = Harness(monkeypatch, auto_complete=False)
    s = h.session
    s._heard, s._answer = "Nechci mluvit", ""

    async def scenario():
        assert await s._announce_opening_facts()
        task = asyncio.create_task(s._watch_silence())
        while h.now < 8.0:
            await h.tick()
        assert len(h.sent) == 1
        s.stop("ended", "agent_hangup")
        await task

    asyncio.run(scenario())
    assert len(h.sent) == 1 and s.outcome == ("ended", "agent_hangup")


def test_an_opening_answer_that_cannot_be_delivered_is_retried_and_then_reported_as_not_delivered(monkeypatch):
    h = Harness(monkeypatch)
    s = h.session
    s._heard, s._answer = "Haló", "Ne, nemám čas"
    attempts: list[str] = []

    async def flaky(text):
        attempts.append(text)
        if len(attempts) == 1:
            raise ConnectionError("provider closed")

    s._session = SimpleNamespace(send_text_turn=flaky)
    assert asyncio.run(s._announce_opening_facts()) is True
    assert len(attempts) == 2 and s._caller_heard is True

    async def broken(text):
        raise ConnectionError("provider closed")

    s._caller_heard, s._opening_reply_pending = False, False
    s._session = SimpleNamespace(send_text_turn=broken)
    assert asyncio.run(s._announce_opening_facts()) is False
    assert s._caller_heard is False and s._opening_reply_pending is False
