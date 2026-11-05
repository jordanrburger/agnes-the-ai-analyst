from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app.chat.copilot_gateway_authority import GATEWAY_PROTOCOL_VERSION, capacity_limit, sdk_session_id
from app.chat.copilot_gateway_runtime import GatewayRelay, GatewayRuntimeServices, workspace_policy_supported
from app.chat.provider import SandboxCapacityError, _coerce_to_bytes, _StreamReaderAdapter
from src.agent_runs import COMPLETION_EXECUTOR_END


@dataclass(frozen=True)
class SessionRuntimeBinding:
    kind: Literal["docker", "kai-agent", "copilot-gateway"]
    provider: Any
    credential_policy: Literal["native", "kai", "copilot-gateway"]
    requires_verified_retirement: bool


class _GatewayWriter:
    def __init__(self, handle: GatewayHandle) -> None:
        self.handle = handle
        self.buffer = bytearray()

    def write(self, data: Any) -> None:
        if self.handle.stopping or self.handle.task.done():
            raise BrokenPipeError("The Copilot foreground executor is closed")
        self.buffer.extend(_coerce_to_bytes(data))
        if len(self.buffer) > 1_000_000:
            raise ValueError("Copilot foreground frame exceeds its bound")
        while b"\n" in self.buffer:
            line, _, remaining = self.buffer.partition(b"\n")
            self.buffer = bytearray(remaining)
            frame = json.loads(line)
            if not isinstance(frame, dict):
                raise TypeError("Invalid Copilot foreground frame")
            if frame.get("type") == "ticket_push":
                if not self.handle.sdk_ready or any(
                    frame.get(key) for key in ("main", "mcp", "git", "data_apps", "foundation_mcp")
                ):
                    raise ValueError("Copilot foreground credentials are unavailable")
                if not isinstance(frame.get("turn_id"), str) or not frame["turn_id"]:
                    raise ValueError("The foreground credentials require their original turn")
                self.handle.relay.turn_id = frame["turn_id"]
                self.handle.relay.set_tickets("", "", model=frame.get("model"))
            elif frame.get("type") in {
                "user_msg",
                "cancel",
                "copilot_prepare",
                "approval_decision",
                "question_answer",
                "steer",
            }:
                self.handle.queue.put_nowait(frame)
            else:
                raise ValueError("Unsupported Copilot foreground control")

    async def drain(self) -> None:
        if self.handle.task.done():
            raise BrokenPipeError("The Copilot foreground executor is closed")


