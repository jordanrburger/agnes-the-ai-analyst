from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.voice import session as session_module
from src.voice.provider import (
    AudioOut,
    FunctionCall,
    InputTranscript,
    Interrupted,
    OutputTranscript,
    ToolCall,
    TurnComplete,
)
from src.voice.session import VoiceSession, _Turn


class VirtualClock:
    def __init__(self):
        self.now = 0.0
        self.real_sleep = asyncio.sleep

    async def sleep(self, seconds):
        deadline = self.now + seconds
        while self.now < deadline:
            await self.real_sleep(0)

    async def advance(self, seconds):
        for _ in range(8):
            await self.real_sleep(0)
        self.now += seconds
        for _ in range(8):
            await self.real_sleep(0)


CLOCK = VirtualClock()


@pytest.fixture(autouse=True)
def virtual_clock(monkeypatch):
    CLOCK.now = 0.0
    monkeypatch.setattr(session_module, "call_clock", lambda: CLOCK.now)
    monkeypatch.setattr(session_module.asyncio, "sleep", CLOCK.sleep)


GOODBYE = "Děkuji za váš čas, na shledanou."
QUESTION = "Kolik lidí máte v týmu?"
LONG_GOODBYE = " ".join(["Moc vám děkuji za všechen čas a trpělivost"] * 3) + ", na shledanou."


def make_session(*, outbound: bool = True) -> VoiceSession:
    s = VoiceSession.__new__(VoiceSession)
    s.call_id = "c1"
    s._snapshot = {"outbound": {"call_id": "oc1"}} if outbound else {}
    s.AGENT_HANGUP_GRACE_S = 0.05
    s._done = asyncio.Event()
    s._turn_completed = asyncio.Event()
    s._outcome = None
    s._turn = _Turn()
    s._completed_turns = 0
    s._exchanges = 0
    s._agent_spoke = False
    s._turn_started_at = None
    s._hangup_task = None
    s._loud_chunks = 0
    s._last_loud_at = None
    s._goodbye_armed = False
    s._unconfirmed_at = None
    s._rearms = 0
    s._agent_turn_open = False
    s.UNCONFIRMED_QUIET_S = 0.1
    s._hanging_up = False
    s._saying_goodbye = False
    s._caller_heard = False
    s._pending_marks = set()
    s.played = set()
    s._next_mark = 0
    s._session = None

    async def end_turn():
        return None

    async def play(pcm, mark):
        return None

    async def persist(write):
        await write

    async def write_turn(*, interrupted):
        s._turn = _Turn()

    async def flush():
        return None

    async def settle_interrupted():
        return None

    s._settle_interrupted = settle_interrupted
    s.transport = SimpleNamespace(end_turn=end_turn, play=play, flush=flush, played_marks=lambda: s.played)
    s._persist = persist
    s._write_turn = write_turn
    return s


async def say_turn(s: VoiceSession, text: str) -> None:
    await s._on_event(OutputTranscript(text))
    await s._on_event(TurnComplete())


async def settle(s: VoiceSession) -> None:
    await CLOCK.advance(5)
    task = s._hangup_task
    if task is not None:
        await asyncio.wait_for(task, 1)


def run(scenario) -> VoiceSession:
    async def main():
        s = scenario[0]
        await scenario[1](s)
        await settle(s)
        return s

    return asyncio.run(main())


