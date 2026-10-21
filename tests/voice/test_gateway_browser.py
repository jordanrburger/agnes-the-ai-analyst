from __future__ import annotations

import asyncio
import contextlib
import json
import struct
import threading
import time

import pytest
from starlette.websockets import WebSocketDisconnect

from src.voice.lifecycle import chat_session_id_for
from src.voice.prompt import goodbye_turn, opening_turn
from src.voice.provider import (
    AudioOut,
    FunctionCall,
    GoAway,
    InputTranscript,
    Interrupted,
    OutputTranscript,
    ResumptionHandle,
    ToolCall,
    TurnComplete,
)
from tests._wait import wait_until
from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)
from tests.voice.fake_provider import FakeVoiceProvider

ORIGIN = {"Origin": "http://testserver"}
SLUG = "ceo"
TEXT_V1 = "You are the CEO. Answer briefly."


class _Vault:
    def get(self, name):
        return {"voice/gemini_api_key": "g-key"}.get(name)


async def _hold(session):
    await asyncio.Event().wait()


def _holding(reached: threading.Event):
    async def hold(session):
        reached.set()
        await asyncio.Event().wait()

    return hold


def pcm16k(seconds: float) -> bytes:
    return b"\x00\x00" * int(16000 * seconds)


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):  # noqa: F811
    if state_backend != "pg":
        pytest.skip("Voice calls are Postgres-only")
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agent_voice_settings_repo,
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )
    from src.voice import config as voice_config_module

    for key in ("AGNES_BASE_URL", "SERVER_URL"):
        monkeypatch.delenv(key, raising=False)
    section = {"enabled": True}
    monkeypatch.setattr(
        voice_config_module,
        "get_value",
        lambda *keys, default=None: section.get(keys[1], default) if keys[0] == "voice" else default,
    )
    monkeypatch.setattr(voice_config_module, "system_secrets_repo", lambda: _Vault())
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    with contextlib.suppress(Exception):
        user_group_members_repo().add_member("analyst1", everyone, source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    agents_repo().create(id="agent-ceo", owner_user_id="analyst1", name="CEO", slug=SLUG, system_prompt="Be brief.")
    agent_voice_settings_repo().upsert(
        "agent-ceo", enabled=True, voice_name=None, language_hint="auto", twilio_number=None, updated_by="analyst1"
    )
    return {
        "c": seeded_app_both["client"],
        "analyst": {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
    }


@pytest.fixture
def fake_provider(monkeypatch):
    provider = FakeVoiceProvider([_hold])
    monkeypatch.setattr("app.api.voice_browser.make_provider", lambda: provider)
    return provider


def _ticket(env) -> dict:
    r = env["c"].post(f"/api/v1/agents/{SLUG}/voice/ticket", json={}, headers=env["analyst"])
    assert r.status_code == 201, r.text
    return r.json()


URL = f"/api/v1/agents/{SLUG}/voice"


@contextlib.contextmanager
def _socket(env, ticket: dict, headers: dict | None = None):
    with env["c"].websocket_connect(URL, headers=ORIGIN if headers is None else headers) as ws:
        ws.send_json({"type": "auth", "ticket": ticket["ticket"]})
        yield ws


def _call(cid: str) -> dict:
    from src.repositories import voice_calls_repo

    return voice_calls_repo().get(cid)


def _chunks(cid: str) -> list[dict]:
    from src.repositories import voice_calls_repo

    return voice_calls_repo().chunks(cid)


def _until(ws, predicate) -> list[dict]:
    seen = []
    while True:
        message = ws.receive()
        seen.append(message)
        if message["type"] == "websocket.close" or predicate(message):
            return seen


def _is_audio(message: dict) -> bool:
    return message.get("bytes") is not None


def _json(message: dict) -> dict | None:
    return json.loads(message["text"]) if message.get("text") else None


def _is_state(state: str):
    return lambda message: (_json(message) or {}).get("state") == state


def _until_closed(ws) -> list[dict]:
    return _until(ws, lambda message: False)


def _wait_for(condition, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.02)


def test_full_browser_call(env, fake_provider):
    fake_provider.script = [
        AudioOut(b"\x01\x00" * 240),
        OutputTranscript("Hi, this is CEO, an AI assistant."),
        TurnComplete(),
        _hold,
    ]
    t = _ticket(env)
    assert t["agent"]["slug"] == SLUG
    with _socket(env, t) as ws:
        ws.send_bytes(pcm16k(0.2))
        frames = _until(ws, _is_audio)
        audio = frames[-1]["bytes"]
        assert struct.unpack(">I", audio[:4])[0] == 0 and audio[4:] == b"\x01\x00" * 240
        ws.send_json({"type": "ack", "mark": 0})
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "hangup")
    assert fake_provider.text_turns == [opening_turn("en")]
    assert fake_provider.connect_configs[0].api_key == "g-key"
    assert _chunks(t["call_id"])[0]["speaker"] == "agent"
    assert _chunks(t["call_id"])[0]["interrupted"] is False


def test_goaway_resumes_without_second_greeting(env, fake_provider):
    def go_away_first(session):
        if session is session.provider.sessions[0]:
            return GoAway(1.0)
        return AudioOut(b"\x02\x00" * 240)

    fake_provider.script = [ResumptionHandle("h1"), go_away_first, _hold]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    assert len(fake_provider.connect_configs) == 2
    assert fake_provider.connect_configs[0].resumption_handle is None
    assert fake_provider.connect_configs[1].resumption_handle == "h1"
    assert fake_provider.text_turns.count(opening_turn("en")) == 1
    assert _call(t["call_id"])["state"] == "ended"


def test_barge_in_flushes_and_marks_unplayed_interrupted(env, fake_provider):
    fake_provider.script = [
        AudioOut(b"\x03\x00" * 240),
        OutputTranscript("Let me walk you through the whole quarterly plan"),
        Interrupted(),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        frames = _until(ws, lambda message: (_json(message) or {}).get("type") == "flush")
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    json_frames = [_json(m) for m in frames if m.get("text")]
    assert {"type": "flush"} in json_frames
    last = _chunks(t["call_id"])[-1]
    assert last["speaker"] == "agent" and last["interrupted"] is True


def test_hangup_during_barge_in_write_keeps_the_interrupted_turn(env, fake_provider, monkeypatch):
    from src.voice import session as session_module

    real_append = session_module.append_transcript
    write_started = threading.Event()

    def slow_append(call_id, *args, **kwargs):
        write_started.set()
        wait_until(
            lambda: any(
                s.call_id == call_id and s.outcome is not None for s in session_module.voice_registry().active()
            )
        )
        return real_append(call_id, *args, **kwargs)

    monkeypatch.setattr(session_module, "append_transcript", slow_append)
    fake_provider.script = [
        AudioOut(b"\x03\x00" * 240),
        OutputTranscript("Let me walk you through the whole quarterly plan"),
        Interrupted(),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, lambda message: (_json(message) or {}).get("type") == "flush")
        assert write_started.wait(5)
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
        chunks = _chunks(t["call_id"])
    assert [(c["speaker"], c["interrupted"]) for c in chunks] == [("agent", True)]


def test_closing_socket_ends_call(env, fake_provider):
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_state("connected"))
        ws.close(1001)
        _until_closed(ws)
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "client_disconnected")


