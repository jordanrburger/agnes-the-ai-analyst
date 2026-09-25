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
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self
from urllib.parse import parse_qs

REPO_ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------
# The fake server
# --------------------------------------------------------------------------


# Set by `_Handler` at the top of every do_GET/do_POST/do_DELETE so
# `_Server.handle_error` — which only gets `(request, client_address)`, not
# the handler instance — can still report which path was being served.
# One `_Handler` runs per connection on its own thread (`ThreadingHTTPServer`),
# and `handle_error` runs on that SAME thread when that handler's dispatch
# raises, so a thread-local is exactly the right scope: no cross-request
# leakage, no lock needed.
_current_path: threading.local = threading.local()


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:
        """Silence expected disconnects; surface everything else loudly.

        Every scenario this fake exists to drive on purpose disconnects a
        socket mid-response (a killed child, a deliberately truncated
        stream, an EPIPE test) — those come through as `BrokenPipeError`/
        `ConnectionResetError` and are exactly what several tests assert as
        legitimate outcomes, so they stay silent (matching the stdlib
        default's traceback-suppression intent, without the traceback
        noise). Anything else — `turns.pop(0)` on a turn the test forgot to
        script, a missing `script` key, a bad `json.dumps` — is a bug in
        the fake server's own scenario setup, not product behavior, and
        would otherwise present to the CLI as an ordinary closed
        connection, indistinguishable from the legitimate cases above.
        Recording it on `fake.errors` (checked by the `fake` fixture at
        teardown) turns that into a loud, attributable test failure instead
        of a silently-wrong pass.
        """
        exc_type, exc, _tb = sys.exc_info()
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        fake = getattr(self, "fake", None)
        if fake is not None and exc is not None:
            fake.errors.append(
                {
                    "type": exc_type.__name__ if exc_type is not None else "?",
                    "message": str(exc),
                    "path": getattr(_current_path, "value", "?"),
                }
            )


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
        _current_path.value = self.path
        s: FakeAgnes = self.server.fake  # type: ignore[attr-defined]
        s.requests.append(("GET", self.path, {}))
        if self.path == "/api/chat/sessions":
            return self._json(200, s.script["sessions_rows"])
        path, _, query = self.path.partition("?")
        if path.startswith("/api/v1/sessions/") and path.endswith("/artifacts"):
            # The listing is paged, so this fake pages too: `artifacts_pages`
            # maps a cursor (`None` for the first page) to the envelope to
            # serve, and `artifacts_body` remains the single-page default.
            pages = s.script.get("artifacts_pages")
            if pages is not None:
                cursor = parse_qs(query).get("cursor", [None])[0]
                body = pages.get(cursor)
                if body is None:
                    return self._json(400, {"detail": {"code": "invalid_cursor"}})
                return self._json(s.script["artifacts_status"], body)
            return self._json(s.script["artifacts_status"], s.script["artifacts_body"])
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
        if self.path == "/api/me":
            return self._json(200, s.script["me"])
        # Fix round 1, M1: `/api/library` only — NOT `startswith`, which used
        # to also swallow `GET /api/library/{kind}/{id}` (`library show`) and
        # `/api/library/{kind}/{id}/membership`, silently answering both with
        # the list envelope. Each sub-path has its own route below.
        if self.path == "/api/library" or self.path.startswith("/api/library?"):
            return self._json(200, s.script["library"])
        if path.startswith("/api/library/files/"):
            # `agnes library upload` reads its new row back through here
            # (`app/api/library.py`'s files route: the same `{row, detail,
            # access}` envelope `library show` prints).
            return self._json(200, s.library_envelope(s.script["upload_row"]))
        if path.startswith("/api/library/"):
            kind, _, item_id = path[len("/api/library/") :].partition("/")
            row = s.library_row(kind, item_id)
            if row is None:
                return self._json(404, {"detail": "not_found"})
            return self._json(200, s.library_envelope(row))
        if self.path == "/api/knowledge/search" or self.path.startswith("/api/knowledge/search?"):
            return self._json(200, s.script["search"])
        self._json(404, {"detail": "no route"})

    def do_DELETE(self) -> None:
        _current_path.value = self.path
        s: FakeAgnes = self.server.fake  # type: ignore[attr-defined]
        s.requests.append(("DELETE", self.path, {}))
        if self.path.startswith("/api/library/") and self.path.endswith("/membership"):
            return self._library_membership(s, member=False)
        if s.script.get("delete_hold") is not None:
            s.script["delete_hold"].wait(30)
        self.send_response(s.script["delete_status"])
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:
        _current_path.value = self.path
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
        if "/approvals/" in self.path:
            if s.script.get("answer_hold") is not None:
                s.script["answer_hold"].wait(30)
            return self._json(s.script["approve_status"], s.script["approve_body"])
        if "/questions/" in self.path:
            if s.script.get("answer_hold") is not None:
                s.script["answer_hold"].wait(30)
            return self._json(s.script["answer_status"], s.script["answer_body"])
        if self.path.endswith("/cancel"):
            # Set BEFORE the hold: the CLI's local pending-cancel reservation
            # (a synchronous, in-process state-lock update) always happens
            # before its control worker makes this HTTP call, so a test
            # blocking on this event — instead of racing a `cancel` command
            # against some other action with no ordering guarantee between
            # them — has a deterministic proof that the cancel was already
            # registered, not just sent.
            s.cancel_received.set()
            if s.script.get("cancel_hold") is not None:
                s.script["cancel_hold"].wait(30)
            return self._json(s.script["cancel_status"], {})
        if self.path == "/api/chat/uploads":
            if s.script.get("upload_hold") is not None:
                s.script["upload_hold"].wait(30)
            return self._json(s.script["upload_status"], s.script["upload_body"])
        if self.path.startswith("/api/library/") and self.path.endswith("/membership"):
            return self._library_membership(s, member=True)
        # `agnes library upload`: `POST /api/collections` then
        # `POST /api/collections/{id}/files` (`cli/commands/library.py`).
        if self.path == "/api/collections":
            row = s.script["upload_row"]
            return self._json(201, {"id": row["id"], "name": body.get("name")})
        if self.path.startswith("/api/collections/") and self.path.endswith("/files"):
            return self._json(200, {"files": []})
        self._json(404, {"detail": "no route"})

    def _library_membership(self, s: FakeAgnes, *, member: bool) -> None:
        """`POST|DELETE /api/library/{kind}/{id}/membership` — answers
        `{"row": ...}` (201 on a real add), the shape `app/api/library.py`'s
        add/remove routes return and `agnes library add|remove --json`
        echoes."""
        kind, _, rest = self.path[len("/api/library/") :].partition("/")
        item_id = rest[: -len("/membership")]
        row = s.library_row(kind, item_id)
        if row is None:
            return self._json(404, {"detail": "not_found"})
        row = json.loads(json.dumps(row))
        row["access"]["member"] = member
        return self._json(201 if member else 200, {"row": row})

    def _stream_turn(self, s: FakeAgnes) -> None:
        turn = s.script["turns"].pop(0)
        status = turn.get("status", 200)
        if status != 200:
            return self._json(status, turn.get("body", {"detail": {"code": "turn_in_flight"}}))
        if s.script.get("messages_hold") is not None:
            s.script["messages_hold"].wait(30)
        s.release.clear()
        s.holding.clear()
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
                # Announce the hold BEFORE waiting on it: a test that wants
                # the CLI to be mid-turn — with events still to come — needs
                # to know the stream is actually parked, not guess from
                # "some record arrived" (which proves nothing about what is
                # still ahead).
                s.holding.set()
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

        if turn.get("reset_connection"):
            # A plain `.close()` (above) sends a graceful FIN: for an
            # `HTTP/1.1` response with no `Content-Length` and no chunked
            # encoding, "the peer closed the connection" IS the documented
            # end-of-body signal, so the client reads it as a clean (if
            # early) stream end, not an error — that is what
            # `close_without_terminal` exercises (`TURN_END truncated`).
            # Golden `transport_uncertain` needs a genuine transport-level
            # failure instead (`TURN_END transport_error`), which requires
            # a TCP RST rather than a FIN: `SO_LINGER` with a zero timeout
            # makes the kernel discard any unsent/unacked data and RST the
            # connection on `close()` instead of finishing the handshake.
            try:
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            except OSError:
                pass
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
    "continue streaming" gate a turn's `hold_after` blocks on, and
    `.holding` is set the moment a turn actually parks on it — a test that
    needs the CLI to be mid-turn waits for that, rather than inferring it
    from a record that happens to have arrived;
    `create_hold` / `messages_hold` / `upload_hold` / `cancel_hold` /
    `delete_hold` / `answer_hold` are per-scenario `threading.Event`s the
    test installs into `.script` to hold a specific request open at a
    specific point (`answer_hold` blocks both `/approvals/` and
    `/questions/` responses, for exercising the CLI's answer-lane
    backpressure).
    `.cancel_received` is set the instant a `/cancel` request arrives
    (before any `cancel_hold` wait) — a test can block on it for a
    deterministic proof that the CLI's local pending-cancel state is
    already registered, instead of racing a `cancel` command against some
    other action with no ordering guarantee between them.
    `.errors` collects any handler exception that isn't an expected
    disconnect — see `_Server.handle_error` — and is asserted empty by the
    `fake` fixture at teardown.
    """

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, Any]] = []
        self.release = threading.Event()
        #: Set the instant a turn parks on its `hold_after` point, cleared
        #: with `release` at the start of every turn. Lets a test synchronise
        #: on "the stream is held, and there is more to send" instead of
        #: inferring it from a record it happened to read.
        self.holding = threading.Event()
        self.cancel_received = threading.Event()
        self.chunk_bytes = 64 * 1024
        # Populated by `_Server.handle_error` for any exception that isn't
        # an expected disconnect (`BrokenPipeError`/`ConnectionResetError`)
        # — a bug in a test's own scenario script, not product behavior.
        # The `fake` fixture asserts this is empty at teardown.
        self.errors: list[dict[str, str]] = []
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
            # `/api/me`, `/api/library`, `/api/knowledge/search` (Task 12).
            # Provenance (fix round 1, C2): each body below was checked,
            # read-only, against the real server tree on
            # `pd-desktop-web-ia-parity` — the branch that implements this
            # desktop build's CLI/server dependency (spec 8,
            # `CLIRequirements.step1Release` 0.102.0) — not invented from the
            # desktop's own expectations. Field names are snake_case, since
            # the desktop's `AgnesCLIOutputParser` decodes with
            # `.convertFromSnakeCase`.
            #
            # `me`: matches `app/api/me.py` (the body `GET /api/me` returns,
            # which `cli/commands/auth.py`'s `agnes whoami --json` echoes
            # verbatim plus `"source": "server"`) field for field.
            "me": {
                "account_id": "u_1",
                "name": "Fake Agnes",
                "first_name": "Fake",
                "email": "fake@example.com",
                "is_admin": False,
                "admin_elevated": False,
                "credential": "test",
                "features": {
                    "can_chat": True,
                    "can_agent_profiles": True,
                    "can_news": False,
                    "password_auth": False,
                    "data_apps": False,
                },
                "brand": {"name": "Agnes"},
                "instance": {"id": "i_1", "web_url": "https://example.com"},
                "journey": None,
            },
            # `library`: matches `app/api/library.py` (the body `GET
            # /api/library` returns, which `cli/commands/library.py`'s
            # `agnes library list --json` echoes verbatim) — `load_errors`
            # (optional, additive) is the only field this fixture omits.
            "library": {
                "generated_for": {
                    "account_id": "u_1",
                    "instance_id": "i_1",
                    "credential": "test",
                },
                "definitions": {
                    "semantic_models": 0,
                    "metrics": 0,
                    "glossary_terms": 0,
                    "browse_path": None,
                },
                "counts": {"knowledge": 1, "capabilities": 0, "in_stack": 0},
                "tabs": [
                    {
                        "key": "knowledge",
                        "label": "Knowledge",
                        "sections": [
                            {
                                "key": "data_package",
                                "label": "Data packages",
                                "lede": None,
                                "total": 1,
                                "rows": [
                                    {
                                        "kind": "data_package",
                                        "id": "dp_1",
                                        "key": "data_package:dp_1",
                                        "name": "CRM export",
                                        "description": "Sample data package",
                                        "owner": {
                                            "kind": "team",
                                            "label": "Team",
                                            "name": None,
                                            "is_me": False,
                                        },
                                        "sharing": {"kind": "shared", "label": "Shared"},
                                        "access": {
                                            "member": True,
                                            "requirement": "none",
                                            "label": None,
                                            "actions": {
                                                "add": {"available": False, "reason": None, "label": None},
                                                "remove": {"available": False, "reason": None, "label": None},
                                            },
                                        },
                                        "detail_path": None,
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "next_cursor": None,
            },
            # `search`: fix round 1, C2 — this used to be a `{"groups": [...]}`
            # shape invented from the desktop's OWN hand-authored Swift
            # fixture, not from the real endpoint; a green test against it
            # proved nothing about the real contract. The real
            # `GET /api/knowledge/search` (`app/api/knowledge_search.py`,
            # echoed verbatim by `cli/commands/search.py`'s
            # `agnes search --json`) returns a FLAT
            # `{"query", "results", "retrieval"}` — no `groups` key anywhere
            # in that server tree.
            #
            # Final review, I6: server Task 10 landed a per-result `open`
            # field (`_open_route`) — exactly one of `native`/`path`, verified
            # read-only against the current `app/api/knowledge_search.py`.
            # A table hit never gets a native destination
            # (`_NATIVE_SEARCH_KINDS` is `plugin`-only today), so this row's
            # `open` is `{"path": "/catalog/t/dp_1"}` (`_result_web_path`'s
            # own table branch) — the desktop's `SearchResultRow` decodes
            # this field directly (`Models/SearchModels.swift`) instead of
            # re-deriving the route table client-side.
            "search": {
                "query": "crm",
                "results": [
                    {
                        "type": "table",
                        "name": "data_package:dp_1",
                        "table_id": "dp_1",
                        "pivot_hint": "SELECT * FROM data_package_dp_1",
                        "score": 0.92,
                        "open": {"path": "/catalog/t/dp_1"},
                    }
                ],
                "retrieval": {"mode": "lexical"},
            },
            "approve_status": 202,
            "approve_body": {"delivered": True, "outcome": "accepted_local"},
            "answer_status": 202,
            "answer_body": {"delivered": True, "outcome": "accepted_local"},
            "answer_hold": None,
            "artifacts_status": 200,
            "artifacts_body": {"data": [], "has_more": False, "next_cursor": None},
            # cursor (None for the first page) -> envelope; None disables paging
            "artifacts_pages": None,
        }
        # The row `agnes library upload` creates and reads back.
        self.script["upload_row"] = {
            "kind": "files",
            "id": "col_1",
            "key": "files:col_1",
            "name": "notes",
            "description": None,
            "owner": {"kind": "me", "label": "You", "name": None, "is_me": True},
            "sharing": {"kind": "private", "label": "Private"},
            "access": {
                "member": True,
                "requirement": "none",
                "label": None,
                "actions": {
                    "add": {"available": False, "reason": "already_member", "label": None},
                    "remove": {"available": True, "reason": None, "label": None},
                },
            },
            "detail_path": None,
        }
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None
        self.url = ""

    def library_row(self, kind: str, item_id: str) -> dict | None:
        """The Library row with this wire `kind` + `id`, from the scripted list."""
        for tab in self.script["library"]["tabs"]:
            for section in tab["sections"]:
                for row in section["rows"]:
                    if row["kind"] == kind and row["id"] == item_id:
                        return row
        return None

    @staticmethod
    def library_envelope(row: dict) -> dict:
        """`GET /api/library/{kind}/{id}`'s `{row, detail, access}` envelope.
        `detail` mirrors the real builders' OBJECT lists
        (`app/api/stack_views.py::package_detail_payload`'s table rows)."""
        detail: dict = {"id": row["id"], "name": row["name"]}
        if row["kind"] == "data_package":
            detail["tables"] = [{"id": "t_1", "name": "orders", "sync_state": "ok", "last_synced_at": None}]
        if row["kind"] == "files":
            detail["files"] = []
        return {"row": row, "detail": detail, "access": row["access"]}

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
        self.config_dir: str | None = None  # set by `spawn()`; removed by `child_factory`'s teardown
        self._q: queue.Queue[bytes] = queue.Queue()
        self._stop = threading.Event()
        # The reader loop's own not-yet-a-full-line tail. Lives on `self`
        # (not a local in `_read_loop`) so `remaining_output()` can read it
        # after joining the thread — the one point at which touching it
        # from another thread is safe, since `_read_loop` is the only
        # other writer and is guaranteed to have stopped by then.
        self._partial = b""
        self._thread = threading.Thread(target=self._read_loop, daemon=True, name="chat-jsonl-test-reader")
        self._thread.start()

    def _read_loop(self) -> None:
        """Drain stdout via the raw fd, never through `proc.stdout`'s own API.

        `test_epipe_exits_without_hang` closes the read end from the test's
        own thread to force the child into EPIPE. If this loop read through
        that same `io.BufferedReader` (`.readline()`), its internal
        per-stream lock is held for the duration of a blocking read — and
        since nothing is arriving yet (the server is deliberately holding),
        the close would block forever waiting for the same lock instead of
        ever reaching the code, deadlocking the test rather than exercising
        it. Reading the integer fd directly with a bounded `select()` shares
        no lock with `proc.stdout`.

        It does NOT make a concurrent close harmless, though — that costs a
        join, which is why nothing closes the read end except
        `close_stdout()`. A close landing while this thread sits in
        `select()`/`os.read()` is not merely "seen up to one poll interval
        late": on Linux the parked syscall holds a reference to the open
        file description, so until it returns the pipe still has a reader
        and the child's writes keep succeeding. See `close_stdout`.
        """
        stream = self.proc.stdout
        assert stream is not None
        try:
            fd = stream.fileno()
        except (OSError, ValueError):
            return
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
            self._partial += chunk
            while b"\n" in self._partial:
                line, self._partial = self._partial.split(b"\n", 1)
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
        """The child's raw `Popen.returncode` — NOT shell-normalized.

        A positive value is a real process exit (`os._exit(N)`/`sys.exit(N)`);
        a negative value (`-signum`, POSIX) means the process was killed by
        an unhandled signal rather than exiting on its own. Deliberately
        does not fold `-15` into `143` the way a shell's `$?` would: this
        protocol's whole point is that a signal is handled gracefully
        (`CLI_EXIT` written, then a real `os._exit(130/143)`), so a raw
        kill and a real exit must stay distinguishable — see `signaled()`.
        """
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise AssertionError("child did not exit within timeout") from None

    def signaled(self, timeout: float = 5) -> int | None:
        """The signal number that killed the child, or `None` if it exited normally.

        Convenience wrapper over the same raw `exit_code()` semantics:
        `-15` (killed by SIGTERM) becomes `15` here; a normal exit (any
        non-negative return code, including an explicit `os._exit(143)`)
        is `None`.
        """
        rc = self.exit_code(timeout=timeout)
        return -rc if rc < 0 else None

    def close_stdin(self) -> None:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.close()
        except OSError:
            pass

    def close_stdout(self, timeout: float = 5.0) -> None:
        """Close the read end of the child's stdout pipe — for real, on every platform.

        Stops the reader thread and **joins** it before closing. That join
        is the whole point: on Linux a thread parked in `select()`/`read()`
        on an fd holds a reference to the underlying open file description
        for the duration of the syscall, so `close()` from another thread
        does not drop the pipe's last reader while the reader thread is
        still inside its 200 ms `select()`. Until that syscall returns the
        kernel still counts a reader, and the child's writes keep
        *succeeding* instead of raising EPIPE.

        A test that closes stdout to provoke EPIPE therefore has a window
        in which the child can write everything it had left and never fail
        — after which it legitimately has nothing more to write and simply
        goes on running, and the test blames the product for the harness's
        own dangling reference. macOS hides this completely (`close()`
        there releases the fd and even wakes the parked `select()` with
        EBADF), so it reproduces only on Linux CI, and only under enough
        load that the reader thread is not rescheduled before the child's
        remaining records are out: measured 9/10 failures on a Linux box
        loaded to a run-queue of ~16, and 0/35 with this join in place.

        Draining stops here, so call this only when nothing further needs
        to be read — which is inherent to closing stdout anyway.
        """
        self.stop_reading()
        self._thread.join(timeout)
        assert not self._thread.is_alive(), (
            "the reader thread did not stop within "
            f"{timeout}s — it still references the stdout fd, so closing it "
            "would not make the child's next write fail with EPIPE"
        )
        assert self.proc.stdout is not None
        try:
            self.proc.stdout.close()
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
        """Every byte the child wrote to stdout after the last record a test consumed.

        Only meaningful once the process is known to have exited (call
        after `exit_code()`) — used to prove nothing followed `CLI_EXIT`.
        Draining the queue alone (what an earlier version of this method
        did) can under-report: the reader thread's own trailing partial
        line lives in a local buffer between reads, and the thread can be
        up to one `select()` poll (200 ms) behind, so a real stray write
        could be missed entirely. This stops the reader thread first (so
        nothing races the direct read below), then combines whatever was
        already queued, the reader's own leftover partial-line tail, and a
        final direct drain of the fd to EOF — immediate once the child is
        dead, since its write end is already closed. The drain is still
        deadline-bounded (`select` per iteration) rather than a bare
        blocking `os.read`, in case this is ever called before the process
        has actually exited.
        """
        self._stop.set()
        self._thread.join(timeout=2)
        queued: list[bytes] = []
        while True:
            try:
                queued.append(self._q.get_nowait())
            except queue.Empty:
                break
        tail, self._partial = self._partial, b""
        drained: list[bytes] = []
        stream = self.proc.stdout
        if stream is not None:
            try:
                fd = stream.fileno()
            except (OSError, ValueError):
                fd = None
            if fd is not None:
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    try:
                        ready, _, _ = select.select([fd], [], [], 0.2)
                    except OSError:
                        break
                    if not ready:
                        break  # nothing more arriving right now — EOF-equivalent for a dead process
                    try:
                        chunk = os.read(fd, 65536)
                    except OSError:
                        break
                    if not chunk:
                        break  # real EOF
                    drained.append(chunk)
        return b"".join(queued) + tail + b"".join(drained)

    def stderr_text(self, timeout: float = 5.0) -> str:
        """Best-effort snapshot of the child's stderr, for failure diagnostics.

        Read on a daemon thread with a bound: `read()` runs to EOF, and EOF
        only comes when the child is gone — so a child that somehow survived
        `kill()` turned a failed assertion into a hang for the whole pytest
        timeout, hiding the real failure behind a timeout report. Diagnostics
        must never be able to do that.
        """
        box: dict[str, str] = {}

        def _read() -> None:
            try:
                assert self.proc.stderr is not None
                box["text"] = self.proc.stderr.read().decode(errors="replace")
            except (OSError, ValueError, AssertionError):
                box["text"] = ""

        t = threading.Thread(target=_read, daemon=True, name="chat-jsonl-test-stderr")
        t.start()
        t.join(timeout)
        return box.get("text", "")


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
    child = Child(proc)
    child.config_dir = config_dir  # `child_factory`'s teardown removes this
    return child


def _serve_standalone(*, first_turn_uncertain: bool = False) -> None:
    """Run the fake server until stdin closes, for a non-pytest client.

    Prints one line — the base URL — then blocks. The macOS client's
    integration test starts this, points a real `agnes chat --jsonl` at the
    printed URL, and closes stdin to stop it.

    The script is seeded with a handful of identical successful turns
    (`turns` is popped once per `POST /messages`), which is enough for a
    client-side smoke test; a scenario needing more should use the pytest
    fixtures instead. `--first-turn-uncertain` replaces the first turn with a
    TCP reset before any body byte (the `transport_uncertain` golden's
    scenario), so the CLI ends it `TURN_END transport_error remote_state:
    unknown` and gates the session with `session_uncertain`.
    """
    fake = FakeAgnes()
    fake.script["turns"] = [
        {
            "events": [
                {"id": "s1:1", "data": {"type": "RUN_STARTED"}},
                {"id": "s1:2", "data": {"type": "TEXT_MESSAGE_CONTENT", "delta": "po"}},
                {"id": "s1:3", "data": {"type": "TEXT_MESSAGE_CONTENT", "delta": "ng"}},
                {"id": "s1:4", "data": {"type": "TEXT_MESSAGE_END", "content": "pong"}},
                {"id": "s1:5", "data": {"type": "RUN_FINISHED"}},
            ]
        }
        for _ in range(8)
    ]
    if first_turn_uncertain:
        fake.script["turns"][0] = {"events": [], "reset_connection": True}
    fake.script["sessions_rows"] = [
        {
            "id": "s1",
            "surface": "cli",
            "title": "Integration conversation",
            "started_at": "2026-09-15T08:00:00+00:00",
            "last_message_at": "2026-09-15T08:00:01+00:00",
            "message_count": 2,
            "paused": False,
            "agent_id": "a1",
            "pinned": False,
            "pinned_at": None,
        }
    ]
    fake.start()
    try:
        print(fake.url, flush=True)
        sys.stdin.read()
    finally:
        fake.stop()


if __name__ == "__main__":
    _serve_standalone(first_turn_uncertain="--first-turn-uncertain" in sys.argv[1:])
