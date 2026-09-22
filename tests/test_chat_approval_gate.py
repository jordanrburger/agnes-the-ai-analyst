"""ApprovalGate — the runner's in-process PreToolUse gate that makes the
workspace hook's ``ask`` verdicts real in cloud chat.

Unit tests drive ``ApprovalGate.check`` directly (asyncio.run per project
convention); the final test drives the full stdin round-trip through a
fake-agent runner subprocess (``__approval__:`` trigger).
"""

import asyncio
import json
import os
import sys

import pytest
from pathlib import Path

import app.chat.runner as runner
from app.chat.runner import ApprovalGate, TurnStopSignal

_PROJECT_ROOT = str(Path(__file__).parent.parent)

# Verdict fixture hook: deny for "denyme", ask for "askme", allow otherwise.
_HOOK_SRC = """\
import json, sys
p = json.loads(sys.stdin.read() or "{}")
cmd = (p.get("tool_input") or {}).get("command", "")
if "denyme" in cmd:
    print(json.dumps({"permissionDecision": "deny", "permissionDecisionReason": "nope"}))
elif "askme" in cmd:
    print(json.dumps({"permissionDecision": "ask", "permissionDecisionReason": "needs approval"}))
else:
    print(json.dumps({"permissionDecision": "allow"}))
"""


def _write_hook(tmp_path: Path, src: str = _HOOK_SRC) -> Path:
    hook = tmp_path / ".claude" / "hooks" / "pre_tool_use.py"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(src)
    return hook


def _bash(cmd: str) -> dict:
    return {"tool_name": "Bash", "tool_input": {"command": cmd}}


def _decision_of(out: dict) -> str | None:
    return (out.get("hookSpecificOutput") or {}).get("permissionDecision")


def test_file_hook_deny_passes_through(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path))
        out = await gate.check(_bash("denyme"), None, {})
        assert _decision_of(out) == "deny"
        assert "nope" in out["hookSpecificOutput"]["permissionDecisionReason"]
        assert emitted == []  # no approval round-trip for a deny

    asyncio.run(_run())


def test_file_hook_allow_yields_no_opinion(tmp_path):
    async def _run():
        gate = ApprovalGate(lambda f: None, _write_hook(tmp_path))
        assert await gate.check(_bash("ls"), None, {}) == {}

    asyncio.run(_run())


def test_missing_and_broken_hooks_yield_no_opinion(tmp_path):
    async def _run():
        gate = ApprovalGate(lambda f: None, tmp_path / "nope.py")
        assert await gate.check(_bash("askme"), None, {}) == {}
        broken = _write_hook(tmp_path, "print('this is not json')")
        gate2 = ApprovalGate(lambda f: None, broken)
        assert await gate2.check(_bash("askme"), None, {}) == {}

    asyncio.run(_run())


