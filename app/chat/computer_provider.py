from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.chat.docker_provider import EntryInfo
from app.chat.provider import RUNNER_UNREACHABLE_RC, SANDBOX_WORKDIR, _StreamReaderAdapter
from app.chat.workdir import user_root_dir
from src.agent_runs import COMPLETION_EXECUTOR_END
from src.computers import service as computers_service
from src.computers.errors import ComputerError
from src.computers.runner_client import (
    ComputersRunnerClient,
    ComputersRunnerError,
    ComputersRunnerUnavailable,
    runner_client,
)
from src.repositories import chat_session_repo, computers_repo, users_repo

logger = logging.getLogger(__name__)

SANDBOX_ID_PREFIX = "computer:"
GUEST_HOME = "/home/agent"
GUEST_PATH = "/opt/agnes-runner/.venv/bin:/usr/local/bin:/usr/bin:/bin"
BOOT_FILES = ("/tmp/agnes-cli", "/tmp/agnes-context.md", "/tmp/agnes-history.md")
SESSION_DIR_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
STREAM_RECONNECT_ATTEMPTS = 5
STREAM_RECONNECT_DELAY = 2.0
STREAM_UNAVAILABLE_ATTEMPTS = 60
NOT_READY = "computer_not_ready"
NOT_READY_BACKOFF = (2.0, 4.0, 8.0, 15.0)
NOT_READY_BUDGET = 120.0
SESSION_EXISTS = "session_exists"
ORPHAN_EXIT_POLLS = 20
ORPHAN_EXIT_POLL_SECONDS = 0.25
PLUGIN_RESET_DONE = "agnes-plugin-installs-cleared"
PLUGIN_RESET_SCRIPT = (
    r"""
import json, os, shutil, sys
marketplace = sys.argv[1]
suffix = "@" + marketplace
claude_dir = os.path.join(os.environ["HOME"], ".claude")
plugins = os.path.join(claude_dir, "plugins")
files = {
    "settings": os.path.join(claude_dir, "settings.json"),
    "installed": os.path.join(plugins, "installed_plugins.json"),
    "known": os.path.join(plugins, "known_marketplaces.json"),
}


def load(path):
    if not os.path.lexists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise SystemExit(5)
    return data


def section(data, key):
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise SystemExit(6)
    return value


def strip(data, name):
    if name == "settings":
        enabled = section(data, "enabledPlugins")
        for key in [k for k in enabled if k.endswith(suffix)]:
            del enabled[key]
        section(data, "extraKnownMarketplaces").pop(marketplace, None)
    elif name == "installed":
        installed = section(data, "plugins")
        for key in [k for k in installed if k.endswith(suffix)]:
            del installed[key]
    else:
        data.pop(marketplace, None)


def leftover(data, name):
    if name == "settings":
        return any(k.endswith(suffix) for k in section(data, "enabledPlugins")) or marketplace in section(
            data, "extraKnownMarketplaces"
        )
    if name == "installed":
        return any(k.endswith(suffix) for k in section(data, "plugins"))
    return marketplace in data


for name, path in files.items():
    data = load(path)
    if data is None:
        continue
    strip(data, name)
    staged = path + ".agnes-tmp"
    with open(staged, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(staged, path)
for tree in (os.path.join(plugins, "cache", marketplace), os.path.join(plugins, "marketplaces", marketplace)):
    if os.path.islink(tree) or os.path.isfile(tree):
        os.unlink(tree)
    elif os.path.lexists(tree):
        shutil.rmtree(tree)
for name, path in files.items():
    data = load(path)
    if data is not None and leftover(data, name):
        raise SystemExit(3)
for tree in (os.path.join(plugins, "cache", marketplace), os.path.join(plugins, "marketplaces", marketplace)):
    if os.path.lexists(tree):
        raise SystemExit(4)
print("%s")
"""
    % PLUGIN_RESET_DONE
)


def boot_dir_for(session_id: str) -> str:
    return f"/work/{session_id}/tmp"


def sandbox_id_for(computer_id: str, session_id: str) -> str:
    return f"{SANDBOX_ID_PREFIX}{computer_id}:{session_id}"