class GatewayHandle:
    def __init__(
        self, session: Any, workdir: Path, executor_ref: str, owner_gateway: str, owner_generation: int, config: Any
    ) -> None:
        from app.api.sandbox_foundation import _mcp_internal_base

        self.session_id = session.id
        self.sandbox_id = executor_ref
        self.owner_gateway = owner_gateway
        self.owner_generation = owner_generation
        self.pid = 0
        self.workdir = workdir
        self.config = config
        self.stdout = _StreamReaderAdapter()
        self.stderr = _StreamReaderAdapter()
        self.queue: asyncio.Queue[dict] = asyncio.Queue()
        self.relay = GatewayRelay(_mcp_internal_base())
        self.native_process: subprocess.Popen | None = None
        self.client: Any = None
        self.model_client: Any = None
        self.sdk_transport: Any = None
        self.callback_tasks: set[asyncio.Task] = set()
        self.execution_root: tempfile.TemporaryDirectory | None = None
        self.sdk_ready = False
        self.stopping = False
        self.cleaned = False
        self.exit_code = 1
        self.started: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        self.stdin = _GatewayWriter(self)
        self.task = asyncio.create_task(self._run())
        self.completion_task = asyncio.create_task(self._complete())

    def _client_created(self, client: Any) -> None:
        self.client = client

    def _client_started(self, client: Any) -> None:
        process = getattr(client, "_cli_process", None)
        if not isinstance(process, subprocess.Popen) or process.poll() is not None:
            raise RuntimeError("The Copilot foreground child is not owned")
        self.client = client
        self.native_process = process
        self.sdk_transport = getattr(client, "_client", None)
        self.pid = process.pid
        if not self.started.done():
            self.started.set_result(self.pid)

    def _emit(self, frame: dict) -> None:
        self.stdout.feed((json.dumps(frame, separators=(",", ":")) + "\n").encode())

    def _prepared(self, native_session: str) -> None:
        if (
            self.stopping
            or self.native_process is None
            or self.native_process.poll() is not None
            or native_session != sdk_session_id(self.session_id)
        ):
            raise RuntimeError("The Copilot foreground session is not ready")
        self.sdk_ready = True
        self._emit(
            {
                "type": "runner_ready",
                "relay_protocol_version": GATEWAY_PROTOCOL_VERSION,
                "harness": "copilot",
                "sdk_session_id": native_session,
            }
        )

    async def _run(self) -> None:
        import httpx

        from app import agent_execution_policy
        from app.chat import runner
        from app.chat.copilot_runtime import copilot_agent_loop

        handle = self

        class GatewayApprovalGate(runner.ApprovalGate):
            def run_file_hook(self, payload: dict) -> dict:
                allowed = workspace_policy_supported(handle.workdir) and payload.get("tool_name") != "Bash"
                return {"permissionDecision": "allow" if allowed else "deny"}

            async def check(self, input_data: dict, tool_use_id: Any, context: Any) -> dict:
                name = str(input_data.get("tool_name") or "")
                args = input_data.get("tool_input") or {}
                if not workspace_policy_supported(handle.workdir):
                    return runner._hook_output("deny", "This workspace policy requires the isolated sandbox")
                if name in {"AskUserQuestion", "BackgroundRun", "BackgroundRunUpdate", "ToolSearch"}:
                    return {}
                prefix = "mcp__agnes-foundation__"
                if not name.startswith(prefix):
                    return runner._hook_output("deny", "This tool requires the isolated sandbox")
                short = name[len(prefix) :]
                if (
                    short in runner._READ_ONLY_FOUNDATION_MCP_TOOLS
                    or name in runner._MANDATE_AUTHORIZED_TOOLS
                    or name in runner._POSTING_TOOLS
                ):
                    return {}
                preview = runner._args_preview(args)
                return await self._round_trip(
                    runner._ApprovalRequest(
                        tool_name=name,
                        command=f"{short}({preview})",
                        reason=f"The tool {short!r} can change state; confirm before it runs.",
                        session_key=f"{name} {preview}",
                        copy=runner._MCP_COPY,
                        tool_use_id=str(tool_use_id or ""),
                        arguments=args,
                    )
                )

        try:
            private = self.workdir / ".agnes-runtime" / "gateway"
            private.resolve().relative_to(self.workdir.resolve())
            private.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.execution_root = tempfile.TemporaryDirectory(prefix="agnes-copilot-gateway-")
            execution_root = Path(self.execution_root.name)
            home = execution_root / "home"
            home.mkdir(mode=0o700)
            execution_directory = execution_root / "cwd"
            execution_directory.mkdir(mode=0o700)
            profile = await asyncio.to_thread(
                agent_execution_policy.load_effective_profile, self.config["agent_id"], strict=True
            )
            port = await self.relay.start()
            self.model_client = httpx.AsyncClient(timeout=None, trust_env=False, follow_redirects=False)
            stop = runner.TurnStopSignal()
            gate = GatewayApprovalGate(
                self._emit,
                Path("/opt/agnes-copilot/no-workspace-hook"),
                enabled=self.config["approvals"],
                timeout_seconds=self.config["approval_timeout"],
                stop_signal=stop,
                policy_shadowed=False,
            )
            questions = runner.QuestionGate(
                self._emit, timeout_seconds=self.config["question_timeout"], stop_signal=stop
            )
            services = GatewayRuntimeServices(
                session_id=self.session_id,
                emit=self._emit,
                model_base_url=f"http://127.0.0.1:{port}/anthropic",
                environment={"PATH": os.defpath, "HOME": str(home), "LANG": "C.UTF-8"},
                execution_directory=execution_directory,
                restore_path=private / "restored-context.md",
                max_model_calls=int((profile or {}).get("max_turns") or self.config["tool_calls"] + 1),
                tool_timeout=float((profile or {}).get("tool_timeout_s") or self.config["tool_timeout"]),
                idle_seconds=self.config["idle_seconds"],
                client_created=self._client_created,
                client_started=self._client_started,
                prepared=self._prepared,
                http_client=self.model_client,
                callback_tasks=self.callback_tasks,
            )
            await copilot_agent_loop(
                self.queue,
                self.workdir,
                tool_calls_per_turn=self.config["tool_calls"],
                gate=gate,
                question_gate=questions,
                stop_signal=stop,
                fast_conversation=True,
                gateway_services=services,
            )
            self.exit_code = 0
        except asyncio.CancelledError:
            self.exit_code = 0 if self.stopping else 1
            raise
        except Exception as exc:  # noqa: BLE001
            if not self.started.done():
                self.started.set_exception(RuntimeError("Copilot foreground startup failed"))
            self.stderr.feed((type(exc).__name__ + "\n").encode())
            self._emit(
                {
                    "type": "error",
                    "kind": "gateway_runtime_error",
                    "message": "The conversation executor could not continue.",
                }
            )

    async def _complete(self) -> None:
        try:
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        finally:
            await self._cleanup()

    async def _cleanup(self) -> None:
        self.sdk_ready = False
        sdk_settled = self.client is None
        if self.client is not None:
            process = getattr(self.client, "_cli_process", None)
            if self.native_process is None and isinstance(process, subprocess.Popen):
                self.native_process = process
            with contextlib.suppress(Exception):
                async with asyncio.timeout(5):
                    await self.client.force_stop()
                    sdk_settled = True
        if self.native_process is not None and self.native_process.poll() is None:
            self.native_process.kill()
            await asyncio.to_thread(self.native_process.wait, timeout=5)
        callbacks = [task for task in self.callback_tasks if task is not asyncio.current_task()]
        for task in callbacks:
            task.cancel()
        if callbacks:
            async with asyncio.timeout(5):
                await asyncio.gather(*callbacks, return_exceptions=True)
        if self.model_client is not None:
            await self.model_client.aclose()
        await self.relay.stop()
        threads_ended = all(
            thread is None or not thread.is_alive()
            for thread in (
                getattr(self.sdk_transport, "_read_thread", None),
                getattr(self.sdk_transport, "_stderr_thread", None),
            )
        )
        self.cleaned = bool(
            sdk_settled
            and threads_ended
            and not self.callback_tasks
            and self.relay.closed
            and (self.model_client is None or self.model_client.is_closed)
            and (self.native_process is None or self.native_process.poll() is not None)
        )
        if self.cleaned and self.execution_root is not None:
            self.execution_root.cleanup()
            self.execution_root = None
        if not self.started.done():
            self.started.set_exception(RuntimeError("Copilot foreground startup ended"))
        self.stdout.feed_eof()
        self.stderr.feed_eof()

    async def wait(self) -> int:
        await asyncio.shield(self.completion_task)
        return self.exit_code

    async def kill(self, *, grace_sec: float = 5.0) -> None:
        if not self.stopping:
            self.stopping = True
            self.relay.disarm()
            if not self.task.done():
                self.task.cancel()
        async with asyncio.timeout(max(1.0, grace_sec + 6.0)):
            await self.wait()
        if not self.cleaned:
            raise RuntimeError("Copilot foreground shutdown was not verified")