def test_wrong_origin_and_reused_ticket_refused(env, fake_provider):
    t = _ticket(env)
    with (
        pytest.raises(WebSocketDisconnect) as refused,
        _socket(env, t, {"Origin": "https://evil.example"}) as ws,
    ):
        ws.receive_text()
    assert refused.value.code == 4403
    with pytest.raises(WebSocketDisconnect) as reused, _socket(env, t) as ws:
        ws.receive_text()
    assert reused.value.code == 4401
    assert _call(t["call_id"])["state"] == "failed"
    assert fake_provider.connect_configs == []


def test_access_lost_between_ticket_and_socket_refused(env, fake_provider):
    from src.repositories import agents_repo

    t = _ticket(env)
    agents_repo().soft_delete("agent-ceo")
    with pytest.raises(WebSocketDisconnect) as refused, _socket(env, t) as ws:
        ws.receive_text()
    assert refused.value.code == 4403
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("failed", "agent_not_accessible")
    assert fake_provider.connect_configs == []


def test_ticket_only_accepted_as_first_message(env, fake_provider):
    t = _ticket(env)
    assert t["ws_url"] == URL and t["ticket"] not in t["ws_url"]
    with (
        pytest.raises(WebSocketDisconnect) as refused,
        env["c"].websocket_connect(f"{URL}?ticket={t['ticket']}", headers=ORIGIN) as ws,
    ):
        ws.send_json({"type": "hangup"})
        ws.receive_text()
    assert refused.value.code == 4401
    assert _call(t["call_id"])["state"] == "ringing"
    with _socket(env, t) as ws:
        _until(ws, _is_state("ringing"))
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    assert _call(t["call_id"])["state"] == "ended"


