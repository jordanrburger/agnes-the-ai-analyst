"""The fake agent's scripted ``__mcp_call__`` trigger (§I of
docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).

It is what lets the autonomous-agent E2E drive a REAL MCP tool call without
an LLM: the call takes the ApprovalGate exactly as an SDK PreToolUse hook
would, and an allowed one goes relay → broker → passthrough the way the
in-sandbox ``agnes mcp`` server's does. These tests pin both halves against
a stub broker on loopback: the relay attaches the ``mcp`` ticket the manager
pushed before any relay existed, and a denied call never reaches it.

Also pins the spawn-env forwarding of ``AGNES_RUNNER_FAKE_AGENT``: the
runner reads the switch from its own environment, which is exactly the dict
the manager builds, so without the forward a fake-agent server still ran the
real loop inside every sandbox.
"""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.chat import runner
from app.chat.types import Surface
from tests.chat_fakes import FakeHandle
from tests.test_chat_manager import manager  # noqa: F401 — fixture

# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------


def test_parse_accepts_the_sandbox_facing_name():
    assert runner._parse_fake_mcp_call('__mcp_call__:mcp__agnes__gh.create_pull_request:{"title": "t"}') == (
        "mcp__agnes__gh.create_pull_request",
        {"title": "t"},
    )


def test_parse_namespaces_a_bare_name_and_finds_the_marker_mid_text():
    text = 'preamble line\n__mcp_call__:gh.get_issue:{"number": 7} trailing words'
    assert runner._parse_fake_mcp_call(text) == ("mcp__agnes__gh.get_issue", {"number": 7})


def test_parse_without_args_is_an_empty_dict():
    assert runner._parse_fake_mcp_call("__mcp_call__:gh.ping") == ("mcp__agnes__gh.ping", {})


@pytest.mark.parametrize("text", ["hello", "__mcp_call__:", "__mcp_call__:gh.x:{not json", "__mcp_call__:gh.x:[1]"])
def test_parse_refuses_what_is_not_a_call(text):
    assert runner._parse_fake_mcp_call(text) is None


# ---------------------------------------------------------------------------
# the loop, against a stub broker
# ---------------------------------------------------------------------------