def parse_sandbox_id(sandbox_id: str) -> tuple[str, str]:
    if not sandbox_id.startswith(SANDBOX_ID_PREFIX):
        raise ValueError(f"not a computer sandbox id: {sandbox_id!r}")
    computer_id, _, session_id = sandbox_id[len(SANDBOX_ID_PREFIX) :].partition(":")
    if not computer_id or not session_id:
        raise ValueError(f"malformed computer sandbox id: {sandbox_id!r}")
    return computer_id, session_id


class ComputerGone(RuntimeError):
    pass


def _runner_error(exc: ComputersRunnerError) -> ComputerError:
    return ComputerError(502, "computers_runner_error", str(exc))


class _ComputerFiles:
    def __init__(
        self, client: ComputersRunnerClient, name: str, boot_dir: str | None = None, share_root: Path | None = None
    ) -> None:
        self._client = client
        self._name = name
        self._boot_dir = boot_dir
        self._share_root = share_root

    def _remap(self, path: str) -> str:
        if self._boot_dir and any(path == name or path.startswith(f"{name}/") for name in BOOT_FILES):
            return self._boot_dir + path[len("/tmp") :]
        return path

    def _host(self, path: str) -> Path | None:
        if self._share_root is None or not path.startswith("/"):
            return None
        root = self._share_root.resolve()
        target = Path(os.path.normpath(path))
        if target != root and root not in target.parents:
            return None
        resolved = target.resolve()
        return resolved if resolved == root or root in resolved.parents else None

    async def list(self, path: str) -> list[EntryInfo]:
        path = self._remap(path)
        host = self._host(path)
        if host is not None:
            return await asyncio.to_thread(_host_list, host)
        rows = await asyncio.to_thread(self._client.list_files, self._name, path)
        return [
            EntryInfo(
                name=str(r.get("name") or ""),
                path=str(r.get("path") or ""),
                type=str(r.get("type") or "FILE"),
                size=int(r["size"]) if isinstance(r.get("size"), (int, float)) else None,
                mtime=int(r["mtime"]) if isinstance(r.get("mtime"), (int, float)) else None,
            )
            for r in rows
        ]

    async def read(self, path: str, format: str = "bytes") -> Any:
        path = self._remap(path)
        host = self._host(path)
        if host is not None:
            data = await asyncio.to_thread(host.read_bytes)
        else:
            data = await asyncio.to_thread(self._client.read_file, self._name, path)
        if format == "bytes":
            return data
        return data.decode("utf-8", errors="replace")

    async def write(self, path: str, data: bytes | str) -> None:
        path = self._remap(path)
        payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        host = self._host(path)
        if host is not None:
            await asyncio.to_thread(_host_write, host, payload)
            return
        await asyncio.to_thread(self._client.write_file, self._name, path, payload)


def _host_list(directory: Path) -> list[EntryInfo]:
    rows = []
    for entry in sorted(os.scandir(directory), key=lambda e: e.name):
        info = entry.stat(follow_symlinks=False)
        kind = "symlink" if entry.is_symlink() else "dir" if entry.is_dir() else "file"
        rows.append(EntryInfo(name=entry.name, path=entry.path, type=kind, size=info.st_size, mtime=int(info.st_mtime)))
    return rows


def _host_write(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)


async def _remove_session_dir(client: ComputersRunnerClient, name: str, session_id: str) -> None:
    if not SESSION_DIR_ID.fullmatch(session_id):
        return
    try:
        await asyncio.to_thread(client.exec, name, ["rm", "-rf", "--", f"/work/{session_id}"], 30)
    except Exception:
        logger.warning("removing /work/%s in computer %s failed", session_id, name, exc_info=True)


class _StdinWriter:
    def __init__(self, client: ComputersRunnerClient, name: str, session_id: str) -> None:
        self._client = client
        self._name = name
        self._session_id = session_id
        self._buf = bytearray()
        self._closed = False

    def write(self, data) -> None:
        if self._closed:
            raise RuntimeError("stdin closed")
        if isinstance(data, str):
            data = data.encode("utf-8", errors="replace")
        self._buf.extend(data)

    async def drain(self) -> None:
        if not self._buf:
            return
        payload = bytes(self._buf)
        self._buf.clear()
        await self._client.session_stdin_async(self._name, self._session_id, payload)

    def close(self) -> None:
        self._closed = True

    async def wait_closed(self) -> None:
        return None