@pytest.fixture
def artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def test_artifact_edit_mid_call_keeps_snapshot(env, artifacts_env, fake_provider):
    c, h = env["c"], env["analyst"]
    art = c.post("/api/artifacts", json={"markdown": TEXT_V1, "title": "How to work with me"}, headers=h)
    assert art.status_code == 201, art.text
    bound = c.put("/api/v1/agents/agent-ceo/instruction-artifact", json={"artifact_id": art.json()["id"]}, headers=h)
    assert bound.status_code == 200, bound.text
    t = _ticket(env)
    v2 = c.post(
        f"/api/artifacts/{art.json()['id']}/versions", json={"markdown": "New text", "base_version": 1}, headers=h
    )
    assert v2.status_code in (200, 201), v2.text
    with _socket(env, t) as ws:
        _until(ws, _is_state("connected"))
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    instruction = fake_provider.connect_configs[0].system_instruction
    assert TEXT_V1 in instruction and "New text" not in instruction


def test_allowance_end_says_goodbye(env, fake_provider, monkeypatch):
    from src.voice.session import VoiceSession

    offset = {"s": 0.0}
    monkeypatch.setattr("src.voice.session.call_clock", lambda: time.monotonic() + offset["s"])
    monkeypatch.setattr(VoiceSession, "GOODBYE_TIMEOUT_S", 0.2)
    monkeypatch.setattr(VoiceSession, "PLAYBACK_DRAIN_S", 0.2)
    monkeypatch.setattr(VoiceSession, "TICK_S", 0.05)
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_state("connected"))
        offset["s"] = 10_000.0
        frames = _until_closed(ws)
    ended = [_json(m) for m in frames if m.get("text")]
    assert {"type": "state", "state": "ended", "reason": "allowance_exhausted"} in ended
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "allowance_exhausted")
    assert fake_provider.text_turns == [opening_turn("en"), goodbye_turn("en")]


def test_hangup_while_ringing_ends_call(env, fake_provider, monkeypatch):
    async def never_connects(cfg):
        fake_provider.connect_configs.append(cfg)
        await asyncio.Event().wait()

    monkeypatch.setattr(fake_provider, "connect", never_connects)
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_state("ringing"))
        ws.send_json({"type": "hangup"})
        frames = _until_closed(ws)
    assert {"type": "state", "state": "ended", "reason": "hangup"} in [_json(m) for m in frames if m.get("text")]
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"], call["connected_at"]) == ("ended", "hangup", None)


def test_agent_hangs_up_after_its_goodbye_has_played(env, fake_provider, monkeypatch):
    from src.voice import lifecycle
    from src.voice.presence import presence_payload

    frames_out: list[dict] = []
    real_publish = lifecycle.publish_presence

    def recording_publish(user, call, agent):
        frames_out.append(presence_payload(call, agent))
        real_publish(user, call, agent)

    monkeypatch.setattr(lifecycle, "publish_presence", recording_publish)
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("Thanks for calling, goodbye."),
        TurnComplete(),
        ToolCall((FunctionCall("fc-1", "end_call"),)),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        frames = _until(ws, _is_audio)
        assert not any((_json(m) or {}).get("state") == "ended" for m in frames)
        ws.send_json({"type": "ack", "mark": 0})
        frames = _until_closed(ws)
    assert {"type": "state", "state": "ended", "reason": "agent_hangup"} in [_json(m) for m in frames if m.get("text")]
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "agent_hangup")
    assert fake_provider.tool_responses == [("fc-1", "end_call", {"result": "ok"})]
    assert [c["text"] for c in _chunks(t["call_id"])] == ["Thanks for calling, goodbye."]
    ended = [f for f in frames_out if f["state"] == "ended"]
    assert [(f["end_reason"], f["chat_session_id"]) for f in ended] == [
        ("agent_hangup", chat_session_id_for(t["call_id"]))
    ]


def test_agent_that_speaks_the_hangup_tool_name_still_hangs_up(env, fake_provider):
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("Nemáš zač. Ahoj! end_"),
        OutputTranscript("call"),
        TurnComplete(),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        _until_closed(ws)
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "agent_hangup")
    assert [c["text"] for c in _chunks(t["call_id"])] == ["Nemáš zač. Ahoj!"]


def test_spoken_end_call_with_a_space_hangs_up_despite_a_late_caller_transcript(env, fake_provider):
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("Thanks, goodbye, end call."),
        InputTranscript("sure, I will send you the numbers for the pilot"),
        TurnComplete(),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        _until_closed(ws)
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "agent_hangup")
    assert [c["text"] for c in _chunks(t["call_id"]) if c["speaker"] == "agent"] == ["Thanks, goodbye"]


