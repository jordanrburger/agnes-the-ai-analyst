import asyncio
import json
import time
from pathlib import Path

import pytest

from app.chat import approval_timeout, runner
from app.chat.message_parts import build_message_parts
from app.chat.types import Surface
from tests.chat_fakes import _wait_until

HOOK_TEXT = (
    "PreToolUse:mcp__agnes-foundation__create_agent_from_conversation hook error: The MCP tool "
    "'agnes-foundation.create_agent_from_conversation' is not declared read-only — The user did not "
    "approve this action: the request timed out after 300s"
)


def _switches(monkeypatch, *, ask_again: bool) -> None:
    from app import switches

    real = switches.switch_value
    values = {"approval_ask_again": ask_again, "plain_approval_cards": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: values.get(name, real(name)))


def _timed_out_turn(
    tmp_path, monkeypatch, *, ask_again: bool, decision: str = "timeout", call_after_resolution: bool = False
):
    from tests.chat_fakes import FakeWS
    from tests.test_chat_approval_preview import _manager
    from tests.test_chat_manager import _attach_fake_live_with_fake_handle

    _switches(monkeypatch, ask_again=ask_again)
    mgr = _manager(tmp_path)
    tool = "mcp__agnes-foundation__create_agent_from_conversation"
    arguments = {"name": "Access Auditor"}
    out: dict = {}

    async def _run():
        session = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(mgr, session.id, "u@x", ws)
        pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
        call = {"type": "tool_call", "tool": tool, "tool_use_id": "tu-1", "args": arguments}
        if not call_after_resolution:
            live.handle.emit(call)
        live.handle.emit(
            {
                "type": "approval_request",
                "request_id": "appr-1",
                "tool": tool,
                "tool_use_id": "tu-1",
                "command": json.dumps(arguments),
                "arguments": arguments,
                "reason": "r",
                "timeout_seconds": 300,
            }
        )
        live.handle.emit(
            {"type": "approval_resolved", "request_id": "appr-1", "decision": decision, "tool_use_id": "tu-1"}
        )
        if call_after_resolution:
            live.handle.emit(call)
        live.handle.emit(
            {"type": "tool_result", "tool": tool, "tool_use_id": "tu-1", "is_error": True, "result": HOOK_TEXT}
        )
        assert await _wait_until(lambda: any(f.get("type") == "tool_result" for f in live.turn_buffer))
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass
        out["sent"] = [f for f in ws.sent if f.get("type") == "tool_result"]
        out["parts"] = build_message_parts(live.turn_buffer)

    asyncio.run(_run())
    return out


def test_a_timed_out_step_shows_a_plain_line_and_keeps_what_was_not_done(tmp_path, monkeypatch):
    out = _timed_out_turn(tmp_path, monkeypatch, ask_again=True)
    part = out["parts"][0]
    assert part["approval"] == "timeout"
    assert "Access Auditor" in part["approval_action"]
    assert out["sent"][0]["result"] == part["result"] != HOOK_TEXT
    assert "PreToolUse" not in json.dumps(out)


def test_a_resolution_that_beats_its_call_still_keeps_what_was_not_done(tmp_path, monkeypatch):
    out = _timed_out_turn(tmp_path, monkeypatch, ask_again=True, call_after_resolution=True)
    part = out["parts"][0]
    assert part["approval"] == "timeout"
    assert "Access Auditor" in part["approval_action"]


@pytest.mark.parametrize("decision", ["deny", runner.UNATTENDED])
def test_the_plain_step_line_needs_no_switch_and_no_card_comes_back_without_one(tmp_path, monkeypatch, decision):
    out = _timed_out_turn(tmp_path, monkeypatch, ask_again=False, decision=decision)
    assert out["sent"][0]["result"] != HOOK_TEXT
    assert "approval_action" not in out["parts"][0]


def test_the_agent_is_told_how_to_end_the_turn_by_surface(monkeypatch):
    _switches(monkeypatch, ask_again=True)
    assert approval_timeout.reply_mode(Surface.WEB) == runner.TIMEOUT_REPLY_CARD
    assert approval_timeout.reply_mode(Surface.SLACK_THREAD) == runner.TIMEOUT_REPLY_SENTENCE
    assert approval_timeout.reply_mode(Surface.TEAMS_DM) == runner.TIMEOUT_REPLY_SENTENCE
    _switches(monkeypatch, ask_again=False)
    assert approval_timeout.reply_mode(Surface.WEB) == ""


def test_the_kai_engine_closing_a_card_after_its_window_is_a_timeout():
    from app.chat.kai_engine_provider import _ENGINE_APPROVAL_WINDOW_SECONDS, _engine_resolution

    assert _engine_resolution(time.monotonic() - _ENGINE_APPROVAL_WINDOW_SECONDS) == "timeout"
    assert _engine_resolution(time.monotonic() - 5) == "cancelled"
    assert _engine_resolution(None) == "cancelled"


@pytest.mark.parametrize(
    ("reply", "configured", "expected"),
    [
        ("", 40, {"seconds": 40}),
        (
            runner.TIMEOUT_REPLY_CARD,
            40,
            {"seconds": 40, "message": runner.mcp_timeout_message(runner.TIMEOUT_REPLY_CARD, 40), "endTurn": True},
        ),
        (
            runner.TIMEOUT_REPLY_SENTENCE,
            900,
            {
                "seconds": 300,
                "message": runner.mcp_timeout_message(runner.TIMEOUT_REPLY_SENTENCE, 300),
                "endTurn": False,
            },
        ),
    ],
)
def test_the_kai_engine_is_told_the_window_and_the_agnes_timeout_wording(reply, configured, expected):
    from app.chat.kai_engine_provider import KaiEngineProvider
    from tests.test_kai_engine_provider import FakeEngine, _drain_until_done, _mint_factory, _send

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "start"}, {"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={
                "AGNES_SESSION_ID": "s-1",
                "AGNES_USER_EMAIL": "u@x",
                "AGNES_APPROVAL_TIMEOUT_SECONDS": str(configured),
                runner.TIMEOUT_REPLY_ENV: reply,
            },
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _drain_until_done(handle)
        await handle.kill()
        return engine.chat_requests[0]["body"]["approvalTimeout"]

    assert asyncio.run(_run()) == expected


def test_a_resumed_engine_handle_keeps_the_reply_mode_of_its_surface(monkeypatch):
    from types import SimpleNamespace

    from app.chat.manager import ChatManager

    _switches(monkeypatch, ask_again=True)
    mgr = ChatManager.__new__(ChatManager)
    mgr._config = SimpleNamespace(approval_timeout_seconds=40, question_timeout_seconds=2, approvals_enabled=True)

    def env(surface):
        session = SimpleNamespace(id="s", user_email="u@x", is_co_session=False, surface=surface)
        return mgr._provider_resume_env(session)[runner.TIMEOUT_REPLY_ENV]

    assert env(Surface.WEB) == runner.TIMEOUT_REPLY_CARD
    assert env(Surface.SLACK_DM) == runner.TIMEOUT_REPLY_SENTENCE
