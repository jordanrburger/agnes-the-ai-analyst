"""An unattended run that auto-denied a tool call nobody could approve must
not close as a clean ``succeeded`` — the owner never got to weigh in on the
refusal. Covers the full chain:

* ``ChatManager._resolve_if_unattended`` -> the ``approval_resolved`` frame
  seam in ``app/chat/manager.py`` counts the denial onto the live session
  (``turn_unattended_denials`` / ``turn_unattended_denied_tool``);
* ``app/chat/headless.py`` carries those fields off the session into the
  run/job result dict;
* ``src.agent_runs.unattended_denial_outcome`` demotes an otherwise-
  ``succeeded`` status to ``needs_attention``, consumed by both closers
  (``app/chat/agent_run_close.py`` for the job path,
  ``app/api/agent_runtime.py::_close_sync_run`` for the synchronous path).

An ATTENDED turn never reaches ``_resolve_if_unattended`` at all (it returns
immediately for anything but ``Surface.API``), so a human's own "deny" must
never be miscounted as an unattended one.
"""

from __future__ import annotations

import asyncio

from app.chat.manager import Surface
from src.agent_runs import unattended_denial_outcome
from tests.chat_fakes import _wait_until
from tests.test_chat_manager import _attach_fake_live_with_fake_handle
from tests.test_chat_unattended_approvals import (  # noqa: F401 - fixtures
    _api_live,
    _mcp_approval_frame,
    approvals,
    manager,
)


class TestUnattendedDenialOutcome:
    """The pure function every closer shares."""

    def test_a_denial_demotes_succeeded_to_needs_attention(self):
        result = {"answer": "hi", "unattended_denials": 1, "unattended_denied_tool": "Bash"}
        status, reason = unattended_denial_outcome(result, "succeeded")
        assert status == "needs_attention"
        assert reason is not None
        assert "Bash" in reason

    def test_a_denial_never_touches_an_already_failed_run(self):
        # `failed` already has the owner's attention through that status;
        # demoting it here would overwrite the real failure reason.
        result = {"unattended_denials": 3, "unattended_denied_tool": "Bash"}
        status, reason = unattended_denial_outcome(result, "failed")
        assert status == "failed"
        assert reason is None


class TestCloseAgentRunForJobDemotion:
    def _closed(self, monkeypatch):
        from src import repositories

        calls: list[dict] = []

        class FakeRepo:
            def close_by_job_id(self, job_id, status, **kw):
                calls.append({"job_id": job_id, "status": status, **kw})
                return True

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRepo())
        return calls

    def test_a_denial_flags_an_otherwise_successful_run(self, monkeypatch):
        from app.chat.agent_run_close import close_agent_run_for_job

        calls = self._closed(monkeypatch)
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={
                "answer": "did the thing",
                "session_id": "sess_1",
                "timed_out": False,
                "unattended_denials": 2,
                "unattended_denied_tool": "Bash",
            },
        )
        assert len(calls) == 1
        assert calls[0]["status"] == "needs_attention"
        assert calls[0]["attention_reason"] is not None
        assert "Bash" in calls[0]["attention_reason"]
        # The answer is real — it must not be dropped just because the run
        # is flagged.
        assert calls[0]["summary"] == "did the thing"


class TestCloseSyncRunDemotion:
    def test_a_denial_flags_the_synchronous_close(self, monkeypatch):
        from app.api import agent_runtime as runtime

        closed: list[dict] = []

        class FakeRepo:
            def close_run(self, run_id, status, **kw):
                closed.append({"id": run_id, "status": status, **kw})
                return True

        monkeypatch.setattr(runtime, "agent_runs_repo", lambda: FakeRepo())
        monkeypatch.setattr(runtime, "measured_cost_usd", lambda *a, **k: None)

        runtime._close_sync_run(
            "run_1",
            {"id": "agent_1"},
            {
                "answer": "hi",
                "chat_id": "sess_1",
                "unattended_denials": 1,
                "unattended_denied_tool": "Bash",
            },
            {"input": 1, "output": 2},
            200,
            {},
        )
        assert closed[0]["status"] == "needs_attention"
        assert "Bash" in closed[0]["attention_reason"]