def test_end_call_leaked_with_arguments_is_cut_and_hangs_up_before_the_turn_completes(env, fake_provider):
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        InputTranscript("Stačí, čus."),
        OutputTranscript("Dík, čus! end_call{reason:the caller said goodbye"),
        OutputTranscript('Tak jo, měj se. Čus! end_call{reason: "caller ended conversation"}'),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        _until_closed(ws)
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "agent_hangup")
    chunks = _chunks(t["call_id"])
    assert [c["text"] for c in chunks if c["speaker"] == "agent"] == ["Dík, čus!"]
    assert not any("end_call" in c["text"] for c in chunks)


def test_spoken_marker_keeps_queued_goodbye_audio_and_drops_later_output(env, fake_provider):
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("Dík, čus! end_call{reason: bye"),
        AudioOut(b"\x05\x00" * 240),
        OutputTranscript(" a ještě jednou čus"),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        frames = _until_closed(ws)
    assert not any((_json(m) or {}).get("type") == "flush" for m in frames)
    assert not any(_is_audio(m) for m in frames)
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "agent_hangup")
    assert [c["text"] for c in _chunks(t["call_id"]) if c["speaker"] == "agent"] == ["Dík, čus!"]


def test_agent_explaining_the_end_call_function_keeps_the_call(env, fake_provider):
    sentence = "The function is end_call(reason) for ending a call, so I only use it when you say goodbye."
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript(sentence),
        TurnComplete(),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        _wait_for(lambda: _chunks(t["call_id"]))
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    assert _call(t["call_id"])["end_reason"] == "hangup"
    assert [c["text"] for c in _chunks(t["call_id"])] == [sentence]


def test_end_call_with_an_object_argument_is_cut_and_hangs_up(env, fake_provider):
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript('Čus! end_call( {"reason":"bye"} )'),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        _until_closed(ws)
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "agent_hangup")
    assert [c["text"] for c in _chunks(t["call_id"])] == ["Čus!"]


def test_transcripts_after_the_call_stopped_are_not_stored(env, fake_provider):
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("Čus! end_call{reason: bye}"),
        InputTranscript("pozdní věta volajícího"),
        OutputTranscript("pozdní věta agenta"),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        _until_closed(ws)
    assert [c["text"] for c in _chunks(t["call_id"])] == ["Čus!"]


def test_czech_colloquial_farewell_exchange_hangs_up(env, fake_provider):
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("Dobrý den, tady CEO."),
        TurnComplete(),
        InputTranscript("Stačí, čus."),
        AudioOut(b"\x05\x00" * 240),
        OutputTranscript("Dík, čus!"),
        TurnComplete(),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 1})
        _until_closed(ws)
    assert _call(t["call_id"])["end_reason"] == "agent_hangup"


def test_farewell_exchange_after_the_greeting_hangs_up(env, fake_provider):
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("Dobrý den, tady CEO, asistent s umělou inteligencí."),
        TurnComplete(),
        InputTranscript("Bye, thanks."),
        AudioOut(b"\x05\x00" * 240),
        OutputTranscript("Goodbye, have a great day."),
        TurnComplete(),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 1})
        _until_closed(ws)
    call = _call(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "agent_hangup")


