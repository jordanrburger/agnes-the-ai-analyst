"""A scriptable fake Agnes server + subprocess helpers for `agnes chat --jsonl`.

Why a real local HTTP server, not a `MockTransport` / patched `httpx.Client`:
`tests/test_cli_chat_jsonl.py` drives `agnes chat --jsonl` as a genuine
*subprocess* (`spawn()` below) — there is no shared Python call stack to
monkeypatch into. The CLI process reads `AGNES_SERVER` from its own
environment and opens a real socket to it, so the test double has to be a
real socket too. This mirrors `tests/databricks_fake_warehouse.py`'s
approach for the Databricks connector (different wire protocol, same idea).

`FakeAgnes` implements just enough of the V1b agent-session API
(`app/api/agent_sessions.py` / `app/api/agent_sse.py`) for `cli/commands/
chat_jsonl.py` to drive a full session lifecycle against it: open/resume a
session, stream one turn's AG-UI SSE events, cancel, upload, delete. Every
response is driven by `FakeAgnes.script`, a plain dict the test mutates
in place before triggering the request that reads it.

`spawn()` + `Child` wrap the subprocess plumbing: writing one JSON command
per line to the child's stdin, and reading one JSON record per line back
off its stdout without ever blocking a test indefinitely — every `read`/
`read_until` call takes a deadline and raises `AssertionError` instead of
hanging forever, which is what lets a genuinely broken protocol
implementation fail a test in seconds instead of wedging the whole run.
"""

from __future__ import annotations

import json
import os
import queue
import select
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self

REPO_ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------
# The fake server
# --------------------------------------------------------------------------


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:
        # Every scenario this fake exists to drive on purpose disconnects a
        # socket mid-response (a killed child, a deliberately truncated
        # stream, an EPIPE test) — the stdlib default prints a full
        # traceback to stderr for each one. Silence it; the tests assert on
        # CLI-side behavior, not on this server's own log noise.
        pass


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: Any) -> None:
        pass

    # -- small helpers ------------------------------------------------------

    def _json(self, status: int, body: Any) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> Any:
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return {"_raw": raw.decode(errors="replace")}

    # -- routes ---------------------------------------------------------

    def do_GET(self) -> None:
        s: FakeAgnes = self.server.fake  # type: ignore[attr-defined]
        s.requests.append(("GET", self.path, {}))
        if self.path == "/api/chat/sessions":
            return self._json(200, s.script["sessions_rows"])
        if self.path.startswith("/api/v1/sessions/"):
            return self._json(
                s.script["get_status"],
                {
                    "session_id": s.script["session_id"],
                    "agent_id": s.script["agent_id"],
                    "state": s.script["state"],
                    "messages": s.script["messages"],
                },
            )
        self._json(404, {"detail": "no route"})

    def do_DELETE(self) -> None:
        s: FakeAgnes = self.server.fake  # type: ignore[attr-defined]
        s.requests.append(("DELETE", self.path, {}))
        if s.script.get("delete_hold") is not None:
            s.script["delete_hold"].wait(30)
        self.send_response(s.script["delete_status"])
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:
        s: FakeAgnes = self.server.fake  # type: ignore[attr-defined]
        body = self._body()
        s.requests.append(("POST", self.path, body))
        if self.path.startswith("/api/v1/agents/") and self.path.endswith("/sessions"):
            if s.script.get("create_hold") is not None:
                s.script["create_hold"].wait(30)
            if s.script["create_status"] == 201:
                return self._json(201, {"session_id": s.script["session_id"]})
            return self._json(s.script["create_status"], {"detail": {"code": "agent_not_found"}})
        if self.path.endswith("/messages"):
            return self._stream_turn(s)
        if self.path.endswith("/cancel"):
            if s.script.get("cancel_hold") is not None:
                s.script["cancel_hold"].wait(30)
            return self._json(s.script["cancel_status"], {})
        if self.path == "/api/chat/uploads":
            if s.script.get("upload_hold") is not None:
                s.script["upload_hold"].wait(30)
            return self._json(s.script["upload_status"], s.script["upload_body"])
        self._json(404, {"detail": "no route"})

    def _stream_turn(self, s: FakeAgnes) -> None:
        turn = s.script["turns"].pop(0)
        status = turn.get("status", 200)
        if status != 200:
            return self._json(status, turn.get("body", {"detail": {"code": "turn_in_flight"}}))
        if s.script.get("messages_hold") is not None:
            s.script["messages_hold"].wait(30)
        s.release.clear()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        for k, v in turn.get("headers", {}).items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        # No Content-Length / chunked encoding on this response — the
        # client reads until the connection closes, same as the real
        # AG-UI SSE endpoint. Force it closed once this handler returns
        # (or explicitly mid-stream, below) so that read-until-EOF is
        # actually satisfied rather than hanging.
        self.close_connection = True

        if "raw_records" in turn:
            for raw in turn["raw_records"]:
                try:
                    self.wfile.write(raw.encode())
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return
            return

        events = list(turn.get("events", []))
        if turn.get("big"):
            n = turn["big"]
            chunk = "x" * s.chunk_bytes
            full, rem = divmod(n, len(chunk))
            parts = [chunk] * full + ([chunk[:rem]] if rem else [])
            events = (
                [{"data": {"type": "RUN_STARTED"}}]
                + [{"data": {"type": "TEXT_MESSAGE_CONTENT", "delta": p}} for p in parts]
                + [{"data": {"type": "RUN_FINISHED"}}]
            )

        for i, ev in enumerate(events):
            if turn.get("hold_after") is not None and i == turn["hold_after"]:
                s.release.wait(60)
            rec = (f"id: {ev['id']}\n" if ev.get("id") else "") + (
                f"event: {ev['data'].get('type')}\ndata: {json.dumps(ev['data'])}\n\n"
            )
            try:
                self.wfile.write(rec.encode())
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return

        if turn.get("close_without_terminal"):
            try:
                self.connection.close()
            except OSError:
                pass