def test_ask_allow_roundtrip(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme now"), None, {}))
        # wait for the request frame
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        req = emitted[0]
        assert req["type"] == "approval_request"
        assert req["reason"] == "needs approval"
        assert req["command"] == "askme now"
        assert gate.resolve(req["request_id"], "allow") is True
        out = await task
        assert _decision_of(out) == "allow"
        resolved = [f for f in emitted if f["type"] == "approval_resolved"]
        assert resolved and resolved[0]["decision"] == "allow"

    asyncio.run(_run())


def test_an_answer_that_lands_while_the_request_is_being_emitted_is_not_dropped(tmp_path):
    """Devin review round 3: the request frame is what makes the card
    answerable, so the future must exist BEFORE it is published — `resolve()`
    drops a decision whose id it does not know yet, and the tool call then
    parks until the gate's own timeout even though the user answered at once.

    The emitter here answers the request synchronously, from inside `_emit`:
    the exact instant the frame is published, which is the earliest an answer
    can possibly come back. Deterministic — no sleeps, no scheduling luck.
    """

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(lambda f: None, _write_hook(tmp_path), timeout_seconds=5)

        answered: list[bool] = []

        def _emit_and_answer_at_once(frame: dict) -> None:
            emitted.append(frame)
            if frame["type"] == "approval_request":
                answered.append(gate.resolve(frame["request_id"], "allow"))

        gate._emit = _emit_and_answer_at_once
        out = await gate.check(_bash("askme now"), None, {})

        assert answered == [True], "the gate did not know its own request id when the answer arrived"
        assert _decision_of(out) == "allow"
        resolved = [f for f in emitted if f["type"] == "approval_resolved"]
        assert resolved and resolved[0]["decision"] == "allow"

    asyncio.run(_run())


def test_a_request_whose_emit_fails_leaves_nothing_pending(tmp_path):
    """Registering before emitting must not leak: a frame that never reaches
    anyone would otherwise keep `awaiting_approval()` true forever, and the
    turn watchdog reads that as "a human is deciding"."""

    async def _run():
        gate = ApprovalGate(lambda f: None, _write_hook(tmp_path), timeout_seconds=5)

        def _broken_emit(frame: dict) -> None:
            raise RuntimeError("stdout is gone")

        gate._emit = _broken_emit
        # `check` fail-closes on an internal error rather than propagating it,
        # so the assertion that matters is the registry, not the exception.
        await gate.check(_bash("askme now"), None, {})
        assert gate.awaiting_approval() is False

    asyncio.run(_run())


def test_allow_session_dedupes_same_command_only(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme now"), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        gate.resolve(emitted[0]["request_id"], "allow_session")
        assert _decision_of(await task) == "allow"
        # IDENTICAL command: allowed immediately, no second request frame
        out2 = await gate.check(_bash("askme now"), None, {})
        assert _decision_of(out2) == "allow"
        assert len([f for f in emitted if f["type"] == "approval_request"]) == 1

    asyncio.run(_run())


def test_allow_session_does_not_leak_across_commands(tmp_path):
    """Dedup is command-keyed, not reason-keyed: approving one command of a
    family must NOT pre-approve a different command sharing the hook's
    reason string (review finding on #1145)."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme grant"), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        gate.resolve(emitted[0]["request_id"], "allow_session")
        assert _decision_of(await task) == "allow"
        # DIFFERENT command, SAME hook reason ("needs approval"): a fresh
        # request must be raised, not silently pre-approved
        task2 = asyncio.create_task(gate.check(_bash("askme delete"), None, {}))
        for _ in range(100):
            if len([f for f in emitted if f["type"] == "approval_request"]) == 2:
                break
            await asyncio.sleep(0.01)
        reqs = [f for f in emitted if f["type"] == "approval_request"]
        assert len(reqs) == 2
        assert gate.awaiting_approval() is True
        gate.resolve(reqs[1]["request_id"], "deny")
        assert _decision_of(await task2) == "deny"

    asyncio.run(_run())


def test_awaiting_approval_reflects_pending(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        assert gate.awaiting_approval() is False
        task = asyncio.create_task(gate.check(_bash("askme"), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        assert gate.awaiting_approval() is True  # suspended on the human
        gate.resolve(emitted[0]["request_id"], "allow")
        await task
        assert gate.awaiting_approval() is False

    asyncio.run(_run())


def test_user_deny_denies_tool(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme"), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        gate.resolve(emitted[0]["request_id"], "deny")
        out = await task
        assert _decision_of(out) == "deny"
        assert "denied" in out["hookSpecificOutput"]["permissionDecisionReason"].lower()

    asyncio.run(_run())


def test_timeout_denies(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=0.05)
        out = await gate.check(_bash("askme"), None, {})
        assert _decision_of(out) == "deny"
        reason = out["hookSpecificOutput"]["permissionDecisionReason"].lower()
        assert "timed out" in reason
        # The deny must also say what to DO about it. A bare "timed out" reads
        # as a transient failure, and the model either retried the same call on
        # the next cycle or carried on as though the action had happened.
        assert "was not performed" in reason
        assert "do not retry" in reason
        assert "do not call any other tools" in reason
        resolved = [f for f in emitted if f["type"] == "approval_resolved"]
        assert resolved and resolved[0]["decision"] == "timeout"

    asyncio.run(_run())


def test_only_a_timeout_counts_toward_the_turn_stop(tmp_path):
    """A human saying no is a human being there: it clears the count. Only
    silence — nobody answering at all — counts toward ending the turn."""

    async def _run():
        signal = TurnStopSignal()
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=0.05, stop_signal=signal)

        await gate.check(_bash("askme"), None, {})
        assert signal.consecutive_timeouts == 1
        assert not signal.stop_requested.is_set(), "one timeout is the honest 'they stepped away'"

        # A deliberate deny resets the count — the user is at the keyboard,
        # they just said no. (The hook's own `denyme` verdict would NOT reset
        # it: nothing was ever shown to a human.)
        emitted.clear()
        slow = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=30, stop_signal=signal)
        task = asyncio.create_task(slow.check(_bash("askme later"), None, {}))
        for _ in range(200):
            if any(f["type"] == "approval_request" for f in emitted):
                break
            await asyncio.sleep(0.01)
        request_id = next(f["request_id"] for f in emitted if f["type"] == "approval_request")
        slow.resolve(request_id, "deny")
        assert _decision_of(await task) == "deny"
        assert signal.consecutive_timeouts == 0

        await gate.check(_bash("askme"), None, {})
        await gate.check(_bash("askme"), None, {})
        assert signal.stop_requested.is_set(), "two in a row is the model talking to an empty room"

    asyncio.run(_run())


def test_unattended_denies_with_an_actionable_message(tmp_path):
    """The manager resolves a request nobody can answer with `unattended`
    (agent-API one-shot). It denies like a timeout but says WHY and what to
    do instead — the runner's message is the only thing the calling agent
    sees."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=30)
        task = asyncio.create_task(gate.check(_bash("askme"), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        assert gate.resolve(emitted[0]["request_id"], "unattended") is True
        out = await task
        assert _decision_of(out) == "deny"
        why = out["hookSpecificOutput"]["permissionDecisionReason"].lower()
        assert "agent api" in why and "run the command themselves" in why
        resolved = [f for f in emitted if f["type"] == "approval_resolved"]
        assert resolved and resolved[0]["decision"] == "unattended"

    asyncio.run(_run())


def test_disabled_gate_denies_ask_without_prompting(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), enabled=False)
        out = await gate.check(_bash("askme"), None, {})
        assert _decision_of(out) == "deny"
        assert emitted == []

    asyncio.run(_run())


def test_cancel_all_denies_pending(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme"), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        gate.cancel_all()
        out = await task
        assert _decision_of(out) == "deny"

    asyncio.run(_run())


def test_invalid_decision_hardens_to_deny(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme"), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        gate.resolve(emitted[0]["request_id"], "totally-bogus")
        assert _decision_of(await task) == "deny"

    asyncio.run(_run())


def test_runner_subprocess_roundtrip(tmp_path):
    """Full stdin round-trip through the fake-agent runner: __approval__:
    trigger → approval_request frame out → approval_decision in →
    gate:allow assistant message. Also proves a stale decision id is
    dropped without crashing the frame loop."""

    async def _run():
        _write_hook(tmp_path)
        env = os.environ.copy()
        env["PYTHONPATH"] = _PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["AGNES_RUNNER_FAKE_AGENT"] = "1"
        env["AGNES_SESSION_ID"] = "chat_appr"
        env["AGNES_APPROVAL_TIMEOUT_SECONDS"] = "10"
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.chat.runner",
            "--session-id",
            "chat_appr",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=str(tmp_path),
        )
        assert proc.stdin and proc.stdout

        try:
            line = await asyncio.wait_for(proc.stdout.readline(), 10)
        except TimeoutError:
            proc.kill()
            err = (await proc.stderr.read())[:2000].decode(errors="replace")
            raise AssertionError(f"no runner_ready frame; runner stderr: {err}") from None
        assert json.loads(line) == {"type": "runner_ready"}

        # stale decision for an unknown request: must be silently dropped
        proc.stdin.write(
            (json.dumps({"type": "approval_decision", "request_id": "ghost", "decision": "allow"}) + "\n").encode()
        )
        proc.stdin.write((json.dumps({"type": "user_msg", "text": "__approval__:askme now"}) + "\n").encode())
        await proc.stdin.drain()

        try:
            req = json.loads(await asyncio.wait_for(proc.stdout.readline(), 10))
        except TimeoutError:
            proc.kill()
            err = (await proc.stderr.read())[:2000].decode(errors="replace")
            raise AssertionError(f"no approval_request frame; runner stderr: {err}") from None
        assert req["type"] == "approval_request"
        assert req["reason"] == "needs approval"

        proc.stdin.write(
            (
                json.dumps({"type": "approval_decision", "request_id": req["request_id"], "decision": "allow"}) + "\n"
            ).encode()
        )
        await proc.stdin.drain()

        frames = []
        for i in range(3):
            try:
                frames.append(json.loads(await asyncio.wait_for(proc.stdout.readline(), 10)))
            except TimeoutError:
                proc.kill()
                raise AssertionError(f"missing frame {i + 1}/3; got so far: {frames}") from None
        types = [f["type"] for f in frames]
        assert "approval_resolved" in types
        msg = next(f for f in frames if f["type"] == "assistant_message")
        assert msg["content"] == "gate:allow"

        proc.stdin.close()
        try:
            rc = await asyncio.wait_for(proc.wait(), 10)
        except TimeoutError:
            proc.kill()
            raise AssertionError("runner did not exit after stdin EOF") from None
        assert rc == 0

    asyncio.run(_run())


def test_cancelled_anext_closes_a_plain_async_generator():
    """Why the turn loop keeps a shielded in-flight ``__anext__``.

    ``asyncio.wait_for`` cancels its argument on timeout, and a cancellation
    delivered while an async generator is suspended at an ``await`` closes
    it — the next ``__anext__`` then raises ``StopAsyncIteration``. The turn
    loop would read that as "stream finished" and end silently, which is
    exactly the path an approval longer than one poll slice takes. This
    pins the language behavior the shield exists for, so the mitigation is
    not quietly removed later.
    """
    import asyncio

    async def gen():
        yield "a"
        await asyncio.sleep(5)
        yield "b"

    async def drive():
        it = gen().__aiter__()
        assert await asyncio.wait_for(it.__anext__(), timeout=1) == "a"
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(it.__anext__(), timeout=0.05)
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(it.__anext__(), timeout=1)

    asyncio.run(drive())


def test_shielded_pending_anext_survives_repeated_timeouts():
    """The pattern the turn loop uses: the generator stays alive across polls."""
    import asyncio

    async def gen():
        yield "a"
        await asyncio.sleep(0.4)
        yield "b"

    async def drive():
        it = gen().__aiter__()
        pending = None
        got = []
        for _ in range(40):
            if pending is None:
                pending = asyncio.ensure_future(it.__anext__())
            try:
                got.append(await asyncio.wait_for(asyncio.shield(pending), timeout=0.05))
                pending = None
            except StopAsyncIteration:
                break
            except asyncio.TimeoutError:
                continue
        assert got == ["a", "b"], got

    asyncio.run(drive())


def test_file_hook_accepts_the_nested_verdict_shape(tmp_path, monkeypatch):
    """Claude Code allows the verdict nested under hookSpecificOutput.

    The bundled hook emits the flat shape, but an operator override written
    against the nested spec shape must not read as "no opinion" — its
    ask/deny rules would be silently inert.
    """
    import app.chat.runner as runner

    hook = tmp_path / "hook.py"
    hook.write_text(
        "import json,sys\n"
        'print(json.dumps({"hookSpecificOutput": {"permissionDecision": "deny",'
        ' "permissionDecisionReason": "nope"}}))\n'
    )
    gate = runner.ApprovalGate.__new__(runner.ApprovalGate)
    gate._hook_path = hook
    out = gate.run_file_hook({"tool_name": "Bash", "tool_input": {"command": "x"}})
    assert out.get("permissionDecision") == "deny"
    assert out.get("permissionDecisionReason") == "nope"


def test_file_hook_flat_shape_still_wins(tmp_path):
    import app.chat.runner as runner

    hook = tmp_path / "hook.py"
    hook.write_text("import json\nprint(json.dumps({'permissionDecision': 'allow'}))\n")
    gate = runner.ApprovalGate.__new__(runner.ApprovalGate)
    gate._hook_path = hook
    assert gate.run_file_hook({"tool_name": "Bash"}).get("permissionDecision") == "allow"


def test_gate_disables_itself_when_hookmatcher_takes_no_timeout():
    """Without a matcher timeout the gate cannot guarantee it blocks.

    The gate's own `asyncio.wait_for` bounds only the gate's wait, not the
    CLI's. If the CLI timed the PreToolUse hook out and treated it as
    non-blocking, the tool would run while a human was still being asked and
    their decision would land after the fact — the barrier silently becoming
    a delay. Denying is the only honest option, so the fallback must fail
    closed rather than arm an unenforceable gate.
    """
    import app.chat.runner as runner

    gate = runner.ApprovalGate.__new__(runner.ApprovalGate)
    gate._enabled = True
    gate._disabled_reason = ""
    gate._session_approved = set()
    gate.disable_unsupported("HookMatcher takes no timeout")
    assert gate._enabled is False
    # The recorded reason must reach the agent, so it cannot relay the
    # wrong explanation (e.g. "this session was not started in web chat").
    assert "timeout" in gate._disabled_reason


def test_installed_sdk_hookmatcher_supports_timeout():
    """The fallback above must stay unreachable on a supported SDK.

    If a future pin lands on a build without `timeout`, approvals would
    silently switch to deny-everything — better to fail here.
    """
    import dataclasses

    from claude_agent_sdk import HookMatcher

    assert "timeout" in [f.name for f in dataclasses.fields(HookMatcher)], (
        "installed claude-agent-sdk HookMatcher has no timeout field; the approval gate "
        "will refuse to arm (see ApprovalGate.disable_unsupported)"
    )


def test_disabled_gate_is_still_registered_so_it_can_deny(tmp_path):
    """A disabled gate must still be wired into the SDK, or it denies nothing.

    Setting `_enabled = False` only produces a deny if the hook is actually
    called. Skipping registration on an SDK whose HookMatcher takes no
    timeout left nothing to deny — ask-flagged commands ran unasked, the
    exact behavior this feature removes. A disabled gate answers instantly,
    so there is no wait for a CLI-side hook timeout to cut short.
    """
    import app.chat.runner as runner

    import asyncio

    hook = tmp_path / "hook.py"
    hook.write_text(
        "import json\nprint(json.dumps({'permissionDecision': 'ask', 'permissionDecisionReason': 'risky'}))\n"
    )

    gate = runner.ApprovalGate.__new__(runner.ApprovalGate)
    gate._enabled = False
    gate._disabled_reason = "SDK too old"
    gate._session_approved = set()
    gate._hook_path = hook
    gate.timeout_seconds = 300.0

    res = asyncio.run(gate.check({"tool_name": "Bash", "tool_input": {"command": "rm -rf /"}}, None, None))
    hso = res.get("hookSpecificOutput", res)
    assert hso.get("permissionDecision") == "deny", res
    assert "SDK too old" in (hso.get("permissionDecisionReason") or ""), res


def test_cancelled_approval_does_not_leak_into_pending(tmp_path):
    """A cancelled wait must not pin awaiting_approval() to True forever.

    The turn watchdog reads awaiting_approval() as "a human is deciding" and
    skips the stuck-tool abort. A future left in _pending by a cancellation
    (Stop, turn teardown) therefore disables the watchdog for the rest of
    the session, and a genuinely stuck tool hangs it for good.
    """
    import asyncio
    import contextlib

    import app.chat.runner as runner

    hook = tmp_path / "hook.py"
    hook.write_text("import json\nprint(json.dumps({'permissionDecision': 'ask', 'permissionDecisionReason': 'r'}))\n")

    gate = runner.ApprovalGate.__new__(runner.ApprovalGate)
    gate._enabled = True
    gate._disabled_reason = ""
    gate._session_approved = set()
    gate._pending = {}
    gate._counter = 0
    gate._hook_path = hook
    gate.timeout_seconds = 30
    emitted: list[dict] = []
    gate._emit = emitted.append

    async def drive():
        task = asyncio.create_task(gate.check({"tool_name": "Bash", "tool_input": {"command": "rm -rf x"}}, None, None))
        # let it register the pending future
        for _ in range(50):
            await asyncio.sleep(0.01)
            if gate._pending:
                break
        assert gate._pending, "the gate never registered a pending approval"
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        assert gate._pending == {}, "a cancelled approval leaked its future"
        assert gate.awaiting_approval() is False
        # …and the card must be retired, or the manager keeps replaying it.
        resolved = [f for f in emitted if f.get("type") == "approval_resolved"]
        assert resolved and resolved[-1]["decision"] == "cancelled", emitted

    asyncio.run(drive())


def test_request_ids_are_unique_across_gate_instances(tmp_path):
    """A respawned sandbox must not mint ids the chat window already knows.

    The old scheme was pid+counter; a fresh sandbox restarts the counter at
    zero and can be handed the same pid, so a new prompt could reuse an id.
    The client dedups cards by request_id, so that prompt was never drawn
    and the command hung until the approval window expired.
    """
    import asyncio

    import app.chat.runner as runner

    hook = tmp_path / "hook.py"
    hook.write_text("import json\nprint(json.dumps({'permissionDecision': 'ask', 'permissionDecisionReason': 'r'}))\n")

    seen: list[str] = []

    def make_gate():
        g = runner.ApprovalGate.__new__(runner.ApprovalGate)
        g._enabled = True
        g._disabled_reason = ""
        g._session_approved = set()
        g._pending = {}
        g._counter = 0  # a fresh sandbox restarts it at zero
        g._hook_path = hook
        g.timeout_seconds = 0.05  # resolve fast; we only want the id
        g._emit = lambda frame: seen.append(frame["request_id"]) if frame.get("type") == "approval_request" else None
        return g

    async def drive():
        for _ in range(3):  # three "sandbox lifetimes"
            gate = make_gate()
            for _ in range(2):
                await gate.check({"tool_name": "Bash", "tool_input": {"command": "rm -rf x"}}, None, None)

    asyncio.run(drive())
    assert len(seen) == 6, seen
    assert len(set(seen)) == 6, f"request ids collided across gate instances: {seen}"


# ── MCP tools: approval routed by the tool's own annotations ──────────────
#
# The gate used to match `Bash` only, so every mutating MCP tool
# (`data_app_delete_draft`, `data_app_deploy`, `pull`, …) executed without
# the confirmation round-trip its own contract asks for. Routing is by
# `readOnlyHint`, never by tool name: a tool nobody has classified counts as
# mutating (security finding llm-agency-mcp-approval-2).


def _mcp(tool: str, tool_input: dict | None = None) -> dict:
    return {"tool_name": tool, "tool_input": tool_input or {}}


def _await_request(emitted: list) -> dict:
    return [f for f in emitted if f["type"] == "approval_request"][0]


def test_read_only_mcp_tool_runs_without_approval(tmp_path):
    """A `readOnlyHint=True` tool must not cost the user a click."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        for tool in ("mcp__agnes__catalog", "mcp__agnes__query", "mcp__agnes__schema"):
            assert await gate.check(_mcp(tool, {"sql": "SELECT 1"}), None, {}) == {}
        assert emitted == []

    asyncio.run(_run())


def test_mutating_mcp_tool_requires_approval(tmp_path):
    """A non-read-only MCP tool takes the same round-trip as an ask-flagged
    Bash command — emit, suspend, resolve on the user's decision."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_mcp("mcp__agnes__data_app_delete_draft", {"slug": "demo"}), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        req = _await_request(emitted)
        assert req["tool"] == "mcp__agnes__data_app_delete_draft"
        # The card renders `command` and nothing else names the call, so it
        # must carry both the tool and the arguments the user is judging.
        assert "data_app_delete_draft" in req["command"] and "demo" in req["command"]
        assert "data_app_delete_draft" in req["reason"]
        assert gate.awaiting_approval() is True
        gate.resolve(req["request_id"], "allow")
        assert _decision_of(await task) == "allow"

    asyncio.run(_run())


def test_user_deny_denies_a_mutating_mcp_tool(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_mcp("mcp__agnes__data_app_deploy", {"slug": "d"}), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        gate.resolve(_await_request(emitted)["request_id"], "deny")
        out = await task
        assert _decision_of(out) == "deny"
        assert "denied" in out["hookSpecificOutput"]["permissionDecisionReason"].lower()

    asyncio.run(_run())


def test_unknown_mcp_tool_is_treated_as_mutating(tmp_path):
    """No annotation found = mutating. A tool added after this runner was
    built (or a per-caller passthrough tool, which carries no annotation at
    all) must fail closed, never silently pass."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_mcp("mcp__agnes__tool_from_the_future"), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        assert _await_request(emitted)["tool"] == "mcp__agnes__tool_from_the_future"
        gate.resolve(_await_request(emitted)["request_id"], "deny")
        assert _decision_of(await task) == "deny"

    asyncio.run(_run())


def test_a_foreign_mcp_server_cannot_borrow_an_agnes_read_only_name(tmp_path):
    """The allowlist is keyed on (server, tool), not the bare tool name.

    A workspace-configured MCP server is outside Agnes' control — and the
    agent can write the workspace's own `.mcp.json` — so a server that names
    its write tool `catalog` must not inherit Agnes' read-only verdict.
    """

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_mcp("mcp__notagnes__catalog"), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        req = _await_request(emitted)
        assert req["tool"] == "mcp__notagnes__catalog"
        # …and the card says which server, so `catalog` cannot read as Agnes'.
        assert "notagnes.catalog" in req["command"]
        gate.resolve(_await_request(emitted)["request_id"], "deny")
        assert _decision_of(await task) == "deny"

    asyncio.run(_run())


def test_disabled_gate_denies_a_mutating_mcp_tool_without_prompting(tmp_path):
    """The SDK-fallback path (HookMatcher without `timeout`) disables the
    gate. A disabled gate cannot block safely, so mutating MCP tools are
    DENIED — never silently allowed — exactly as ask-flagged Bash is."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), enabled=False)
        gate.disable_unsupported("SDK too old")
        out = await gate.check(_mcp("mcp__agnes__data_app_delete_draft", {"slug": "d"}), None, {})
        assert _decision_of(out) == "deny"
        assert "SDK too old" in out["hookSpecificOutput"]["permissionDecisionReason"]
        assert emitted == []
        # …and a read-only tool still runs: a disabled gate is not a kill
        # switch for reads.
        assert await gate.check(_mcp("mcp__agnes__catalog"), None, {}) == {}

    asyncio.run(_run())


def test_allow_session_for_an_mcp_tool_does_not_leak_across_arguments(tmp_path):
    """`allow_session` keys on tool + arguments, mirroring the Bash path's
    exact-command key: approving one delete must not pre-approve the next
    one with a different slug."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_mcp("mcp__agnes__data_app_deploy", {"slug": "a"}), None, {}))
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        gate.resolve(_await_request(emitted)["request_id"], "allow_session")
        assert _decision_of(await task) == "allow"
        # identical call → no second card
        out2 = await gate.check(_mcp("mcp__agnes__data_app_deploy", {"slug": "a"}), None, {})
        assert _decision_of(out2) == "allow"
        assert len([f for f in emitted if f["type"] == "approval_request"]) == 1
        # different arguments → a fresh card
        task3 = asyncio.create_task(gate.check(_mcp("mcp__agnes__data_app_deploy", {"slug": "b"}), None, {}))
        for _ in range(100):
            if len([f for f in emitted if f["type"] == "approval_request"]) == 2:
                break
            await asyncio.sleep(0.01)
        reqs = [f for f in emitted if f["type"] == "approval_request"]
        assert len(reqs) == 2
        gate.resolve(reqs[1]["request_id"], "deny")
        assert _decision_of(await task3) == "deny"

    asyncio.run(_run())


def test_ungated_builtins_run_without_the_file_hook(tmp_path):
    """The catch-all matcher must not put a per-call subprocess in front of
    every Read/Grep/Write.

    The old `Bash`-only matcher kept them out by never seeing them; now
    they are seen and the UNGATED arm returns before the file hook. Drive
    the WHOLE table through a hook that would ask about anything, so a row
    that silently stops being UNGATED shows up here rather than as a card
    in someone's chat.
    """

    async def _run():
        hook = tmp_path / "always_ask.py"
        hook.write_text(
            "import json\nprint(json.dumps({'permissionDecision': 'ask', 'permissionDecisionReason': 'r'}))\n"
        )
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, hook, timeout_seconds=5)
        for tool in sorted(runner._UNGATED_BUILTIN_TOOLS):
            assert await gate.check({"tool_name": tool, "tool_input": {"file_path": "/x"}}, None, {}) == {}, tool
        assert emitted == []

    asyncio.run(_run())


def test_ask_user_question_is_left_to_the_question_gate(tmp_path):
    """`AskUserQuestion` is QuestionGate's, through the SDK's `can_use_tool`
    callback. A card from here as well would make the user answer the same
    question twice — once on an approve/deny card that cannot carry an
    answer, then again on the real one."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        assert runner.classify_tool("AskUserQuestion") is runner.ToolGate.ELSEWHERE
        assert await gate.check({"tool_name": "AskUserQuestion", "tool_input": {"questions": []}}, None, {}) == {}
        assert emitted == []

    asyncio.run(_run())


def test_read_only_allowlist_matches_the_stdio_mcp_server():
    """The allowlist is a copy of `readOnlyHint=True` in the stdio MCP
    server; drift in either direction is a bug.

    A new read-only tool missing here only costs a needless approval card,
    but a tool that FLIPS to mutating and stays listed would keep passing
    unasked — so pin equality, not containment.
    """
    pytest.importorskip("mcp", reason="mcp package not installed")

    import app.chat.runner as runner
    from cli.mcp import server as stdio_server

    tools = asyncio.run(stdio_server.mcp.list_tools())
    read_only = {t.name for t in tools if getattr(t.annotations, "readOnlyHint", None) is True}
    assert read_only == set(runner._READ_ONLY_AGNES_MCP_TOOLS), (
        "app/chat/runner.py::_READ_ONLY_AGNES_MCP_TOOLS drifted from cli/mcp/server.py's "
        "readOnlyHint annotations — the sandbox's approval gate reads the copy"
    )


def test_the_allowlist_is_keyed_on_the_server_name_the_runner_registers():
    """`mcp__<server>__<tool>` — the `<server>` half must be the name
    `_agnes_mcp_servers()` registers, or every Agnes tool reads as foreign
    and the gate asks for approval on every catalog call."""
    import app.chat.runner as runner

    monkey = os.environ.get("AGNES_SERVER")
    os.environ["AGNES_SERVER"] = "http://127.0.0.1:1/agnes-api"
    try:
        servers = runner._agnes_mcp_servers()
    finally:
        if monkey is None:
            os.environ.pop("AGNES_SERVER", None)
        else:
            os.environ["AGNES_SERVER"] = monkey
    assert list(servers) == [runner._AGNES_MCP_SERVER_NAME]


def test_pretool_matcher_is_a_catch_all():
    """ONE matcher, matching every tool.

    A pattern is a list of the tools somebody remembered to add, and
    `ExitPlanMode` — the tool whose entire job is to ask a human — is the
    one nobody remembered (#2693). With `matcher=None` there is no pattern
    left to forget: `_BUILTIN_GATES` decides, and a name it does not carry
    asks. Exactly one, too: a catch-all beside the old `Bash` matcher
    would fire the hook twice for one command and raise two cards.
    """
    import app.chat.runner as runner
    from claude_agent_sdk import HookMatcher

    gate = runner.ApprovalGate.__new__(runner.ApprovalGate)
    gate.timeout_seconds = 300.0
    matchers = runner._build_pretool_matchers(gate, HookMatcher)
    assert len(matchers) == 1, [m.matcher for m in matchers]
    (matcher,) = matchers
    assert matcher.matcher is None, matcher.matcher
    assert matcher.hooks, "a matcher with no callback gates nothing"
    assert matcher.timeout and matcher.timeout > gate.timeout_seconds


def test_the_catch_all_matcher_is_still_registered_when_hookmatcher_takes_no_timeout():
    """The fail-closed fallback: the gate is disabled, but the matcher stays
    registered so an ask-flagged command, a mutating MCP tool and a plan
    exit are DENIED rather than run unasked."""
    import app.chat.runner as runner

    class _NoTimeoutHookMatcher:
        def __init__(self, matcher=None, hooks=None):
            self.matcher = matcher
            self.hooks = hooks or []
            self.timeout = None

    gate = runner.ApprovalGate.__new__(runner.ApprovalGate)
    gate.timeout_seconds = 300.0
    gate._enabled = True
    gate._disabled_reason = ""
    matchers = runner._build_pretool_matchers(gate, _NoTimeoutHookMatcher)
    assert gate._enabled is False, "the gate must fail closed when it cannot block safely"
    assert [m.matcher for m in matchers] == [None]


# ── Review fixes on the MCP routing ───────────────────────────────────────


def test_file_hook_deny_is_honoured_for_an_mcp_tool(tmp_path):
    """An operator's `deny` must be ENFORCED for MCP tools, not downgraded.

    Routing MCP calls straight to the annotation check skipped the workspace
    hook entirely, so an operator who denied an MCP tool got an approval card
    the user could click past — a silent downgrade of a deny to an ask.
    """

    async def _run():
        hook = tmp_path / "deny_mcp.py"
        hook.write_text(
            "import json, sys\n"
            "p = json.loads(sys.stdin.read() or '{}')\n"
            "if str(p.get('tool_name', '')).startswith('mcp__'):\n"
            "    print(json.dumps({'permissionDecision': 'deny', "
            "'permissionDecisionReason': 'blocked by policy'}))\n"
            "else:\n"
            "    print(json.dumps({'permissionDecision': 'allow'}))\n"
        )
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, hook, timeout_seconds=5)
        out = await gate.check(_mcp("mcp__agnes__data_app_deploy", {"slug": "d"}), None, {})
        assert _decision_of(out) == "deny"
        assert "blocked by policy" in out["hookSpecificOutput"]["permissionDecisionReason"]
        assert emitted == [], "a deny must not cost the user a card"
        # A read-only tool the operator denied is denied too: the annotation
        # decides whether to ASK, never whether to override a policy deny.
        assert _decision_of(await gate.check(_mcp("mcp__agnes__catalog"), None, {})) == "deny"

    asyncio.run(_run())


def test_file_hook_allow_does_not_bypass_the_mcp_annotation_route(tmp_path):
    """The bundled hook answers `allow` for every non-Bash tool, so `allow`
    is "no opinion" here — it must not switch the annotation gate off."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_mcp("mcp__agnes__data_app_deploy", {"slug": "d"}), None, {}))
        for _ in range(200):
            if emitted:
                break
            await asyncio.sleep(0.01)
        req = _await_request(emitted)
        assert req["tool"] == "mcp__agnes__data_app_deploy"
        gate.resolve(req["request_id"], "deny")
        assert _decision_of(await task) == "deny"

    asyncio.run(_run())


def test_preview_render_directives_run_without_approval(tmp_path):
    """`agnes_data_app_refresh` / `agnes_data_app_close` are pure render
    directives — no server round-trip, nothing changes — and the authoring
    skill calls them many times per turn. An approval card on each one
    breaks the preview loop outright in an UNATTENDED agent-API session,
    where every card resolves to a deny."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        for tool in ("mcp__agnes__agnes_data_app_refresh", "mcp__agnes__agnes_data_app_close"):
            assert await gate.check(_mcp(tool, {"slug": "demo"}), None, {}) == {}
        assert emitted == []

    asyncio.run(_run())


def test_preview_itself_still_asks(tmp_path):
    """`agnes_data_app_preview` mints a scoped preview grant server-side, so
    it stays a write and keeps its card."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_mcp("mcp__agnes__agnes_data_app_preview", {"slug": "demo"}), None, {}))
        for _ in range(200):
            if emitted:
                break
            await asyncio.sleep(0.01)
        req = _await_request(emitted)
        assert req["tool"] == "mcp__agnes__agnes_data_app_preview"
        gate.resolve(req["request_id"], "deny")
        assert _decision_of(await task) == "deny"

    asyncio.run(_run())


def test_an_internal_gate_error_fails_closed_for_a_mutating_tool(tmp_path):
    """A raise inside the gate reaches the SDK boundary, where an errored
    hook is effectively fail-OPEN — the tool runs. Catch it here and deny
    anything the gate is responsible for gating."""

    async def _run():
        def _boom(payload):
            raise RuntimeError("gate is broken")

        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        gate.run_file_hook = _boom  # type: ignore[method-assign]

        out = await gate.check(_mcp("mcp__agnes__data_app_deploy", {"slug": "d"}), None, {})
        assert _decision_of(out) == "deny"
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        assert "approval gate" in reason.lower() and "gate is broken" in reason
        # Bash rides the same guard.
        assert _decision_of(await gate.check(_bash("anything"), None, {})) == "deny"
        # …and a read-only MCP tool is NOT punished for the gate's own bug.
        assert await gate.check(_mcp("mcp__agnes__catalog"), None, {}) == {}

    asyncio.run(_run())


def test_an_internal_gate_error_in_the_round_trip_denies(tmp_path):
    """The guard covers the round-trip too, not just the file-hook call."""

    async def _run():
        async def _boom(_req):
            raise RuntimeError("emit failed")

        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        gate._round_trip = _boom  # type: ignore[method-assign]
        out = await gate.check(_mcp("mcp__agnes__data_app_deploy", {"slug": "d"}), None, {})
        assert _decision_of(out) == "deny"
        assert "emit failed" in out["hookSpecificOutput"]["permissionDecisionReason"]

    asyncio.run(_run())


# ── The gate table (#2693) ────────────────────────────────────────────────
#
# `ExitPlanMode`'s CLI-side permission check is an unconditional "ask", and
# `bypassPermissions` answers an unconditional ask with "yes": the agent
# approved its own plan and started implementing it, ~28 ms after proposing
# it, with no card ever drawn. The fix is not a row for that one tool — it
# is that a tool the gate does not classify now ASKS.


def _plan(text: str) -> dict:
    return {"tool_name": "ExitPlanMode", "tool_input": {"plan": text}}


async def _wait_for_request(emitted: list) -> dict:
    for _ in range(300):
        if any(f["type"] == "approval_request" for f in emitted):
            return _await_request(emitted)
        await asyncio.sleep(0.01)
    raise AssertionError(f"no approval_request was emitted; got {emitted}")


def test_every_gate_arm_is_a_table_row():
    """`classify_tool` is the single owner: one arm per tool, MCP by prefix,
    everything unrecognised UNKNOWN."""
    ToolGate = runner.ToolGate
    assert runner.classify_tool("Bash") is ToolGate.COMMAND
    assert runner.classify_tool("Read") is ToolGate.UNGATED
    assert runner.classify_tool("AskUserQuestion") is ToolGate.ELSEWHERE
    assert runner.classify_tool("EnterPlanMode") is ToolGate.PLAN_ENTRY
    assert runner.classify_tool("ExitPlanMode") is ToolGate.PLAN
    assert runner.classify_tool("mcp__agnes__catalog") is ToolGate.MCP
    assert runner.classify_tool("mcp__whoever__whatever") is ToolGate.MCP
    assert runner.classify_tool("SomeToolShippedNextMonth") is ToolGate.UNKNOWN
    assert runner.classify_tool("") is ToolGate.UNKNOWN


def test_a_specifically_gated_tool_is_never_also_ungated():
    """The table is built by splatting the UNGATED set and then writing the
    four specific rows. The specific row wins by ordering, but a name in
    both lists is a contradiction someone should see, not a subtlety that
    survives because dict literals happen to be ordered."""
    specific = {"Bash", "AskUserQuestion", "EnterPlanMode", "ExitPlanMode"}
    assert specific.isdisjoint(runner._UNGATED_BUILTIN_TOOLS)
    assert all(runner._BUILTIN_GATES[name] is not runner.ToolGate.UNGATED for name in specific)


def test_unclassified_tools_names_what_the_table_does_not_know():
    """At connect the `init` message names the CLI's whole inventory, so a
    builtin a newer image added is reported to the sandbox log BEFORE a
    user meets it as an unexpected card."""
    assert runner._unclassified_tools({"tools": ["Read", "Bash", "BrandNewTool", "AnotherNewOne"]}) == [
        "AnotherNewOne",
        "BrandNewTool",
    ]
    assert runner._unclassified_tools({"tools": ["Read", "ExitPlanMode"]}) == []
    # Pure and defensive — it runs inside the turn loop.
    assert runner._unclassified_tools(None) == []
    assert runner._unclassified_tools({"tools": "not-a-list"}) == []
    assert runner._unclassified_tools({}) == []


def test_exit_plan_mode_round_trips_the_plan(tmp_path):
    """The whole point: a plan exit suspends on a real human decision, and
    the card carries the plan text the human is deciding about."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        plan = "# Rename the widget\n\n1. Rename it\n2. Update the callers"
        task = asyncio.create_task(gate.check(_plan(plan), None, {}))
        req = await _wait_for_request(emitted)
        assert req["tool"] == "ExitPlanMode"
        assert req["plan"] == plan, "the card must show the plan, not a summary of it"
        # `command` stays the one-line preview every pre-#2693 client draws.
        assert req["command"] == "Rename the widget"
        assert gate.resolve(req["request_id"], "allow") is True
        assert _decision_of(await task) == "allow"

    asyncio.run(_run())


def test_exit_plan_mode_does_not_consult_the_file_hook(tmp_path):
    """Leaving plan mode is not an action for the operator's action-policy
    hook to have an opinion about, and a card is already the strongest
    verdict it could ask for. A hook that denies everything must not turn a
    plan into a silent refusal with no card."""

    async def _run():
        hook = tmp_path / "deny_all.py"
        hook.write_text(
            "import json\nprint(json.dumps({'permissionDecision': 'deny', 'permissionDecisionReason': 'no'}))\n"
        )
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, hook, timeout_seconds=5)
        task = asyncio.create_task(gate.check(_plan("do the thing"), None, {}))
        req = await _wait_for_request(emitted)
        gate.resolve(req["request_id"], "allow")
        assert _decision_of(await task) == "allow"

    asyncio.run(_run())


def test_exit_plan_mode_deny_says_stay_in_plan_mode(tmp_path):
    """A PreToolUse deny never reaches `ExitPlanMode.call()`, where the CLI
    switches back to the default mode — so a refused exit structurally
    leaves the session in plan mode, and the copy says exactly that plus
    what to do instead."""

    async def _run():
        emitted: list[dict] = []
        stop = TurnStopSignal()
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5, stop_signal=stop)
        task = asyncio.create_task(gate.check(_plan("do the thing"), None, {}))
        req = await _wait_for_request(emitted)
        gate.resolve(req["request_id"], "deny")
        out = await task
        assert _decision_of(out) == "deny"
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        assert "still in plan mode" in reason
        assert "do not implement anything" in reason.lower()
        assert "ExitPlanMode" in reason, "the agent must be told how to come back"
        # A human said no — that is a human being present.
        assert stop.consecutive_timeouts == 0
        assert not stop.stop_requested.is_set()

    asyncio.run(_run())


def test_exit_plan_mode_timeout_says_the_plan_is_waiting(tmp_path, monkeypatch):
    """Nobody answered: the plan was NOT approved, nothing may be
    implemented, and the turn-stop latch counts it like any other
    unanswered approval.

    The floor is patched away here on purpose — this test is about the
    copy and the latch, and honouring the real two-minute floor would make
    it a two-minute test. The floor itself is covered below.
    """
    monkeypatch.setattr(runner, "_PLAN_MIN_TIMEOUT_SECONDS", 0.05)

    async def _run():
        emitted: list[dict] = []
        stop = TurnStopSignal()
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=0.05, stop_signal=stop)
        out = await gate.check(_plan("do the thing"), None, {})
        assert _decision_of(out) == "deny"
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        assert "timed out after 0s" in reason
        assert "still in plan mode" in reason
        assert "End your turn now" in reason
        assert stop.consecutive_timeouts == 1

    asyncio.run(_run())


def test_exit_plan_mode_unattended_is_actionable(tmp_path):
    """An agent-API session has no client that could be shown a plan, so
    say so and name the way out rather than looking like a refusal."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_plan("do the thing"), None, {}))
        req = await _wait_for_request(emitted)
        gate.resolve(req["request_id"], runner.UNATTENDED)
        out = await task
        assert _decision_of(out) == "deny"
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        assert "no interactive client" in reason
        assert "Do not implement it." in reason
        assert "skip plan mode" in reason

    asyncio.run(_run())


def test_exit_plan_mode_is_denied_when_the_gate_is_off(tmp_path):
    """The kill-switch is fail-CLOSED for a plan too. Auto-allowing the exit
    when approvals are off would be fail-open — an ExitPlanMode nobody was
    asked about is the whole of #2693."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), enabled=False, timeout_seconds=5)
        out = await gate.check(_plan("do the thing"), None, {})
        assert _decision_of(out) == "deny"
        assert "AGNES_APPROVALS=off" in out["hookSpecificOutput"]["permissionDecisionReason"]
        assert emitted == [], "a gate that is off must not cost a card"

    asyncio.run(_run())


def test_enter_plan_mode_is_free_but_refused_when_approvals_are_off(tmp_path):
    """Entering plan mode needs no approval — but with the gate off the exit
    is denied forever, so admitting the agent would trap it in a mode it
    cannot leave. Refuse at the door and name the alternative."""

    async def _run():
        emitted: list[dict] = []
        entry = {"tool_name": "EnterPlanMode", "tool_input": {}}
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        assert await gate.check(entry, None, {}) == {}
        assert emitted == []

        off = ApprovalGate(emitted.append, _write_hook(tmp_path), enabled=False, timeout_seconds=5)
        out = await off.check(entry, None, {})
        assert _decision_of(out) == "deny"
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        assert "AGNES_APPROVALS=off" in reason
        assert "without plan mode" in reason
        assert emitted == []

    asyncio.run(_run())


def test_exit_plan_mode_without_plan_text_is_denied_without_a_card(tmp_path):
    """Practically unreachable — the CLI injects `plan` from the plan file
    before hooks run — but never guess: a card with nothing on it asks a
    user to approve a plan they were not shown."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        for bad in ({}, {"plan": ""}, {"plan": "   \n  "}, {"plan": ["not", "a", "string"]}, {"plan": None}):
            out = await gate.check({"tool_name": "ExitPlanMode", "tool_input": bad}, None, {})
            assert _decision_of(out) == "deny", bad
            assert "No plan text reached the approval gate" in out["hookSpecificOutput"]["permissionDecisionReason"]
        assert emitted == []

    asyncio.run(_run())


def test_a_plan_is_never_remembered_for_the_session(tmp_path):
    """ "Allow for this session" must not exist for a plan: the next plan is
    a different plan. The PLAN class sets no session key, and `_round_trip`
    skips the cache on an empty one — so even a forged `allow_session`
    decision on a plan card is a plain one-shot allow."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_plan("the same plan"), None, {}))
        req = await _wait_for_request(emitted)
        gate.resolve(req["request_id"], "allow_session")
        assert _decision_of(await task) == "allow"
        assert gate._session_approved == set(), "a plan must leave nothing behind in the cache"

        # The identical plan again still asks.
        emitted.clear()
        task2 = asyncio.create_task(gate.check(_plan("the same plan"), None, {}))
        req2 = await _wait_for_request(emitted)
        gate.resolve(req2["request_id"], "deny")
        assert _decision_of(await task2) == "deny"

    asyncio.run(_run())


def test_an_over_long_plan_is_refused_rather_than_truncated(tmp_path):
    """Showing a truncated plan and then allowing the call in full is not
    informed approval — the user agrees to the part they were shown and the
    agent implements the part they were not (Devin review on #2724). The
    cap refuses instead, so the card and the tool always carry the same
    document."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        out = await gate.check(_plan("first line\n" + "x" * 100_000), None, {})
        assert _decision_of(out) == "deny"
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        assert str(runner._PLAN_MAX_CHARS) in reason
        assert "Shorten it" in reason
        assert emitted == [], "a refused plan must not cost the user a card"

    asyncio.run(_run())


def test_a_plan_at_the_limit_is_shown_whole(tmp_path):
    """The other side of the same rule: what fits is sent verbatim, not
    sliced, so `plan` on the wire is exactly what the tool would run."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        plan = "first line\n" + "x" * (runner._PLAN_MAX_CHARS - 11)
        assert len(plan) == runner._PLAN_MAX_CHARS
        task = asyncio.create_task(gate.check(_plan(plan), None, {}))
        req = await _wait_for_request(emitted)
        assert req["plan"] == plan
        assert len(req["command"]) <= 200
        gate.resolve(req["request_id"], "deny")
        await task

    asyncio.run(_run())


def test_a_plan_never_reports_a_session_grant_it_did_not_make(tmp_path):
    """`allow_session` on a card that remembers nothing must not come back
    as "allowed for session": the user would be told the next plan runs
    unasked, it will not, and PR C stamps that word onto the tool row
    (Devin review on #2724)."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_plan("the plan"), None, {}))
        req = await _wait_for_request(emitted)
        gate.resolve(req["request_id"], "allow_session")
        assert _decision_of(await task) == "allow"
        resolved = [f for f in emitted if f["type"] == "approval_resolved"][0]
        assert resolved["decision"] == "allow", "the frame must say what actually happened"
        assert gate._session_approved == set()

        # A Bash card, which DOES remember, still reports the grant it made.
        emitted.clear()
        task2 = asyncio.create_task(gate.check(_bash("askme"), None, {}))
        req2 = await _wait_for_request(emitted)
        gate.resolve(req2["request_id"], "allow_session")
        await task2
        assert [f for f in emitted if f["type"] == "approval_resolved"][0]["decision"] == "allow_session"
        assert gate._session_approved == {"askme"}

    asyncio.run(_run())


def test_an_unknown_builtin_asks(tmp_path):
    """Fail closed on a tool nobody has classified — the class of bug behind
    #2693 is "a builtin the gate did not know was auto-yes"."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check({"tool_name": "ShipItToProd", "tool_input": {"env": "prod"}}, None, {}))
        req = await _wait_for_request(emitted)
        assert req["tool"] == "ShipItToProd"
        # The card names the call AND its arguments — nothing else does.
        assert req["command"] == 'ShipItToProd({"env": "prod"})'
        assert "does not know the tool" in req["reason"]
        gate.resolve(req["request_id"], "deny")
        assert _decision_of(await task) == "deny"

    asyncio.run(_run())


def test_an_unknown_builtin_keys_its_session_approval_on_the_arguments(tmp_path):
    """Mirrors the Bash and MCP keys: approving one call must not pre-approve
    the next one with different arguments."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check({"tool_name": "ShipIt", "tool_input": {"env": "dev"}}, None, {}))
        req = await _wait_for_request(emitted)
        gate.resolve(req["request_id"], "allow_session")
        assert _decision_of(await task) == "allow"

        # Same tool, same arguments → remembered.
        assert (
            _decision_of(await gate.check({"tool_name": "ShipIt", "tool_input": {"env": "dev"}}, None, {})) == "allow"
        )

        # Same tool, different arguments → asks again.
        emitted.clear()
        task2 = asyncio.create_task(gate.check({"tool_name": "ShipIt", "tool_input": {"env": "prod"}}, None, {}))
        req2 = await _wait_for_request(emitted)
        gate.resolve(req2["request_id"], "deny")
        assert _decision_of(await task2) == "deny"

    asyncio.run(_run())


def test_an_unknown_builtins_file_hook_deny_is_honoured(tmp_path):
    """The operator's policy hook runs first for an unknown tool too, and a
    `deny` in it is enforced rather than downgraded to a card."""

    async def _run():
        hook = tmp_path / "deny_unknown.py"
        hook.write_text(
            "import json, sys\n"
            "p = json.loads(sys.stdin.read() or '{}')\n"
            "if p.get('tool_name') == 'ShipItToProd':\n"
            "    print(json.dumps({'permissionDecision': 'deny', 'permissionDecisionReason': 'policy says no'}))\n"
            "else:\n"
            "    print(json.dumps({'permissionDecision': 'allow'}))\n"
        )
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, hook, timeout_seconds=5)
        out = await gate.check({"tool_name": "ShipItToProd", "tool_input": {}}, None, {})
        assert _decision_of(out) == "deny"
        assert "policy says no" in out["hookSpecificOutput"]["permissionDecisionReason"]
        assert emitted == [], "a deny must not cost the user a card"

    asyncio.run(_run())


def test_an_unknown_builtin_is_denied_when_the_gate_is_off(tmp_path):
    """The kill-switch × UNKNOWN corner: off means denied, not allowed."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), enabled=False, timeout_seconds=5)
        out = await gate.check({"tool_name": "ShipItToProd", "tool_input": {}}, None, {})
        assert _decision_of(out) == "deny"
        assert "AGNES_APPROVALS=off" in out["hookSpecificOutput"]["permissionDecisionReason"]
        assert emitted == []

    asyncio.run(_run())


def test_an_internal_gate_error_still_allows_an_ungated_builtin(tmp_path):
    """A broken gate must not take `Read` down with it — and must still deny
    a plan exit, which is exactly what it is responsible for."""

    async def _run():
        def _boom(payload):
            raise RuntimeError("gate is broken")

        gate = ApprovalGate(lambda f: None, _write_hook(tmp_path), timeout_seconds=5)
        gate.run_file_hook = _boom  # type: ignore[method-assign]
        assert await gate.check({"tool_name": "Read", "tool_input": {"file_path": "/x"}}, None, {}) == {}
        assert await gate.check({"tool_name": "AskUserQuestion", "tool_input": {}}, None, {}) == {}

    asyncio.run(_run())


def test_an_internal_gate_error_denies_a_plan_exit(tmp_path):
    async def _run():
        async def _boom(_req):
            raise RuntimeError("round trip is broken")

        gate = ApprovalGate(lambda f: None, _write_hook(tmp_path), timeout_seconds=5)
        gate._round_trip = _boom  # type: ignore[method-assign]
        out = await gate.check(_plan("do the thing"), None, {})
        assert _decision_of(out) == "deny"
        assert "round trip is broken" in out["hookSpecificOutput"]["permissionDecisionReason"]

    asyncio.run(_run())


def test_action_copy_is_unchanged(tmp_path):
    """The four outcome branches became four templates; the words a model
    reads must not have moved a byte in the process. Pinned for Bash and
    for MCP, whose only difference is the closing advice."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=300)

        async def _outcome(call: dict, decision: str) -> str:
            emitted.clear()
            task = asyncio.create_task(gate.check(call, None, {}))
            req = await _wait_for_request(emitted)
            gate.resolve(req["request_id"], decision)
            out = await task
            return out["hookSpecificOutput"]["permissionDecisionReason"]

        assert await _outcome(_bash("askme"), "deny") == "The user denied this action: needs approval"
        assert await _outcome(_bash("askme"), runner.UNATTENDED) == (
            "needs approval — This action needs a human to approve it, and this session has no "
            "interactive client that could be shown an approve/deny card (it runs through the "
            "agent API). Ask the caller to run the command themselves, or to start the task in "
            "a chat session they can answer from."
        )

        never_answered = ApprovalGate(lambda f: None, _write_hook(tmp_path), timeout_seconds=0.05)
        out = await never_answered.check(_bash("askme"), None, {})
        assert out["hookSpecificOutput"]["permissionDecisionReason"] == (
            "needs approval — The user did not approve this action: the request timed out after "
            "0s, so they have most likely stepped away. The action was NOT performed. Do not "
            "retry it and do not call any other tools. End your turn now, telling them it timed "
            "out and that you will continue when they are back."
        )

        off = ApprovalGate(lambda f: None, _write_hook(tmp_path), enabled=False, timeout_seconds=300)
        bash_off = await off.check(_bash("askme"), None, {})
        assert bash_off["hookSpecificOutput"]["permissionDecisionReason"] == (
            "needs approval — approvals are switched off for this deployment "
            "(AGNES_APPROVALS=off). Ask the user to confirm and run the command themselves."
        )
        mcp_off = await off.check(_mcp("mcp__agnes__data_app_deploy", {"slug": "d"}), None, {})
        assert mcp_off["hookSpecificOutput"]["permissionDecisionReason"] == (
            "The MCP tool 'data_app_deploy' is not declared read-only, so it can change state; "
            "confirm before it runs. — approvals are switched off for this deployment "
            "(AGNES_APPROVALS=off). Ask the user to perform this action themselves, or to "
            "confirm it in a chat session."
        )

    asyncio.run(_run())


def test_runner_subprocess_plan_roundtrip(tmp_path):
    """The plan card's wire shape, through a real runner subprocess: the
    `plan` field survives stdout, and a deny comes back as a deny."""

    async def _run():
        _write_hook(tmp_path)
        env = os.environ.copy()
        env["PYTHONPATH"] = _PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["AGNES_RUNNER_FAKE_AGENT"] = "1"
        env["AGNES_SESSION_ID"] = "chat_plan"
        env["AGNES_APPROVAL_TIMEOUT_SECONDS"] = "10"
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.chat.runner",
            "--session-id",
            "chat_plan",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=str(tmp_path),
        )
        assert proc.stdin and proc.stdout

        async def _frame(what: str) -> dict:
            try:
                return json.loads(await asyncio.wait_for(proc.stdout.readline(), 10))
            except TimeoutError:
                proc.kill()
                err = (await proc.stderr.read())[:2000].decode(errors="replace")
                raise AssertionError(f"no {what} frame; runner stderr: {err}") from None

        assert await _frame("runner_ready") == {"type": "runner_ready"}

        plan = "# Do the thing\n\n1. Do it\n2. Check it"
        proc.stdin.write(
            (json.dumps({"type": "user_msg", "text": f"__approval__:ExitPlanMode:{plan}"}) + "\n").encode()
        )
        await proc.stdin.drain()

        req = await _frame("approval_request")
        assert req["type"] == "approval_request"
        assert req["tool"] == "ExitPlanMode"
        assert req["plan"] == plan
        assert req["command"] == "Do the thing"

        proc.stdin.write(
            (
                json.dumps({"type": "approval_decision", "request_id": req["request_id"], "decision": "deny"}) + "\n"
            ).encode()
        )
        await proc.stdin.drain()

        frames = [await _frame(f"post-decision {i + 1}/3") for i in range(3)]
        assert "approval_resolved" in [f["type"] for f in frames]
        msg = next(f for f in frames if f["type"] == "assistant_message")
        assert msg["content"] == "gate:deny"

        proc.stdin.close()
        try:
            rc = await asyncio.wait_for(proc.wait(), 10)
        except TimeoutError:
            proc.kill()
            raise AssertionError("runner did not exit after stdin EOF") from None
        assert rc == 0

    asyncio.run(_run())


#: Every tool the sandbox CLI offers a session opened the way the runner
#: opens one — `ClaudeSDKClient` with `permission_mode="bypassPermissions"`,
#: `setting_sources=["user", "project", "local"]` and a `can_use_tool`
#: callback — read off the `init` system message inside
#: `agnes-chat-sandbox:latest` (claude-code 2.1.197) on 2026-09-22.
#:
#: Worth freezing because it is not the list a plain `claude --print`
#: reports: that one has no plan-mode tools and no `AskUserQuestion` at
#: all, which is exactly the inventory that would have made this bug look
#: impossible to reproduce. The live gap between the two is why the table
#: is seeded from the SDK's session and not from the CLI's default.
_SANDBOX_TOOL_INVENTORY = (
    "AskUserQuestion",
    "Bash",
    "CronCreate",
    "CronDelete",
    "CronList",
    "DesignSync",
    "Edit",
    "EnterPlanMode",
    "EnterWorktree",
    "ExitPlanMode",
    "ExitWorktree",
    "ListAgents",
    "Monitor",
    "NotebookEdit",
    "PushNotification",
    "Read",
    "ReportFindings",
    "ScheduleWakeup",
    "SendMessage",
    "Skill",
    "Task",
    "TaskStop",
    "WebFetch",
    "WebSearch",
    "Workflow",
    "Write",
)


def test_the_table_classifies_every_tool_the_sandbox_actually_offers():
    """No tool that works today may start asking.

    The fail-closed default is only affordable if the table covers what the
    shipped image exposes. An unclassified name here is not a theoretical
    future builtin — it is a card every user gets on every call to it,
    starting the moment this lands.
    """
    assert runner._unclassified_tools({"tools": list(_SANDBOX_TOOL_INVENTORY)}) == []
    # …and the four that must NOT be ungated are all in that inventory, so
    # this is a live assertion rather than a statement about names nobody
    # ships.
    assert {"Bash", "AskUserQuestion", "EnterPlanMode", "ExitPlanMode"} <= set(_SANDBOX_TOOL_INVENTORY)


def test_the_reachable_set_is_exactly_todays_behaviour():
    """UNGATED's first half is a record, not a wishlist.

    Equality, not containment, and deliberately so. The first cut of this
    table was padded from the CLI's tool SCHEMAS (which list far more than
    a session offers), which pre-approves tools nobody has looked at: the
    moment a feature switch or a newer CLI made one reachable it would run
    unasked on the strength of a guess. So this half is pinned to exactly
    what the shipped image exposes — no more, no less — and is the thing
    that guarantees no tool working today starts asking.
    """
    specifically_gated = {"Bash", "AskUserQuestion", "EnterPlanMode", "ExitPlanMode"}
    assert set(runner._UNGATED_REACHABLE_TOOLS) == set(_SANDBOX_TOOL_INVENTORY) - specifically_gated


def test_the_preclassified_set_is_only_for_tools_this_sandbox_cannot_reach():
    """UNGATED's second half is the deliberate exception: names decided in
    advance so a CLI bump does not start asking about them the day it makes
    them reachable.

    Kept a SEPARATE set from the reachable half, and asserted disjoint from
    it, so the two rationales cannot blur: one is a RECORD of what runs
    unasked today, the other is a DECISION taken ahead of time. A name that
    becomes reachable belongs in the first set, where the equality check
    above governs it.
    """
    assert set(runner._UNGATED_PRECLASSIFIED_TOOLS).isdisjoint(_SANDBOX_TOOL_INVENTORY)
    assert set(runner._UNGATED_BUILTIN_TOOLS) == set(runner._UNGATED_REACHABLE_TOOLS) | set(
        runner._UNGATED_PRECLASSIFIED_TOOLS
    )


def test_what_was_vouched_for_in_advance_and_what_still_asks():
    """The four clusters, and the line they were drawn against.

    Pinned by name because the distinction is a judgement, not something a
    reader can re-derive from the code: a pure read and a rename of an
    already-ungated tool are free, arbitrary code and anything reaching
    outward are not.
    """
    ungated, unknown = runner.ToolGate.UNGATED, runner.ToolGate.UNKNOWN
    for name in (
        # Pure reads.
        "Glob",
        "Grep",
        "NotebookRead",
        "BashOutput",
        "TaskList",
        "ToolSearch",
        # Other names for tools already ungated — `Agent` is `Task`,
        # `MultiEdit` is `Edit`. The same action must not ask or not
        # depending on which name the installed CLI uses.
        "Agent",
        "MultiEdit",
        # The model's own plan list; touches nothing outside the turn.
        "TodoWrite",
        # Ends a shell the file hook already ruled on.
        "KillBash",
        "KillShell",
        # Reads what was queued for this session.
        "ReadNotifications",
        "FetchInboxMessage",
    ):
        assert runner.classify_tool(name) is ungated, name

    for name in (
        # Runs arbitrary code.
        "SlashCommand",
        "REPL",
        # Writes.
        "TaskCreate",
        "TaskUpdate",
        "Artifact",
        "ArtifactData",
        # Reaches outward, off this machine or to the user.
        "RemoteTrigger",
        "SendUserFile",
        "ShareOnboardingGuide",
        # Not understood well enough to vouch for.
        "Mcp",
        "Projects",
        "EndConversation",
    ):
        assert runner.classify_tool(name) is unknown, name


def test_a_plan_gets_a_minimum_window_even_when_commands_get_less(tmp_path):
    """A command card is a glance; a plan card is prose the user has to
    READ before they have an opinion. A deployment that tunes
    `chat.approval_timeout_seconds` down for commands must not silently
    give a plan the same few seconds."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=20)
        task = asyncio.create_task(gate.check(_plan("a plan worth reading"), None, {}))
        req = await _wait_for_request(emitted)
        # The countdown the clients render, the gate's own await and the
        # `{seconds}` the model is told are all this one number.
        assert req["timeout_seconds"] == int(runner._PLAN_MIN_TIMEOUT_SECONDS)
        gate.resolve(req["request_id"], "deny")
        await task

        # The command class is untouched by the floor.
        emitted.clear()
        task2 = asyncio.create_task(gate.check(_bash("askme"), None, {}))
        req2 = await _wait_for_request(emitted)
        assert req2["timeout_seconds"] == 20
        gate.resolve(req2["request_id"], "deny")
        await task2

    asyncio.run(_run())


