"""`AGNES_MAX_TURNS` — the native runner half of an agent execution profile
(§E of docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).

The manager sets the env from the agent's profile; the runner turns it into
`ClaudeAgentOptions.max_turns`. Absent, zero or garbage leaves the SDK's own
default in place, and an older SDK without the field degrades to no cap
rather than a TypeError that kills every turn.
"""

from __future__ import annotations

import dataclasses

import pytest

from tests.test_chat_runner import _make_fake_sdk, _run_real_agent_turn


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, None), ("", None), ("0", None), ("-3", None), ("lots", None), ("25", 25)],
)
def test_max_turns_is_read_from_the_environment(monkeypatch, raw, expected):
    from app.chat import runner

    if raw is None:
        monkeypatch.delenv("AGNES_MAX_TURNS", raising=False)
    else:
        monkeypatch.setenv("AGNES_MAX_TURNS", raw)
    assert runner._max_turns_from_env() == expected


def _options_with(mod, extra: tuple[str, ...]):
    fields = [
        (f, object, dataclasses.field(default=None))
        for f in ("permission_mode", "cwd", "setting_sources", "mcp_servers", "env", "settings", "hooks", *extra)
    ]
    fields.append(("include_partial_messages", bool, dataclasses.field(default=False)))
    mod.ClaudeAgentOptions = dataclasses.make_dataclass("ClaudeAgentOptions", fields)


def test_the_profile_cap_reaches_the_sdk_options(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    _options_with(mod, ("max_turns",))
    monkeypatch.setenv("AGNES_MAX_TURNS", "7")
    script = [mod.AssistantMessage(content=[mod.TextBlock(text="ok")]), mod.ResultMessage()]
    _emitted, client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])
    assert client.options.max_turns == 7


def test_no_cap_without_the_env(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    _options_with(mod, ("max_turns",))
    monkeypatch.delenv("AGNES_MAX_TURNS", raising=False)
    script = [mod.AssistantMessage(content=[mod.TextBlock(text="ok")]), mod.ResultMessage()]
    _emitted, client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])
    assert client.options.max_turns is None


def test_an_sdk_without_the_field_still_runs(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    _options_with(mod, ())  # no max_turns field on this SDK build
    monkeypatch.setenv("AGNES_MAX_TURNS", "7")
    script = [mod.AssistantMessage(content=[mod.TextBlock(text="ok")]), mod.ResultMessage()]
    emitted, client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])
    assert not hasattr(client.options, "max_turns")
    assert any(f["type"] == "assistant_message" for f in emitted)
