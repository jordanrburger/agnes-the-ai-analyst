from __future__ import annotations

import asyncio
import os
import signal
import sys
from dataclasses import replace
from pathlib import Path

from agents.sandbox.sandboxes.unix_local import UnixLocalSandboxClient, UnixLocalSandboxSession
from agents.sandbox.util.token_truncation import approx_token_count, formatted_truncate_text_with_token_count


async def _settle_spawn(task):
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    return task.result()


class NativeSandboxSession(UnixLocalSandboxSession):
    def __init__(self, *, state):
        super().__init__(state=state)
        self._native_spawns: set[asyncio.Task] = set()
        self._native_cleanup = asyncio.Lock()

    def _confined_exec_command(self, *, command_parts, workspace_root, env):
        command = super()._confined_exec_command(command_parts=command_parts, workspace_root=workspace_root, env=env)
        supervisor = Path(__file__).with_name("native_process_supervisor.py")
        return [sys.executable, "-I", str(supervisor), *command]

    async def pty_exec_start(self, *command, yield_time_s=None, **kwargs):
        spawn = asyncio.create_task(super().pty_exec_start(*command, yield_time_s=0, **kwargs))
        self._native_spawns.add(spawn)
        try:
            try:
                update = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                await _settle_spawn(spawn)
                await self.pty_terminate_all()
                raise
        finally:
            self._native_spawns.discard(spawn)
        wait = 10 if yield_time_s is None else yield_time_s
        if update.process_id is not None and wait > 0:
            following = await self.pty_write_stdin(
                session_id=update.process_id,
                chars="",
                yield_time_s=wait,
                max_output_tokens=kwargs.get("max_output_tokens"),
            )
            combined = (update.output + following.output).decode("utf-8", errors="replace")
            output, count = formatted_truncate_text_with_token_count(combined, kwargs.get("max_output_tokens"))
            if update.original_token_count is not None or following.original_token_count is not None:
                count = sum(
                    part.original_token_count
                    if part.original_token_count is not None
                    else approx_token_count(part.output.decode("utf-8", errors="replace"))
                    for part in (update, following)
                )
            update = replace(following, output=output.encode("utf-8"), original_token_count=count)
        return update

    async def _terminate_pty_entry(self, entry):
        process = entry.process
        if process.returncode is None:
            try:
                process.send_signal(signal.SIGCONT)
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(asyncio.shield(process.wait()), 5)
            except TimeoutError as exc:
                if process.returncode is None:
                    os.killpg(process.pid, signal.SIGKILL)
                await super()._terminate_pty_entry(entry)
                raise RuntimeError("Native command descendants could not be confirmed stopped") from exc
        await super()._terminate_pty_entry(entry)

    async def pty_terminate_all(self):
        async with self._native_cleanup:
            await asyncio.gather(
                *(_settle_spawn(spawn) for spawn in tuple(self._native_spawns)), return_exceptions=True
            )
            async with self._pty_lock:
                entries = list(self._pty_processes.values())
                self._pty_processes.clear()
                self._reserved_pty_process_ids.clear()
            results = await asyncio.gather(
                *(self._terminate_pty_entry(entry) for entry in entries), return_exceptions=True
            )
            for result in results:
                if isinstance(result, BaseException):
                    raise result


class NativeSandboxClient(UnixLocalSandboxClient):
    def _wrap_session(self, inner, *, instrumentation=None):
        native = NativeSandboxSession.from_state(inner.state)
        native._host_environment_allowlist = inner._host_environment_allowlist
        return super()._wrap_session(native, instrumentation=instrumentation)