class FakeAgnes:
    """Scriptable stand-in for the Agnes server, over a real local socket.

    `.script` drives every response; the test mutates it directly before
    (or between) turns. `.requests` records every request as it arrives —
    `(method, path, parsed_json_body_or_empty_dict)` — in server-observed
    order, which is what lets a test assert request ordering across
    connections (e.g. a `/cancel` landing before the next `/messages`).

    `.release` (cleared at the start of every turn) is the one shared
    "continue streaming" gate a turn's `hold_after` blocks on;
    `create_hold` / `messages_hold` / `upload_hold` / `cancel_hold` /
    `delete_hold` are per-scenario `threading.Event`s the test installs
    into `.script` to hold a specific request open at a specific point.
    """

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, Any]] = []
        self.release = threading.Event()
        self.chunk_bytes = 64 * 1024
        self.script: dict[str, Any] = {
            "session_id": "s1",
            "agent_id": "a1",
            "create_status": 201,
            "get_status": 200,
            "state": "active",
            "messages": [],
            "turns": [],
            "cancel_status": 202,
            "cancel_hold": None,
            "delete_status": 204,
            "delete_hold": None,
            "upload_status": 200,
            "upload_body": {"ok": True},
            "sessions_rows": [],
            "create_hold": None,
            "messages_hold": None,
            "upload_hold": None,
        }
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None
        self.url = ""

    def start(self) -> Self:
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.fake = self  # type: ignore[attr-defined]
        port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="fake-agnes")
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.stop()


# --------------------------------------------------------------------------
# Subprocess helpers
# --------------------------------------------------------------------------