async def after_a_question(s: VoiceSession) -> None:
    await say_turn(s, "Dobrý den, mám pár otázek.")
    await s._on_event(InputTranscript("Ano, prosím."))
    await say_turn(s, "Rozumím, díky.")


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        ("goodbye_after_question", ("ended", "agent_hangup")),
        ("goodbye_with_question", None),
        ("long_goodbye", None),
        ("goodbye_before_the_caller_said_anything", None),
        ("callee_speaks_in_grace", None),
        ("callee_interrupts_in_grace", None),
    ],
)
def test_an_outbound_agent_goodbye_hangs_up_only_when_the_call_is_really_over(steps, expected):
    s = make_session()

    async def scenario(s):
        if steps == "goodbye_before_the_caller_said_anything":
            await say_turn(s, GOODBYE)
            return
        await after_a_question(s)
        if steps == "goodbye_with_question":
            await say_turn(s, "Děkuji, na shledanou. Ještě něco?")
        elif steps == "long_goodbye":
            await say_turn(s, LONG_GOODBYE)
        else:
            await say_turn(s, GOODBYE)
        if steps == "callee_speaks_in_grace":
            await s._on_event(InputTranscript("Moment, ještě jedna věc"))
        elif steps == "callee_interrupts_in_grace":
            await s._on_event(Interrupted())

    assert run((s, scenario)).outcome == expected


def test_an_inbound_call_never_hangs_up_on_the_agents_goodbye_alone():
    s = make_session(outbound=False)

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)

    assert run((s, scenario)).outcome is None


def test_the_grace_timer_and_an_end_call_arriving_together_stop_the_call_once():
    s = make_session()
    stops = []
    real_stop = s.stop

    def counting_stop(state, reason):
        stops.append((state, reason))
        real_stop(state, reason)

    s.stop = counting_stop

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)
        await s._on_event(ToolCall((FunctionCall(id="1", name="end_call", args={}),)))

    run((s, scenario))
    assert s.outcome == ("ended", "agent_hangup")
    assert stops == [("ended", "agent_hangup")]


def loud(n=640):
    return b"\xe8\x03" * n


def quiet(n=640):
    return b"\x00\x00" * n


def test_caller_speech_on_the_uplink_cancels_the_timer_before_any_transcript_arrives():
    s = make_session()

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)
        await CLOCK.advance(0.02)
        for _ in range(3):
            s._watch_caller_speech(loud())

    assert run((s, scenario)).outcome is None


def test_quiet_line_noise_on_the_uplink_does_not_cancel_the_timer():
    s = make_session()

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)
        for _ in range(6):
            s._watch_caller_speech(quiet())
        s._watch_caller_speech(loud())

    assert run((s, scenario)).outcome == ("ended", "agent_hangup")


@pytest.mark.parametrize("between", ["transcript", "uplink"])
def test_caller_speech_between_the_goodbye_and_the_turn_end_prevents_arming(between):
    s = make_session()

    async def scenario(s):
        await after_a_question(s)
        await s._on_event(OutputTranscript(GOODBYE))
        if between == "transcript":
            await s._on_event(InputTranscript("Moment, ještě jedna věc"))
        else:
            for _ in range(3):
                s._watch_caller_speech(loud())
        await s._on_event(TurnComplete())

    result = run((s, scenario))
    assert result.outcome is None and result._hangup_task is None


def test_the_grace_starts_only_after_the_goodbye_audio_has_played():
    s = make_session()
    s._pending_marks = {1}

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)
        await CLOCK.advance(0.3)
        assert s.outcome is None
        s.played = {1}
        s._poll_agent_hangup()

    assert run((s, scenario)).outcome == ("ended", "agent_hangup")


def test_a_goodbye_whose_audio_never_finishes_playing_does_not_hang_up():
    s = make_session()
    s._pending_marks = {1}

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)

    assert run((s, scenario)).outcome is None


def test_an_end_call_cancels_the_pending_timer_and_stops_once():
    s = make_session()
    stops = []
    real_stop = s.stop
    s.stop = lambda state, reason: (stops.append((state, reason)), real_stop(state, reason))

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)
        task = s._hangup_task
        await s._on_event(ToolCall((FunctionCall(id="1", name="end_call", args={}),)))
        assert task.cancelled() or task.done() or s._hangup_task is None

    run((s, scenario))
    assert stops == [("ended", "agent_hangup")]