class TestTheManagerCountsAnUnattendedDenialOnTheLiveSession:
    """The one seam every ``approval_resolved`` frame passes through
    (``app/chat/manager.py``), whichever provider raised the card.

    ``_pump_one_frame``'s own fake handle only records what the manager
    WROTE to the runner's stdin (``_resolve_if_unattended``'s auto-deny) —
    it never loops that back into an ``approval_resolved`` frame the way a
    real gate would once it reads its own stdin. These tests simulate that
    return trip explicitly, at the one place both providers report it.
    """

    async def _emit_and_wait_for_pending(self, manager, live, frame):
        pump = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit(frame)
        await _wait_until(lambda: bool(live.pending_approvals))
        return pump

    async def _resolve_and_stop(self, live, pump, decision):
        live.handle.emit({"type": "approval_resolved", "request_id": "appr-1", "decision": decision})
        await _wait_until(lambda: not live.pending_approvals)
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass

    def test_an_unattended_denial_is_counted_with_the_tool_name(self, manager, approvals):  # noqa: F811
        approvals["keys"] = {"tool:some_other_tool"}

        async def _run():
            live = await _api_live(manager)
            pump = await self._emit_and_wait_for_pending(manager, live, _mcp_approval_frame())
            # What the real runner reports back once its own gate reads the
            # manager's auto-deny off stdin — see `runner.py`'s `UNATTENDED`
            # branch and the kai provider's mirror of it.
            await self._resolve_and_stop(live, pump, "unattended")
            assert live.turn_unattended_denials == 1
            assert live.turn_unattended_denied_tool == "mcp__agnes__github.create_pr"

        asyncio.run(_run())

    def test_a_second_unattended_denial_in_the_same_turn_still_counts_and_keeps_the_first_tool(
        self, manager, approvals
    ):  # noqa: F811
        async def _run():
            live = await _api_live(manager)
            pump = await self._emit_and_wait_for_pending(manager, live, _mcp_approval_frame())
            await self._resolve_and_stop(live, pump, "unattended")
            pump2 = await self._emit_and_wait_for_pending(manager, live, _mcp_approval_frame(tool="Bash"))
            await self._resolve_and_stop(live, pump2, "unattended")
            assert live.turn_unattended_denials == 2
            # The FIRST tool is kept — that is what the attention_reason
            # names, and a later denial must not overwrite it.
            assert live.turn_unattended_denied_tool == "mcp__agnes__github.create_pr"

        asyncio.run(_run())

    def test_an_allowed_tool_is_not_counted_as_a_denial(self, manager, approvals):  # noqa: F811
        async def _run():
            live = await _api_live(manager)
            pump = await self._emit_and_wait_for_pending(manager, live, _mcp_approval_frame())
            await self._resolve_and_stop(live, pump, "allow")
            assert live.turn_unattended_denials == 0
            assert live.turn_unattended_denied_tool is None

        asyncio.run(_run())

    def test_a_human_deny_on_an_attended_session_is_never_counted(self, manager):  # noqa: F811
        """A person's own "deny" — the decision `_resolve_if_unattended`
        never produces — must not be mistaken for an unattended one, on any
        surface."""
        from tests.chat_fakes import FakeWS

        async def _run():
            live = _attach_fake_live_with_fake_handle(
                manager, "chat-attended", "u@x", FakeWS(), surface=Surface.WEB.value
            )
            pump = await self._emit_and_wait_for_pending(manager, live, _mcp_approval_frame())
            await self._resolve_and_stop(live, pump, "deny")
            assert live.turn_unattended_denials == 0
            assert live.turn_unattended_denied_tool is None

        asyncio.run(_run())


class TestARunnerRefusalInAWorkflowStepIsRecordedOnce:
    async def _tool_round(self, manager, live, tool, is_error):
        pump = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "tool_call", "tool": tool, "args": {}, "tool_use_id": "t1"})
        live.handle.emit({"type": "tool_result", "tool_use_id": "t1", "is_error": is_error, "content": "x"})
        await _wait_until(lambda: len(live.turn_buffer) >= 2)
        await asyncio.sleep(0.05)
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass

    def _run(self, manager, monkeypatch, tool, is_error, step=True):
        from src.agent_action_policy import WORKFLOW_STEP_PROFILE

        noted: list[tuple] = []
        monkeypatch.setattr(
            "src.workflows.agent_claims.note_step_refusal", lambda sid, code, tool=None: noted.append((code, tool))
        )

        async def go():
            live = await _api_live(manager)
            if step:
                live.profile = WORKFLOW_STEP_PROFILE
            await self._tool_round(manager, live, tool, is_error)
            assert live.turn_unattended_denials == 0

        asyncio.run(go())
        return noted

    def test_a_denied_non_agnes_tool_in_a_step_session_is_recorded(self, manager, monkeypatch):  # noqa: F811
        assert self._run(manager, monkeypatch, "Bash", True) == [("runner_confinement", "Bash")]

    def test_a_transient_error_of_an_agnes_tool_is_not_a_refusal(self, manager, monkeypatch):  # noqa: F811
        assert self._run(manager, monkeypatch, "mcp__agnes__linear_issues", True) == []

    def test_a_successful_result_is_not_a_refusal(self, manager, monkeypatch):  # noqa: F811
        assert self._run(manager, monkeypatch, "Bash", False) == []

    def test_an_ordinary_session_is_unaffected(self, manager, monkeypatch):  # noqa: F811
        assert self._run(manager, monkeypatch, "Bash", True, step=False) == []

    def test_the_refusal_is_recorded_before_the_turn_completes(self, manager, monkeypatch):  # noqa: F811
        import threading

        from src.agent_action_policy import WORKFLOW_STEP_PROFILE

        noted: list[str] = []
        seen_at_done: list[bool] = []

        done_published = threading.Event()

        def slow_note(sid, code, tool=None):
            done_published.wait(0.3)
            noted.append(code)

        monkeypatch.setattr("src.workflows.agent_claims.note_step_refusal", slow_note)
        original = manager._broadcast

        async def spy(live, frame):
            if frame.get("type") == "done":
                seen_at_done.append(bool(noted))
                done_published.set()
            return await original(live, frame)

        monkeypatch.setattr(manager, "_broadcast", spy)

        async def go():
            live = await _api_live(manager)
            live.profile = WORKFLOW_STEP_PROFILE
            pump = asyncio.create_task(manager._pump_subprocess_to_ws(live))
            live.handle.emit({"type": "tool_call", "tool": "Bash", "args": {}, "tool_use_id": "t1"})
            live.handle.emit({"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "x"})
            live.handle.emit({"type": "done", "turn_id": live.turn_id})
            await _wait_until(lambda: bool(seen_at_done))
            pump.cancel()
            try:
                await pump
            except asyncio.CancelledError:
                pass

        asyncio.run(go())
        assert seen_at_done == [True]
        assert noted == ["runner_confinement"]