class Child:
    """One `agnes chat --jsonl` subprocess plus a non-blocking stdout reader.

    A daemon thread continuously drains `proc.stdout` into a queue so
    `read`/`read_until` can enforce their own deadlines instead of blocking
    on the OS pipe directly. `stop_reading()` halts that thread (used by
    the undrained-pipe test to let the pipe actually fill and back-pressure
    the child).
    """

    def __init__(self, proc: subprocess.Popen) -> None:
        self.proc = proc
        self._q: queue.Queue[bytes] = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._read_loop, daemon=True, name="chat-jsonl-test-reader")
        self._thread.start()

    def _read_loop(self) -> None:
        """Drain stdout via the raw fd, never through `proc.stdout`'s own API.

        `test_epipe_exits_without_hang` closes `proc.stdout` directly from
        the test's own thread to force the child into EPIPE. If this loop
        read through that same `io.BufferedReader` (`.readline()`), its
        internal per-stream lock is held for the duration of a blocking
        read — and since nothing is arriving yet (the server is deliberately
        holding), that `.close()` call would block forever waiting for the
        same lock instead of ever reaching the code, deadlocking the test
        rather than exercising it. Reading the integer fd directly with a
        bounded `select()` avoids sharing any lock with `proc.stdout`: a
        concurrent `close()` either wakes the pending `select()`/`read()` or,
        worst case, is only ever seen up to one poll interval late.
        """
        stream = self.proc.stdout
        assert stream is not None
        try:
            fd = stream.fileno()
        except (OSError, ValueError):
            return
        buf = b""
        while not self._stop.is_set():
            try:
                ready, _, _ = select.select([fd], [], [], 0.2)
            except OSError:
                break
            if not ready:
                continue
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break  # EOF
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self._q.put(line + b"\n")

    def send(self, obj: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(obj) + "\n").encode())
        self.proc.stdin.flush()

    def read(self, timeout: float = 10) -> dict:
        try:
            raw = self._q.get(timeout=timeout)
        except queue.Empty:
            raise AssertionError("child produced no record within timeout") from None
        return json.loads(raw)

    def read_until(self, type_: str, op_id: str | None = None, timeout: float = 10) -> list[dict]:
        deadline = time.monotonic() + timeout
        out: list[dict] = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(
                    f"child produced no {type_!r} record (op_id={op_id!r}) within timeout; got {out!r}"
                )
            try:
                raw = self._q.get(timeout=remaining)
            except queue.Empty:
                raise AssertionError(
                    f"child produced no {type_!r} record (op_id={op_id!r}) within timeout; got {out!r}"
                ) from None
            rec = json.loads(raw)
            out.append(rec)
            if rec.get("type") == type_ and (op_id is None or rec.get("op_id") == op_id):
                return out

    def exit_code(self, timeout: float = 5) -> int:
        try:
            rc = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise AssertionError("child did not exit within timeout") from None
        # A process killed by an unhandled signal (no handler installed
        # yet, e.g. mid-startup) reports a negative `returncode` on POSIX
        # (`-signum`) rather than the shell's 128+signum convention that
        # the rest of these tests assert against for an explicit
        # `os._exit(130/143)` — normalize both to the same number.
        return rc if rc >= 0 else 128 - rc

    def close_stdin(self) -> None:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.close()
        except OSError:
            pass

    def kill(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.kill()
            except OSError:
                pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    def stop_reading(self) -> None:
        self._stop.set()

    def remaining_output(self) -> bytes:
        """Bytes sitting in the queue beyond the last record a test consumed.

        Non-blocking: drains whatever the reader thread has already pulled
        off stdout right now. Used to prove nothing followed `CLI_EXIT`.
        """
        chunks: list[bytes] = []
        while True:
            try:
                chunks.append(self._q.get_nowait())
            except queue.Empty:
                break
        return b"".join(chunks)

    def stderr_text(self) -> str:
        """Best-effort snapshot of the child's stderr, for failure diagnostics."""
        try:
            assert self.proc.stderr is not None
            return self.proc.stderr.read().decode(errors="replace")
        except (OSError, ValueError):
            return ""


def spawn(fake: FakeAgnes, *argv: str, env_extra: dict[str, str] | None = None) -> Child:
    """Start `agnes chat <argv...>` as a subprocess wired to `fake`.

    `AGNES_CHAT_JSONL_HARD_EXIT_S=2` and `AGNES_CHAT_JSONL_STDIN_POLL_S=0.05`
    are baked in as defaults (every scenario using signals or the hard
    deadline stays fast without a per-test override); `env_extra` can
    override or add to them.
    """
    config_dir = tempfile.mkdtemp(prefix="agnes-chat-jsonl-")
    env = {
        **os.environ,
        "AGNES_SERVER": fake.url,
        "AGNES_TOKEN": "test",
        "AGNES_CONFIG_DIR": config_dir,
        "AGNES_NO_UPDATE_CHECK": "1",
        "PYTHONUNBUFFERED": "1",
        "AGNES_CHAT_JSONL_HARD_EXIT_S": "2",
        "AGNES_CHAT_JSONL_STDIN_POLL_S": "0.05",
        **(env_extra or {}),
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "cli.main", "chat", *argv],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=str(REPO_ROOT),
    )
    return Child(proc)