def test_greeting_turn_and_long_answers_never_count_as_farewell(env, fake_provider):
    reached = threading.Event()
    fake_provider.script = [
        InputTranscript("Ahoj"),
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("Ahoj, tady CEO."),
        TurnComplete(),
        InputTranscript("Ahoj, mám nápad na zmrzlinu."),
        OutputTranscript(
            "Ahoj, Pavel by se nejdřív zeptal na čísla, kolik to bude stát, kdo to bude mít na starosti "
            "a jak poznáme, že to funguje, takže si to sepiš a pak se k tomu vrátíme."
        ),
        TurnComplete(),
        _holding(reached),
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        assert reached.wait(5)
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    assert _call(t["call_id"])["end_reason"] == "hangup"


def test_greeting_mid_conversation_is_not_a_farewell(env, fake_provider):
    reached = threading.Event()
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("Dobrý den, tady CEO."),
        TurnComplete(),
        InputTranscript("Ahoj, mám nápad na zmrzlinu."),
        OutputTranscript("Ahoj, pověz mi o něm víc."),
        TurnComplete(),
        InputTranscript("Tak ahoj"),
        OutputTranscript("Ahoj, ještě něco?"),
        TurnComplete(),
        _holding(reached),
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        assert reached.wait(5)
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    assert _call(t["call_id"])["end_reason"] == "hangup"


def test_agent_mentioning_end_call_mid_answer_keeps_the_call(env, fake_provider):
    reached = threading.Event()
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("You can end call recording or keep the end_call option for later, what do you prefer?"),
        TurnComplete(),
        _holding(reached),
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        assert reached.wait(5)
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    call = _call(t["call_id"])
    assert call["end_reason"] == "hangup"
    assert [c["text"] for c in _chunks(t["call_id"])] == [
        "You can end call recording or keep the end_call option for later, what do you prefer?"
    ]


def test_failed_post_end_withholds_the_transcript_link_until_the_sweeper_writes_it(env, fake_provider, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.voice import lifecycle
    from src.voice.presence import presence_payload

    frames_out: list[dict] = []

    def recording_publish(user, call, agent):
        frames_out.append(presence_payload(call, agent))

    def broken_write(call, chunks):
        raise RuntimeError("chat store down")

    real_write = lifecycle._write_transcript_session
    monkeypatch.setattr(lifecycle, "publish_presence", recording_publish)
    monkeypatch.setattr(lifecycle, "_write_transcript_session", broken_write)
    fake_provider.script = [
        AudioOut(b"\x04\x00" * 240),
        OutputTranscript("Thanks for calling, goodbye."),
        TurnComplete(),
        ToolCall((FunctionCall("fc-1", "end_call"),)),
        _hold,
    ]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_audio)
        ws.send_json({"type": "ack", "mark": 0})
        _until_closed(ws)
    ended = [f for f in frames_out if f["state"] == "ended"]
    assert [f["chat_session_id"] for f in ended] == [None]
    monkeypatch.setattr(lifecycle, "_write_transcript_session", real_write)
    lifecycle.sweep(datetime.now(UTC) + timedelta(hours=1))
    ended = [f for f in frames_out if f["state"] == "ended"]
    assert [f["chat_session_id"] for f in ended] == [None, chat_session_id_for(t["call_id"])]


def test_unknown_tool_is_answered_with_an_error_and_the_call_continues(env, fake_provider):
    fake_provider.script = [ToolCall((FunctionCall("fc-2", "lookup_revenue"),)), _hold]
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_state("connected"))
        wait_until(lambda: fake_provider.tool_responses)
        assert _call(t["call_id"])["state"] == "connected"
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    assert fake_provider.tool_responses == [("fc-2", "lookup_revenue", {"error": "unknown_function"})]
    assert _call(t["call_id"])["end_reason"] == "hangup"


def test_voice_instruction_never_names_the_owner(env, fake_provider):
    from src.repositories import users_repo

    owner = users_repo().get_by_id("analyst1") or {}
    t = _ticket(env)
    with _socket(env, t) as ws:
        _until(ws, _is_state("connected"))
        ws.send_json({"type": "hangup"})
        _until_closed(ws)
    instruction = fake_provider.connect_configs[0].system_instruction
    assert owner.get("name") and owner["name"] not in instruction
    assert "question for" not in instruction and "end_call" in instruction


def _chat_session_for(user_email: str, agent_id: str) -> str:
    import uuid

    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    session_id = str(uuid.uuid4())
    chat_session_repo().create_session(
        user_email=user_email, surface=Surface.WEB, agent_id=agent_id, session_id=session_id
    )
    return session_id


def _post_ticket(env, session_id):
    return env["c"].post(
        f"/api/v1/agents/{SLUG}/voice/ticket", json={"chat_session_id": session_id}, headers=env["analyst"]
    )


def test_ticket_accepts_an_own_session_of_the_same_agent(env):
    session_id = _chat_session_for("analyst@test.com", "agent-ceo")
    r = _post_ticket(env, session_id)
    assert r.status_code == 201, r.text
    assert _call(r.json()["call_id"])["config_snapshot"]["attach_session_id"] == session_id


def test_ticket_refuses_a_foreign_session(env):
    r = _post_ticket(env, _chat_session_for("admin@test.com", "agent-ceo"))
    assert r.status_code == 404
    assert r.json()["error"] == "chat_session_not_found"


def test_ticket_refuses_a_session_of_another_agent(env):
    from src.repositories import agents_repo

    agents_repo().create(id="agent-two", owner_user_id="analyst1", name="Two", slug="two")
    r = _post_ticket(env, _chat_session_for("analyst@test.com", "agent-two"))
    assert r.status_code == 409
    assert r.json()["error"] == "chat_session_agent_mismatch"


def test_ticket_without_a_session_still_works(env):
    r = env["c"].post(f"/api/v1/agents/{SLUG}/voice/ticket", headers=env["analyst"])
    assert r.status_code == 201, r.text
    assert "attach_session_id" not in _call(r.json()["call_id"])["config_snapshot"]