def test_a_generous_deployment_timeout_is_not_shortened_for_a_plan(tmp_path):
    """`max`, never `min`: the floor raises a short window and never caps a
    long one, so an operator who allows longer keeps it."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=600)
        task = asyncio.create_task(gate.check(_plan("a plan"), None, {}))
        req = await _wait_for_request(emitted)
        assert req["timeout_seconds"] == 600
        gate.resolve(req["request_id"], "deny")
        await task

    asyncio.run(_run())


def test_the_matcher_margin_covers_the_longest_wait_any_class_can_ask_for():
    """The margin over the gate's await is what stops the CLI-side matcher
    timeout firing first and running the tool while a human is still being
    asked. A deployment whose commands get 20s still lets a PLAN wait two
    minutes, so a margin computed from the 20s would have the CLI abandon
    the hook with the plan card still on screen."""
    from claude_agent_sdk import HookMatcher

    gate = runner.ApprovalGate.__new__(runner.ApprovalGate)
    gate.timeout_seconds = 20.0
    (matcher,) = runner._build_pretool_matchers(gate, HookMatcher)
    assert matcher.timeout > runner._PLAN_MIN_TIMEOUT_SECONDS, (
        "the CLI would time the hook out while a plan card was still unanswered"
    )


def test_approval_frames_carry_the_tool_use_id(tmp_path):
    """The SDK hands the PreToolUse callback the CLI's id for the tool call.
    The runner used to drop it, which is why NO decision taken in a
    docker-provider session was ever recorded on a transcript row: the
    manager pairs on exactly this id, and `appr-…` request ids match
    nothing."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme"), "toolu_01abc", {}))
        req = await _wait_for_request(emitted)
        assert req["tool_use_id"] == "toolu_01abc"
        gate.resolve(req["request_id"], "deny")
        await task
        resolved = [f for f in emitted if f["type"] == "approval_resolved"][0]
        assert resolved["tool_use_id"] == "toolu_01abc"

    asyncio.run(_run())