@dataclass
class ComputerSessionHandle:
    pid: int
    sandbox_id: str
    computer_name: str
    session_id: str
    stdin: _StdinWriter
    stdout: _StreamReaderAdapter
    stderr: _StreamReaderAdapter
    _client: ComputersRunnerClient
    boot_dir: str | None = None
    share_root: Path | None = None
    _open_stream: Callable[[int | None, int | None], Any] | None = None
    _positions: dict[str, int | None] = field(default_factory=lambda: {"stdout": None, "stderr": None})
    _sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    _final_status: dict | None = None
    _stream: Any = None
    _pump_task: asyncio.Task | None = None
    _exit_event: asyncio.Event = field(default_factory=asyncio.Event)
    _detached: bool = False

    @property
    def files(self) -> _ComputerFiles:
        return _ComputerFiles(self._client, self.computer_name, self.boot_dir, self.share_root)

    def _start_pump(self) -> None:
        self._pump_task = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        cancelled = False
        attempts = 0
        try:
            while True:
                try:
                    async for stream, payload, offset in self._stream:
                        attempts = 0
                        if offset is not None:
                            self._positions[stream] = offset + len(payload)
                        if stream == "stderr":
                            self.stderr.feed(payload)
                        else:
                            self.stdout.feed(payload)
                    break
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.debug("computer session %s stream failed", self.sandbox_id, exc_info=True)
                attempts += 1
                if attempts > STREAM_RECONNECT_ATTEMPTS or not await self._reconnect():
                    break
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if not cancelled:
                stream, self._stream = self._stream, None
                if stream is not None:
                    with contextlib.suppress(Exception):
                        await stream.aclose()
            self.stdout.feed_eof()
            self.stderr.feed_eof()
            self._exit_event.set()

    async def _reconnect(self) -> bool:
        unavailable = 0
        while True:
            await self._sleep(STREAM_RECONNECT_DELAY)
            try:
                status = await asyncio.to_thread(self._client.session_status, self.computer_name, self.session_id)
                break
            except ComputersRunnerUnavailable:
                unavailable += 1
                if unavailable < STREAM_UNAVAILABLE_ATTEMPTS:
                    continue
                logger.warning(
                    "computer session %s: the sidecar stayed unreachable after a stream drop", self.sandbox_id
                )
                return False
            except Exception:
                logger.warning(
                    "computer session %s: status lookup failed after a stream drop", self.sandbox_id, exc_info=True
                )
                return False
        if status.get("state") not in ("running", "stopped") or self._open_stream is None:
            self._final_status = status
            return False
        old, self._stream = self._stream, None
        if old is not None:
            with contextlib.suppress(Exception):
                await old.aclose()
        self._stream = self._open_stream(self._positions["stdout"], self._positions["stderr"])
        return True

    async def _detach(self) -> None:
        self._detached = True
        task, self._pump_task = self._pump_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        stream, self._stream = self._stream, None
        if stream is not None:
            with contextlib.suppress(Exception):
                await stream.aclose()
        self.stdout.feed_eof()
        self.stderr.feed_eof()
        self._exit_event.set()

    async def wait(self) -> int:
        await self._exit_event.wait()
        if self._detached:
            return 0
        status = self._final_status
        if status is None:
            try:
                status = await asyncio.to_thread(self._client.session_status, self.computer_name, self.session_id)
            except ComputersRunnerUnavailable:
                logger.warning("computer session %s: runner unreachable after stream end", self.sandbox_id)
                return RUNNER_UNREACHABLE_RC
            except Exception:
                logger.warning(
                    "computer session %s: status lookup failed after stream end", self.sandbox_id, exc_info=True
                )
                return -1
        if status.get("state") == "running":
            return -1
        code = status.get("exit_code")
        return int(code) if code is not None else -1

    async def kill(self, *, grace_sec: float = 5.0) -> None:
        await self._detach()
        try:
            await asyncio.wait_for(
                asyncio.to_thread(self._client.session_signal, self.computer_name, self.session_id, "KILL"),
                timeout=max(grace_sec, 1.0) + 10.0,
            )
            await _remove_session_dir(self._client, self.computer_name, self.session_id)
        except ComputersRunnerError as exc:
            if exc.status_code == 404:
                logger.info("computer session %s: already gone on kill", self.sandbox_id)
            else:
                logger.warning("computer session %s: kill failed", self.sandbox_id, exc_info=True)
        except Exception:
            logger.warning("computer session %s: kill failed", self.sandbox_id, exc_info=True)


