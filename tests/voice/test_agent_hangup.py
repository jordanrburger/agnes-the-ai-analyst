from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.voice.provider import FunctionCall, InputTranscript, Interrupted, OutputTranscript, ToolCall, TurnComplete
from src.voice.session import VoiceSession, _Turn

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
    s._question_turns = 0
    s._hangup_task = None
    s._hanging_up = False
    s._saying_goodbye = False
    s._caller_heard = False
    s._pending_marks = set()
    s._next_mark = 0
    s._session = None

    async def end_turn():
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
    s.transport = SimpleNamespace(end_turn=end_turn, flush=flush, played_marks=lambda: set())
    s._persist = persist
    s._write_turn = write_turn
    return s


async def say_turn(s: VoiceSession, text: str) -> None:
    await s._on_event(OutputTranscript(text))
    await s._on_event(TurnComplete())


async def settle(s: VoiceSession) -> None:
    await asyncio.sleep(0.2)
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
    await say_turn(s, QUESTION)
    await say_turn(s, "Rozumím, díky.")


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        ("goodbye_after_question", ("ended", "agent_hangup")),
        ("goodbye_with_question", None),
        ("long_goodbye", None),
        ("goodbye_before_any_question", None),
        ("callee_speaks_in_grace", None),
        ("callee_interrupts_in_grace", None),
    ],
)
def test_an_outbound_agent_goodbye_hangs_up_only_when_the_call_is_really_over(steps, expected):
    s = make_session()

    async def scenario(s):
        if steps == "goodbye_before_any_question":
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