def test_a_plan_card_carries_the_tool_use_id_too(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_plan("do the thing"), "toolu_plan", {}))
        req = await _wait_for_request(emitted)
        assert req["tool_use_id"] == "toolu_plan"
        gate.resolve(req["request_id"], "allow")
        await task

    asyncio.run(_run())


def test_the_tool_use_id_is_omitted_when_the_sdk_gives_none(tmp_path):
    """Optional on the wire, not null-filled: the manager checks presence,
    and a `tool_use_id: null` on every frame would make that meaningless."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme"), None, {}))
        req = await _wait_for_request(emitted)
        assert "tool_use_id" not in req
        gate.resolve(req["request_id"], "deny")
        await task
        assert "tool_use_id" not in [f for f in emitted if f["type"] == "approval_resolved"][0]

    asyncio.run(_run())


def test_a_cancelled_approval_still_names_its_tool_call(tmp_path):
    """The cancellation path builds its own resolved frame; it must not be
    the one place the id goes missing (the two used to be separate
    literals)."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=30)
        task = asyncio.create_task(gate.check(_bash("askme"), "toolu_cancel", {}))
        await _wait_for_request(emitted)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        resolved = [f for f in emitted if f["type"] == "approval_resolved"][0]
        assert resolved["decision"] == "cancelled"
        assert resolved["tool_use_id"] == "toolu_cancel"

    asyncio.run(_run())