def test_a_goodbye_whose_last_audio_plays_after_a_long_delay_still_hangs_up_once_it_has():
    s = make_session()
    s._pending_marks = {1}

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)
        await CLOCK.advance(0.5)
        assert s.outcome is None and s._goodbye_armed
        s.played = {1}
        s._poll_agent_hangup()

    assert run((s, scenario)).outcome == ("ended", "agent_hangup")


def test_caller_speech_between_two_goodbye_fragments_is_not_forgotten():
    s = make_session()

    async def scenario(s):
        await after_a_question(s)
        await s._on_event(OutputTranscript("Děkuji za váš čas,"))
        for _ in range(3):
            s._watch_caller_speech(loud())
        await s._on_event(OutputTranscript(" na shledanou."))
        await s._on_event(TurnComplete())
        assert s._hangup_task is None and s._unconfirmed_at is not None

    assert run((s, scenario)).outcome is None


def test_unconfirmed_noise_pauses_the_hangup_and_the_quiet_line_rearms_it():
    s = make_session()
    s.AGENT_HANGUP_GRACE_S = 0.3

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)
        for _ in range(3):
            s._watch_caller_speech(loud())
        assert s._hangup_task is None
        for _ in range(3):
            s._watch_caller_speech(quiet())
        await CLOCK.advance(0.15)
        s._poll_agent_hangup()
        assert s._hangup_task is not None

    assert run((s, scenario)).outcome == ("ended", "agent_hangup")


def test_noise_that_keeps_coming_back_stops_rearming_after_two_tries():
    s = make_session()
    s.AGENT_HANGUP_GRACE_S = 0.5

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)
        for _ in range(3):
            for _ in range(3):
                s._watch_caller_speech(loud())
            s._watch_caller_speech(quiet())
            await CLOCK.advance(0.15)
            s._poll_agent_hangup()
        assert not s._goodbye_armed
        await CLOCK.advance(0.6)

    assert run((s, scenario)).outcome is None


def test_a_confirmed_caller_transcript_ends_the_pending_hangup_for_good():
    s = make_session()

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)
        await s._on_event(InputTranscript("Moment"))
        assert not s._goodbye_armed
        await CLOCK.advance(0.2)
        s._poll_agent_hangup()

    assert run((s, scenario)).outcome is None


def test_a_spoken_request_without_a_question_mark_still_counts_as_an_exchange():
    s = make_session()

    async def scenario(s):
        await say_turn(s, "Prosím řekněte mi počet lidí v týmu.")
        await s._on_event(InputTranscript("Je nás dvacet."))
        await say_turn(s, GOODBYE)

    assert run((s, scenario)).outcome == ("ended", "agent_hangup")


def test_speech_before_the_agents_turn_does_not_delay_the_hangup_but_speech_during_it_does():
    before = make_session()
    during = make_session()

    async def speech_before(s):
        await after_a_question(s)
        for _ in range(3):
            s._watch_caller_speech(loud())
        await CLOCK.advance(0.02)
        await say_turn(s, GOODBYE)

    async def speech_after_first_audio(s):
        await after_a_question(s)
        await s._on_event(AudioOut(b"\x00\x00"))
        await CLOCK.advance(0.02)
        for _ in range(3):
            s._watch_caller_speech(loud())
        await s._on_event(OutputTranscript(GOODBYE))
        await s._on_event(TurnComplete())
        assert s._hangup_task is None and s._unconfirmed_at is not None

    assert run((before, speech_before)).outcome == ("ended", "agent_hangup")
    assert run((during, speech_after_first_audio)).outcome is None


def test_a_playback_mark_alone_starts_the_grace_without_any_uplink_audio():
    s = make_session()
    s._pending_marks = {1}

    async def scenario(s):
        await after_a_question(s)
        await say_turn(s, GOODBYE)
        s.played = {1}
        s.transport.on_mark()

    s.transport.on_mark = s._poll_agent_hangup
    assert run((s, scenario)).outcome == ("ended", "agent_hangup")
