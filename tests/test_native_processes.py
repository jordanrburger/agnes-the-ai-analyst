import asyncio
import shlex
import sys

import pytest

from app.chat import runner
from tests.native_process_helpers import process_ended, stop_child, wait_until, write_waiting_child
from tests.test_openai_runner import ScriptedModel, function_call, setup_runner


class WaitingModel(ScriptedModel):
    async def stream_response(self, *args, **kwargs):
        if self.inputs:
            await asyncio.Event().wait()
        async for event in super().stream_response(*args, **kwargs):
            yield event


def test_native_shell_preserves_output_across_initial_spawn(tmp_path):
    from agents.sandbox import Manifest, SandboxPathGrant

    from app.chat.native_processes import NativeSandboxClient

    async def run():
        client = NativeSandboxClient(inherit_host_environment=False, host_environment_allowlist={"PATH"})
        sandbox = await client.create(
            manifest=Manifest(root=str(tmp_path), extra_path_grants=(SandboxPathGrant(path=str(tmp_path)),))
        )
        await sandbox.start()
        try:
            result = await sandbox.pty_exec_start("printf early; sleep 0.4; printf late", yield_time_s=1)
            assert result.exit_code == 0
            assert result.output == b"earlylate"
        finally:
            await sandbox.shutdown()

    asyncio.run(run())


@pytest.mark.parametrize(
    "new_session",
    [False, pytest.param(True, marks=pytest.mark.skipif(sys.platform != "linux", reason="Linux subreaper contract"))],
)
def test_stop_terminates_detached_shell_descendants(monkeypatch, tmp_path, new_session):
    child = tmp_path / "child.py"
    write_waiting_child(child, new_session=new_session)
    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(child))} >/dev/null 2>&1 &"
    model = WaitingModel([function_call("exec_command", {"cmd": command, "login": False, "yield_time_ms": 0})])
    module = setup_runner(monkeypatch, tmp_path, model)
    monkeypatch.delenv("AGNES_MAX_TURNS", raising=False)
    frames = []

    async def run():
        queue = asyncio.Queue()

        def emit(frame):
            frames.append(frame)
            if frame["type"] == "done":
                queue.put_nowait({"type": "_eof"})

        async def cancel_when_started():
            await wait_until((tmp_path / "started").exists)
            queue.put_nowait({"type": "cancel", "turn_id": "turn-1"})

        monkeypatch.setattr(runner, "_emit", emit)
        queue.put_nowait({"type": "user_msg", "text": "Run", "model": "fixture", "turn_id": "turn-1"})
        cancel = asyncio.create_task(cancel_when_started())
        try:
            await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 10)
        finally:
            cancel.cancel()
            await asyncio.gather(cancel, return_exceptions=True)
        pid = int((tmp_path / "started").read_text())
        try:
            await wait_until(lambda: process_ended(pid))
        finally:
            stop_child(pid)

    asyncio.run(run())
    assert (tmp_path / "started").exists()
    assert not (tmp_path / "late-effect").exists()
    assert next(frame for frame in frames if frame["type"] == "run_end")["facts"]["local_cause"] == "cancel_requested"


def test_openai_max_turns_pauses_and_allows_followup(monkeypatch, tmp_path):
    model = ScriptedModel([function_call("exec_command", {"cmd": "true", "login": False}), "Follow-up completed"])
    module = setup_runner(monkeypatch, tmp_path, model)
    monkeypatch.setenv("AGNES_MAX_TURNS", "1")
    frames = []
    monkeypatch.setattr(runner, "_emit", frames.append)

    async def run():
        queue = asyncio.Queue()
        for turn_id in ("turn-1", "turn-2"):
            queue.put_nowait({"type": "user_msg", "text": "Continue", "model": "fixture", "turn_id": turn_id})
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 10)

    asyncio.run(run())
    assert [frame["content"] for frame in frames if frame["type"] == "assistant_message"] == ["Follow-up completed"]
    assert len([frame for frame in frames if frame["type"] == "done"]) == 2
    assert any(frame["type"] == "confirmation_required" for frame in frames)
    assert next(frame for frame in frames if frame["type"] == "run_end")["facts"]["local_cause"] != "turn_crashed"