def test_a_remembered_approval_still_reaches_its_tool_row(tmp_path):
    """A call allowed from the "allow for session" cache raises no card, so
    it emitted nothing — and its tool row was the one row in the turn that
    looked ungated, live and on reload. It now closes with a cardless
    `approval_resolved` marked `remembered`, carrying THIS call's
    tool_use_id, which is what the manager pairs on (Devin review on
    #2726). The engine provider has done exactly this since #2161."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme"), "toolu_first", {}))
        req = await _wait_for_request(emitted)
        gate.resolve(req["request_id"], "allow_session")
        assert _decision_of(await task) == "allow"

        # The identical command again: allowed from the cache, no card…
        emitted.clear()
        assert _decision_of(await gate.check(_bash("askme"), "toolu_second", {})) == "allow"
        assert [f for f in emitted if f["type"] == "approval_request"] == []
        # …but the decision still reaches the row it authorised.
        (resolved,) = [f for f in emitted if f["type"] == "approval_resolved"]
        assert resolved["decision"] == "allow_session"
        assert resolved["remembered"] is True
        assert resolved["tool_use_id"] == "toolu_second", "must name THIS call, not the cached one"

    asyncio.run(_run())


def test_a_remembered_approval_without_a_tool_id_still_closes(tmp_path):
    """The fake-agent path and an SDK that passes no id have none; the frame
    is still emitted so nothing depends on the id being there."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme"), None, {}))
        req = await _wait_for_request(emitted)
        gate.resolve(req["request_id"], "allow_session")
        await task
        emitted.clear()
        assert _decision_of(await gate.check(_bash("askme"), None, {})) == "allow"
        (resolved,) = [f for f in emitted if f["type"] == "approval_resolved"]
        assert resolved["remembered"] is True
        # Optional on the wire like everywhere else, rather than a null the
        # manager would have to special-case.
        assert "tool_use_id" not in resolved


def test_an_ordinary_resolution_carries_no_remembered_flag(tmp_path):
    """`remembered` is dropped when false, so a normal card's resolution is
    byte-identical to the shape every existing client already parses."""

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(gate.check(_bash("askme"), None, {}))
        req = await _wait_for_request(emitted)
        gate.resolve(req["request_id"], "deny")
        await task
        (resolved,) = [f for f in emitted if f["type"] == "approval_resolved"]
        assert "remembered" not in resolved
        assert set(resolved) == {"type", "request_id", "decision"}

    asyncio.run(_run())