class ComputerSandboxProvider:
    syncs_workspace: bool = True
    enforces_action_mode: bool = True
    verifies_termination = True
    done_provenance = True
    done_completion_default = COMPLETION_EXECUTOR_END
    can_prepare = True

    def __init__(
        self,
        client: ComputersRunnerClient | None = None,
        data_dir: Path | None = None,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client_override = client
        self._data_dir = data_dir
        self._sleep = sleep

    @property
    def _client(self) -> ComputersRunnerClient:
        return self._client_override or runner_client()

    @staticmethod
    def _stage_runner(workdir: Path) -> None:
        try:
            src = (Path(__file__).with_name("runner.py")).read_text(encoding="utf-8")
            (workdir / "runner.py").write_text(src, encoding="utf-8")
        except OSError:
            logger.exception("failed to stage runner.py into %s", workdir)

    @staticmethod
    def _guest_command(argv: list[str], workdir: Path) -> list[str]:
        prefix = f"{SANDBOX_WORKDIR}/"
        guest = [str(workdir / a[len(prefix) :]) if a.startswith(prefix) else a for a in argv]
        return ["/bin/sh", "-c", 'cd "$0" && exec "$@"', str(workdir), *guest]

    @staticmethod
    def _share_root(computer_id: str) -> Path | None:
        row = computers_repo().get(computer_id)
        owner = users_repo().get_by_id(row["owner_user_id"]) if row else None
        return user_root_dir(str(owner["email"])) if owner else None

    @staticmethod
    async def _computer_name(computer_id: str) -> str:
        row = await asyncio.to_thread(computers_repo().get, computer_id)
        if row is None:
            raise ComputerGone(f"computer {computer_id} no longer exists")
        return str(row["incus_name"])

    async def _session_up(
        self, name: str, session_id: str, argv: list[str], env: dict[str, str], cwd: str | None
    ) -> dict:
        client = self._client
        waited = 0.0
        attempt = 0
        orphan_cleared = False
        while True:
            try:
                return await asyncio.to_thread(client.session_up, name, session_id, argv, env, cwd)
            except ComputersRunnerError as exc:
                if exc.status_code == 409 and exc.detail == SESSION_EXISTS and not orphan_cleared:
                    orphan_cleared = True
                    await self._end_orphan(name, session_id)
                    continue
                if exc.status_code != 503 or exc.detail != NOT_READY:
                    raise _runner_error(exc) from exc
                delay = NOT_READY_BACKOFF[min(attempt, len(NOT_READY_BACKOFF) - 1)]
                if waited + delay > NOT_READY_BUDGET:
                    raise ComputerError(503, NOT_READY, "The computer did not become ready in time.") from exc
                await self._sleep(delay)
                waited += delay
                attempt += 1

    async def _exec_when_ready(self, name: str, cmd: list[str], timeout: int) -> tuple[int, bytes, bytes]:
        waited = 0.0
        attempt = 0
        while True:
            try:
                return await asyncio.to_thread(self._client.exec, name, cmd, timeout)
            except ComputersRunnerError as exc:
                if exc.status_code != 503 or exc.detail != NOT_READY:
                    raise _runner_error(exc) from exc
                delay = NOT_READY_BACKOFF[min(attempt, len(NOT_READY_BACKOFF) - 1)]
                if waited + delay > NOT_READY_BUDGET:
                    raise ComputerError(503, NOT_READY, "The computer did not become ready in time.") from exc
                await self._sleep(delay)
                waited += delay
                attempt += 1

    async def _clear_boot_dir(self, name: str, session_id: str) -> None:
        if not SESSION_DIR_ID.fullmatch(session_id):
            raise RuntimeError(f"invalid session id for a computer boot dir: {session_id!r}")
        code, _, err = await self._exec_when_ready(name, ["rm", "-rf", "--", boot_dir_for(session_id)], 30)
        if code != 0:
            raise ComputerError(
                502,
                "computers_runner_error",
                f"clearing the boot files of {session_id} failed: {err.decode(errors='replace').strip()}",
            )

    async def _end_orphan(self, name: str, session_id: str) -> None:
        logger.info(
            "computer %s: ending the runner left behind by session %s before starting it again", name, session_id
        )
        try:
            await asyncio.to_thread(self._client.session_signal, name, session_id, "KILL")
        except ComputersRunnerError:
            return
        for _ in range(ORPHAN_EXIT_POLLS):
            try:
                status = await asyncio.to_thread(self._client.session_status, name, session_id)
            except ComputersRunnerError:
                return
            if status.get("state") != "running":
                return
            await self._sleep(ORPHAN_EXIT_POLL_SECONDS)

    async def spawn(
        self,
        *,
        workdir: Path,
        env: dict[str, str],
        argv: list[str],
        sandbox_template: str | None = None,
        computer: dict,
    ) -> ComputerSessionHandle:
        session_id = (env.get("AGNES_SESSION_ID") or "").strip()
        if not session_id:
            raise RuntimeError("AGNES_SESSION_ID missing from sandbox env — refusing to spawn in a computer")
        from app.auth.scoring_identity import session_is_scoring
        from app.chat.manager import SessionRuntimeUnavailable

        try:
            stored = await asyncio.to_thread(lambda: chat_session_repo().get_session(session_id))
        except Exception as exc:
            logger.warning("computer %s: session %s could not be read before spawn", computer.get("id"), session_id)
            raise SessionRuntimeUnavailable("computer_session_unreadable") from exc
        if session_is_scoring(stored):
            raise SessionRuntimeUnavailable("brain_score_runtime_unsupported")
        if computer.get("status") != "running":
            computer = await asyncio.to_thread(computers_service.start, computer)
        self._stage_runner(workdir)
        name = str(computer["incus_name"])
        boot_dir = boot_dir_for(session_id)
        guest_env = {
            **env,
            "HOME": GUEST_HOME,
            "PATH": GUEST_PATH,
            "AGNES_BOOT_DIR": boot_dir,
            "AGNES_ON_COMPUTER": "1",
        }
        await self._clear_boot_dir(name, session_id)
        started = await self._session_up(name, session_id, self._guest_command(argv, workdir), guest_env, None)
        try:
            try:
                await asyncio.to_thread(computers_service.touch, computer)
            except Exception:
                logger.warning(
                    "touching computer %s failed after the session started", computer.get("id"), exc_info=True
                )
            return self._attach(
                computer,
                name,
                session_id,
                pid=int(started.get("pid") or 1),
                replay=True,
                share_root=workdir.parents[1],
            )
        except BaseException:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(self._client.session_signal, name, session_id, "KILL")
            raise

    def _attach(
        self,
        computer: dict | None,
        name: str,
        session_id: str,
        *,
        pid: int,
        replay: bool,
        computer_id: str | None = None,
        share_root: Path | None = None,
    ) -> ComputerSessionHandle:
        client = self._client
        cid = computer_id or str((computer or {})["id"])
        handle = ComputerSessionHandle(
            pid=pid,
            sandbox_id=sandbox_id_for(cid, session_id),
            computer_name=name,
            session_id=session_id,
            stdin=_StdinWriter(client, name, session_id),
            stdout=_StreamReaderAdapter(),
            stderr=_StreamReaderAdapter(),
            _client=client,
            boot_dir=boot_dir_for(session_id),
            share_root=share_root,
            _open_stream=lambda out, err: client.session_stream(name, session_id, False, out, err),
            _positions={"stdout": 0, "stderr": 0} if replay else {"stdout": None, "stderr": None},
            _sleep=self._sleep,
            _stream=client.session_stream(name, session_id, replay),
        )
        handle._start_pump()
        return handle

    async def held_session_ids(self, name: str) -> list[str]:
        try:
            return list(await asyncio.to_thread(self._client.list_sessions, name, include_stopped=True))
        except ComputersRunnerError as exc:
            raise _runner_error(exc) from exc

    async def end_session(self, name: str, session_id: str) -> None:
        try:
            await asyncio.to_thread(self._client.session_signal, name, session_id, "KILL")
        except ComputersRunnerError as exc:
            if exc.status_code != 409:
                raise _runner_error(exc) from exc
        await _remove_session_dir(self._client, name, session_id)

    async def pause(self, handle: ComputerSessionHandle) -> None:
        await handle._detach()
        await asyncio.to_thread(self._client.session_signal, handle.computer_name, handle.session_id, "STOP")

    async def resume(self, *, sandbox_id: str, runner_pid: int, env: dict[str, str]) -> ComputerSessionHandle:
        computer_id, session_id = parse_sandbox_id(sandbox_id)
        row = await asyncio.to_thread(computers_repo().get, computer_id)
        if row is None or row.get("status") != "running":
            raise RuntimeError(f"computer {computer_id} is not running — cannot resume {sandbox_id}")
        name = str(row["incus_name"])
        try:
            status = await asyncio.to_thread(self._client.session_status, name, session_id)
        except ComputersRunnerError as exc:
            raise RuntimeError(f"computer session {sandbox_id} is gone ({exc.status_code}) — cannot resume") from exc
        if status.get("state") not in ("running", "stopped"):
            raise RuntimeError(f"computer session {sandbox_id} is {status.get('state')!r} — cannot resume")
        await asyncio.to_thread(self._client.session_signal, name, session_id, "CONT")
        share_root = await asyncio.to_thread(self._share_root, computer_id)
        return self._attach(
            None, name, session_id, pid=runner_pid, replay=False, computer_id=computer_id, share_root=share_root
        )

    async def keepalive(self, handle: ComputerSessionHandle, *, timeout_seconds: int) -> None:
        computer_id, _ = parse_sandbox_id(handle.sandbox_id)
        await asyncio.to_thread(computers_service.touch, {"id": computer_id})

    async def destroy(self, *, sandbox_id: str) -> None:
        try:
            computer_id, session_id = parse_sandbox_id(sandbox_id)
            name = await self._computer_name(computer_id)
            await asyncio.to_thread(self._client.session_signal, name, session_id, "KILL")
            await _remove_session_dir(self._client, name, session_id)
        except ComputerGone:
            logger.info("destroy: computer of %s is already gone", sandbox_id)
        except Exception:
            logger.info("destroy: computer session removal failed for %s", sandbox_id, exc_info=True)

    async def verify_terminated(self, *, sandbox_id: str) -> bool | None:
        try:
            computer_id, session_id = parse_sandbox_id(sandbox_id)
            name = await self._computer_name(computer_id)
            status = await asyncio.to_thread(self._client.session_status, name, session_id)
        except ComputerGone:
            logger.info("verify_terminated: computer of %s is already gone", sandbox_id)
            return True
        except ComputersRunnerError as exc:
            return True if exc.status_code == 404 else None
        except Exception:
            logger.info("verify_terminated: status lookup failed for %s", sandbox_id, exc_info=True)
            return None
        state = status.get("state")
        if state == "exited":
            return True
        if state in ("running", "stopped"):
            return False
        return None

    async def clear_plugin_installs(self, computer: dict) -> bool:
        from app.chat.marketplace_payload import MARKETPLACE_NAME

        try:
            if computer.get("status") != "running":
                computer = await asyncio.to_thread(computers_service.start, computer)
            code, out, err = await self._exec_when_ready(
                str(computer["incus_name"]), ["python3", "-c", PLUGIN_RESET_SCRIPT, MARKETPLACE_NAME], 60
            )
        except Exception:
            logger.warning("clearing plugin installs on computer %s failed", computer.get("id"), exc_info=True)
            return False
        if code != 0 or out.strip() != PLUGIN_RESET_DONE.encode():
            logger.warning(
                "clearing plugin installs on computer %s was not confirmed (exit %s): %s",
                computer.get("id"),
                code,
                err.decode(errors="replace").strip()[-500:],
            )
            return False
        return True

    async def stage_file(self, handle: ComputerSessionHandle, path: str, data: bytes | str) -> None:
        await handle.files.write(path, data)

    async def prepare(self, *, chat_id: str, user_email: str, computer: dict | None = None) -> bool:
        try:
            if computer is None:
                user = await asyncio.to_thread(users_repo().get_by_email, user_email)
                if not user:
                    return False
                computer = await asyncio.to_thread(computers_repo().get_default, user["id"])
            if computer is None or computer["status"] == "running":
                return False
            await asyncio.to_thread(computers_service.start, computer)
        except Exception:
            logger.debug("prepare: starting the computer failed for %s", chat_id, exc_info=True)
            return False
        return True