class _StubBroker:
    """Plays ``/api/broker/agnes-mcp``: records every envelope + the ticket,
    answers the passthrough list and call."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        outer = self

        class _H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def do_POST(self):
                length = int(self.headers.get("content-length") or 0)
                env = json.loads(self.rfile.read(length) or b"{}")
                outer.calls.append({"url": self.path, "auth": self.headers.get("authorization"), "envelope": env})
                if env.get("method") == "GET" and env.get("path") == "/api/mcp/passthrough/tools":
                    body = [{"tool_id": "tid-1", "source_name": "gh", "exposed_name": "create_pull_request"}]
                elif env.get("path") == "/api/mcp/passthrough/tools/tid-1/call":
                    body = {"text": "created #42", "is_error": False}
                else:
                    body = {"detail": "unexpected"}
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()


class _Gate:
    def __init__(self, decision: str | None) -> None:
        self.decision = decision
        self.seen: list[dict] = []

    async def check(self, input_data, tool_use_id, context):
        self.seen.append(input_data)
        if self.decision is None:
            return {}
        return {"hookSpecificOutput": {"permissionDecision": self.decision, "permissionDecisionReason": "nope"}}

    def resolve(self, *a):
        pass


@pytest.fixture(autouse=True)
def _restore_relay_env():
    """``_start_relay`` writes AGNES_REAL_SERVER / AGNES_SERVER / … straight
    into ``os.environ``; a lazily started relay can do so outside any
    monkeypatch. Snapshot and restore the whole environment so nothing leaks
    into later tests on the same worker (the bundled hook derives its
    allowlist from AGNES_REAL_SERVER)."""
    import os

    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture
def broker(monkeypatch):
    stub = _StubBroker()
    # _start_relay rewrites these in os.environ; monkeypatch restores them.
    for key in ("AGNES_REAL_SERVER", "AGNES_SERVER_BASE", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AGNES_SERVER", stub.url)
    monkeypatch.setattr(runner, "_relay", None)
    monkeypatch.setattr(runner, "_fake_pending_tickets", None)
    yield stub
    stub.close()


def _drive(monkeypatch, gate, text: str) -> list[dict]:
    frames: list[dict] = []
    monkeypatch.setattr(runner, "_emit", frames.append)

    async def _go():
        queue: asyncio.Queue = asyncio.Queue()
        # The manager pushes tickets right after spawn — before any relay
        # exists in fake mode.
        await runner._dispatch_frame({"type": "ticket_push", "main": "m-t", "mcp": "mcp-t", "data_apps": "d-t"}, queue)
        await queue.put({"type": "user_msg", "text": text})
        loop_task = asyncio.create_task(runner._fake_agent_loop(queue, gate=gate))
        for _ in range(200):
            if any(f.get("type") == "done" for f in frames):
                break
            await asyncio.sleep(0.05)
        await queue.put({"type": "_eof"})
        await loop_task
        if runner._relay is not None:
            await runner._relay.stop()

    asyncio.run(_go())
    return frames


def test_an_allowed_call_goes_through_the_relay_with_the_mcp_ticket(broker, monkeypatch):
    gate = _Gate(None)
    frames = _drive(monkeypatch, gate, '__mcp_call__:gh.create_pull_request:{"title": "Fix it"}')

    assert gate.seen == [{"tool_name": "mcp__agnes__gh.create_pull_request", "tool_input": {"title": "Fix it"}}]
    assert [c["url"] for c in broker.calls] == ["/api/broker/agnes-mcp", "/api/broker/agnes-mcp"]
    assert {c["auth"] for c in broker.calls} == {"Bearer mcp-t"}
    assert broker.calls[1]["envelope"] == {
        "method": "POST",
        "path": "/api/mcp/passthrough/tools/tid-1/call",
        "body": {"arguments": {"title": "Fix it"}},
    }
    types = [f["type"] for f in frames]
    assert types == ["tool_call", "tool_result", "assistant_message", "done"]
    assert frames[0]["tool"] == "mcp__agnes__gh.create_pull_request"
    assert frames[2]["content"] == "mcp_call ok: created #42"


def test_a_denied_call_never_reaches_the_broker(broker, monkeypatch):
    frames = _drive(monkeypatch, _Gate("deny"), '__mcp_call__:gh.create_pull_request:{"title": "x"}')
    assert broker.calls == []
    answer = next(f for f in frames if f["type"] == "assistant_message")
    assert answer["content"] == "mcp_call denied: nope"
    assert frames[-1] == {"type": "done"}


def test_an_unknown_tool_is_reported_not_raised(broker, monkeypatch):
    frames = _drive(monkeypatch, _Gate(None), "__mcp_call__:gh.nope:{}")
    answer = next(f for f in frames if f["type"] == "assistant_message")
    assert answer["content"].startswith("mcp_call failed: no passthrough tool named 'gh.nope'")


# ---------------------------------------------------------------------------
# spawn env forwarding
# ---------------------------------------------------------------------------


@pytest.fixture
def spawn_env(manager, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")
    captured: dict = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    manager._provider.spawn = fake_spawn

    def _run() -> dict:
        async def _go():
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            await manager._spawn_runner(manager._repo.get_session(s.id), Path("/tmp"))

        asyncio.run(_go())
        return captured["env"]

    return _run


def test_the_fake_agent_switch_reaches_the_sandbox(spawn_env, monkeypatch):
    monkeypatch.setenv("AGNES_RUNNER_FAKE_AGENT", "1")
    assert spawn_env()["AGNES_RUNNER_FAKE_AGENT"] == "1"


def test_without_the_switch_the_sandbox_env_carries_none(spawn_env, monkeypatch):
    monkeypatch.delenv("AGNES_RUNNER_FAKE_AGENT", raising=False)
    assert "AGNES_RUNNER_FAKE_AGENT" not in spawn_env()


# ---------------------------------------------------------------------------
# the multi-step ``__script__`` trigger (shell + MCP in one turn)
# ---------------------------------------------------------------------------


def test_parse_script_finds_the_marker_mid_text():
    text = 'Ticket DEMO-1 …\n__script__:[{"bash": "true"}, {"mcp": "gh.create_pull_request", "args": {}}] tail'
    assert runner._parse_fake_script(text) == [{"bash": "true"}, {"mcp": "gh.create_pull_request", "args": {}}]


@pytest.mark.parametrize(
    "text", ["hello", "__script__:", "__script__:{not json", "__script__:[]", '__script__:[{"x": 1}]', "__script__:[1]"]
)
def test_parse_script_refuses_what_is_not_a_script(text):
    assert runner._parse_fake_script(text) is None


def test_a_script_runs_bash_then_mcp_and_threads_saved_output(broker, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_WORKDIR", str(tmp_path))
    monkeypatch.setenv("AGNES_GIT_BROKER", "1")
    gate = _Gate(None)
    script = [
        # The git broker's insteadOf rewrite reaches the child's env: the
        # relay is started before the first shell step.
        {"bash": "git config --get-regexp '^url\\..*insteadof$' | sed 's/ .*//'; echo branch-7", "save_as": "out"},
        {"mcp": "gh.create_pull_request", "args": {"title": "PR for @@out@@"}},
    ]
    frames = _drive(monkeypatch, gate, "__script__:" + json.dumps(script))

    assert [s["tool_name"] for s in gate.seen] == ["Bash", "mcp__agnes__gh.create_pull_request"]
    answer = next(f for f in frames if f["type"] == "assistant_message")["content"]
    assert answer.startswith("script ok: 2/2 steps"), answer
    call = broker.calls[-1]["envelope"]
    assert call["path"] == "/api/mcp/passthrough/tools/tid-1/call"
    title = call["body"]["arguments"]["title"]
    # the child saw `url.http://127.0.0.1:<port>/git/github.com/.insteadof`
    assert "/git/github.com/.insteadof" in title and title.endswith("branch-7"), title
    assert frames[-1] == {"type": "done"}


def test_a_denied_step_stops_the_script(broker, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_WORKDIR", str(tmp_path))
    marker = tmp_path / "ran"
    frames = _drive(
        monkeypatch,
        _Gate("deny"),
        "__script__:" + json.dumps([{"bash": f"touch {marker}"}, {"mcp": "gh.create_pull_request", "args": {}}]),
    )
    answer = next(f for f in frames if f["type"] == "assistant_message")["content"]
    assert answer.startswith("script failed: 1/2 steps") and "denied: nope" in answer, answer
    assert not marker.exists()
    assert broker.calls == []


def test_a_failing_shell_step_stops_the_script(broker, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_WORKDIR", str(tmp_path))
    frames = _drive(
        monkeypatch, _Gate(None), "__script__:" + json.dumps([{"bash": "echo boom; exit 3"}, {"bash": "true"}])
    )
    answer = next(f for f in frames if f["type"] == "assistant_message")["content"]
    assert answer.startswith("script failed: 1/2 steps") and "boom" in answer, answer
