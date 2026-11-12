from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.chat.kai_engine_provider import KaiEngineHandle
from app.chat.manager import ChatManager


def _live(handle):
    return SimpleNamespace(chat_id="chat-1", handle=handle)


def _wire(live, text):
    return asyncio.run(ChatManager._text_with_voice_handoff(SimpleNamespace(), live, text))


def test_a_native_runner_gets_the_call_transcript_in_its_next_turn(monkeypatch):
    monkeypatch.setattr("src.voice.lifecycle.engine_handoff_context", lambda session_id: f"CALL for {session_id}")
    assert _wire(_live(SimpleNamespace()), "and then?") == "CALL for chat-1\n\nand then?"


def test_a_native_runner_without_a_call_is_untouched(monkeypatch):
    monkeypatch.setattr("src.voice.lifecycle.engine_handoff_context", lambda session_id: None)
    assert _wire(_live(SimpleNamespace()), "and then?") == "and then?"


def test_the_engine_handle_is_left_to_its_own_seed(monkeypatch):
    monkeypatch.setattr("src.voice.lifecycle.engine_handoff_context", lambda session_id: "CALL")
    handle = KaiEngineHandle.__new__(KaiEngineHandle)
    assert _wire(_live(handle), "and then?") == "and then?"


def test_a_failing_lookup_never_blocks_the_turn(monkeypatch):
    def boom(session_id):
        raise RuntimeError("down")

    monkeypatch.setattr("src.voice.lifecycle.engine_handoff_context", boom)
    assert _wire(_live(SimpleNamespace()), "and then?") == "and then?"