class CopilotGatewayProvider:
    verifies_termination = True
    done_provenance = True
    done_completion_default = COMPLETION_EXECUTOR_END
    provides_own_credentials = True
    can_prepare = True

    def __init__(self) -> None:
        self.handles: dict[str, GatewayHandle] = {}

    async def spawn_session(
        self, session: Any, workdir: Path, *, owner_gateway: str, owner_generation: int, config: dict
    ) -> GatewayHandle:
        from app.chat.critical_threads import critical_thread, settle_owned
        from src.repositories import chat_session_repo, ticket_repo

        repo = chat_session_repo()
        ref = "copilot-gateway:" + secrets.token_hex(16)

        def release_empty(result: str) -> None:
            if result == "reserved":
                repo.compare_and_set_runner_ref(
                    session.id,
                    sandbox_id=None,
                    runner_pid=None,
                    expected_sandbox_id=ref,
                    expected_runner_pid=None,
                    expected_protocol_version=5,
                    owner_gateway=owner_gateway,
                    owner_generation=owner_generation,
                )

        result = await critical_thread(
            repo.reserve_gateway_ref,
            session.id,
            executor_ref=ref,
            owner_gateway=owner_gateway,
            owner_generation=owner_generation,
            expected_ref=(session.sandbox_id, session.runner_pid, session.relay_protocol_version),
            capacity=capacity_limit(),
            on_cancel=release_empty,
        )
        if result == "capacity":
            raise SandboxCapacityError("The Copilot foreground conversation limit was reached")
        if result != "reserved":
            raise RuntimeError("Copilot foreground ownership changed")
        handle = None
        try:
            await critical_thread(ticket_repo().revoke_session, session.id)
            handle = GatewayHandle(session, workdir, ref, owner_gateway, owner_generation, config)
            self.handles[ref] = handle
            await asyncio.shield(handle.started)
            bound = await critical_thread(
                repo.bind_gateway_pid,
                session.id,
                executor_ref=ref,
                runner_pid=handle.pid,
                owner_gateway=owner_gateway,
                owner_generation=owner_generation,
            )
            if not bound:
                raise RuntimeError("Copilot foreground ownership changed")
            return handle
        except BaseException:
            if handle is not None:
                await settle_owned(asyncio.create_task(handle.kill()))
                row = await critical_thread(repo.get_session, session.id)
                cleared = row is None or row.sandbox_id != ref
                if row is not None and row.sandbox_id == ref and row.runner_pid in (None, handle.pid):
                    cleared = await critical_thread(
                        repo.compare_and_set_runner_ref,
                        session.id,
                        sandbox_id=None,
                        runner_pid=None,
                        expected_sandbox_id=ref,
                        expected_runner_pid=row.runner_pid,
                        expected_protocol_version=5,
                        owner_gateway=owner_gateway,
                        owner_generation=owner_generation,
                    )
                if cleared:
                    self.forget_terminated(ref)
            else:
                await critical_thread(release_empty, "reserved")
            raise

    def owns_ready(self, handle: Any, *, owner_gateway: str, owner_generation: int) -> bool:
        return bool(
            isinstance(handle, GatewayHandle)
            and self.handles.get(handle.sandbox_id) is handle
            and handle.owner_gateway == owner_gateway
            and handle.owner_generation == owner_generation
            and handle.sdk_ready
            and not handle.stopping
            and not handle.task.done()
            and handle.native_process is not None
            and handle.native_process.poll() is None
        )

    async def pause(self, handle: GatewayHandle) -> None:
        await handle.kill()

    async def resume(self, *, sandbox_id: str, runner_pid: int, env: dict[str, str]) -> GatewayHandle:
        handle = self.handles.get(sandbox_id)
        if handle is None or handle.pid != runner_pid or handle.task.done():
            raise RuntimeError("The previous Copilot foreground executor is unavailable")
        return handle

    async def keepalive(self, handle: GatewayHandle, *, timeout_seconds: int) -> None:
        if handle.task.done():
            raise RuntimeError("The Copilot foreground executor ended")

    async def destroy(self, *, sandbox_id: str) -> None:
        handle = self.handles.get(sandbox_id)
        if handle is None:
            raise RuntimeError("The Copilot foreground executor is not locally owned")
        await handle.kill()

    async def verify_terminated(self, *, sandbox_id: str) -> bool | None:
        handle = self.handles.get(sandbox_id)
        return (
            None
            if handle is None
            else bool(
                handle.task.done()
                and handle.completion_task.done()
                and handle.cleaned
                and (handle.native_process is None or handle.native_process.poll() is not None)
            )
        )

    def forget_terminated(self, sandbox_id: str) -> None:
        handle = self.handles.get(sandbox_id)
        if handle is not None and handle.completion_task.done() and handle.cleaned:
            self.handles.pop(sandbox_id, None)

    async def stage_file(self, handle: GatewayHandle, path: str, data: bytes) -> None:
        from app.chat import runner

        if self.handles.get(handle.sandbox_id) is not handle or handle.stopping:
            raise RuntimeError("The foreground executor is unavailable")
        if path == runner._CONTEXT_RESTORE_PATH:
            target = handle.workdir / ".agnes-runtime" / "gateway" / "restored-context.md"
        elif path.startswith("/work/"):
            target = handle.workdir / path.removeprefix("/work/")
        else:
            raise ValueError("Unsupported foreground staging path")
        target.resolve().relative_to(handle.workdir.resolve())
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        target.write_bytes(data)

    async def prepare(self, *, chat_id: str, user_email: str) -> bool:
        return False
