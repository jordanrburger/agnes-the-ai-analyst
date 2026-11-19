"""KaiEngineProvider — web chat on the embedded kai-agent turn engine.

Covers the whole seam (``chat.provider: kai-agent``, app/chat/kai_engine_provider.py):

* the SSE → runner-frame translation contract (tokens, tool calls/results,
  approvals, errors, terminal discipline — every turn ends in ``done``);
* the control frames back the other way (cancel → POST /stop with the
  engine's abort noise suppressed; approval_decision → POST /approval);
* turn serialization (a mid-turn user_msg is buffered, never a 409);
* session-token minting + refresh, and the provider lifecycle mapping
  (UUID-only ids, resume-from-sandbox-ref, pause == teardown);
* the two manager touches: engine-shaped session ids at create time, and
  the native ticket mint skipped for a provider that brings its own
  credentials;
* the boot gate (KAI_HOST_JWT_SECRET) and the ``chat.kai_agent_url`` config
  key;
* ``mint_engine_session_token`` signing the same claim set the
  ``POST /api/kai/sessions`` route serves.

asyncio.run() per the project convention (no pytest-asyncio).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.chat import runner
from app.chat.agent_run_cards import plain_error
from app.chat.config import ChatConfig
from app.chat.kai_engine_provider import ENGINE_RESOLVED_APPROVAL_REASON, KaiEngineProvider, _budget_refusal
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.chat.workdir import UPLOADS_SYNC_MARKER, WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from src.agent_runs import COMPLETION_NOT_SUBMITTED
from tests._system_db import migrated_system_db


@pytest.fixture(autouse=True, scope="module")
def _system_db_opened_before_any_turn_clock():
    _budget_refusal(str(uuid.uuid4()), 1)


@pytest.fixture(autouse=True)
def _no_profile_lookup(monkeypatch):
    """Handles built here have no real session row behind them; the default
    fingerprint would import the kai host wiring and read the session store
    on the first turn, which is slow enough to break the timing-sensitive
    teardown tests. Tests that exercise the fingerprint inject their own."""
    import app.chat.kai_engine_provider as kep

    monkeypatch.setattr(kep, "_default_profile_fingerprint", lambda session_id: "")
    monkeypatch.setattr(kep, "_default_history_seed", lambda session_id: None)


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture(autouse=True)
def _uploads_visible_everywhere(monkeypatch):
    """This file tests turn/tarball PACKING mechanics against a fake engine,
    not TEAG-212 per-chat SCOPING (Postgres-only, covered separately in
    tests/test_sandbox_uploads_visibility.py and tests/db_pg/test_chat_
    uploads_pg.py). Without this, every upload written straight to disk here
    would need a real `chat_uploads` row — pure incidental coupling to a
    backend these tests otherwise never touch. Patched to "the whole
    directory is visible", matching the pre-TEAG-212 behavior these tests
    were written against."""
    from app.chat import sandbox_uploads
    from app.chat.workdir import user_uploads_dir

    def _everything(user_email: str, chat_id: str) -> dict:
        uploads = user_uploads_dir(user_email)
        try:
            return {p.name: p for p in uploads.iterdir() if p.is_file()}
        except OSError:
            return {}

    monkeypatch.setattr(sandbox_uploads, "visible_upload_paths", _everything)


# ---------------------------------------------------------------------------
# fake engine (httpx transport)
# ---------------------------------------------------------------------------


def _sse(events: list[dict]) -> bytes:
    out = b""
    for i, event in enumerate(events):
        out += f"id: {i}\ndata: {json.dumps(event)}\n\n".encode()
    return out


class _GatedStream(httpx.AsyncByteStream):
    """SSE body that can hold mid-stream on an event (cancel/approval tests)."""

    def __init__(self, pre: list[dict], gate: asyncio.Event | None = None, post: list[dict] | None = None):
        self._pre, self._gate, self._post = pre, gate, post or []

    async def __aiter__(self):
        yield b":ping\n\n"
        if self._pre:
            yield _sse(self._pre)
        if self._gate is not None:
            await self._gate.wait()
        if self._post:
            yield _sse(self._post)

    async def aclose(self) -> None:
        return None


class _RaisingStream(httpx.AsyncByteStream):
    """SSE body that dies mid-stream — a stalled engine (ReadTimeout) or a
    dropped connection, the two ways a turn ends with the engine still on it."""

    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    async def __aiter__(self):
        yield b":ping\n\n"
        raise self._exc

    async def aclose(self) -> None:
        return None


class _RawStream(httpx.AsyncByteStream):
    """SSE body from raw bytes — for wire shapes _GatedStream can't express
    (e.g. a stream that closes without the trailing blank line)."""

    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    async def __aiter__(self):
        yield self._raw

    async def aclose(self) -> None:
        return None


class FakeEngine(httpx.AsyncBaseTransport):
    """Just enough of the engine's HTTP surface: POST /api/chat (SSE),
    POST /api/chat/{id}/stop, POST /api/chat/{id}/approval."""

    def __init__(self) -> None:
        self.chat_requests: list[dict] = []
        self.stop_count = 0
        #: Status POST /stop answers with. 200 unless a test wants to see
        #: what happens when the engine refuses to stop a turn.
        self.stop_status = 200
        #: When set, POST /approval blocks until the test releases it — the
        #: window in which the world can move on under a timeout task that is
        #: mid-await.
        self.approval_gate: asyncio.Event | None = None
        self.approvals: list[dict] = []
        #: When set, POST /stop blocks until the test releases it — the
        #: window in which the turn it was meant to interrupt can finish on
        #: its own underneath the parked stop.
        self.stop_gate: asyncio.Event | None = None
        #: Per-turn scripts, consumed in order. Each: {"status": int,
        #: "body": dict}, {"raise": exc} or
        #: {"pre": [...], "gate": Event|None, "post": [...]}.
        self.turns: list[dict] = []
        self.close_requests: list[dict] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = await request.aread()
        if request.method == "DELETE" and path.endswith("/sandbox"):
            chat_id = path.removeprefix("/api/chat/").removesuffix("/sandbox")
            self.close_requests.append({"chat_id": chat_id, "auth": request.headers.get("authorization", "")})
            return httpx.Response(204)
        if request.method == "POST" and path == "/api/chat":
            self.chat_requests.append({"body": json.loads(body), "auth": request.headers.get("authorization", "")})
            spec = self.turns.pop(0) if self.turns else {"pre": [{"type": "finish"}]}
            if spec.get("on_turn"):
                spec["on_turn"]()
            status = spec.get("status", 200)
            if status != 200:
                return httpx.Response(
                    status, json=spec.get("body", {"message": "refused"}), headers=spec.get("headers")
                )
            stream: httpx.AsyncByteStream
            if "raise" in spec:
                stream = _RaisingStream(spec["raise"])
            elif "raw" in spec:
                stream = _RawStream(spec["raw"])
            else:
                stream = _GatedStream(spec.get("pre", []), spec.get("gate"), spec.get("post"))
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=stream)
        if request.method == "POST" and path.endswith("/stop"):
            self.stop_count += 1
            if self.stop_gate is not None:
                await self.stop_gate.wait()
            if self.stop_status != 200:
                return httpx.Response(self.stop_status, json={"message": "cannot stop"})
            return httpx.Response(200, json={"stopped": True})
        if request.method == "POST" and path.endswith("/approval"):
            self.approvals.append(json.loads(body))
            if self.approval_gate is not None:
                await self.approval_gate.wait()
            return httpx.Response(200, json={"success": True, "toolUseId": "x", "approved": True})
        return httpx.Response(404, json={"message": "no such route"})


def _mint_factory(calls: list, ttl: int = 12 * 3600):
    def _mint(user_email: str, session_id: str) -> tuple[str, int]:
        calls.append((user_email, session_id))
        return f"tok-{len(calls)}", int(time.time()) + ttl

    return _mint


async def _spawn(provider: KaiEngineProvider, chat_id: str | None = None):
    return await provider.spawn(
        workdir=Path("/tmp"),
        env={"AGNES_SESSION_ID": chat_id or str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x"},
        argv=[],
    )


async def _send(handle, frame: dict) -> None:
    handle.stdin.write((json.dumps(frame) + "\n").encode())
    await handle.stdin.drain()


async def _drain_until_done(handle, timeout: float = 5.0) -> list[dict]:
    frames: list[dict] = []

    async def _read() -> None:
        while True:
            line = await handle.stdout.readline()
            if not line:
                return
            frame = json.loads(line)
            frames.append(frame)
            if frame.get("type") == "done":
                return

    await asyncio.wait_for(_read(), timeout)
    return frames


async def _until(predicate, timeout: float = 5.0) -> None:
    async def _poll() -> None:
        while not predicate():
            await asyncio.sleep(0)

    await asyncio.wait_for(_poll(), timeout)


def _types(frames: list[dict]) -> list[str]:
    return [f["type"] for f in frames]


async def _read_trailing(handle, quiet_for: float = 0.2) -> list[dict]:
    """Whatever else reaches stdout, until it stays quiet for `quiet_for`.

    For assertions about what must NOT be on the stream. `_drain_until_done`
    stops at `done`, so a frame a side task emits a tick later never reaches
    it — and a test that only drains cannot tell "never sent" from "sent
    late", which is how an orphan resolution frame slipped through review.
    """
    frames: list[dict] = []
    while True:
        try:
            line = await asyncio.wait_for(handle.stdout.readline(), quiet_for)
        except TimeoutError:
            return frames
        if not line:
            return frames
        frames.append(json.loads(line))


# ---------------------------------------------------------------------------
# chat uploads (#2589)
# ---------------------------------------------------------------------------


def _session_dir_with_uploads(tmp_path, monkeypatch):
    """A session dir shaped like ``prepare_session_dir``'s, under a DATA_DIR
    of its own. Returns (session_dir, workspace_uploads).

    ``_uploads_dir`` reads the WORKSPACE directory, never the session dir's
    own ``uploads/`` (that copy — a real directory of per-file symlinks
    since TEAG-212's ``_sync_visible_uploads`` — only matters to the docker
    provider's bind mounts; this provider delivers straight from Python, no
    container filesystem involved). What gates it is
    ``UPLOADS_SYNC_MARKER``, a file only that sync writes, so a session dir
    built by hand here has to plant it too or every test through this helper
    reads as "session has no uploads at all".
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    workspace_uploads = tmp_path / "users" / "u@x" / "workspace" / "uploads"
    workspace_uploads.mkdir(parents=True)
    session_dir = tmp_path / "users" / "u@x" / "sessions" / "s1"
    session_dir.mkdir(parents=True)
    session_uploads = session_dir / "uploads"
    session_uploads.mkdir()
    (session_uploads / UPLOADS_SYNC_MARKER).touch()
    return session_dir, workspace_uploads


def _file_parts(request_body: dict) -> list[dict]:
    return [p for p in request_body["message"]["parts"] if p.get("type") == "file"]


def _text_part(request_body: dict) -> str:
    return next(p["text"] for p in request_body["message"]["parts"] if p.get("type") == "text")


def test_an_upload_pasted_mid_conversation_rides_the_turn(tmp_path, monkeypatch):
    """#2589. The workspace tarball is fetched only on a turn that starts a
    fresh SDK process, so a file attached to a RUNNING conversation has one
    route left: the turn's own file parts, which the engine writes into
    ``<workspace>/uploads/<name>`` on every turn, reconnect included.
    """

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}, {"pre": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        (uploads / "before.txt").write_bytes(b"predates the sandbox")

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _drain_until_done(handle)

        (uploads / "pasted.csv").write_bytes(b"region,revenue\nCZ,42\n")
        await _send(handle, {"type": "user_msg", "text": "what is in the file?"})
        await _drain_until_done(handle)
        await handle.kill()

        # The first turn ships too: whether its tarball is fetched at all is
        # the engine's call (a rebuilt handle reconnects instead), so the
        # choice is between re-sending bounded bytes and losing a file.
        assert [p["filename"] for p in _file_parts(engine.chat_requests[0]["body"])] == ["before.txt"]
        (part,) = _file_parts(engine.chat_requests[1]["body"])
        assert part["filename"] == "pasted.csv"
        assert base64.b64decode(part["url"].split(",", 1)[1]) == b"region,revenue\nCZ,42\n"

    asyncio.run(_run())


def test_queued_turns_each_receive_the_images_their_own_message_names(tmp_path, monkeypatch):
    import os

    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 100)

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]} for _ in range(2)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        first = "artifact-selection-20260930-100000-aaaaaaaa-1.png"
        second = "artifact-selection-20260930-100001-bbbbbbbb-1.png"
        (uploads / first).write_bytes(b"a" * 80)
        (uploads / second).write_bytes(b"b" * 80)
        os.utime(uploads / first, ns=(1_000_000_000, 1_000_000_000))
        os.utime(uploads / second, ns=(2_000_000_000, 2_000_000_000))
        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": f'{{"images": ["uploads/{first}"]}} first chart?'})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": f'{{"images": ["uploads/{second}"]}} second chart?'})
        await _drain_until_done(handle)
        await handle.kill()
        assert [p["filename"] for p in _file_parts(engine.chat_requests[0]["body"])] == [first]
        assert [p["filename"] for p in _file_parts(engine.chat_requests[1]["body"])] == [second]

    asyncio.run(_run())


def test_an_upload_is_not_re_sent_on_every_later_turn(tmp_path, monkeypatch):
    """Each turn pays for its own attachments in engine request body; a file
    the sandbox already holds must not be paid for again."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]} for _ in range(3)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _drain_until_done(handle)
        (uploads / "notes.txt").write_bytes(b"content")
        await _send(handle, {"type": "user_msg", "text": "read it"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "and again"})
        await _drain_until_done(handle)
        await handle.kill()

        assert len(_file_parts(engine.chat_requests[1]["body"])) == 1
        assert _file_parts(engine.chat_requests[2]["body"]) == []

    asyncio.run(_run())


def test_an_attachment_too_big_for_a_turn_is_flagged_not_silently_dropped(tmp_path, monkeypatch):
    """The failure #2589 reported is a prompt naming a path the sandbox does
    not have, and a model that looks like it is lying about its own
    attachments when it says so. Told plainly, it can say what happened.

    The evidence is the archive record: a tarball WAS served for this chat and
    did not carry this file, so no channel can still deliver it."""
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 8)

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "huge.pptx").write_bytes(b"x" * 64)

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the deck"})
        await _drain_until_done(handle)
        await handle.kill()

        body = engine.chat_requests[0]["body"]
        assert _file_parts(body) == []
        text = _text_part(body)
        assert text.startswith("summarize the deck")
        assert "huge.pptx" in text and "Do not claim to have read it" in text

    asyncio.run(_run())


def test_the_undeliverable_note_is_said_once_per_file_not_once_per_turn(tmp_path, monkeypatch):
    """The scan is over the whole uploads directory, not over this message's
    attachments — so an unremembered warning would attach a note about last
    week's deck to every unrelated question after it. A re-upload is a new
    file and is worth saying again."""
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 8)

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]} for _ in range(3)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "deck.pptx").write_bytes(b"x" * 64)

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the deck"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "what were last quarter's sales?"})
        await _drain_until_done(handle)
        (uploads / "deck.pptx").unlink()
        (uploads / "deck.pptx").write_bytes(b"y" * 72)
        await _send(handle, {"type": "user_msg", "text": "try the new deck"})
        await _drain_until_done(handle)
        await handle.kill()

        said = [("deck.pptx" in _text_part(r["body"])) for r in engine.chat_requests]
        assert said == [True, False, True]

    asyncio.run(_run())


def test_a_long_message_shrinks_the_attachment_budget_rather_than_failing_the_turn(tmp_path, monkeypatch):
    """The engine refuses an oversize request WHOLE — text and file — so a
    question long enough to crowd out an attachment must cost the attachment,
    never the question."""
    from app.chat import sandbox_uploads

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        (uploads / "notes.txt").write_bytes(b"n" * (sandbox_uploads.MAX_TURN_UPLOAD_BYTES - 1024))
        long_question = "why? " * 40_000

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": long_question})
        await _drain_until_done(handle)
        await handle.kill()

        body = engine.chat_requests[0]["body"]
        assert _text_part(body).startswith("why? "), "the question must survive"
        assert _file_parts(body) == []
        assert len(json.dumps(body).encode()) < 1024 * 1024

    asyncio.run(_run())


def test_a_file_the_tarball_carried_is_neither_re_sent_nor_called_undeliverable(tmp_path, monkeypatch):
    """The archive and the turn are two channels into one sandbox. Without the
    record they contradict each other: the turn re-sends what the payload was
    built with, and calls a file it cannot carry undeliverable while the agent
    is reading it."""
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 8)

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}, {"pre": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        deck = uploads / "deck.pptx"
        deck.write_bytes(b"x" * 64)
        small = uploads / "notes.txt"
        small.write_bytes(b"ab")
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(
            chat_id, sandbox_uploads.list_uploads(uploads, visible_names=frozenset(p.name for p in uploads.iterdir()))
        )

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "what is in the deck?"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "and the notes?"})
        await _drain_until_done(handle)
        await handle.kill()

        for request in engine.chat_requests:
            assert _file_parts(request["body"]) == [], "the payload already carried both"
            assert "deck.pptx" not in _text_part(request["body"])

    asyncio.run(_run())


def test_a_turn_the_engine_refused_leaves_its_warning_pending_too(tmp_path, monkeypatch):
    """A refused turn said nothing, so the file it named must still be
    reportable — otherwise a 500 costs the user the file AND the explanation
    of where it went."""
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 8)

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {"status": 500, "body": {"message": "engine exploded"}},
            {"pre": [{"type": "finish"}]},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "deck.pptx").write_bytes(b"x" * 64)

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the deck"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "try again"})
        await _drain_until_done(handle)
        await handle.kill()

        assert "deck.pptx" in _text_part(engine.chat_requests[1]["body"])

    asyncio.run(_run())


def test_a_turn_the_engine_refused_leaves_its_attachments_pending(tmp_path, monkeypatch):
    """The stamps are recorded once the engine has ACCEPTED the turn. Marking
    them where they are read drops the file from every later turn after one
    refusal or dropped connection — the sandbox never got it."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {"status": 500, "body": {"message": "engine exploded"}},
            {"pre": [{"type": "finish"}]},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        (uploads / "notes.csv").write_bytes(b"a,b\n1,2\n")

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "read it"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "try again"})
        await _drain_until_done(handle)
        await handle.kill()

        assert [p["filename"] for p in _file_parts(engine.chat_requests[1]["body"])] == ["notes.csv"]

    asyncio.run(_run())


def test_nothing_is_called_undeliverable_without_evidence(tmp_path, monkeypatch):
    """With no record of a tarball for this chat, whether the payload carried
    the file has no answer here — and a false "I could not receive it" about a
    file the agent can in fact read is its own kind of wrong answer."""
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 8)

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        (uploads / "deck.pptx").write_bytes(b"x" * 64)

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the deck"})
        await _drain_until_done(handle)
        await handle.kill()

        assert _text_part(engine.chat_requests[0]["body"]) == "summarize the deck"

    asyncio.run(_run())


def test_a_co_session_delivers_no_uploads(tmp_path, monkeypatch):
    """``prepare_ephemeral_session_dir`` links no workspace entries, so a
    co-drive session dir has no ``uploads`` symlink — and the owner's files
    must not start arriving in a session several people drive."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}, {"pre": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "users" / "u@x" / "workspace" / "uploads").mkdir(parents=True)
        (tmp_path / "users" / "u@x" / "workspace" / "uploads" / "owned.txt").write_bytes(b"the owner's file")
        ephemeral = tmp_path / "co"
        ephemeral.mkdir()
        # A plain directory of the same name is the agent's own scratch, not
        # the user's inbox — it must not be mistaken for the link.
        (ephemeral / "uploads").mkdir()
        (ephemeral / "uploads" / "scratch.txt").write_bytes(b"agent wrote this")

        handle = await provider.spawn(
            workdir=ephemeral,
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "again"})
        await _drain_until_done(handle)
        await handle.kill()

        assert all(_file_parts(r["body"]) == [] for r in engine.chat_requests)

    asyncio.run(_run())


def test_a_forged_sync_marker_does_not_unlock_uploads_in_a_co_session(tmp_path, monkeypatch):
    """The ephemeral session dir is agent-writable — a co-drive agent could
    plant its own ``uploads/`` directory AND ``UPLOADS_SYNC_MARKER`` inside
    it, which the marker check alone would then read as a legitimate server
    sync. ``AGNES_CO_SESSION`` on env is checked first and is authoritative
    — the server sets it before spawn, the agent cannot rewrite it — so this
    forgery must still resolve to no uploads at all (#2869, round 6, SR-6)."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "users" / "u@x" / "workspace" / "uploads").mkdir(parents=True)
        (tmp_path / "users" / "u@x" / "workspace" / "uploads" / "owned.txt").write_bytes(b"the owner's file")
        ephemeral = tmp_path / "co"
        ephemeral.mkdir()
        # The forgery: an agent-planted directory carrying the exact marker
        # only the server's own sync is supposed to write.
        (ephemeral / "uploads").mkdir()
        (ephemeral / "uploads" / UPLOADS_SYNC_MARKER).touch()

        handle = await provider.spawn(
            workdir=ephemeral,
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x", "AGNES_CO_SESSION": "1"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _drain_until_done(handle)
        await handle.kill()

        assert _file_parts(engine.chat_requests[0]["body"]) == []

    asyncio.run(_run())


def test_resume_carries_the_co_session_flag_rather_than_guessing(tmp_path, monkeypatch):
    """``resume`` gets env, not a session dir, so the absent symlink cannot
    answer for it — resolving uploads from ``user_email`` alone would hand a
    co-session its OWNER's files."""

    async def _run():
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=FakeEngine())
        chat_id = str(uuid.uuid4())
        base = {"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"}

        solo = await provider.resume(sandbox_id=f"kai-engine:{chat_id}", runner_pid=1, env=base)
        co = await provider.resume(
            sandbox_id=f"kai-engine:{chat_id}", runner_pid=1, env={**base, "AGNES_CO_SESSION": "1"}
        )
        try:
            from app.chat.workdir import user_uploads_dir

            assert solo._uploads_dir == user_uploads_dir("u@x")
            assert co._uploads_dir is None
        finally:
            await solo.kill()
            await co.kill()

    asyncio.run(_run())


def test_manager_resume_env_states_whether_the_session_is_co_driven():
    """The provider cannot ask the row on every resume; the manager, which
    already holds the session, says so on env."""
    from app.chat.manager import ChatManager

    mgr = ChatManager.__new__(ChatManager)
    mgr._config = SimpleNamespace(approval_timeout_seconds=1, question_timeout_seconds=2, approvals_enabled=True)
    solo = SimpleNamespace(id="s", user_email="u@x", is_co_session=False, surface="web")
    co = SimpleNamespace(id="s", user_email="u@x", is_co_session=True, surface="web")

    assert mgr._provider_resume_env(solo)["AGNES_CO_SESSION"] == ""
    assert mgr._provider_resume_env(co)["AGNES_CO_SESSION"] == "1"


# ---------------------------------------------------------------------------
# SSE → frame translation
# ---------------------------------------------------------------------------


def test_turn_translates_stream_to_frames():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "text-start", "id": "t1"},
                    {"type": "text-delta", "id": "t1", "delta": "Hel"},
                    {"type": "text-delta", "id": "t1", "delta": "lo"},
                    {"type": "text-end", "id": "t1"},
                    {"type": "tool-input-start", "toolCallId": "call-1", "toolName": "run_query"},
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-1",
                        "toolName": "run_query",
                        "input": {"sql": "SELECT 1"},
                    },
                    {"type": "tool-output-available", "toolCallId": "call-1", "output": {"rows": 1}},
                    {"type": "text-start", "id": "t2"},
                    {"type": "text-delta", "id": "t2", "delta": "Done."},
                    {"type": "text-end", "id": "t2"},
                    {"type": "finish"},
                ]
            }
        ]
        mint_calls: list = []
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory(mint_calls), transport=engine)
        chat_id = str(uuid.uuid4())
        handle = await _spawn(provider, chat_id)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()

        assert _types(frames) == [
            "activity",
            "activity",
            "token",
            "token",
            "activity",
            "tool_call",
            "tool_result",
            "token",
            "assistant_message",
            "done",
        ]
        assert frames[0] == {"type": "activity", "kind": "starting"}
        assert frames[1] == {"type": "activity", "kind": "thinking"}
        assert frames[4] == {"type": "activity", "kind": "tool_input", "tool": "run_query", "tool_use_id": "call-1"}
        tool_call = frames[5]
        assert tool_call["tool"] == "run_query"
        assert tool_call["tool_use_id"] == "call-1"
        assert tool_call["args"] == {"sql": "SELECT 1"}
        tool_result = frames[6]
        assert tool_result["tool_use_id"] == "call-1"
        # The name, same as the paired tool_call — not the pairing id.
        assert tool_result["tool"] == tool_call["tool"] == "run_query"
        assert json.loads(tool_result["result"]) == {"rows": 1}
        # Segments join with a blank line, like the runner's TextBlock join.
        assert frames[8]["content"] == "Hello\n\nDone."

        # Wire contract toward the engine.
        req = engine.chat_requests[0]
        assert req["auth"] == "Bearer tok-1"
        assert req["body"]["id"] == chat_id
        assert req["body"]["supportsApprovalRequestedEvent"] is True
        part = req["body"]["message"]["parts"][0]
        assert part == {"type": "text", "text": "hi"}
        uuid.UUID(req["body"]["message"]["id"])  # engine requires a uuid message id

    asyncio.run(_run())


def _activity_frames(frames: list[dict]) -> list[dict]:
    return [f for f in frames if f["type"] == "activity"]


def test_a_started_tool_call_is_announced_before_its_arguments_exist():
    """`tool-input-start` is the engine saying the model has begun a tool call
    whose arguments are still being generated — seconds for a long script. The
    frame names the tool and nothing else: no arguments exist yet, and the
    model's reasoning that streams around it is never a frame at all."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "reasoning-start", "id": "reasoning-1"},
                    {"type": "reasoning-delta", "id": "reasoning-1", "delta": "PRIVATE-REASONING"},
                    {"type": "reasoning-end", "id": "reasoning-1"},
                    {"type": "tool-input-start", "toolCallId": "call-1", "toolName": "mcp__host__query"},
                    {"type": "tool-input-delta", "toolCallId": "call-1", "inputTextDelta": '{"sql": "SEL'},
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-1",
                        "toolName": "mcp__host__query",
                        "input": {"sql": "SELECT 1"},
                    },
                    {"type": "tool-output-available", "toolCallId": "call-1", "output": {"rows": 1}},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider, str(uuid.uuid4()))
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()

        assert _types(frames) == [
            "activity",
            "activity",
            "activity",
            "tool_call",
            "tool_result",
            "assistant_message",
            "done",
        ]
        assert frames[2] == {
            "type": "activity",
            "kind": "tool_input",
            "tool": "mcp__host__query",
            "tool_use_id": "call-1",
        }
        assert "PRIVATE-REASONING" not in json.dumps(frames)
        assert "SEL" not in json.dumps(frames[2])

    asyncio.run(_run())


def test_a_tool_start_with_no_name_announces_nothing():
    """A frame that cannot name the tool has nothing to tell the reader."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "tool-input-start", "toolCallId": "call-1"},
                    {"type": "text-delta", "id": "t1", "delta": "Hi"},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider, str(uuid.uuid4()))
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()

        assert [f["kind"] for f in _activity_frames(frames)] == ["starting"]

    asyncio.run(_run())


def test_http_refusal_emits_error_then_done():
    # 500, not 409: a conflict is the one refusal with recovery semantics of
    # its own (stop the orphan, retry once — see the conflict tests below), so
    # it can no longer stand in for "any HTTP refusal".
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"status": 500}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert frames[0] == {"type": "activity", "kind": "starting"}
        assert _types(frames) == ["activity", "error", "done"]
        assert frames[1]["kind"] == "engine_error"

    asyncio.run(_run())


def test_final_record_without_trailing_blank_line_still_counts():
    """A stream that closes right after its last `data:` line (no trailing
    blank-line record boundary) must still dispatch that record — dropping it
    loses whatever the engine said last (#2869)."""

    async def _run():
        engine = FakeEngine()
        raw = (
            b'data: {"type": "start"}\n\n'
            b'data: {"type": "text-delta", "id": "a", "delta": "whole answer"}\n\n'
            b'data: {"type": "finish"}\n'  # stream ends here — no blank line
        )
        engine.turns = [{"raw": raw}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert _types(frames) == ["activity", "activity", "token", "assistant_message", "done"]
        # And a final PAYLOAD-BEARING record is translated, not just `finish`:
        engine2 = FakeEngine()
        engine2.turns = [{"raw": b'data: {"type": "text-delta", "id": "a", "delta": "tail"}\n'}]
        provider2 = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine2)
        handle2 = await _spawn(provider2)
        await _send(handle2, {"type": "user_msg", "text": "hi"})
        frames2 = await _drain_until_done(handle2)
        await handle2.kill()
        assert any(f.get("type") == "token" and f["text"] == "tail" for f in frames2)
        assert any(f.get("type") == "assistant_message" and f["content"] == "tail" for f in frames2)

    asyncio.run(_run())


def test_engine_error_event_persists_partial_text():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "text-start", "id": "t1"},
                    {"type": "text-delta", "id": "t1", "delta": "partial answer"},
                    {"type": "error", "errorText": "SDK execution failed"},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert _types(frames) == ["activity", "activity", "token", "error", "assistant_message", "done"]
        # The partial the user already saw survives into history — the
        # open (never text-end'ed) segment still contributes.
        assert frames[4]["content"] == "partial answer"
        assert frames[3]["message"] == "SDK execution failed"

    asyncio.run(_run())


def test_every_turn_on_a_handle_announces_starting_then_thinking():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {"pre": [{"type": "start"}, {"type": "text-delta", "id": "a", "delta": "one"}, {"type": "finish"}]},
            {"pre": [{"type": "start"}, {"type": "text-delta", "id": "b", "delta": "two"}, {"type": "finish"}]},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "first"})
        first = await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "second"})
        second = await _drain_until_done(handle)
        await handle.kill()
        for frames in (first, second):
            assert _types(frames) == ["activity", "activity", "token", "assistant_message", "done"]
            assert [f["kind"] for f in _activity_frames(frames)] == ["starting", "thinking"]

    asyncio.run(_run())


def test_engine_events_the_client_cannot_use_emit_nothing():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "data-status", "data": {"status": "requesting"}},
                    {"type": "step-start"},
                    {"type": "start-step"},
                    {"type": "reasoning-start", "id": "r"},
                    {"type": "reasoning-delta", "id": "r", "delta": "hmm"},
                    {"type": "reasoning-end", "id": "r"},
                    {"type": "data-usage", "data": {"inputTokens": 1}},
                    {"type": "data-chat", "data": {}},
                    {"type": "text-start", "id": "t"},
                    {"type": "text-end", "id": "t"},
                    {"type": "finish-step"},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert frames == [{"type": "activity", "kind": "starting"}, {"type": "done", "completion": "executor_end"}]

    asyncio.run(_run())


def test_a_cancel_that_raced_the_turn_start_announces_no_phase():
    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        handle._stop_requested = True
        await handle._run_turn("hi")
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert frames == [{"type": "done", "completion": "not_submitted"}]
        assert engine.chat_requests == []

    asyncio.run(_run())


def test_no_frame_the_handle_emits_claims_a_runner_booted():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {"pre": [{"type": "start"}, {"type": "text-delta", "id": "a", "delta": "x"}, {"type": "finish"}]}
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        frames += await _read_trailing(handle)
        await handle.kill()
        assert "runner_ready" not in _types(frames)

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# cancel + approvals
# ---------------------------------------------------------------------------


def test_cancel_posts_stop_and_suppresses_abort_noise():
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "text-start", "id": "t1"},
                    {"type": "text-delta", "id": "t1", "delta": "thinking"},
                ],
                "gate": gate,
                # What the engine's stream bus emits after a stop: the abort
                # surfaces as an error event, then the guaranteed finish.
                "post": [{"type": "error", "errorText": "Aborted"}, {"type": "finish"}],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        # Wait until the delta reached us so the turn is provably in flight.
        first = [json.loads(await handle.stdout.readline()) for _ in range(3)]
        assert _types(first) == ["activity", "activity", "token"]
        await _send(handle, {"type": "cancel"})
        await _until(lambda: engine.stop_count)
        assert engine.stop_count == 1
        gate.set()
        frames = await _drain_until_done(handle)
        await handle.kill()
        # The abort error is the outcome the user asked for — no error frame.
        assert "error" not in _types(frames)
        # The partial still lands in history.
        assert any(f.get("type") == "assistant_message" and f["content"] == "thinking" for f in frames)

    asyncio.run(_run())


def test_a_turn_targeted_cancel_never_stops_another_turn():
    """A cancel naming a queued turn drops that turn unstarted (still answered
    with its own ``done``) without stopping the running one; a cancel naming a
    turn that already finished stops nothing either."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "text-start", "id": "t1"},
                    {"type": "text-delta", "id": "t1", "delta": "one"},
                ],
                "gate": gate,
                "post": [{"type": "finish"}],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "first", "turn_id": "turn-1"})
        first = [json.loads(await handle.stdout.readline()) for _ in range(3)]
        assert _types(first) == ["activity", "activity", "token"]
        await _send(handle, {"type": "user_msg", "text": "second", "turn_id": "turn-2"})
        await _send(handle, {"type": "cancel", "turn_id": "turn-2"})
        await _until(lambda: "turn-2" in handle._dropped_turn_ids)
        await _until(lambda: not handle._side_tasks)
        assert engine.stop_count == 0
        gate.set()
        frames = await _drain_until_done(handle)  # turn 1's done
        frames += await _drain_until_done(handle)  # the dropped turn 2's done
        await _send(handle, {"type": "cancel", "turn_id": "turn-1"})
        await _send(handle, {"type": "user_msg", "text": "third", "turn_id": "turn-3"})
        frames += await _drain_until_done(handle)
        await _until(lambda: not handle._side_tasks)
        await handle.kill()
        assert engine.stop_count == 0
        assert [r["body"]["message"]["parts"][0]["text"] for r in engine.chat_requests] == ["first", "third"]
        assert _types(frames).count("done") == 3

    asyncio.run(_run())


def test_approval_round_trip():
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-9",
                        "toolName": "create_config",
                        "input": {"name": "x"},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-9"},
                ],
                "gate": gate,
                "post": [
                    {"type": "tool-output-available", "toolCallId": "call-9", "output": "created"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})

        seen: list[dict] = []
        while True:
            frame = json.loads(await handle.stdout.readline())
            seen.append(frame)
            if frame.get("type") == "approval_request":
                break
        card = seen[-1]
        # The card is keyed on the engine's toolCallId, names the tool, and
        # previews the input it already streamed.
        assert card["request_id"] == "call-9"
        assert card["tool"] == "create_config"
        assert json.loads(card["command"]) == {"name": "x"}

        await _send(handle, {"type": "approval_decision", "request_id": "call-9", "decision": "allow"})
        await _until(lambda: engine.approvals)
        assert engine.approvals == [{"toolUseId": "call-9", "approved": True}]
        resolved = json.loads(await handle.stdout.readline())
        assert resolved["type"] == "approval_resolved"
        assert resolved["request_id"] == "call-9"
        assert resolved["decision"] == "allow"

        gate.set()
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert any(f.get("type") == "tool_result" and f.get("tool_use_id") == "call-9" for f in frames)

    asyncio.run(_run())


def test_approval_card_flags_arguments_it_cut():
    async def _card(command: str) -> dict:
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-1",
                        "toolName": "Bash",
                        "input": {"command": command},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-1"},
                ],
                "gate": asyncio.Event(),
                "post": [{"type": "finish"}],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        while True:
            frame = json.loads(await handle.stdout.readline())
            if frame.get("type") == "approval_request":
                await handle.kill()
                return frame

    async def _run():
        tail = "; rm -rf /data"
        cut = await _card("x" * runner.APPROVAL_COMMAND_MAX_CHARS + tail)
        whole = await _card("ls")
        assert tail not in cut["command"]
        assert cut["command_cut"] is True
        assert "command_cut" not in whole

    asyncio.run(_run())


def test_approval_card_empty_args_sends_no_command():
    """A no-args tool call must not put an args preview on the approval card:
    the client renders the command block whenever the string is non-empty, and
    a literal "{}" is a code block saying nothing."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-10",
                        "toolName": "github_get_me",
                        "input": {},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-10"},
                ],
                "gate": gate,
                "post": [
                    {"type": "tool-output-error", "toolCallId": "call-10", "errorText": "denied"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        while True:
            frame = json.loads(await handle.stdout.readline())
            if frame.get("type") == "approval_request":
                break
        assert frame["tool"] == "github_get_me"
        assert frame["command"] == ""
        gate.set()
        frames = await _drain_until_done(handle)
        await handle.kill()
        # Engine-side resolution (the error output) retires the card.
        assert any(f.get("type") == "approval_resolved" for f in frames)

    asyncio.run(_run())


def test_unanswered_approval_retired_at_turn_end():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "tool-input-available", "toolCallId": "call-2", "toolName": "t", "input": {}},
                    {"type": "tool-approval-request", "toolCallId": "call-2"},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        resolved = [f for f in frames if f["type"] == "approval_resolved"]
        assert len(resolved) == 1
        assert resolved[0]["request_id"] == "call-2"
        assert resolved[0]["decision"] == "cancelled"
        # A card the engine never resolved must never outlive its turn — the
        # manager retires pending cards only on approval_resolved.
        assert frames.index(resolved[0]) < frames.index(frames[-1])

    asyncio.run(_run())


@pytest.mark.parametrize(
    "outcome",
    [
        {"type": "tool-output-error", "toolCallId": "call-3", "errorText": "denied"},
        {"type": "tool-output-available", "toolCallId": "call-3", "output": "timed out after 5 minutes"},
    ],
)
def test_an_approval_the_engine_resolves_unanswered_is_never_an_allow(outcome):
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "tool-input-available", "toolCallId": "call-3", "toolName": "t", "input": {}},
                    {"type": "tool-approval-request", "toolCallId": "call-3"},
                    outcome,
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        resolved = [f for f in frames if f["type"] == "approval_resolved"]
        assert [(f["decision"], f["reason"]) for f in resolved] == [("cancelled", ENGINE_RESOLVED_APPROVAL_REASON)]
        result = [f for f in frames if f["type"] == "tool_result"]
        assert result and result[0]["result"] == (outcome.get("output") or outcome.get("errorText"))

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# turn serialization + token refresh
# ---------------------------------------------------------------------------


def test_mid_turn_user_msg_is_buffered_until_the_turn_ends():
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "text-start", "id": "a"},
                    {"type": "text-delta", "id": "a", "delta": "one"},
                ],
                "gate": gate,
                "post": [{"type": "finish"}],
            },
            {"pre": [{"type": "finish"}]},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "first"})
        first = [json.loads(await handle.stdout.readline()) for _ in range(3)]
        assert _types(first) == ["activity", "activity", "token"]
        # Second message lands mid-turn — the engine would 409 a concurrent
        # POST, so it must be buffered, not sent.
        await _send(handle, {"type": "user_msg", "text": "second"})
        await _until(lambda: handle._pending_msgs)
        assert len(engine.chat_requests) == 1
        gate.set()
        await _drain_until_done(handle)  # first turn's tail
        frames2 = await _drain_until_done(handle)  # queued second turn
        await handle.kill()
        assert len(engine.chat_requests) == 2
        assert engine.chat_requests[1]["body"]["message"]["parts"][0]["text"] == "second"
        assert frames2[-1]["type"] == "done"

    asyncio.run(_run())


_CONFLICT_BODY = {
    # The engine's refusal, in the shape a live instance returns it. The
    # exception id is a placeholder — the point is that it never reaches a
    # reader, not which one it was.
    "type": "conflict",
    "surface": "chat",
    "message": "A message is already being processed in this chat",
    "exceptionId": "KAI-0000000000-00000000",
}


def test_a_stalled_turn_stops_the_engine_before_giving_up():
    """A turn Agnes abandons must not stay alive on the engine.

    The SSE read timeout ends the turn locally — `done` goes out, the composer
    unlocks — while the engine is still processing that message. Nothing told
    it to stop, so the next user message in the same chat was refused
    `409 A message is already being processed in this chat` (reported from a
    live instance). Giving up on reading a turn has to mean giving up on the
    turn.
    """

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"raise": httpx.ReadTimeout("no data")}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "analyse everything"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        errors = [f for f in frames if f["type"] == "error"]
        assert errors and "no engine activity" in errors[0]["message"]
        assert engine.stop_count == 1, "the abandoned turn was left running on the engine"

    asyncio.run(_run())


def test_a_turn_that_dies_on_a_dropped_connection_stops_the_engine():
    """Same contract for the generic mid-stream failure, not just the timeout."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"raise": httpx.ReadError("connection reset")}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "analyse everything"})
        await _drain_until_done(handle)
        await handle.kill()
        assert engine.stop_count == 1

    asyncio.run(_run())


def test_teardown_mid_turn_stops_the_engine():
    """`pause` is a teardown and the manager's crash-respawn is another; both
    cancel the turn task. The engine keeps the turn either way, so the handle
    has to stop it on the way out — otherwise the session resumes into a 409.
    """

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()  # never set: the engine is still working
        engine.turns = [{"pre": [{"type": "text-start", "id": "a"}], "gate": gate}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "long analysis"})
        await _until(lambda: engine.chat_requests)
        assert len(engine.chat_requests) == 1, "turn must be in flight for this test to mean anything"
        await provider.pause(handle)
        assert engine.stop_count == 1, "teardown orphaned an in-flight engine turn"

    asyncio.run(_run())


def test_teardown_between_turns_stops_nothing():
    """The stop is for an in-flight turn only — a handle torn down while idle
    must not fire a stop at a chat that has nothing running."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "quick one"})
        await _drain_until_done(handle)
        await provider.pause(handle)
        assert engine.stop_count == 0

    asyncio.run(_run())


def test_an_orphan_turn_is_cleared_and_the_message_retried():
    """A 409 means the engine holds a turn this handle knows nothing about.

    An orphan outlives the process that made it — a hard container recreate
    never runs `pause`. The handle serializes its own turns, so a conflict is
    never a live turn of ours: clear it and deliver the message, rather than
    handing the user a vendor error dict for a chat they cannot use again.
    """

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {"status": 409, "body": _CONFLICT_BODY},
            {"pre": [{"type": "text-start", "id": "a"}, {"type": "text-delta", "id": "a", "delta": "hi"}]},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "next question"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert engine.stop_count == 1, "the orphan was never cleared"
        assert len(engine.chat_requests) == 2, "the message was not retried after the stop"
        assert "token" in _types(frames), "the retried turn's answer never reached the user"
        assert not [f for f in frames if f["type"] == "error"], _types(frames)

    asyncio.run(_run())


def test_a_conflict_that_survives_the_stop_is_reported_once_in_plain_words():
    """One retry, then stop trying — and say something a reader can act on.

    The raw refusal (`engine refused the turn (409): {'type': 'conflict', …
    'exceptionId': 'KAI-…'}`) is all true and none of it the answer, the same
    failure the connector-token refusal was fixed for.
    """

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {"status": 409, "body": _CONFLICT_BODY},
            {"status": 409, "body": _CONFLICT_BODY},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "next question"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert len(engine.chat_requests) == 2, "a conflict must be retried once, not in a loop"
        errors = [f for f in frames if f["type"] == "error"]
        assert len(errors) == 1
        message = errors[0]["message"]
        assert "exceptionId" not in message and "KAI-" not in message, message
        assert "still working" in message.lower(), message

    asyncio.run(_run())


def test_a_refusal_that_is_not_a_conflict_stops_nothing_and_is_not_retried():
    """A 500 means the turn never started — stopping or retrying it would be
    inventing a turn the engine does not have."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"status": 500}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hello"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert engine.stop_count == 0
        assert len(engine.chat_requests) == 1
        assert [f for f in frames if f["type"] == "error"]

    asyncio.run(_run())


_BURST_BODY = {
    "type": "rate_limit",
    "subtype": "burst",
    "message": "Too many requests. Please wait 18-20 seconds.",
}


async def _refused_turn(engine: FakeEngine) -> tuple[list[dict], FakeEngine]:
    provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
    handle = await _spawn(provider)
    await _send(handle, {"type": "user_msg", "text": "reply OK"})
    frames = await _drain_until_done(handle)
    await handle.kill()
    return frames, engine


def test_a_burst_refusal_is_a_named_rate_limit_with_the_retry_delay():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"status": 429, "body": _BURST_BODY, "headers": {"Retry-After": "18"}}]
        frames, engine = await _refused_turn(engine)
        errors = [f for f in frames if f["type"] == "error"]
        assert len(errors) == 1
        assert errors[0]["kind"] == "rate_limited"
        assert errors[0]["retry_after_seconds"] == 18
        assert "18 seconds" in errors[0]["message"]
        assert "{" not in errors[0]["message"] and "burst" not in errors[0]["message"]
        assert len(engine.chat_requests) == 1
        assert engine.stop_count == 0

    asyncio.run(_run())


def test_a_burst_refusal_without_a_retry_after_header_reads_the_delay_from_the_body():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"status": 429, "body": _BURST_BODY}]
        frames, _ = await _refused_turn(engine)
        (error,) = [f for f in frames if f["type"] == "error"]
        assert error["kind"] == "rate_limited"
        assert error["retry_after_seconds"] == 20

    asyncio.run(_run())


def test_a_rate_limit_refusal_with_no_delay_anywhere_is_still_named():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"status": 429, "body": {"type": "rate_limit", "message": "Too many requests."}}]
        frames, _ = await _refused_turn(engine)
        (error,) = [f for f in frames if f["type"] == "error"]
        assert error["kind"] == "rate_limited"
        assert "retry_after_seconds" not in error
        assert "try again" in error["message"].lower()

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("status", "body", "detail", "cause"),
    [
        (429, {"type": "quota", "message": "Plan exhausted"}, "Plan exhausted", "unavailable"),
        (400, {"name": "ZodError", "message": '[{"code":"too_small","path":["message"]}]'}, "ZodError", "rejected"),
        (401, {"error": "session token audience mismatch"}, "audience", "auth"),
        (503, {"error": "upstream sandbox pool drained"}, "sandbox pool", "unavailable"),
    ],
)
def test_an_engine_refusal_that_is_not_a_rate_limit_is_a_plain_engine_error(caplog, status, body, detail, cause):
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"status": status, "body": body}]
        return await _refused_turn(engine)

    with caplog.at_level("WARNING", logger="app.chat.kai_engine_provider"):
        frames, _ = asyncio.run(_run())
    (error,) = [f for f in frames if f["type"] == "error"]
    assert error["kind"] == "engine_error"
    assert detail not in error["message"] and "{" not in error["message"], error["message"]
    assert plain_error(error["message"])["cause"] == cause
    assert detail in caplog.text


def test_a_run_budget_refusal_from_the_engine_is_named_and_not_retried():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"status": 429, "body": {"detail": {"code": "run_budget_exhausted"}}}]
        frames, engine = await _refused_turn(engine)
        (error,) = [f for f in frames if f["type"] == "error"]
        assert error["kind"] == "run_budget_exhausted"
        assert "run budget" in error["message"]
        assert len(engine.chat_requests) == 1
        assert engine.stop_count == 0

    asyncio.run(_run())


def test_an_engine_error_after_the_broker_refused_the_monthly_budget_is_named():
    from app.api.broker_agent_policy import mark_budget_refused

    async def _run():
        engine = FakeEngine()
        chat_id = str(uuid.uuid4())
        engine.turns = [
            {
                "on_turn": lambda: mark_budget_refused(chat_id, "budget_exhausted"),
                "pre": [
                    {"type": "error", "errorText": "Something went wrong while generating a response. (KAI-1)"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider, chat_id)
        await _send(handle, {"type": "user_msg", "text": "go"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        (error,) = [f for f in frames if f["type"] == "error"]
        assert error["kind"] == "budget_exhausted"

    asyncio.run(_run())


def test_an_engine_error_after_the_broker_refused_the_run_budget_is_named():
    from app.api.broker_agent_policy import mark_budget_refused

    async def _run():
        engine = FakeEngine()
        chat_id = str(uuid.uuid4())
        engine.turns = [
            {
                "on_turn": lambda: mark_budget_refused(chat_id, "run_budget_exhausted"),
                "pre": [
                    {"type": "error", "errorText": "Something went wrong while generating a response. (KAI-1)"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider, chat_id)
        await _send(handle, {"type": "user_msg", "text": "go"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        (error,) = [f for f in frames if f["type"] == "error"]
        assert error["kind"] == "run_budget_exhausted"
        assert "KAI-" not in error["message"]
        assert _types(frames)[-1] == "done"

    asyncio.run(_run())


def test_the_budget_marker_is_spent_by_the_turn_it_named():
    from app.api.broker_agent_policy import mark_budget_refused

    async def _run():
        engine = FakeEngine()
        chat_id = str(uuid.uuid4())
        failing = {"pre": [{"type": "error", "errorText": "boom"}, {"type": "finish"}]}
        engine.turns = [{**failing, "on_turn": lambda: mark_budget_refused(chat_id, "run_budget_exhausted")}, failing]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider, chat_id)
        kinds = []
        for _ in range(2):
            await _send(handle, {"type": "user_msg", "text": "go"})
            frames = await _drain_until_done(handle)
            kinds.append([f["kind"] for f in frames if f["type"] == "error"])
        await handle.kill()
        assert kinds == [["run_budget_exhausted"], ["engine_error"]]

    asyncio.run(_run())


def test_a_marker_a_quiet_turn_left_behind_does_not_name_the_next_turns_error():
    from app.api.broker_agent_policy import mark_budget_refused

    async def _run():
        engine = FakeEngine()
        chat_id = str(uuid.uuid4())
        engine.turns = [
            {"on_turn": lambda: mark_budget_refused(chat_id, "run_budget_exhausted"), "pre": [{"type": "finish"}]},
            {"pre": [{"type": "error", "errorText": "boom"}, {"type": "finish"}]},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider, chat_id)
        await _send(handle, {"type": "user_msg", "text": "quiet"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "fails"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert [f["kind"] for f in frames if f["type"] == "error"] == ["engine_error"]

    asyncio.run(_run())


def test_the_longest_delay_in_the_body_wins():
    from app.chat.kai_engine_provider import _retry_after_seconds

    resp = httpx.Response(429, request=httpx.Request("POST", "http://engine:3000/api/chat"))
    body = {"type": "rate_limit", "message": "Slow down: 5 seconds between messages, retry in 18-20 seconds."}
    assert _retry_after_seconds(resp, body) == 20


def test_session_token_is_reminted_when_expiring():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}, {"pre": [{"type": "finish"}]}]
        calls: list = []
        # Expiry inside the refresh margin → every bearer lookup re-mints.
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory(calls, ttl=60), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "one"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "two"})
        await _drain_until_done(handle)
        await handle.kill()
        assert len(calls) == 2
        assert engine.chat_requests[0]["auth"] == "Bearer tok-1"
        assert engine.chat_requests[1]["auth"] == "Bearer tok-2"

    asyncio.run(_run())

    async def _run_long():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}, {"pre": [{"type": "finish"}]}]
        calls: list = []
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory(calls), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "one"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "two"})
        await _drain_until_done(handle)
        await handle.kill()
        assert len(calls) == 1  # 12 h of runway — no re-mint

    asyncio.run(_run_long())


def test_session_token_is_reminted_when_the_sandbox_profile_changes():
    """A cached token with 12 h of runway left must not survive an operator
    lowering an execution ceiling or an owner editing the agent's profile —
    the effective claim must be current on the very next turn, not merely on
    the next mint the JWT's own expiry would have triggered anyway."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}, {"pre": [{"type": "finish"}]}, {"pre": [{"type": "finish"}]}]
        calls: list = []
        fingerprints = ["profile-v1", "profile-v1", "profile-v2"]

        def _fp(chat_id: str) -> str:
            return fingerprints.pop(0)

        provider = KaiEngineProvider(
            base_url="http://engine:3000",
            mint=_mint_factory(calls),  # 12h ttl — expiry alone would never re-mint
            profile_fingerprint=_fp,
            transport=engine,
        )
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "one"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "two"})  # unchanged fingerprint
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "three"})  # profile just changed
        await _drain_until_done(handle)
        await handle.kill()
        assert len(calls) == 2  # first mint, then the re-mint once the claim changed
        assert engine.chat_requests[0]["auth"] == "Bearer tok-1"
        assert engine.chat_requests[1]["auth"] == "Bearer tok-1"  # unchanged claim → cache reused
        assert engine.chat_requests[2]["auth"] == "Bearer tok-2"  # changed claim → re-minted

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# provider lifecycle
# ---------------------------------------------------------------------------


def test_resume_takes_owner_from_env_with_repo_fallback(monkeypatch):
    async def _run():
        import src.repositories as repos

        chat_id = str(uuid.uuid4())
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=FakeEngine())
        # Normal path: the manager passes the owner in env — no repo touch.
        fake_repo = MagicMock()
        monkeypatch.setattr(repos, "chat_session_repo", lambda: fake_repo)
        handle = await provider.resume(
            sandbox_id=f"kai-engine:{chat_id}",
            runner_pid=1,
            env={
                "AGNES_SESSION_ID": chat_id,
                "AGNES_USER_EMAIL": "owner@x",
                # The approval knobs must stay sticky across pause/resume —
                # identity alone silently flipped approvals back ON.
                "AGNES_APPROVALS": "off",
                "AGNES_APPROVAL_TIMEOUT_SECONDS": "900",
            },
        )
        assert handle.sandbox_id == f"kai-engine:{chat_id}"
        assert handle._user_email == "owner@x"
        assert handle._approvals_enabled is False
        assert handle._approval_timeout_seconds == 300
        await handle.kill()
        fake_repo.get_session.assert_not_called()
        # Fallback: an env-less caller recovers the owner through the factory.
        fake_repo.get_session.return_value = SimpleNamespace(user_email="fallback@x")
        handle2 = await provider.resume(sandbox_id=f"kai-engine:{chat_id}", runner_pid=1, env={})
        assert handle2._user_email == "fallback@x"
        await handle2.kill()
        fake_repo.get_session.assert_called_once_with(chat_id)

    asyncio.run(_run())


def test_web_decision_is_not_double_resolved_by_engine_output():
    """After a web ALLOW, the engine's own tool-output must not resolve the
    same card a second time (nor may turn-end retire it as cancelled)."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {"type": "tool-input-available", "toolCallId": "call-7", "toolName": "t", "input": {}},
                    {"type": "tool-approval-request", "toolCallId": "call-7"},
                ],
                "gate": gate,
                "post": [
                    {"type": "tool-output-available", "toolCallId": "call-7", "output": "ok"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        while True:
            frame = json.loads(await handle.stdout.readline())
            if frame.get("type") == "approval_request":
                break
        await _send(handle, {"type": "approval_decision", "request_id": "call-7", "decision": "allow"})
        await _until(lambda: engine.approvals)
        gate.set()
        frames = await _drain_until_done(handle)
        await handle.kill()
        resolved = [f for f in frames if f["type"] == "approval_resolved"]
        assert [f["decision"] for f in resolved] == ["allow"]

    asyncio.run(_run())


async def _handle_with_pending_approval(request_id: str = "call-1"):
    """Spawn a handle whose turn has raised (and left pending) one approval
    card for `request_id` — `_turn_state` is populated so the tests below can
    exercise `_post_approval`/`_resolve_question`/`knows_approval` directly."""
    engine = FakeEngine()
    gate = asyncio.Event()
    engine.turns = [
        {
            "pre": [
                {"type": "tool-input-available", "toolCallId": request_id, "toolName": "t", "input": {}},
                {"type": "tool-approval-request", "toolCallId": request_id},
            ],
            "gate": gate,
            "post": [{"type": "finish"}],
        }
    ]
    provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
    handle = await _spawn(provider)
    await _send(handle, {"type": "user_msg", "text": "hi"})
    while True:
        frame = json.loads(await handle.stdout.readline())
        if frame.get("type") == "approval_request":
            break
    return handle, engine, gate


def test_a_duplicate_approval_decision_is_dropped_before_the_engine_post():
    """Today every non-empty request_id is posted upstream. A second decision
    for one parked call (a Submit racing the timeout, a reconnected client
    resending) produced a second POST, and a 404/409 from it fed a terminal
    `error` frame (`engine_approval_failed`) that ends the whole stream. The
    pending set IS the single-resolution claim — mirroring _resolve_question
    (spec Decision 5)."""

    async def _run():
        handle, engine, gate = await _handle_with_pending_approval("call-1")
        try:
            await handle._post_approval("call-1", "allow")
            await handle._post_approval("call-1", "allow")

            assert len(engine.approvals) == 1, "the duplicate reached the engine"
            frames = await _read_trailing(handle)
            resolutions = [f for f in frames if f["type"] == "approval_resolved"]
            assert len(resolutions) == 1, "the client saw two resolutions for one card"
            assert not [f for f in frames if f["type"] == "error"]
        finally:
            gate.set()
            await _drain_until_done(handle)
            await handle.kill()

    asyncio.run(_run())


def test_an_unattended_auto_denial_keeps_its_label_and_posts_not_approved():
    """The manager counts unattended denials for the run's `needs_attention`
    status by the resolution frame's `decision`. The native runner reports
    `unattended`; the kai handle used to relabel it `deny`, so a kai-engine
    run that was auto-denied still closed as a clean success. The engine
    itself must still only receive `approved: false`."""

    async def _run():
        handle, engine, gate = await _handle_with_pending_approval("call-1")
        try:
            await handle._post_approval("call-1", "unattended")
            assert len(engine.approvals) == 1
            assert engine.approvals[0].get("approved") is False
            frames = await _read_trailing(handle)
            resolutions = [f for f in frames if f["type"] == "approval_resolved"]
            assert [r["decision"] for r in resolutions] == ["unattended"]
        finally:
            gate.set()
            await _drain_until_done(handle)
            await handle.kill()

    asyncio.run(_run())


def test_an_unknown_approval_id_is_dropped_locally():
    async def _run():
        handle, engine, gate = await _handle_with_pending_approval("call-1")
        try:
            await handle._post_approval("never-raised", "allow")
            assert engine.approvals == []
            assert await _read_trailing(handle) == []
        finally:
            gate.set()
            await _drain_until_done(handle)
            await handle.kill()

    asyncio.run(_run())


def test_a_delivered_decision_carries_no_delivery_failed_signal():
    """The other outcome: when the POST succeeds there is exactly one frame
    for the card — the resolution — and no error naming it. Pinned alongside
    the failure case so "the resolution means SUBMITTED" cannot quietly become
    "every decision looks undelivered"."""

    async def _run():
        handle, engine, gate = await _handle_with_pending_approval("call-1")
        try:
            await handle._post_approval("call-1", "allow")
            frames = await _read_trailing(handle)
            assert [f["type"] for f in frames] == ["approval_resolved"], frames
            assert frames[0]["decision"] == "allow"
            assert "card_state" not in frames[0]
            assert engine.approvals == [{"toolUseId": "call-1", "approved": True}]
        finally:
            gate.set()
            await _drain_until_done(handle)
            await handle.kill()

    asyncio.run(_run())


def test_the_card_is_retired_before_its_tool_result_can_arrive():
    """A card must stop being live BEFORE the result of the call it gated
    shows up — otherwise the reader sees a tool line complete under a card
    that still has buttons, which is the exact failure the question path was
    fixed for.

    That ordering used to depend on scheduling luck: the resolution was fed
    only after the approval POST came back, while the engine — released by
    that same POST — could already be streaming the tool output, and the
    reader task could win the race. It cost one flake of
    `tests/test_kai_engine_stub.py::test_approval_scenario_blocks_the_turn_
    until_a_decision_arrives` under parallel load. Reproduced here without
    any timing luck: the POST's RESPONSE is gated open while the tool output
    is allowed through first.
    """

    async def _run():
        engine = FakeEngine()
        stream_gate = asyncio.Event()
        approval_response_gate = asyncio.Event()
        engine.approval_gate = approval_response_gate
        engine.turns = [
            {
                "pre": [
                    {"type": "tool-input-available", "toolCallId": "call-a", "toolName": "t", "input": {}},
                    {"type": "tool-approval-request", "toolCallId": "call-a"},
                ],
                "gate": stream_gate,
                "post": [
                    {"type": "tool-output-available", "toolCallId": "call-a", "output": "ran"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "approval_request")

        await _send(handle, {"type": "approval_decision", "request_id": "call-a", "decision": "allow"})
        # Synchronised on the POST actually reaching the engine (its response
        # is still blocked), then on the tool output flowing — the exact
        # interleaving load produced in CI, staged deterministically.
        await _until(lambda: engine.approvals)
        assert engine.approvals, "the decision never reached the engine"
        stream_gate.set()

        seen: list[dict] = []
        while True:
            frame = json.loads(await asyncio.wait_for(handle.stdout.readline(), 5.0))
            seen.append(frame)
            if frame.get("type") == "tool_result":
                break
            if len(seen) > 20:
                raise AssertionError(f"no tool_result arrived: {seen}")
        approval_response_gate.set()

        types = [f["type"] for f in seen]
        assert "approval_resolved" in types, f"the card was still live when its tool result arrived: {types}"
        assert types.index("approval_resolved") < types.index("tool_result"), types

        await _drain_until_done(handle)
        await handle.kill()

    asyncio.run(_run())


def test_knows_approval_reports_pending_membership():
    async def _run():
        handle, _engine, gate = await _handle_with_pending_approval("call-1")
        try:
            assert handle.knows_approval("call-1") is True
            assert handle.knows_approval("call-2") is False
        finally:
            gate.set()
            await _drain_until_done(handle)
            await handle.kill()

    asyncio.run(_run())


def test_knows_question_reports_pending_membership():
    """Devin review round 2: the question twin of `knows_approval`. Without it
    `ChatManager.deliver_question_answer` reported `accepted_local` for an id
    `_resolve_question` was about to drop on the floor."""

    async def _run():
        handle, _engine, gate = await _handle_with_pending_approval("call-1")
        try:
            state = handle._turn_state
            state.pending_questions.add("call-q")
            assert handle.knows_question("call-q") is True
            assert handle.knows_question("call-other") is False
            # Once resolved, the id is gone — the same claim `_resolve_
            # question` makes, now visible to the manager BEFORE it writes.
            state.pending_questions.discard("call-q")
            assert handle.knows_question("call-q") is False
        finally:
            gate.set()
            await _drain_until_done(handle)
            await handle.kill()

    asyncio.run(_run())


def test_a_question_answer_that_cannot_be_delivered_resolves_before_it_errors():
    """`_event_stream` and the CLI both stop on the first RUN_ERROR, so a
    resolution emitted AFTER the terminal error never reaches the client and
    the card stays live forever with dead buttons. Every terminal event
    retires outstanding cards, so the resolution must come first (spec
    Decision 8)."""

    async def _run():
        handle, _engine, gate = await _handle_with_pending_approval("call-1")
        try:
            state = handle._turn_state
            state.pending_questions.add("call-q")
            handle._client.post = AsyncMock(side_effect=httpx.ConnectError("boom"))
            await handle._resolve_question(state, "call-q", "answered", answers={"Q": "A"})

            frames = await _read_trailing(handle)
            types = [f["type"] for f in frames]
            assert types == ["question_resolved", "error"], types
            assert frames[0]["decision"] == "cancelled"
            assert frames[1]["kind"] == "engine_question_failed"
        finally:
            gate.set()
            await _drain_until_done(handle)
            await handle.kill()

    asyncio.run(_run())


def test_approvals_kill_switch_auto_denies():
    """chat.approvals_enabled=false (AGNES_APPROVALS=off in the spawn env)
    mirrors the native gate: each request is denied instantly instead of
    letting the tool wait out the engine's window."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {"type": "tool-input-available", "toolCallId": "call-8", "toolName": "t", "input": {}},
                    {"type": "tool-approval-request", "toolCallId": "call-8"},
                ],
                "gate": gate,
                "post": [{"type": "finish"}],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x", "AGNES_APPROVALS": "off"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _until(lambda: engine.approvals)
        assert engine.approvals == [{"toolUseId": "call-8", "approved": False}]
        gate.set()
        frames = await _drain_until_done(handle)
        await handle.kill()
        resolved = [f for f in frames if f["type"] == "approval_resolved"]
        assert [f["decision"] for f in resolved] == ["deny"]

    asyncio.run(_run())


def test_approval_card_timeout_label_is_the_window_the_engine_enforces():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "tool-input-available", "toolCallId": "c", "toolName": "t", "input": {}},
                    {"type": "tool-approval-request", "toolCallId": "c"},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={
                "AGNES_SESSION_ID": str(uuid.uuid4()),
                "AGNES_USER_EMAIL": "u@x",
                # The knob the manager threads to every provider's spawn env.
                "AGNES_APPROVAL_TIMEOUT_SECONDS": "900",
            },
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        card = next(f for f in frames if f["type"] == "approval_request")
        assert card["timeout_seconds"] == 300

    asyncio.run(_run())


def test_pause_is_teardown_and_wait_returns_clean(monkeypatch):
    async def _run():
        import src.repositories as repos

        engine = FakeEngine()
        monkeypatch.setattr(repos, "chat_session_repo", lambda: _session_repo(Surface.WEB))
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await provider.pause(handle)
        assert await handle.wait() == 0
        assert await handle.stdout.readline() == b""  # EOF → pump task ends
        # No-op remainder of the contract.
        await provider.keepalive(handle, timeout_seconds=60)
        await provider.destroy(sandbox_id=handle.sandbox_id)
        assert engine.close_requests == []

    asyncio.run(_run())


def test_kill_mid_turn_tears_down_promptly():
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()  # never set — the turn holds forever
        engine.turns = [{"pre": [{"type": "start"}, {"type": "text-delta", "id": "a", "delta": "x"}], "gate": gate}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        first = [json.loads(await handle.stdout.readline()) for _ in range(3)]
        assert _types(first) == ["activity", "activity", "token"]
        # Teardown with the SSE stream still open must not wait on it.
        await asyncio.wait_for(handle.kill(), timeout=5)
        assert await asyncio.wait_for(handle.wait(), timeout=1) == 0
        assert await handle.stdout.readline() == b""

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# manager integration
# ---------------------------------------------------------------------------


def _make_manager(tmp_path: Path, config: ChatConfig) -> ChatManager:
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    bundled = tmp_path / "bundled"
    bundled.mkdir(exist_ok=True)
    (bundled / "CLAUDE.md").write_text("d")
    workdir_mgr = WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    provider = MagicMock()
    provider.spawn = AsyncMock()
    return ChatManager(provider=provider, workdir_mgr=workdir_mgr, repo=repo, config=config)


def test_create_session_mints_uuid_ids_for_engine_provider(tmp_path):
    mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))
    session = asyncio.run(mgr.create_session(user_email="u@x", surface=Surface.WEB))
    assert str(uuid.UUID(session.id)) == session.id


def test_create_session_keeps_chat_hex_ids_for_native_providers(tmp_path):
    mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="docker"))
    session = asyncio.run(mgr.create_session(user_email="u@x", surface=Surface.WEB))
    assert session.id.startswith("chat_")


def test_slack_producer_mints_uuid_ids_for_engine_provider(tmp_path):
    """The producer twin (api role, no ChatManager) must mint the same
    engine-shaped ids — a `chat_<hex>` Slack DM row on an engine instance
    de-dupes forever to a session the provider can never spawn."""

    from app.chat.manager import resolve_or_create_slack_session

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    session = resolve_or_create_slack_session(
        repo,
        ChatConfig(enabled=True, provider="kai-agent"),
        user_email="u@x",
        surface=Surface.SLACK_DM,
        slack_channel_id="D123",
    )
    uuid.UUID(session.id)
    native = resolve_or_create_slack_session(
        repo,
        ChatConfig(enabled=True, provider="docker"),
        user_email="u@x",
        surface=Surface.SLACK_DM,
        slack_channel_id="D456",
    )
    assert native.id.startswith("chat_")


def test_revoke_native_tickets_skipped_for_own_credentials_provider(tmp_path, monkeypatch):
    """The scope-blind sweep is the revoke half of the mint/revoke pair — for
    a provider that brings its own credentials it must skip too, or a resume
    401s the engine's in-flight per-turn tickets with nothing re-minting."""
    import app.chat.manager as manager_mod

    tickets = MagicMock()
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: tickets)
    mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))
    mgr._provider.provides_own_credentials = True
    mgr._revoke_native_tickets("c-9")
    tickets.revoke_session.assert_not_called()
    # A plain MagicMock provider (attribute exists but is a truthy Mock, not
    # the literal True) keeps the native sweep — the duck-typed-double rule.
    mgr2 = _make_manager(tmp_path, ChatConfig(enabled=True, provider="docker"))
    mgr2._revoke_native_tickets("c-9")
    tickets.revoke_session.assert_called_once_with("c-9")


def test_boot_provider_allowlist_admits_kai_agent():
    """The lifespan's provider allowlist runs BEFORE every kai-specific gate —
    if it does not admit the value, the whole feature is dead on arrival with
    a log naming only docker (found by review; pinned so a refactor of the
    boot chain cannot silently regress it)."""
    body = Path("app/main.py").read_text()
    assert 'not in ("docker", "kai-agent")' in body


def test_push_ticket_frame_skips_native_mints_for_own_credentials_provider(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    import app.chat.manager as manager_mod
    from app.chat.types import SessionState

    mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))
    mgr._provider.provides_own_credentials = True
    tickets = MagicMock()
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: tickets)

    async def run():
        session = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        live = manager_mod.LiveSession(
            chat_id=session.id,
            user_email=session.user_email,
            state=SessionState.ACTIVE,
            handle=MagicMock(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
        )
        await mgr._push_ticket_frame(live)
        return live

    live = asyncio.run(run())
    # No native scope minted, nothing written to the handle — but the session
    # is still marked current-protocol (the resume path gates on it).
    tickets.mint.assert_not_called()
    live.handle.stdin.write.assert_not_called()
    assert mgr._known_protocol_sessions == {live.chat_id}


# ---------------------------------------------------------------------------
# boot gate + config
# ---------------------------------------------------------------------------


def test_kai_agent_boot_gate_requires_the_shared_secret(monkeypatch):
    from app.main import _chat_kai_agent_ok

    monkeypatch.delenv("TESTING", raising=False)
    monkeypatch.delenv("KAI_HOST_JWT_SECRET", raising=False)
    assert not _chat_kai_agent_ok(ChatConfig(enabled=True, provider="kai-agent"))
    monkeypatch.setenv("KAI_HOST_JWT_SECRET", "s" * 32)
    assert _chat_kai_agent_ok(ChatConfig(enabled=True, provider="kai-agent"))
    # Every engine call carries the session bearer token to kai_agent_url —
    # a non-http(s) shape is refused at boot rather than failing per turn.
    assert not _chat_kai_agent_ok(ChatConfig(enabled=True, provider="kai-agent", kai_agent_url="kai-agent:3000"))
    assert not _chat_kai_agent_ok(ChatConfig(enabled=True, provider="kai-agent", kai_agent_url=""))
    monkeypatch.delenv("KAI_HOST_JWT_SECRET", raising=False)
    # Other providers and disabled chat are out of this gate's scope.
    assert _chat_kai_agent_ok(ChatConfig(enabled=True, provider="docker"))
    assert _chat_kai_agent_ok(ChatConfig(enabled=False, provider="kai-agent"))


# ---------------------------------------------------------------------------
# mint helper (app/api/kai.py)
# ---------------------------------------------------------------------------


def _b64url_decode(seg: str) -> bytes:
    return base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4))


def test_mint_engine_session_token_signs_the_route_claim_set(monkeypatch):
    import app.api.kai as kai_mod

    secret = "test-kai-host-secret-that-is-at-least-32-chars"
    monkeypatch.setenv("KAI_HOST_JWT_SECRET", secret)
    monkeypatch.delenv("KAI_HOST_JWT_ISSUER", raising=False)
    monkeypatch.delenv("KAI_HOST_JWT_AUDIENCE", raising=False)
    monkeypatch.delenv("KAI_TENANT_ID", raising=False)
    tickets = MagicMock()
    tickets.mint.return_value = "cred-42"
    monkeypatch.setattr(kai_mod, "ticket_repo", lambda: tickets)

    session_id = str(uuid.uuid4())
    token, expires_at = kai_mod.mint_engine_session_token("u@x", session_id)

    header_b64, payload_b64, sig_b64 = token.split(".")
    claims = json.loads(_b64url_decode(payload_b64))
    assert claims["sub"] == "u@x"
    assert claims["scope_id"] == session_id
    assert claims["downstream_credential"] == "cred-42"
    assert claims["read_only"] is False
    assert claims["iss"] == "agnes"
    assert claims["aud"] == "kai-agent"
    assert claims["exp"] == expires_at
    assert claims["exp"] - claims["iat"] == 12 * 60 * 60
    # The credential is minted against the session with the session TTL.
    tickets.mint.assert_called_once_with(session_id, "kai_session", ttl_seconds=12 * 60 * 60)
    # Signature verifies under the shared secret (the engine's check).
    expected = hmac.new(secret.encode(), f"{header_b64}.{payload_b64}".encode("ascii"), hashlib.sha256).digest()
    assert _b64url_decode(sig_b64) == expected


def test_a_failed_stop_is_not_reported_as_a_successful_one(caplog):
    """`_post_approval` raises for status; `_post_stop` did not. A 4xx/5xx
    refusal therefore read as a successful stop, and the turn hung with the
    composer locked until the SSE read timeout — the user pressed Stop,
    nothing happened, and nothing reached the log either."""
    import logging

    src = Path("app/chat/kai_engine_provider.py").read_text()
    fn = src[src.index("async def _post_stop") :]
    fn = fn[: fn.index("async def _post_approval")]
    assert "raise_for_status()" in fn, "a refused stop must be logged, not swallowed as success"
    assert "logger.warning" in fn
    del logging, caplog


# ---------------------------------------------------------------------------
# AskUserQuestion — the round-trip, not a rubber stamp (#2151)
# ---------------------------------------------------------------------------


def _question_turn(gate: asyncio.Event | None = None, tool_input: dict | None = None) -> dict:
    """One turn that parks on an AskUserQuestion approval and holds there."""
    return {
        "pre": [
            {
                "type": "tool-input-available",
                "toolCallId": "call-q",
                "toolName": "AskUserQuestion",
                "input": tool_input
                if tool_input is not None
                else {
                    "questions": [
                        {
                            "question": "Which region?",
                            "header": "Region",
                            "options": [{"label": "EU"}, {"label": "US"}],
                        }
                    ]
                },
            },
            {"type": "tool-approval-request", "toolCallId": "call-q"},
        ],
        "gate": gate,
        "post": [
            {"type": "tool-output-available", "toolCallId": "call-q", "output": "answered"},
            {"type": "finish"},
        ],
    }


async def _await_frame(handle, wanted: str, timeout: float = 5.0) -> tuple[dict, list[dict]]:
    """Read until `wanted` arrives; return it plus everything seen before it."""
    seen: list[dict] = []

    async def _read() -> dict:
        while True:
            line = await handle.stdout.readline()
            if not line:
                raise AssertionError(f"stream ended before {wanted}: {_types(seen)}")
            frame = json.loads(line)
            if frame.get("type") == wanted:
                return frame
            seen.append(frame)

    return await asyncio.wait_for(_read(), timeout), seen


def test_ask_user_question_raises_a_question_card_not_a_bare_allow():
    """The engine parks ``AskUserQuestion`` on its approval channel, and the
    ANSWER is that decision's ``answers`` map. #1974 removed the shield card in
    front of the question by auto-allowing the request — which also removed the
    only channel the answer had: the tool then returned "The user did not
    answer the questions." while the user was still reading the announcement,
    and the same turn continued with defaults (#2151).

    So the request translates into Agnes's own question card, and NOTHING is
    posted to the engine until a human answers it."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        card, before = await _await_frame(handle, "question_request")

        assert card["request_id"] == "call-q", "the toolCallId is the key the answer goes back on"
        assert card["questions"][0]["question"] == "Which region?", "the card carries the tool's own payload"
        assert card["timeout_seconds"] > 0
        assert "approval_request" not in _types(before), "no shield card in front of a question (#1974)"
        # The heart of the regression: the turn is PARKED, not resolved.
        expiry = handle._turn_state.question_expiries["call-q"]
        await _until(lambda: handle._side_tasks == {expiry})
        assert engine.approvals == [], "an allow with no answers IS the bug — the tool would read 'did not answer'"

        gate.set()
        await handle.kill()

    asyncio.run(_run())


def test_an_answered_question_leaves_no_sleeping_expiry_task():
    """Devin review round 4: every question started an `_expire_question`
    sleeper for its FULL timeout (30 minutes by default), and answering
    promptly left that task asleep to the very end — one live task per
    question asked, for as long as its window lasted. Resolving a card must
    retire its backstop with it."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")

        state = handle._turn_state
        expiry = state.question_expiries["call-q"]
        assert not expiry.done(), "the backstop should be armed while the card is open"

        await _send(
            handle,
            {"type": "question_answer", "request_id": "call-q", "answers": {"Which region?": "EU"}},
        )
        await _await_frame(handle, "question_resolved")

        assert "call-q" not in state.question_expiries, "the resolved card kept its expiry registered"
        await _until(lambda: expiry.done())
        assert expiry.done(), "an answered question left its expiry task asleep for the full timeout"
        assert expiry.cancelled()
        assert not [t for t in handle._side_tasks if not t.done()], "a sleeping side task outlived its card"

        gate.set()
        await handle.kill()

    asyncio.run(_run())


def test_turn_end_cancels_the_expiry_of_a_question_nobody_answered():
    """The other half: a card retired by turn-end teardown must not leave its
    sleeper behind either."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")

        state = handle._turn_state
        expiry = state.question_expiries["call-q"]
        gate.set()  # the turn finishes with the question still parked
        await _await_frame(handle, "question_resolved")
        await _until(lambda: expiry.done())

        assert expiry.done(), "turn teardown left the question's expiry task asleep"
        assert not state.question_expiries

        await handle.kill()

    asyncio.run(_run())


def test_an_answered_question_reaches_the_engine_as_the_approval_answers():
    """The answer's wire shape: ``approved: true`` plus the ``{question:
    label}`` map the engine merges into the SDK's ``updatedInput``. Without the
    map the tool renders "did not answer" no matter how the approval went."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")

        await _send(
            handle,
            {"type": "question_answer", "request_id": "call-q", "answers": {"Which region?": "EU"}},
        )
        resolved, _ = await _await_frame(handle, "question_resolved")

        assert engine.approvals == [{"toolUseId": "call-q", "approved": True, "answers": {"Which region?": "EU"}}]
        assert resolved["decision"] == "answered"
        assert resolved["answers"] == {"Which region?": "EU"}, "the card echoes what was picked"

        gate.set()
        await handle.kill()

    asyncio.run(_run())


def test_the_three_unanswered_outcomes_use_the_runners_own_words():
    """Dismiss / unattended / timeout all DENY the parked call, carrying the
    exact sentence the in-sandbox QuestionGate returns on that outcome. One
    definition, two runtimes: a question that goes unanswered must read the
    same to the model whichever one asked it."""

    async def _run_one(frame: dict, expected: str) -> list[dict]:
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")
        await _send(handle, frame)
        resolved, _ = await _await_frame(handle, "question_resolved")
        assert engine.approvals == [{"toolUseId": "call-q", "approved": False, "reason": expected}]
        gate.set()
        await handle.kill()
        return [resolved]

    async def _run():
        [resolved] = await _run_one(
            {"type": "question_answer", "request_id": "call-q", "dismissed": True},
            runner.QUESTION_DISMISSED_MESSAGE,
        )
        assert resolved["decision"] == "dismissed"
        # Manager-originated only (ChatManager._resolve_if_unattended); a
        # client can never set it — see deliver_question_answer.
        [resolved] = await _run_one(
            {"type": "question_answer", "request_id": "call-q", "unattended": True},
            runner.QUESTION_UNATTENDED_MESSAGE,
        )
        assert resolved["decision"] == "unattended"
        # An answers payload that hardens to nothing is a dismissal, not an
        # "answered" with an empty map — the model must not read "your
        # questions have been answered" with nothing attached.
        [resolved] = await _run_one(
            {"type": "question_answer", "request_id": "call-q", "answers": {"Which region?": "   "}},
            runner.QUESTION_DISMISSED_MESSAGE,
        )
        assert resolved["decision"] == "dismissed"

    asyncio.run(_run())


def test_a_question_nobody_answers_times_out_instead_of_parking_the_turn():
    """The engine never auto-denies an interactive approval — its sandbox waits
    ~24 h — so the bound lives here. Without it a session parks on a card
    forever. On its OWN knob since the deny stopped meaning "carry on": a
    question is the one call whose purpose is to wait for the person, so it
    must not inherit the window a write approval gets."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={
                "AGNES_SESSION_ID": str(uuid.uuid4()),
                "AGNES_USER_EMAIL": "u@x",
                # Deliberately BOTH, with the approval one far shorter: a
                # question expiring on the approval knob is the regression.
                "AGNES_APPROVAL_TIMEOUT_SECONDS": "0",
                "AGNES_QUESTION_TIMEOUT_SECONDS": "1",
            },
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        card, _ = await _await_frame(handle, "question_request")
        assert card["timeout_seconds"] == 1, "the card labels the window it is actually given"

        resolved, _ = await _await_frame(handle, "question_resolved", timeout=5.0)
        assert resolved["decision"] == "timeout"
        assert engine.approvals == [
            {"toolUseId": "call-q", "approved": False, "reason": runner.question_timeout_message(1)}
        ]
        # The words the model reads are the whole point of the fix: silence is
        # not consent to guess.
        (posted,) = engine.approvals
        assert "do not call any other tools" in posted["reason"].lower()
        assert "best judgment" not in posted["reason"].lower()

        gate.set()
        await handle.kill()

    asyncio.run(_run())


def test_an_unanswered_question_stops_the_turn_instead_of_guessing():
    """The whole complaint: look away and the agent "runs wild on its own
    assumptions". The agent said it could not proceed without that answer, so
    the turn is STOPPED — not denied-and-continued, and not left to the model
    to decide whether to obey the deny text."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={
                "AGNES_SESSION_ID": str(uuid.uuid4()),
                "AGNES_USER_EMAIL": "u@x",
                "AGNES_QUESTION_TIMEOUT_SECONDS": "1",
            },
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")
        resolved, _ = await _await_frame(handle, "question_resolved", timeout=5.0)
        assert resolved["decision"] == "timeout"

        err, _ = await _await_frame(handle, "error", timeout=5.0)
        assert err["kind"] == "human_input_timeout"
        # The user is told what happened and how to resume, in their words:
        # "no answer provided, type continue for the agent to ask again".
        assert err["message"] == runner.turn_stopped_no_answer_message()
        # …and structurally, for the client that turns "type continue" into a
        # button: the stop landed, so resuming is a safe offer.
        assert err["resumable"] is True
        await _until(lambda: engine.stop_count)
        assert engine.stop_count == 1, "an unanswered question must stop the turn"

        gate.set()
        await handle.kill()

    asyncio.run(_run())


def test_a_no_answer_stop_still_emits_finish_turns_assistant_message():
    """After a question times out with no preceding prose, the SSE stream
    still winds down normally once the stop lands (the `finish` event that
    follows in `_question_turn`'s `post` script), and `_finish_turn` still
    runs. Its tail fires an `assistant_message` frame with EMPTY content
    because the question's own tool call left `state.tool_names` non-empty
    — that frame is NOT suppressed here any more (#2834 / TEAG-215
    follow-up: suppressing it at the provider silently dropped this turn's
    broker-observed usage, since ChatManager only drains it on an
    `assistant_message` frame). Deduplicating the second,
    near-empty assistant ROW against the `human_input_timeout` notice
    already on the wire is now `ChatManager`'s job
    (`live.turn_interrupted_notice_persisted`, see test_chat_manager.py) —
    this provider-level test only proves the frame keeps flowing."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={
                "AGNES_SESSION_ID": str(uuid.uuid4()),
                "AGNES_USER_EMAIL": "u@x",
                "AGNES_QUESTION_TIMEOUT_SECONDS": "1",
            },
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")
        resolved, _ = await _await_frame(handle, "question_resolved", timeout=5.0)
        assert resolved["decision"] == "timeout"

        err, _ = await _await_frame(handle, "error", timeout=5.0)
        assert err["kind"] == "human_input_timeout"

        # Let the gated stream's `post` script (tool-output-available, finish)
        # run and the SSE stream close, which is what drives `_finish_turn`.
        gate.set()
        frames = await _read_trailing(handle, quiet_for=0.4)
        assistant_messages = [f for f in frames if f.get("type") == "assistant_message"]
        assert len(assistant_messages) == 1, (
            f"expected _finish_turn to still emit its assistant_message frame, got {assistant_messages}"
        )
        assert assistant_messages[0]["content"] == ""
        # The question's own tool call still resolves normally (the engine's
        # `tool-output-available`/`finish` script), and the stream still ends
        # on exactly one `done`.
        assert frames[-1]["type"] == "done", f"expected the stream to end on done, got {frames}"
        assert [f["type"] for f in frames].count("done") == 1

        await handle.kill()

    asyncio.run(_run())


def test_the_stop_suppresses_the_engines_own_interruption_error():
    """One successful stop must reach the reader as ONE notice.

    The engine reports an interrupted run as an SSE `error` event, which is
    why the manual-cancel path raises `_stop_requested` BEFORE posting the
    stop. The timeout path posts the same stop, so it needs the same flag —
    without it the transcript carried the amber "no answer provided" notice
    and a red engine-failure one for the same event (Devin Review on #2484).
    """

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        questions = {
            "questions": [
                {"question": "Which region?", "header": "Region", "options": [{"label": "EU"}, {"label": "US"}]}
            ]
        }
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-q",
                        "toolName": "AskUserQuestion",
                        "input": questions,
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-q"},
                ],
                # Released by the test once the stop has been posted, so the
                # engine's interruption error arrives exactly where a real
                # one would: after the stop.
                "gate": gate,
                "post": [{"type": "error", "errorText": "Chat run interrupted: stop requested"}],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={
                "AGNES_SESSION_ID": str(uuid.uuid4()),
                "AGNES_USER_EMAIL": "u@x",
                "AGNES_QUESTION_TIMEOUT_SECONDS": "1",
            },
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")
        err, _ = await _await_frame(handle, "error", timeout=5.0)
        assert err["kind"] == "human_input_timeout"
        await _until(lambda: engine.stop_count)
        assert engine.stop_count == 1

        gate.set()
        frames = await _read_trailing(handle, quiet_for=0.4)
        assert not [f for f in frames if f.get("kind") == "engine_error"], (
            f"the engine's own interruption surfaced as a failure: {frames}"
        )

        await handle.kill()

    asyncio.run(_run())


def test_a_stop_that_does_not_land_is_not_reported_as_a_stopped_turn():
    """Both runtimes reach the stop through a channel that can fail, and both
    swallow that failure so a recovery path cannot be killed by it. What must
    not be swallowed is the claim to the reader: a turn still running while
    the transcript says it stopped is worse than no notice (Devin Review on
    #2484)."""

    async def _run():
        engine = FakeEngine()
        engine.stop_status = 500
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={
                "AGNES_SESSION_ID": str(uuid.uuid4()),
                "AGNES_USER_EMAIL": "u@x",
                "AGNES_QUESTION_TIMEOUT_SECONDS": "1",
            },
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")
        err, _ = await _await_frame(handle, "error", timeout=5.0)
        assert err["kind"] == "human_input_timeout"
        assert err["message"] == runner.turn_stop_failed_no_answer_message()
        assert err["message"] != runner.turn_stopped_no_answer_message()
        # The turn may still be running, so no Continue is offered: a second
        # turn started on top of a live one is the failure this flag prevents.
        assert err["resumable"] is False
        # And the suppression flag is down again: nothing was interrupted, so
        # a genuine engine error for the rest of this turn must still reach
        # the reader.
        assert handle._stop_requested is False

        gate.set()
        await handle.kill()

    asyncio.run(_run())


def test_a_question_that_expires_after_its_turn_ended_never_stops_the_next_one():
    """The stop is scoped to the CHAT, not to the tool call that timed out.

    `_resolve_question` discards the id and then awaits a network POST, and in
    that window the old turn's stream can end and `_main_loop` can start a
    queued message as the next turn. Posting the stop then cancels the turn
    the user just asked for — worse than not stopping one that already
    stopped itself (Devin Review on #2484).
    """

    async def _run():
        engine = FakeEngine()
        held = asyncio.Event()
        engine.approval_gate = held
        turn_a_gate = asyncio.Event()
        engine.turns = [
            _question_turn(turn_a_gate),
            # Turn B: ordinary and short. It must survive.
            {"pre": [{"type": "text-start", "id": "t1"}, {"type": "finish"}]},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={
                "AGNES_SESSION_ID": str(uuid.uuid4()),
                "AGNES_USER_EMAIL": "u@x",
                "AGNES_QUESTION_TIMEOUT_SECONDS": "1",
            },
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "A"})
        await _await_frame(handle, "question_request")

        # Queue B while A is still in flight, then let the expiry fire and
        # park inside the denial POST.
        await _send(handle, {"type": "user_msg", "text": "B"})
        await _until(lambda: engine.approvals)
        assert engine.approvals, "the question never expired"

        # Now end turn A underneath the parked timeout task, so B starts.
        turn_a_gate.set()
        await _until(lambda: len(engine.chat_requests) == 2)

        # Release the denial POST: the timeout task wakes into a world where
        # its turn is gone.
        held.set()
        await _until(lambda: not handle._side_tasks)
        assert engine.stop_count == 0, "the timeout stopped the turn the user had just asked for"
        assert handle._stop_requested is False

        await handle.kill()

    asyncio.run(_run())


def test_a_stop_resolving_after_its_turn_already_finished_posts_no_notice():
    """The SAME race `_expire_question` already guards against
    (`self._turn_state is not state`, checked before it posts the stop), on
    the OTHER side of the same await: `_stop_within_budget` itself posts to
    the engine and waits, and the SSE turn can finish on its own — clearing
    `_turn_state` (`_finish_turn`) — while that POST is still in flight.
    Emitting the `human_input_timeout` error frame once it resolves would
    tell the reader (and make ChatManager persist an interrupted notice for)
    a turn that actually completed normally, or attach it to whatever turn
    is live by then."""

    async def _run():
        engine = FakeEngine()
        stop_gate = asyncio.Event()
        engine.stop_gate = stop_gate
        turn_gate = asyncio.Event()
        engine.turns = [_question_turn(turn_gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={
                "AGNES_SESSION_ID": str(uuid.uuid4()),
                "AGNES_USER_EMAIL": "u@x",
                "AGNES_QUESTION_TIMEOUT_SECONDS": "1",
            },
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")
        resolved, _ = await _await_frame(handle, "question_resolved", timeout=5.0)
        assert resolved["decision"] == "timeout"

        # The expiry's own stop POST is now parked on `stop_gate`, having
        # already passed `_expire_question`'s pre-stop turn-state check.
        await _until(lambda: engine.stop_count)
        assert engine.stop_count == 1

        # Let the turn's SSE stream finish underneath the parked stop —
        # `_finish_turn` clears `_turn_state` the instant it runs.
        turn_gate.set()
        finished = await _read_trailing(handle, quiet_for=0.3)
        assert any(f["type"] == "done" for f in finished), f"expected the turn to finish normally, got {finished}"
        assert all(frame.get("interrupted_reason") != "stopped_by_user" for frame in finished)
        assert not [f for f in finished if f.get("kind") == "human_input_timeout"], (
            f"no notice expected before the stop even resolves: {finished}"
        )

        # Now release the stop POST — it "lands" after its own turn is gone.
        stop_gate.set()
        trailing = await _read_trailing(handle, quiet_for=0.4)
        assert not trailing, f"a stop resolving after its turn ended must post nothing: {trailing}"

        await handle.kill()

    asyncio.run(_run())


def test_answering_a_question_stops_nothing():
    """The stop is for silence only. A turn whose question WAS answered must
    run on untouched — otherwise the fix breaks the feature it protects."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={
                "AGNES_SESSION_ID": str(uuid.uuid4()),
                "AGNES_USER_EMAIL": "u@x",
                "AGNES_QUESTION_TIMEOUT_SECONDS": "1",
            },
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")
        await _send(
            handle,
            {"type": "question_answer", "request_id": "call-q", "answers": {"Which region?": "EU"}},
        )
        resolved, _ = await _await_frame(handle, "question_resolved", timeout=5.0)
        assert resolved["decision"] == "answered"
        await _until(lambda: not handle._side_tasks)
        assert engine.stop_count == 0

        gate.set()
        await handle.kill()

    asyncio.run(_run())


def test_a_question_card_is_raised_even_when_approvals_are_off():
    """``chat.approvals_enabled=false`` exists so tool calls do not sit waiting
    on a human who is not there. A question waits on the very person the answer
    is for, so the kill-switch does not reach it — the in-sandbox runner agrees
    (``AGNES_APPROVALS=off`` disables its ApprovalGate, not its QuestionGate)."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [_question_turn(gate)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x", "AGNES_APPROVALS": "off"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _await_frame(handle, "question_request")
        expiry = handle._turn_state.question_expiries["call-q"]
        await _until(lambda: handle._side_tasks == {expiry})
        assert engine.approvals == [], "the kill-switch must not instant-deny the question"

        gate.set()
        await handle.kill()

    asyncio.run(_run())


def test_a_question_with_nothing_to_render_is_allowed_rather_than_parked():
    """A card the client would refuse to draw (``renderQuestionRequest`` drops
    a frame with no questions) must not park the turn behind an invisible
    wait. Allowed silently instead — no card was raised, so none is retired."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-q",
                        "toolName": "AskUserQuestion",
                        "input": {"questions": []},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-q"},
                    {"type": "tool-output-available", "toolCallId": "call-q", "output": "ok"},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await _until(lambda: engine.approvals)
        frames += await _read_trailing(handle)
        await handle.kill()

        assert engine.approvals == [{"toolUseId": "call-q", "approved": True}]
        assert "question_request" not in _types(frames)
        assert "approval_request" not in _types(frames)
        # Nothing was raised, so nothing may be retired — a resolution frame
        # for a card the client never saw is a frame about nothing.
        assert "question_resolved" not in _types(frames)
        assert "approval_resolved" not in _types(frames)

    asyncio.run(_run())


def _remember_turn(tool_name, *, finish=True):
    events = [
        {
            "type": "tool-input-available",
            "toolCallId": "call-r",
            "toolName": tool_name,
            "input": {"content": "Report volumes in hectolitres.", "origin": "stated"},
        },
        {"type": "tool-approval-request", "toolCallId": "call-r"},
    ]
    if finish:
        events += [
            {"type": "tool-output-available", "toolCallId": "call-r", "output": "ok"},
            {"type": "finish"},
        ]
    return events


async def _run_remember(env_extra=None):
    engine = FakeEngine()
    engine.turns = [{"pre": _remember_turn("mcp__host__remember")}]
    provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
    env = {"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x", **(env_extra or {})}
    handle = await provider.spawn(workdir=Path("/tmp"), env=env, argv=[])
    await _send(handle, {"type": "user_msg", "text": "hi"})
    frames = await _drain_until_done(handle)
    await _until(lambda: engine.approvals)
    frames += await _read_trailing(handle)
    await handle.kill()
    return engine, frames


def test_remember_is_allowed_without_a_card():
    engine, frames = asyncio.run(_run_remember())
    assert engine.approvals == [{"toolUseId": "call-r", "approved": True}]
    assert "approval_request" not in _types(frames)
    assert "approval_resolved" not in _types(frames)
    assert any(f.get("type") == "tool_call" and f.get("tool") == "mcp__host__remember" for f in frames)
    assert any(f.get("type") == "tool_result" and f.get("tool_use_id") == "call-r" for f in frames)


def test_remember_is_allowed_even_with_approvals_off():
    engine, frames = asyncio.run(_run_remember({"AGNES_APPROVALS": "off"}))
    assert engine.approvals == [{"toolUseId": "call-r", "approved": True}]
    assert "approval_request" not in _types(frames)
    assert "approval_resolved" not in _types(frames)


def test_a_same_named_tool_on_another_server_still_asks():
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": _remember_turn("mcp__other__remember", finish=False),
                "gate": gate,
                "post": [{"type": "finish"}],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frame, _seen = await _await_frame(handle, "approval_request")
        assert frame["request_id"] == "call-r"
        assert engine.approvals == []
        gate.set()
        await _send(handle, {"type": "approval_decision", "request_id": "call-r", "decision": "allow"})
        await _drain_until_done(handle)
        await handle.kill()

    asyncio.run(_run())


def test_an_unanswered_question_card_is_retired_when_the_turn_ends():
    """The manager retires a pending question only on ``question_resolved``. A
    stream that dies mid-question would otherwise replay a dead card on every
    reconnect — the same rule the approval cards follow."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-q",
                        "toolName": "AskUserQuestion",
                        "input": {"questions": [{"question": "Which region?"}]},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-q"},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()

        resolved = [f for f in frames if f["type"] == "question_resolved"]
        assert resolved and resolved[0]["decision"] == "cancelled"
        assert resolved[0]["request_id"] == "call-q"

    asyncio.run(_run())


def test_a_question_abandoned_by_the_turn_is_denied_to_the_engine_too():
    """Retiring the card is only half of it. A parked interactive approval is
    the sandbox's `canUseTool` blocked on a response file, and the abort behind
    a Stop only disconnects the HOST from that sandbox — the SDK process
    survives, and the next turn reconnects to the very same blocked call. Walk
    away without writing a decision and the session is wedged behind a question
    nobody can see any more."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-q",
                        "toolName": "AskUserQuestion",
                        "input": {"questions": [{"question": "Which region?"}]},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-q"},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await _until(lambda: engine.approvals)
        frames += await _read_trailing(handle)
        await handle.kill()

        assert engine.approvals == [
            {"toolUseId": "call-q", "approved": False, "reason": runner.QUESTION_DISMISSED_MESSAGE}
        ], "the parked tool call is unblocked with the gate's own dismissal wording"
        # Exactly one resolution reaches the client: the deny post is
        # frame-free, because the card was already retired above.
        assert _types(frames).count("question_resolved") == 1

    asyncio.run(_run())


def test_a_question_the_engine_resolves_itself_retires_the_card():
    """The engine denies every parked approval on its own drain/teardown
    paths, so a tool output can arrive for a question still on screen with
    live buttons. Retire it there too."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-q",
                        "toolName": "AskUserQuestion",
                        "input": {"questions": [{"question": "Which region?"}]},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-q"},
                    {"type": "tool-output-error", "toolCallId": "call-q", "errorText": "drained"},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()

        resolved = [f for f in frames if f["type"] == "question_resolved"]
        assert len(resolved) == 1, "retired exactly once — the turn-end sweep must not repeat it"
        assert resolved[0]["decision"] == "cancelled"
        assert "approval_resolved" not in _types(frames), "a question card is not an approval card"

    asyncio.run(_run())


def test_a_mutating_tool_still_raises_its_card_when_approvals_are_off():
    """The question path is keyed on ONE tool name, never a "read-only tools"
    inference: whether a tool mutates is a property of the tool, not of its
    name. Everything else keeps its approval card and its instant-deny.

    Gated (unlike a bare "pre" batch) so the engine's own resolution of the
    call cannot land before the kill-switch's deny does: since Task 3 the
    pending-set claim in `_post_approval` treats a call the turn has already
    seen resolved as done, and a synchronous `tool-output-error` racing the
    scheduled deny task in the same dispatch sweep would otherwise starve it
    before it ever posts — exactly the sibling `test_approvals_kill_switch_
    auto_denies` below already avoids the same way."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-m",
                        "toolName": "create_config",
                        "input": {"name": "x"},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-m"},
                ],
                "gate": gate,
                "post": [
                    {"type": "tool-output-error", "toolCallId": "call-m", "errorText": "denied"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x", "AGNES_APPROVALS": "off"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _until(lambda: engine.approvals)
        assert engine.approvals == [{"toolUseId": "call-m", "approved": False}]
        gate.set()
        frames = await _drain_until_done(handle)
        await handle.kill()

        assert "approval_request" in _types(frames), "a mutating tool is still asked about"
        assert "question_request" not in _types(frames)

    asyncio.run(_run())


class TestStopSurvivesTeardownAndRecovery:
    """Three ways a Stop could fail to reach the engine, all reported by Devin
    on #2022. Source inspection: each is a control-flow property that the
    surrounding async machinery makes expensive to drive end to end, and each
    is stated plainly enough in the code to pin."""

    @staticmethod
    def _src() -> str:
        return Path("app/chat/kai_engine_provider.py").read_text(encoding="utf-8")

    def test_teardown_posts_a_stop_even_when_one_was_already_requested(self):
        """A cancel posts its stop as a SIDE TASK, and `_close_resources`
        cancels every side task. So a teardown arriving just after Stop kills
        the stop in flight — and gating the replacement on `_stop_requested`
        means nothing reaches the engine at all, which keeps processing an
        answer nobody will read.

        Re-posting a stop the engine already honoured is a no-op; not posting
        one is not."""
        src = self._src()
        block = src.split("async def _close_resources", 1)[1].split("\n    async def ", 1)[0]
        assert "if turn_in_flight:" in block, (
            "teardown must post the stop on turn_in_flight alone — the cancel's "
            "own stop is a side task this method has just cancelled"
        )
        assert "if turn_in_flight and not self._stop_requested" not in block

    def test_every_recovery_stop_is_bounded(self):
        """Each caller is already recovering from something — a teardown, an
        orphaned turn, a read timeout, a failed turn. An unbounded stop adds
        the client's own read timeout on top of whatever went wrong."""
        src = self._src()
        body = src.split("class ", 1)[1] if "class " in src else src
        bare = [ln for ln in body.splitlines() if ln.strip() == "await self._post_stop()"]
        assert not bare, f"every awaited stop must go through _stop_within_budget; found {bare}"
        helper = src.split("async def _stop_within_budget", 1)[1].split("\n    def ", 1)[0]
        assert "asyncio.wait_for" in helper and "_STOP_BUDGET_SECONDS" in helper

    def test_conflict_recovery_rechecks_the_cancel_flag_after_awaiting(self):
        """A cancel can be processed while the orphan-clearing stop is in
        flight. Retrying then submits the very question the user cancelled, so
        the flag has to be re-read after the await rather than trusted from
        before it."""
        src = self._src()
        i = src.index('_stop_within_budget("orphan-clearing")')
        after = src[i : i + 600]
        assert "if self._stop_requested:" in after.split("continue", 1)[0], (
            "conflict recovery must re-check _stop_requested before retrying"
        )
        assert "self._finish_turn(state, completion=COMPLETION_NOT_SUBMITTED)" in after.split("continue", 1)[0], (
            "a cancelled turn ends through _finish_turn, like the pre-turn race above"
        )


# ---------------------------------------------------------------------------
# "Allow for session" on the engine provider (issue #2161)
# ---------------------------------------------------------------------------


def _gated_call_turn(call_id: str, tool: str, args: dict, gate: asyncio.Event | None, output: str = "ok") -> dict:
    """One engine turn: a tool call that needs approval, then its output."""
    events = [
        {"type": "tool-input-available", "toolCallId": call_id, "toolName": tool, "input": args},
        {"type": "tool-approval-request", "toolCallId": call_id},
    ]
    tail = [{"type": "tool-output-available", "toolCallId": call_id, "output": output}, {"type": "finish"}]
    if gate is None:
        return {"pre": events + tail}
    return {"pre": events, "gate": gate, "post": tail}


async def _answer_card(handle, engine: FakeEngine, request_id: str, decision: str) -> dict:
    """Read frames up to the card for ``request_id``, answer it, and return
    the card. Waits until the engine has taken the decision."""
    while True:
        frame = json.loads(await handle.stdout.readline())
        if frame.get("type") == "approval_request":
            assert frame["request_id"] == request_id
            break
    before = len(engine.approvals)
    await _send(handle, {"type": "approval_decision", "request_id": request_id, "decision": decision})
    await _until(lambda: len(engine.approvals) > before)
    assert engine.approvals[-1] == {"toolUseId": request_id, "approved": decision in ("allow", "allow_session")}
    return frame


def test_allow_for_session_answers_the_next_identical_call_without_a_card():
    """The engine's approval endpoint knows only allow/deny per call, so the
    handle honours ``allow_session`` itself: the user approves ``crm_search
    {"q": "acme"}`` once for the session and the engine's next request for
    that same call is answered here with no card — the same shape as the
    ``AskUserQuestion`` auto-approval, keyed on the user's decision instead of
    a constant (issue #2161). Unlike that one it still closes with an
    ``approval_resolved`` (marked ``remembered``): that frame is what stamps
    the earlier decision onto the call's tool line, so the transcript shows
    the call ran on the session grant rather than unasked."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            _gated_call_turn("call-a", "crm_search", {"q": "acme"}, gate),
            _gated_call_turn("call-b", "crm_search", {"q": "acme"}, None),
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)

        await _send(handle, {"type": "user_msg", "text": "find acme"})
        await _answer_card(handle, engine, "call-a", "allow_session")
        resolved = json.loads(await handle.stdout.readline())
        assert resolved["type"] == "approval_resolved" and resolved["decision"] == "allow_session"
        gate.set()
        first = await _drain_until_done(handle)
        assert any(f.get("type") == "tool_result" and f.get("tool_use_id") == "call-a" for f in first)

        await _send(handle, {"type": "user_msg", "text": "again"})
        second = await _drain_until_done(handle)
        await _until(lambda: len(engine.approvals) == 2)
        second += await _read_trailing(handle)
        await handle.kill()

        assert "approval_request" not in _types(second), "the identical call was approved for the session"
        remembered = [f for f in second if f.get("type") == "approval_resolved"]
        assert remembered == [
            {"type": "approval_resolved", "request_id": "call-b", "decision": "allow_session", "remembered": True}
        ], "the remembered decision is recorded on the call — once, marked as remembered"
        assert engine.approvals == [
            {"toolUseId": "call-a", "approved": True},
            {"toolUseId": "call-b", "approved": True},
        ], "the engine still receives an allow for the second call — it is parked waiting for one"
        assert any(f.get("type") == "tool_result" and f.get("tool_use_id") == "call-b" for f in second)

    asyncio.run(_run())


def test_allow_for_session_is_keyed_on_the_arguments_too():
    """Mirrors the native gate's ``_session_approved`` key (tool + arguments):
    approving one call must not pre-approve the next one with different
    arguments, and a plain ``allow`` remembers nothing at all."""

    async def _run():
        engine = FakeEngine()
        gate_a, gate_b, gate_c = asyncio.Event(), asyncio.Event(), asyncio.Event()
        engine.turns = [
            _gated_call_turn("call-a", "crm_update", {"id": 1}, gate_a),
            _gated_call_turn("call-b", "crm_update", {"id": 2}, gate_b),
            _gated_call_turn("call-c", "crm_update", {"id": 2}, gate_c),
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)

        await _send(handle, {"type": "user_msg", "text": "1"})
        await _answer_card(handle, engine, "call-a", "allow_session")
        gate_a.set()
        await _drain_until_done(handle)

        # Different arguments → a card again.
        await _send(handle, {"type": "user_msg", "text": "2"})
        card = await _answer_card(handle, engine, "call-b", "allow")
        assert json.loads(card["command"]) == {"id": 2}
        gate_b.set()
        await _drain_until_done(handle)

        # Same arguments as call-b, but that one was a plain allow → asks again.
        await _send(handle, {"type": "user_msg", "text": "3"})
        await _answer_card(handle, engine, "call-c", "deny")
        gate_c.set()
        await _drain_until_done(handle)
        await handle.kill()
        assert [a["toolUseId"] for a in engine.approvals] == ["call-a", "call-b", "call-c"]

    asyncio.run(_run())


def test_allow_for_session_is_not_remembered_when_the_engine_refused_the_post():
    """A decision that never reached the engine approved nothing — so it must
    not silently pre-approve the next identical call either."""

    class RefusingEngine(FakeEngine):
        def __init__(self) -> None:
            super().__init__()
            self.refuse_approvals = True

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path.endswith("/approval") and self.refuse_approvals:
                await request.aread()
                return httpx.Response(500, json={"message": "boom"})
            return await super().handle_async_request(request)

    async def _run():
        engine = RefusingEngine()
        gate = asyncio.Event()
        engine.turns = [
            _gated_call_turn("call-a", "crm_update", {"id": 1}, gate),
            _gated_call_turn("call-b", "crm_update", {"id": 1}, None),
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)

        await _send(handle, {"type": "user_msg", "text": "1"})
        while True:
            frame = json.loads(await handle.stdout.readline())
            if frame.get("type") == "approval_request":
                break
        await _send(handle, {"type": "approval_decision", "request_id": "call-a", "decision": "allow_session"})
        seen = []
        while True:
            frame = json.loads(await handle.stdout.readline())
            seen.append(frame)
            if frame.get("type") == "error":
                break
        # A failed delivery must still retire the card — the claim above
        # already discarded it from `pending_approvals`, so nothing else
        # (not the tool-output branch, not turn-end) will ever resolve it,
        # and `ChatManager` pops `live.pending_approvals` only on
        # `approval_resolved` — a stale card would replay to every sink
        # attached for the rest of the session otherwise (Task 3 review,
        # spec Decision 8). The resolution is now fed at CLAIM time, ahead of
        # the POST, so it carries the decision the user actually took rather
        # than `cancelled`; what says the decision never landed is the `error`
        # frame, which is also what ends the stream. Order is unchanged, and
        # is no longer scheduling-dependent.
        assert [f["type"] for f in seen] == ["approval_resolved", "error"], seen
        assert seen[0]["request_id"] == "call-a"
        assert seen[0]["decision"] == "allow_session"
        assert "reason" not in seen[0]
        assert seen[1]["kind"] == "engine_approval_failed"
        # The error names the card it is about (Devin review round 7): the
        # resolution above said the decision was SUBMITTED, this says it never
        # reached the engine, and a client can mark that exact card.
        assert seen[1]["request_id"] == "call-a"
        assert seen[1]["card_state"] == "delivery_failed"
        assert handle.knows_approval("call-a") is False
        gate.set()
        await _drain_until_done(handle)

        engine.refuse_approvals = False
        await _send(handle, {"type": "user_msg", "text": "2"})
        frames = []
        while True:
            frame = json.loads(await handle.stdout.readline())
            frames.append(frame)
            if frame.get("type") in ("approval_request", "done"):
                break
        await handle.kill()
        assert frames[-1]["type"] == "approval_request", "a decision the engine never took is not a session grant"

    asyncio.run(_run())


def test_approval_card_reason_names_the_cause():
    """The card's reason line says WHY the engine asks — the tool is not
    declared read-only — instead of the generic "requires approval", so the
    reader can tell a harmless search from a real write (issue #2161)."""

    async def _run():
        engine = FakeEngine()
        engine.turns = [_gated_call_turn("call-r", "crm_search", {"q": "x"}, asyncio.Event())]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        while True:
            frame = json.loads(await handle.stdout.readline())
            if frame.get("type") == "approval_request":
                break
        await handle.kill()
        assert "read-only" in frame["reason"]
        assert frame["reason"] == "This tool is not marked read-only, so the engine asks before running it."

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# pre-warm (POST /api/chat/{id}/prepare)
# ---------------------------------------------------------------------------


class _PrepareTransport(httpx.AsyncBaseTransport):
    """Answers the prepare route with a scripted status, recording the calls."""

    def __init__(self, status: int = 200, exc: BaseException | None = None) -> None:
        self.status, self.exc = status, exc
        self.calls: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.exc is not None:
            raise self.exc
        return httpx.Response(self.status, json={"prepared": True})


def test_prepare_posts_to_the_engine_with_the_session_jwt():
    async def _run():
        transport = _PrepareTransport()
        mint_calls: list = []
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory(mint_calls), transport=transport)
        chat_id = str(uuid.uuid4())
        assert await provider.prepare(chat_id=chat_id, user_email="u@x") is True
        assert len(transport.calls) == 1
        req = transport.calls[0]
        assert req.method == "POST"
        assert str(req.url) == f"http://engine:3000/api/chat/{chat_id}/prepare"
        assert req.headers["Authorization"] == "Bearer tok-1"
        # Minted for THIS chat under the caller's identity — the same claim
        # contract every other engine call uses.
        assert mint_calls == [("u@x", chat_id)]

    asyncio.run(_run())


@pytest.mark.parametrize(
    "status",
    [
        404,  # an engine build without the route
        409,  # a turn is already in flight, so the sandbox is already there
        500,  # the engine simply failed
    ],
)
def test_prepare_reports_false_without_raising(status):
    """Every refusal is a False. A pre-warm nobody is waiting on must never be
    able to fail a session that would otherwise work."""

    async def _run():
        transport = _PrepareTransport(status=status)
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        assert await provider.prepare(chat_id=str(uuid.uuid4()), user_email="u@x") is False

    asyncio.run(_run())


def test_prepare_swallows_a_transport_failure():
    async def _run():
        transport = _PrepareTransport(exc=httpx.ConnectError("engine down"))
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        assert await provider.prepare(chat_id=str(uuid.uuid4()), user_email="u@x") is False

    asyncio.run(_run())


def test_manager_prepare_session_dedupes_per_chat(tmp_path):
    """The trigger is the composer getting focus, which one user produces many
    times a minute. The manager — not the browser — is what keeps that from
    becoming one container per click."""

    async def _run():
        mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))
        started = asyncio.Event()
        release = asyncio.Event()
        calls: list = []

        async def _prepare(*, chat_id: str, user_email: str) -> bool:
            calls.append(chat_id)
            started.set()
            await release.wait()
            return True

        mgr._provider.prepare = _prepare
        mgr._provider.can_prepare = True
        chat_id = str(uuid.uuid4())

        assert await mgr.prepare_session(chat_id, "u@x") is True
        await started.wait()
        # While the first is still running.
        assert await mgr.prepare_session(chat_id, "u@x") is False
        release.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        # And after it finished, inside the cooldown.
        assert await mgr.prepare_session(chat_id, "u@x") is False
        # A DIFFERENT conversation is a different bet and gets its own.
        assert await mgr.prepare_session(str(uuid.uuid4()), "u@x") is True
        # prepare_session starts the work detached, so let the task run before
        # asserting on what the provider actually saw.
        for _ in range(5):
            await asyncio.sleep(0)
        assert len(calls) == 2

    asyncio.run(_run())


def test_manager_prepare_session_is_false_when_the_provider_cannot_prewarm(tmp_path):
    async def _run():
        mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))
        # The real shape of "this provider cannot pre-warm": `can_prepare` is a
        # required member of SandboxProvider (the docker provider answers False
        # permanently), not an attribute that might be missing.
        mgr._provider.can_prepare = False
        assert await mgr.prepare_session(str(uuid.uuid4()), "u@x") is False

    asyncio.run(_run())


def test_manager_prepare_session_refuses_a_provider_that_would_only_no_op(tmp_path):
    """The endpoint reports and AUDITS what this returns, so a provider that
    cannot pre-warm must not produce a row saying a sandbox was pre-warmed."""

    async def _run():
        mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))
        calls: list = []

        async def _prepare(*, chat_id: str, user_email: str) -> bool:
            calls.append(chat_id)
            return False

        mgr._provider.prepare = _prepare
        mgr._provider.can_prepare = False
        assert await mgr.prepare_session(str(uuid.uuid4()), "u@x") is False
        for _ in range(5):
            await asyncio.sleep(0)
        # And nothing was scheduled at all — the provider was never asked.
        assert calls == []

    asyncio.run(_run())


def test_prepare_capability_goes_false_once_the_engine_answers_404():
    async def _run():
        transport = _PrepareTransport(status=404)
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        assert provider.can_prepare is True
        await provider.prepare(chat_id=str(uuid.uuid4()), user_email="u@x")
        assert provider.can_prepare is False

    asyncio.run(_run())


def test_manager_prepare_session_survives_a_provider_that_raises(tmp_path):
    """The pre-warm runs detached; a provider that raises must not leave the
    chat permanently un-warmable (nor surface anywhere)."""

    async def _run():
        mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))

        async def _boom(*, chat_id: str, user_email: str) -> bool:
            raise RuntimeError("engine exploded")

        mgr._provider.prepare = _boom
        mgr._provider.can_prepare = True
        chat_id = str(uuid.uuid4())
        assert await mgr.prepare_session(chat_id, "u@x") is True
        for _ in range(5):
            await asyncio.sleep(0)
        # The in-flight guard released, so the cooldown is the only thing
        # holding the next attempt off.
        assert chat_id not in mgr._prewarm_inflight

    asyncio.run(_run())


def test_prepare_latches_off_after_the_engine_answers_404():
    """An engine build without the route will not grow one without a redeploy,
    which replaces this process — so stop paying a round trip per focus."""

    async def _run():
        transport = _PrepareTransport(status=404)
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        assert await provider.prepare(chat_id=str(uuid.uuid4()), user_email="u@x") is False
        assert await provider.prepare(chat_id=str(uuid.uuid4()), user_email="u@x") is False
        assert len(transport.calls) == 1

    asyncio.run(_run())


def test_prepare_does_not_latch_off_on_a_conflict():
    """409 means a turn already holds the chat — the sandbox is there, which is
    the opposite of a reason to stop pre-warming later ones."""

    async def _run():
        transport = _PrepareTransport(status=409)
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        assert await provider.prepare(chat_id=str(uuid.uuid4()), user_email="u@x") is False
        assert await provider.prepare(chat_id=str(uuid.uuid4()), user_email="u@x") is False
        assert len(transport.calls) == 2

    asyncio.run(_run())


def test_shutdown_cancels_prewarms_before_draining_sessions(tmp_path):
    """Pre-warms are speculative, so a drain neither waits on them nor leaves
    them running against a half-torn-down process. Cancelling first also frees
    what they hold for the real drain."""

    async def _run():
        mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))
        release = asyncio.Event()
        cancelled = asyncio.Event()

        async def _prepare(*, chat_id: str, user_email: str) -> bool:
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
            return True

        mgr._provider.prepare = _prepare
        mgr._provider.can_prepare = True
        assert await mgr.prepare_session(str(uuid.uuid4()), "u@x") is True
        await asyncio.sleep(0)

        await mgr.shutdown()

        assert cancelled.is_set(), "shutdown must cancel an in-flight pre-warm"
        assert not mgr._prewarm_tasks, "and collect it rather than leave it pending"

    asyncio.run(_run())


def test_shutdown_prewarm_cancellation_respects_the_drain_budget(tmp_path):
    """A pre-warm that outlives its own cancellation must not hold the whole
    shutdown open — which is why the wait is `asyncio.wait` and not
    `wait_for(gather(...))`, whose timeout awaits the cancellation it just
    requested."""

    async def _run():
        mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))
        stop = asyncio.Event()

        async def _stubborn(*, chat_id: str, user_email: str) -> bool:
            # Swallows cancellation until the test lets it go — the shape the
            # bound exists for.
            while not stop.is_set():
                try:
                    await stop.wait()
                except asyncio.CancelledError:
                    continue
            return True

        mgr._provider.prepare = _stubborn
        mgr._provider.can_prepare = True
        assert await mgr.prepare_session(str(uuid.uuid4()), "u@x") is True
        await asyncio.sleep(0)

        started = time.monotonic()
        await mgr.shutdown(budget_s=0.2)
        elapsed = time.monotonic() - started
        assert elapsed < 5, f"the budget must bound the wait, took {elapsed:.1f}s"

        # Let the stubborn task finish so it does not outlive the event loop.
        stop.set()
        for task in list(mgr._prewarm_tasks):
            with contextlib.suppress(Exception):
                await task

    asyncio.run(_run())


def test_prepare_reuses_one_session_token_per_chat():
    """A mint INSERTs a `kai_session` row, that scope is exempt from the
    lifecycle sweeps, and nothing deletes an expired one — so a fresh mint per
    pre-warm left a row behind per composer focus."""

    async def _run():
        transport = _PrepareTransport()
        mint_calls: list = []
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory(mint_calls), transport=transport)
        chat_id = str(uuid.uuid4())
        for _ in range(3):
            assert await provider.prepare(chat_id=chat_id, user_email="u@x") is True
        # Three pre-warms, three engine calls, ONE credential.
        assert len(transport.calls) == 3
        assert mint_calls == [("u@x", chat_id)]
        # A different conversation needs its own, scoped to itself.
        other = str(uuid.uuid4())
        await provider.prepare(chat_id=other, user_email="u@x")
        assert len(mint_calls) == 2

    asyncio.run(_run())


def test_prepare_re_mints_once_the_token_nears_expiry():
    async def _run():
        transport = _PrepareTransport()
        mint_calls: list = []
        # A TTL inside the refresh margin: every call must re-mint.
        provider = KaiEngineProvider(
            base_url="http://engine:3000",
            mint=_mint_factory(mint_calls, ttl=60),
            transport=transport,
        )
        chat_id = str(uuid.uuid4())
        await provider.prepare(chat_id=chat_id, user_email="u@x")
        await provider.prepare(chat_id=chat_id, user_email="u@x")
        assert len(mint_calls) == 2

    asyncio.run(_run())


def test_prepare_session_is_refused_once_the_drain_has_begun(tmp_path):
    """A task registered after shutdown's snapshot would outlive the drain —
    minting credentials and talking to the engine while the repositories it
    uses are closing."""

    async def _run():
        mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))
        calls: list = []

        async def _prepare(*, chat_id: str, user_email: str) -> bool:
            calls.append(chat_id)
            return True

        mgr._provider.prepare = _prepare
        mgr._provider.can_prepare = True
        mgr._shutting_down = True
        assert await mgr.prepare_session(str(uuid.uuid4()), "u@x") is False
        for _ in range(3):
            await asyncio.sleep(0)
        assert calls == []

    asyncio.run(_run())


def test_a_plan_exit_card_carries_the_plan_and_is_never_remembered():
    """The engine treats every tool alike, so an `ExitPlanMode` approval
    arrived as 2 000 characters of pretty-printed JSON with "Allow for
    session" on offer and HONOURED — the user deciding on a serialised blob,
    and the next plan running unasked (#2693, Devin review on #2725).

    Clients branch on the `plan` FIELD, so lifting it out of the engine's
    captured tool args is what makes this provider draw the same plan card
    the native runner does; and a plan is never cached, because the next
    plan is a different plan.
    """

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        plan = "# Rename the widget\n\n1. Rename it\n2. Update the callers"
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-plan-1",
                        "toolName": "ExitPlanMode",
                        "input": {"plan": plan},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-plan-1"},
                ],
                "gate": gate,
                "post": [
                    {"type": "tool-output-available", "toolCallId": "call-plan-1", "output": "ok"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})

        while True:
            card = json.loads(await handle.stdout.readline())
            if card.get("type") == "approval_request":
                break
        assert card["tool"] == "ExitPlanMode"
        assert card["plan"] == plan, "the card must carry the plan, not only its JSON serialisation"

        # Answer it the way a client that still offers the button would.
        await _send(handle, {"type": "approval_decision", "request_id": "call-plan-1", "decision": "allow_session"})
        await _until(lambda: engine.approvals)
        gate.set()
        await _drain_until_done(handle)
        await handle.kill()

        # Nothing was remembered: the identical plan would ask again.
        # (The cache lives on the handle, which owns the session.)
        assert handle._session_approved == set()

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("tool", "message"),
    [("ExitPlanMode", runner.plan_change_message), ("mcp__agnes__send_email", runner.action_change_message)],
)
def test_a_change_rides_a_denied_plan_or_action(tool, message):
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-1",
                        "toolName": tool,
                        "input": {"plan": "1. Do it"},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-1"},
                ],
                "gate": gate,
                "post": [{"type": "finish"}],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        while json.loads(await handle.stdout.readline()).get("type") != "approval_request":
            pass
        await _send(
            handle,
            {"type": "approval_decision", "request_id": "call-1", "decision": "deny", "change": "skip step 3"},
        )
        await _until(lambda: engine.approvals)
        gate.set()
        await _drain_until_done(handle)
        await handle.kill()
        body = engine.approvals[0]
        assert body["approved"] is False
        assert body["reason"] == message("skip step 3")

    asyncio.run(_run())


def test_an_over_long_plan_is_refused_upstream_and_never_shown_truncated():
    """The engine holds the WHOLE plan the moment it asks, so a card showing
    the part that fit would have the user approve steps they never saw,
    released the moment they click (Devin review on #2725). Same rule as the
    native gate: no card, a deny upstream, and the model told to shorten it."""
    from app.chat import runner

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        plan = "# Too long\n\n" + "step\n" * (runner._PLAN_MAX_CHARS // 5 + 10)
        assert len(plan) > runner._PLAN_MAX_CHARS
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-plan-long",
                        "toolName": "ExitPlanMode",
                        "input": {"plan": plan},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-plan-long"},
                ],
                "gate": gate,
                "post": [
                    {"type": "tool-output-available", "toolCallId": "call-plan-long", "output": "denied"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})

        await _until(lambda: engine.approvals)
        assert engine.approvals == [
            {
                "toolUseId": "call-plan-long",
                "approved": False,
                "reason": runner.plan_too_long_message(len(plan)),
            }
        ]
        gate.set()
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert not [f for f in frames if f.get("type") == "approval_request"], "no card for a plan it cannot show whole"

    asyncio.run(_run())


@pytest.mark.parametrize(
    "plan_input",
    [{}, {"plan": ""}, {"plan": "   \n  "}, {"plan": ["not", "a", "string"]}, {"plan": None}],
    ids=["absent", "empty", "blank", "not-a-string", "null"],
)
def test_a_plan_exit_without_a_plan_is_refused_and_draws_no_card(plan_input):
    """The plan IS the subject of the approval. Without one the call fell
    through to an ordinary command card with "allow" on it — leaving plan
    mode approved without a plan ever shown (Devin review on #2725). Same
    rule and same words as the native gate."""
    from app.chat import runner

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-plan-empty",
                        "toolName": "ExitPlanMode",
                        "input": plan_input,
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-plan-empty"},
                ],
                "gate": gate,
                "post": [
                    {"type": "tool-output-available", "toolCallId": "call-plan-empty", "output": "denied"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _until(lambda: engine.approvals)
        assert engine.approvals == [
            {"toolUseId": "call-plan-empty", "approved": False, "reason": runner.PLAN_MISSING_MESSAGE}
        ]
        gate.set()
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert not [f for f in frames if f.get("type") == "approval_request"], "no card for a plan nobody can see"

    asyncio.run(_run())


def test_the_engine_provider_bounds_a_plan_with_the_native_cap():
    """Both providers draw the same plan card, so they must put the same
    bound on it. The engine provider used to carry its own copy of the
    number, which is exactly how the two would drift the next time one
    changed — it is read from the native gate now, and pinned to be the
    same value."""
    import app.chat.kai_engine_provider as kai
    from app.chat import runner

    assert kai._PLAN_MAX_CHARS == runner._PLAN_MAX_CHARS
    assert runner._PLAN_MAX_CHARS >= 32_000, "a real engineering plan runs well past 16k"


def test_an_ordinary_tool_with_a_plan_argument_is_not_a_plan_card():
    """Clients branch on the `plan` FIELD, so lifting it from any tool's
    arguments would turn an ordinary call into a plan card — its real
    arguments hidden, "allow for session" gone, the user deciding on a card
    that does not describe the call. Only the plan exit carries one (Devin
    review on #2725)."""

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-12",
                        "toolName": "create_config",
                        "input": {"name": "x", "plan": "a deployment plan, not plan mode"},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-12"},
                ],
                "gate": gate,
                "post": [
                    {"type": "tool-output-available", "toolCallId": "call-12", "output": "ok"},
                    {"type": "finish"},
                ],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        while True:
            card = json.loads(await handle.stdout.readline())
            if card.get("type") == "approval_request":
                break
        assert "plan" not in card
        await _send(handle, {"type": "approval_decision", "request_id": "call-12", "decision": "allow"})
        gate.set()
        await _drain_until_done(handle)
        await handle.kill()

    asyncio.run(_run())


def test_a_document_too_big_for_a_turn_reaches_a_running_sandbox_as_text(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 64 * 1024)
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "EBITDA margin 31%")

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]} for _ in range(2)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "draft the SOW from the CIM"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "and the risks?"})
        await _drain_until_done(handle)
        await handle.kill()

        first = engine.chat_requests[0]["body"]
        (part,) = _file_parts(first)
        assert part["filename"] == "cim.pdf.txt"
        assert base64.b64decode(part["url"].split(",", 1)[1]) == b"EBITDA margin 31%"
        assert "uploads/cim.pdf.txt" in _text_part(first)
        assert "Do not claim to have read it" not in _text_part(first)
        second = engine.chat_requests[1]["body"]
        assert _file_parts(second) == []
        assert "cim.pdf" not in _text_part(second)

    asyncio.run(_run())


def _wallet_turn(tool_name: str, gate: asyncio.Event) -> list[dict]:
    return [
        {
            "pre": [
                {
                    "type": "tool-input-available",
                    "toolCallId": "call-w",
                    "toolName": tool_name,
                    "input": {"url": "https://merchant.test/data", "max_amount_usd": "0.5"},
                },
                {"type": "tool-approval-request", "toolCallId": "call-w"},
            ],
            "gate": gate,
            "post": [{"type": "finish"}],
        }
    ]


@pytest.mark.parametrize("approvals", ["on", "off"])
def test_wallet_purchase_runs_on_the_mandate_without_a_card(approvals):
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = _wallet_turn("mcp__host__wallet_paid_fetch", gate)
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await provider.spawn(
            workdir=Path("/tmp"),
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x", "AGNES_APPROVALS": approvals},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "buy it"})
        await _until(lambda: engine.approvals)
        assert engine.approvals == [{"toolUseId": "call-w", "approved": True}]
        gate.set()
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert not [f for f in frames if f["type"] in ("approval_request", "approval_resolved")]

    asyncio.run(_run())


def test_a_document_that_found_no_room_is_retried_on_a_later_shorter_turn(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "EBITDA margin 31%")

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]} for _ in range(2)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (1024 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "q" * 1_000_000})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "short question"})
        await _drain_until_done(handle)
        await handle.kill()

        first = engine.chat_requests[0]["body"]
        assert _file_parts(first) == []
        assert "will be delivered with a later message" in _text_part(first)
        (part,) = _file_parts(engine.chat_requests[1]["body"])
        assert part["filename"] == "cim.pdf.txt"

    asyncio.run(_run())


def test_a_document_whose_text_cannot_be_read_is_still_reported_undeliverable(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 64 * 1024)

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "scan.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize"})
        await _drain_until_done(handle)
        await handle.kill()

        body = engine.chat_requests[0]["body"]
        assert _file_parts(body) == []
        assert "scan.pdf" in _text_part(body) and "Do not claim to have read it" in _text_part(body)
        assert "text could not be read" in _text_part(body)

    asyncio.run(_run())


def test_a_finished_turn_asks_for_a_continuation_while_a_document_is_still_chunking(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    full_text = "x" * 5000
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: full_text)

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})

        progress_messages: list[str] = []
        continuations = 0
        for _ in range(5):
            frames = await _drain_until_done(handle)
            progress_messages += [f["message"] for f in frames if f.get("type") == "attachment_progress"]
            trailing = await _read_trailing(handle)
            continuation = next((f for f in trailing if f.get("type") == "continue_attachment_delivery"), None)
            if continuation is None:
                break
            continuations += 1
            await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await handle.kill()

        assert len(engine.chat_requests) == 3
        assert continuations == 2
        names = [[p["filename"] for p in _file_parts(r["body"])] for r in engine.chat_requests]
        assert names == [["cim.pdf.part1.txt"], ["cim.pdf.part2.txt"], ["cim.pdf.part3.txt"]]
        delivered = b"".join(
            base64.b64decode(_file_parts(r["body"])[0]["url"].split(",", 1)[1]) for r in engine.chat_requests
        )
        assert delivered == full_text.encode("utf-8")
        assert progress_messages

    asyncio.run(_run())


def test_the_streak_cap_does_not_cross_documents(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    texts = {"a.pdf": "a" * 5000, "b.pdf": "b" * 5000}
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: texts[path.name])

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(
            base_url="http://engine:3000",
            mint=_mint_factory([]),
            transport=engine,
            chat_config=ChatConfig(sidecar_continuation_streak_cap=4),
        )
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "a.pdf").write_bytes(b"a" * (128 * 1024))
        (uploads / "b.pdf").write_bytes(b"b" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize both"})

        for _ in range(10):
            await _drain_until_done(handle)
            trailing = await _read_trailing(handle)
            continuation = next((f for f in trailing if f.get("type") == "continue_attachment_delivery"), None)
            if continuation is None:
                break
            await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await handle.kill()

        delivered_a = b"".join(
            base64.b64decode(p["url"].split(",", 1)[1])
            for r in engine.chat_requests
            for p in _file_parts(r["body"])
            if p["filename"].startswith("a.pdf")
        )
        delivered_b = b"".join(
            base64.b64decode(p["url"].split(",", 1)[1])
            for r in engine.chat_requests
            for p in _file_parts(r["body"])
            if p["filename"].startswith("b.pdf")
        )
        assert delivered_a == texts["a.pdf"].encode("utf-8")
        assert delivered_b == texts["b.pdf"].encode("utf-8")

    asyncio.run(_run())


def test_no_continuation_is_asked_for_once_the_document_is_fully_delivered(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "EBITDA margin 31%")

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        await handle.kill()

        assert not [f for f in trailing if f.get("type") == "continue_attachment_delivery"]

    asyncio.run(_run())


def test_a_stop_drops_a_continuation_already_queued_behind_it():
    async def _run():
        from app.chat import kai_engine_provider as kep

        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "text-start", "id": "t1"},
                    {"type": "text-delta", "id": "t1", "delta": "one"},
                ],
                "gate": gate,
                "post": [{"type": "finish"}],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "first", "turn_id": "turn-1"})
        first = [json.loads(await handle.stdout.readline()) for _ in range(3)]
        assert _types(first) == ["activity", "activity", "token"]

        await _send(handle, {"type": "user_msg", "text": kep._CONTINUE_DELIVERY_TEXT})
        await _until(lambda: handle._pending_msgs)

        await _send(handle, {"type": "cancel", "turn_id": "turn-1"})
        await _until(lambda: not handle._pending_msgs)
        gate.set()
        await _drain_until_done(handle)
        await handle.kill()

        assert not handle._pending_msgs
        assert len(engine.chat_requests) == 1

    asyncio.run(_run())


def test_a_dropped_continuation_does_not_misattribute_a_later_real_turns_done():
    async def _run():
        from app.chat import kai_engine_provider as kep

        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [{"type": "start"}, {"type": "text-start", "id": "a"}],
                "gate": gate,
                "post": [{"type": "finish"}],
            },
            {"pre": [{"type": "finish"}]},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "first", "turn_id": "turn-a"})
        await asyncio.wait_for(handle.stdout.readline(), 5.0)
        await _until(lambda: len(engine.chat_requests) == 1)

        await _send(handle, {"type": "user_msg", "text": "second", "turn_id": "turn-b"})
        await _send(handle, {"type": "user_msg", "text": kep._CONTINUE_DELIVERY_TEXT, "turn_id": "turn-c"})
        await _until(lambda: len(handle._pending_msgs) == 2)
        assert [tid for _, tid in handle._pending_msgs] == ["turn-b", "turn-c"]

        await _send(handle, {"type": "cancel", "turn_id": "turn-a"})
        await _until(lambda: handle._dropped_turn_ids == {"turn-c"})
        assert handle._dropped_turn_ids == {"turn-c"}
        assert [tid for _, tid in handle._pending_msgs] == ["turn-b", "turn-c"]

        gate.set()
        await _drain_until_done(handle)
        assert len(engine.chat_requests) == 1

        frames = await _drain_until_done(handle)
        assert len(engine.chat_requests) == 2
        assert [f["type"] for f in frames][-1] == "done"

        frames = await _read_trailing(handle)
        await handle.kill()

        assert len(engine.chat_requests) == 2
        assert [f["type"] for f in frames] == ["done"]
        assert frames[0]["completion"] == COMPLETION_NOT_SUBMITTED

    asyncio.run(_run())


def test_a_stop_of_an_unrelated_later_turn_still_drops_a_continuation_requested_earlier(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 5000)

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {"pre": [{"type": "finish"}]},
            {
                "pre": [{"type": "start"}, {"type": "text-start", "id": "b"}],
                "gate": gate,
                "post": [{"type": "finish"}],
            },
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim", "turn_id": "turn-a"})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        continuation = next(f for f in trailing if f.get("type") == "continue_attachment_delivery")
        assert handle._continuation_requested_epoch == handle._interrupt_epoch

        await _send(handle, {"type": "user_msg", "text": "something else", "turn_id": "turn-b"})
        await asyncio.wait_for(handle.stdout.readline(), 5.0)
        await _until(lambda: len(engine.chat_requests) == 2)
        await _send(handle, {"type": "cancel", "turn_id": "turn-b"})
        await _until(lambda: handle._continuation_requested_epoch != handle._interrupt_epoch)
        gate.set()
        await _drain_until_done(handle)
        assert handle._continuation_requested_epoch != handle._interrupt_epoch

        await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        frames = await _drain_until_done(handle)
        await handle.kill()

        assert len(engine.chat_requests) == 2, "the stale continuation must never reach the engine"
        assert [f["type"] for f in frames] == ["done"]
        assert frames[0]["completion"] == COMPLETION_NOT_SUBMITTED

    asyncio.run(_run())


def test_a_failed_turn_does_not_ask_for_a_continuation(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 5000)

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "error", "errorText": "SDK execution failed"},
                    {"type": "finish", "finishReason": "stop"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        trailing = await _drain_until_done(handle)
        await handle.kill()

        assert not [f for f in trailing if f.get("type") == "continue_attachment_delivery"]

    asyncio.run(_run())


def test_a_cancelled_turn_does_not_ask_for_a_continuation(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 5000)

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [{"pre": [], "gate": gate, "post": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _send(handle, {"type": "cancel"})
        gate.set()
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        await handle.kill()

        assert not [f for f in trailing if f.get("type") == "continue_attachment_delivery"]

    asyncio.run(_run())


def test_a_chunked_delivery_stops_asking_once_the_cap_is_hit(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    full_text = "x" * 5000
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: full_text)

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(
            base_url="http://engine:3000",
            mint=_mint_factory([]),
            transport=engine,
            chat_config=ChatConfig(sidecar_max_parts=2),
        )
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        (continuation,) = [f for f in trailing if f.get("type") == "continue_attachment_delivery"]
        await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        assert not [f for f in trailing if f.get("type") == "continue_attachment_delivery"]
        await _send(handle, {"type": "user_msg", "text": "anything else?"})
        await _drain_until_done(handle)
        await handle.kill()

        assert len(engine.chat_requests) == 3
        assert "was not sent" in _text_part(engine.chat_requests[1]["body"])
        assert _file_parts(engine.chat_requests[2]["body"]) == []
        assert "cim.pdf" not in _text_part(engine.chat_requests[2]["body"])

    asyncio.run(_run())


def test_a_persistent_coordination_outage_still_completes_delivery(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    monkeypatch.setattr(sandbox_uploads, "load_sidecar_progress", lambda chat_id, **kwargs: {})
    monkeypatch.setattr(sandbox_uploads, "save_sidecar_progress", lambda chat_id, progress, **kwargs: None)
    full_text = "x" * 5000
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: full_text)

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})

        continuations = 0
        for _ in range(10):
            await _drain_until_done(handle)
            trailing = await _read_trailing(handle)
            continuation = next((f for f in trailing if f.get("type") == "continue_attachment_delivery"), None)
            if continuation is None:
                break
            continuations += 1
            await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await handle.kill()

        assert continuations == 2
        names = [[p["filename"] for p in _file_parts(r["body"])] for r in engine.chat_requests]
        assert names == [["cim.pdf.part1.txt"], ["cim.pdf.part2.txt"], ["cim.pdf.part3.txt"]]
        delivered = b"".join(
            base64.b64decode(_file_parts(r["body"])[0]["url"].split(",", 1)[1]) for r in engine.chat_requests
        )
        assert delivered == full_text.encode("utf-8")

    asyncio.run(_run())


def test_a_rejected_turns_post_does_not_skip_its_document_part(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    full_text = "x" * 5000
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: full_text)

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {"pre": [{"type": "finish"}]},
            {"status": 400, "body": {"message": "refused"}},
            {"pre": [{"type": "finish"}]},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        (continuation,) = [f for f in trailing if f.get("type") == "continue_attachment_delivery"]

        await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await _drain_until_done(handle)

        await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await _drain_until_done(handle)
        await handle.kill()

        assert len(engine.chat_requests) == 3
        retried = [p["filename"] for p in _file_parts(engine.chat_requests[2]["body"])]
        assert retried == ["cim.pdf.part2.txt"], "the rejected part must be re-sent, not skipped"

    asyncio.run(_run())


def test_a_stale_stored_cursor_does_not_replay_an_already_delivered_part(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    full_text = "x" * 5000
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: full_text)
    real_save = sandbox_uploads.save_sidecar_progress
    skip_next_save = [False]

    def _save(chat_id, progress, **kwargs):
        if skip_next_save[0]:
            skip_next_save[0] = False
            return
        real_save(chat_id, progress, **kwargs)

    monkeypatch.setattr(sandbox_uploads, "save_sidecar_progress", _save)

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        (continuation,) = [f for f in trailing if f.get("type") == "continue_attachment_delivery"]

        skip_next_save[0] = True
        await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        (continuation,) = [f for f in trailing if f.get("type") == "continue_attachment_delivery"]

        await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await _drain_until_done(handle)
        await handle.kill()

        names = [[p["filename"] for p in _file_parts(r["body"])] for r in engine.chat_requests]
        assert names == [["cim.pdf.part1.txt"], ["cim.pdf.part2.txt"], ["cim.pdf.part3.txt"]], (
            "the handle's own newer in-memory progress must win over a stale, durably-stored one"
        )

    asyncio.run(_run())


async def _deliver_a_large_document(provider, session_dir, env, engine):
    handle = await provider.spawn(workdir=session_dir, env=env, argv=[])
    await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
    await _drain_until_done(handle)
    for _ in range(8):
        trailing = await _read_trailing(handle)
        continuations = [f for f in trailing if f.get("type") == "continue_attachment_delivery"]
        if not continuations:
            break
        await _send(handle, {"type": "user_msg", "text": continuations[0]["text"]})
        await _drain_until_done(handle)
    await handle.kill()
    return len(engine.chat_requests)


async def _filenames_sent_on_next_message(provider, session_dir, env, engine):
    first_new_request = len(engine.chat_requests)
    handle = await provider.spawn(workdir=session_dir, env=env, argv=[])
    await _send(handle, {"type": "user_msg", "text": "and what about the risks?"})
    await _drain_until_done(handle)
    await handle.kill()
    return [p["filename"] for p in _file_parts(engine.chat_requests[first_new_request]["body"])]


def _large_document_chat(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 5000)
    session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
    chat_id = str(uuid.uuid4())
    sandbox_uploads.record_archive_uploads(chat_id, [])
    (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))
    return session_dir, {"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"}


def _set_live_part_limit(tmp_path, limit):
    from app import instance_config

    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(f"chat:\n  sidecar_max_parts: {limit}\n")
    instance_config.reset_cache()


def _provider_with_cap(engine, cap=None):
    config = ChatConfig(sidecar_max_parts=cap) if cap else ChatConfig()
    return KaiEngineProvider(
        base_url="http://engine:3000", mint=_mint_factory([]), transport=engine, chat_config=config
    )


def test_a_rebuilt_handle_resends_a_finished_document_only_to_a_replacement_sandbox(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    session_dir, env = _large_document_chat(tmp_path, monkeypatch)

    async def _run():
        engine = FakeEngine()
        assert await _deliver_a_large_document(_provider_with_cap(engine), session_dir, env, engine) >= 2

        assert await _filenames_sent_on_next_message(_provider_with_cap(engine), session_dir, env, engine) == []

        sandbox_uploads.record_archive_uploads(env["AGNES_SESSION_ID"], [])
        again = await _filenames_sent_on_next_message(_provider_with_cap(engine), session_dir, env, engine)
        assert again == ["cim.pdf.part1.txt"]

    asyncio.run(_run())


def test_a_capped_document_is_resent_once_the_part_limit_is_raised(tmp_path, monkeypatch):
    session_dir, env = _large_document_chat(tmp_path, monkeypatch)

    async def _run():
        engine = FakeEngine()
        await _deliver_a_large_document(_provider_with_cap(engine, 2), session_dir, env, engine)

        assert await _filenames_sent_on_next_message(_provider_with_cap(engine, 2), session_dir, env, engine) == []

        raised = await _filenames_sent_on_next_message(_provider_with_cap(engine, 6), session_dir, env, engine)
        assert raised == ["cim.pdf.part1.txt"]

    asyncio.run(_run())


def test_an_open_chat_resends_a_capped_document_once_the_part_limit_is_raised(tmp_path, monkeypatch):
    session_dir, env = _large_document_chat(tmp_path, monkeypatch)
    _set_live_part_limit(tmp_path, 2)

    async def _run():
        engine = FakeEngine()
        provider = _provider_with_cap(engine)
        handle = await provider.spawn(workdir=session_dir, env=env, argv=[])
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _drain_until_done(handle)
        for _ in range(8):
            trailing = await _read_trailing(handle)
            continuations = [f for f in trailing if f.get("type") == "continue_attachment_delivery"]
            if not continuations:
                break
            await _send(handle, {"type": "user_msg", "text": continuations[0]["text"]})
            await _drain_until_done(handle)
        before = len(engine.chat_requests)

        _set_live_part_limit(tmp_path, 6)
        await _send(handle, {"type": "user_msg", "text": "and what about the risks?"})
        await _drain_until_done(handle)
        await handle.kill()

        names = [p["filename"] for p in _file_parts(engine.chat_requests[before]["body"])]
        assert names == ["cim.pdf.part1.txt"]

    asyncio.run(_run())


def test_an_expired_in_memory_cursor_is_not_reused_past_its_ttl(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    full_text = "x" * 5000
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: full_text)
    monkeypatch.setattr(sandbox_uploads, "load_sidecar_progress", lambda chat_id, **kwargs: {})
    monkeypatch.setattr(sandbox_uploads, "save_sidecar_progress", lambda chat_id, progress, **kwargs: None)

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(
            base_url="http://engine:3000",
            mint=_mint_factory([]),
            transport=engine,
            chat_config=ChatConfig(sidecar_progress_ttl_hours=1),
        )
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        (continuation,) = [f for f in trailing if f.get("type") == "continue_attachment_delivery"]

        handle._sidecar_progress_memory_set_at -= 2 * 3600
        await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await _drain_until_done(handle)
        await handle.kill()

        names = [p["filename"] for p in _file_parts(engine.chat_requests[1]["body"])]
        assert names == ["cim.pdf.part1.txt"], "an abandoned in-memory cursor must not resume mid-document"

    asyncio.run(_run())


def test_a_stored_cursor_outside_a_lowered_live_ttl_is_not_resumed(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    full_text = "x" * 5000
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: full_text)

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(
            base_url="http://engine:3000",
            mint=_mint_factory([]),
            transport=engine,
            chat_config=ChatConfig(sidecar_progress_ttl_hours=24),
        )
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        (continuation,) = [f for f in trailing if f.get("type") == "continue_attachment_delivery"]
        await handle.kill()

        real_time = time.time
        monkeypatch.setattr(sandbox_uploads.time, "time", lambda: real_time() + 2 * 3600)

        second_provider = KaiEngineProvider(
            base_url="http://engine:3000",
            mint=_mint_factory([]),
            transport=engine,
            chat_config=ChatConfig(sidecar_progress_ttl_hours=1),
        )
        second_handle = await second_provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(second_handle, {"type": "user_msg", "text": continuation["text"]})
        await _drain_until_done(second_handle)
        await second_handle.kill()

        names = [p["filename"] for p in _file_parts(engine.chat_requests[1]["body"])]
        assert names == ["cim.pdf.part1.txt"], (
            "a durably-stored cursor must not survive a live TTL reduction, even while the backend's own key is"
            " still unexpired"
        )

    asyncio.run(_run())


def test_a_non_advancing_continuation_stops_instead_of_retrying(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 5000)

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))
        (uploads / "cim.pdf.part1.txt").write_bytes(b"someone else's file")

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        await handle.kill()

        assert not [f for f in trailing if f.get("type") == "continue_attachment_delivery"]
        assert "could not be delivered" in _text_part(engine.chat_requests[0]["body"])

    asyncio.run(_run())


def test_a_refused_continuation_does_not_ask_for_another_one(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    full_text = "x" * 5000
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: full_text)

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {"pre": [{"type": "finish"}]},
            {"status": 429, "body": {"message": "too many requests, retry in 5 seconds"}},
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        (continuation,) = [f for f in trailing if f.get("type") == "continue_attachment_delivery"]

        await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await _drain_until_done(handle)
        trailing = await _read_trailing(handle)
        await handle.kill()

        assert len(engine.chat_requests) == 2, "the refused turn must not be retried automatically forever"
        assert not [f for f in trailing if f.get("type") == "continue_attachment_delivery"]

    asyncio.run(_run())


def test_a_continuation_that_finds_nothing_left_to_deliver_never_reaches_the_engine(tmp_path, monkeypatch):
    from app.chat import kai_engine_provider as kep
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "EBITDA margin 31%")

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})
        await _drain_until_done(handle)

        await _send(handle, {"type": "user_msg", "text": kep._CONTINUE_DELIVERY_TEXT})
        await _drain_until_done(handle)
        await handle.kill()

        assert len(engine.chat_requests) == 1, "the leftover continuation request must be a no-op, never POSTed"

    asyncio.run(_run())


def test_a_continuation_deferred_by_pending_extraction_keeps_being_retried(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    full_text = "x" * 3000
    calls = {"n": 0}

    def _text(path, max_bytes):
        calls["n"] += 1
        return None if calls["n"] == 2 else full_text

    monkeypatch.setattr(sandbox_uploads, "_document_text", _text)

    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "cim.pdf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "summarize the cim"})

        for _ in range(10):
            await _drain_until_done(handle)
            trailing = await _read_trailing(handle)
            continuation = next((f for f in trailing if f.get("type") == "continue_attachment_delivery"), None)
            if continuation is None:
                break
            await _send(handle, {"type": "user_msg", "text": continuation["text"]})
        await handle.kill()

        delivered = b"".join(
            base64.b64decode(p["url"].split(",", 1)[1]) for r in engine.chat_requests for p in _file_parts(r["body"])
        )
        assert delivered == full_text.encode("utf-8")
        assert len(engine.chat_requests) == 2, "the deferred attempt must not reach the engine as an empty turn"

    asyncio.run(_run())


def test_an_unavailable_conversion_is_looked_at_again_once_its_retry_is_due(tmp_path, monkeypatch):
    from app.chat import pdf_conversion, sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 64 * 1024)
    state = {"retry_due": False, "resolved": 0}

    class _Conversions:
        def __init__(self, owner_email, chat_id):
            pass

        def retry_due(self, entry):
            return state["retry_due"]

        def resolve(self, entry):
            state["resolved"] += 1
            return pdf_conversion.PENDING if state["retry_due"] else pdf_conversion.BLOCKED

    monkeypatch.setattr(pdf_conversion, "UploadConversions", _Conversions)

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]} for _ in range(3)]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = str(uuid.uuid4())
        sandbox_uploads.record_archive_uploads(chat_id, [])
        (uploads / "old.rtf").write_bytes(b"x" * (128 * 1024))

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        for question in ("first", "second", "third"):
            if question == "third":
                state["retry_due"] = True
            await _send(handle, {"type": "user_msg", "text": question})
            await _drain_until_done(handle)
        await handle.kill()

        first, second, third = (request["body"] for request in engine.chat_requests)
        assert "old.rtf" in _text_part(first) and "Do not claim to have read it" in _text_part(first)
        assert "old.rtf" not in _text_part(second)
        assert "being converted to PDF" in _text_part(third)
        assert state["resolved"] == 2

    asyncio.run(_run())


@pytest.mark.parametrize("tool_name", ["mcp__other__wallet_paid_fetch", "wallet_paid_fetch", "mcp__host__paid_fetch"])
def test_mandate_allow_is_the_exact_host_tool_name(tool_name):
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = _wallet_turn(tool_name, gate)
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "buy it"})
        while True:
            frame = json.loads(await handle.stdout.readline())
            if frame.get("type") == "approval_request":
                break
        assert frame["tool"] == tool_name
        assert engine.approvals == []
        gate.set()
        await _drain_until_done(handle)
        await handle.kill()

    asyncio.run(_run())


_ACCESS_TOOL_NAMES = (
    "wallet_buy_access",
    "wallet_access_list",
    "wallet_access_share",
    "wallet_access_usage",
    "apify_search_actors",
    "apify_fetch_actor_details",
    "apify_call_actor",
    "apify_get_actor_run",
    "apify_get_dataset_items",
)


async def _native_decision(tool: str, mode: str, tmp_path: Path) -> tuple[dict, list[dict]]:
    hook = tmp_path / "pre_tool_use.py"
    hook.write_text("import json\nprint(json.dumps({'permissionDecision': 'allow'}))\n")
    emitted: list[dict] = []
    holder: dict = {}

    def emit(frame: dict) -> None:
        emitted.append(frame)
        if mode == "headless" and frame.get("type") == "approval_request":
            holder["gate"].resolve(frame["request_id"], runner.UNATTENDED)

    gate = runner.ApprovalGate(emit, hook, timeout_seconds=1)
    holder["gate"] = gate
    out = await gate.check({"tool_name": f"mcp__agnes-wallet__{tool}", "tool_input": {"actor": "a/b"}}, "t", {})
    return out, emitted


async def _kai_decision(tool: str, approvals: str) -> tuple[list[dict], list[dict]]:
    engine = FakeEngine()
    gate = asyncio.Event()
    engine.turns = _wallet_turn(f"mcp__host__{tool}", gate)
    provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
    handle = await provider.spawn(
        workdir=Path("/tmp"),
        env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x", "AGNES_APPROVALS": approvals},
        argv=[],
    )
    await _send(handle, {"type": "user_msg", "text": "go"})
    await _until(lambda: engine.approvals)
    approvals_sent = list(engine.approvals)
    gate.set()
    frames = await _drain_until_done(handle)
    await handle.kill()
    return approvals_sent, [f for f in frames if f["type"] in ("approval_request", "approval_resolved")]


@pytest.mark.parametrize("mode", ["interactive", "headless"])
@pytest.mark.parametrize("tool", _ACCESS_TOOL_NAMES)
def test_same_approval_decision_per_tool_on_native_and_kai(tool, mode, tmp_path):
    native_out, native_frames = asyncio.run(_native_decision(tool, mode, tmp_path))
    assert native_out == {}
    assert native_frames == []
    kai_approvals, kai_cards = asyncio.run(_kai_decision(tool, "on" if mode == "interactive" else "off"))
    assert kai_approvals == [{"toolUseId": "call-w", "approved": True}]
    assert kai_cards == []


def test_existing_kai_wallet_classifications_unchanged():
    from app.chat import kai_engine_provider

    for name in ("wallet_paid_fetch", "wallet_status", "wallet_discover"):
        assert f"mcp__host__{name}" in kai_engine_provider._MANDATE_AUTHORIZED_TOOLS
    assert "mcp__host__wallet_overview" not in kai_engine_provider._MANDATE_AUTHORIZED_TOOLS
    assert "mcp__host__paid_fetch" not in kai_engine_provider._MANDATE_AUTHORIZED_TOOLS


@pytest.mark.parametrize("stop_status", [200, 500])
def test_a_turn_given_up_on_a_read_timeout_ends_unverified_whether_or_not_the_stop_lands(stop_status):
    async def _run():
        engine = FakeEngine()
        engine.stop_status = stop_status
        engine.turns = [{"raise": httpx.ReadTimeout("no data")}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "analyse everything"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        return frames, engine.stop_count

    frames, stops = asyncio.run(_run())
    assert stops >= 1
    assert frames[-1] == {"type": "done", "completion": "unverified"}


def test_a_dropped_connection_without_the_terminal_record_ends_unverified():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"raise": httpx.ReadError("connection reset")}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hello"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        return frames

    assert asyncio.run(_run())[-1]["completion"] == "unverified"


def test_a_stream_that_closes_without_the_terminal_record_ends_unverified():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "text-delta", "id": "t", "delta": "partial"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hello"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        return frames

    frames = asyncio.run(_run())
    assert {"type": "assistant_message", "content": "partial"} in frames
    assert frames[-1] == {"type": "done", "completion": "unverified"}


def test_the_engines_terminal_record_is_the_only_executor_end():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "text-delta", "id": "t", "delta": "all of it"}, {"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hello"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        return frames

    assert asyncio.run(_run())[-1] == {"type": "done", "completion": "executor_end"}


@pytest.mark.parametrize("status", [400, 500])
def test_a_turn_the_engine_refused_was_never_submitted(status):
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"status": status}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hello"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        return frames

    assert asyncio.run(_run())[-1] == {"type": "done", "completion": "not_submitted"}


def test_a_queued_turn_dropped_by_a_targeted_cancel_was_never_submitted():
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [{"pre": [], "gate": gate, "post": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "first", "turn_id": "t1"})
        await _send(handle, {"type": "user_msg", "text": "second", "turn_id": "t2"})
        await _send(handle, {"type": "cancel", "turn_id": "t2"})
        await _until(lambda: "t2" in handle._dropped_turn_ids)
        gate.set()
        first = await _drain_until_done(handle)
        second = await _drain_until_done(handle)
        await handle.kill()
        return first, second, len(engine.chat_requests)

    first, second, requests = asyncio.run(_run())
    assert first[-1] == {"type": "done", "completion": "executor_end"}
    assert all(frame.get("interrupted_reason") != "stopped_by_user" for frame in first)
    assert second == [{"type": "done", "completion": "not_submitted"}]
    assert requests == 1


_COMPACTING = "\n\n*Compacting conversation...*\n\n"
_COMPACTED = "*Conversation compacted.*\n\n"
_PAUSED_TOOL_ERROR = "Paused to prevent runaway spend"


def _turn_paused_for_spend() -> list[dict]:
    return [
        {"type": "start"},
        {"type": "text-start", "id": "t1"},
        {"type": "text-delta", "id": "t1", "delta": "Launching the analysis agents."},
        {"type": "text-end", "id": "t1"},
        {"type": "tool-input-available", "toolCallId": "c1", "toolName": "Task", "input": {"prompt": "a"}},
        {"type": "tool-input-available", "toolCallId": "c2", "toolName": "Bash", "input": {"command": "ls"}},
        {"type": "text-start", "id": "t2"},
        {"type": "text-delta", "id": "t2", "delta": _COMPACTING},
        {"type": "tool-output-error", "toolCallId": "c1", "errorText": _PAUSED_TOOL_ERROR},
        {"type": "tool-output-error", "toolCallId": "c2", "errorText": _PAUSED_TOOL_ERROR},
        {"type": "message-metadata", "messageMetadata": {"pausedReason": "turn-budget"}},
    ]


async def _run_one_turn(pre: list[dict]) -> list[dict]:
    engine = FakeEngine()
    engine.turns = [{"pre": pre}]
    provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
    handle = await _spawn(provider)
    await _send(handle, {"type": "user_msg", "text": "analyse everything"})
    frames = await _drain_until_done(handle)
    await handle.kill()
    return frames


def test_a_turn_paused_for_spend_ends_on_a_resumable_notice():
    frames = asyncio.run(_run_one_turn(_turn_paused_for_spend()))

    assert _types(frames)[-3:] == ["assistant_message", "error", "done"]
    notice = frames[-2]
    assert notice["kind"] == "turn_paused"
    assert notice["resumable"] is True
    assert "runaway spend" in notice["message"]
    assert '"continue"' in notice["message"]
    assert "background" in notice["message"]
    assert frames[-3] == {
        "type": "assistant_message",
        "content": "Launching the analysis agents.",
        "interrupted_reason": "turn_paused",
        "interrupted_message": notice["message"],
    }


def test_a_compaction_the_pause_killed_leaves_no_dangling_marker():
    frames = asyncio.run(_run_one_turn(_turn_paused_for_spend()))

    streamed = "".join(f["text"] for f in frames if f["type"] == "token")
    assert "Compacting" not in streamed
    assert "Compacting" not in frames[-3]["content"]
    assert {"type": "activity", "kind": "compacting"} in frames


def test_a_finished_compaction_is_a_phase_not_part_of_the_answer():
    frames = asyncio.run(
        _run_one_turn(
            [
                {"type": "start"},
                {"type": "text-start", "id": "t1"},
                {"type": "text-delta", "id": "t1", "delta": "Before."},
                {"type": "text-end", "id": "t1"},
                {"type": "text-start", "id": "t2"},
                {"type": "text-delta", "id": "t2", "delta": _COMPACTING},
                {"type": "text-start", "id": "t3"},
                {"type": "text-delta", "id": "t3", "delta": _COMPACTED},
                {"type": "text-end", "id": "t3"},
                {"type": "text-start", "id": "t4"},
                {"type": "text-delta", "id": "t4", "delta": "After."},
                {"type": "text-end", "id": "t4"},
                {"type": "finish"},
            ]
        )
    )

    activities = [f["kind"] for f in frames if f["type"] == "activity"]
    assert activities[-2:] == ["compacting", "thinking"]
    assert [f["text"] for f in frames if f["type"] == "token"] == ["Before.", "After."]
    assert frames[-2] == {"type": "assistant_message", "content": "Before.\n\nAfter."}
    assert "error" not in _types(frames)


def test_a_pause_with_nothing_said_still_tells_the_reader():
    frames = asyncio.run(
        _run_one_turn([{"type": "message-metadata", "messageMetadata": {"pausedReason": "turn-budget"}}])
    )

    assert _types(frames)[-3:] == ["assistant_message", "error", "done"]
    assert frames[-3]["content"] == ""
    assert frames[-3]["interrupted_reason"] == "turn_paused"
    assert frames[-2]["kind"] == "turn_paused"


@pytest.mark.parametrize(
    "metadata",
    [{}, {"pausedReason": "something-else"}, {"pausedReason": None}, "turn-budget"],
)
def test_metadata_that_is_not_a_spend_pause_ends_the_turn_normally(metadata):
    frames = asyncio.run(
        _run_one_turn(
            [
                {"type": "text-delta", "id": "t1", "delta": "Done."},
                {"type": "message-metadata", "messageMetadata": metadata},
                {"type": "finish"},
            ]
        )
    )

    assert "error" not in _types(frames)
    assert frames[-2] == {"type": "assistant_message", "content": "Done."}


def test_a_spend_pause_is_the_engines_own_end_only_once_its_terminal_record_arrives():
    finished = asyncio.run(_run_one_turn([*_turn_paused_for_spend(), {"type": "finish"}]))
    cut_off = asyncio.run(_run_one_turn(_turn_paused_for_spend()))

    assert finished[-1] == {"type": "done", "completion": "executor_end"}
    assert cut_off[-1] == {"type": "done", "completion": "unverified"}
    assert finished[-2]["kind"] == cut_off[-2]["kind"] == "turn_paused"


async def _turn_frames(engine: FakeEngine, *, chat_id: str | None = None, turn_id: str = "turn-1") -> list[dict]:
    provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
    handle = await _spawn(provider, chat_id)
    await _send(handle, {"type": "user_msg", "text": "hi", "turn_id": turn_id})
    frames = await _drain_until_done(handle)
    await handle.kill()
    return frames


def _the_run_end(frames: list[dict]) -> dict:
    (end,) = [f for f in frames if f["type"] == "run_end"]
    assert frames[-1]["type"] == "done"
    assert frames[-2] is end
    return end


def test_an_empty_turn_still_reports_how_it_ended():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "start"}, {"type": "finish", "finishReason": "stop"}]}]
        frames = await _turn_frames(engine)
        assert "assistant_message" not in _types(frames)
        end = _the_run_end(frames)
        assert end["engine"] == "kai-agent"
        assert end["turn_id"] == "turn-1"
        assert end["final"] is True
        assert end["compactions"] == 0
        assert end["facts"]["stop_reason"] == "end_turn"
        assert end["facts"]["terminal_observed"] is True
        assert end["facts"]["local_cause"] is None
        assert end["facts"]["compactions_complete"] is True

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("finish_reason", "expected"),
    [
        ("stop", "end_turn"),
        ("length", "max_tokens"),
        ("content-filter", "refusal"),
        ("tool-calls", "tool_use"),
        ("something-new", "other"),
        ("other", "other"),
        ("unknown", "other"),
    ],
)
def test_the_engine_finish_reason_is_normalised_into_the_shared_vocabulary(finish_reason, expected):
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "start"}, {"type": "finish", "finishReason": finish_reason}]}]
        end = _the_run_end(await _turn_frames(engine))
        assert end["facts"]["stop_reason"] == expected
        assert end["facts"]["terminal_observed"] is True

    asyncio.run(_run())


def test_the_last_finish_step_reason_stands_in_when_finish_carries_none():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "finish-step", "finishReason": "tool-calls"},
                    {"type": "finish-step", "finishReason": "stop"},
                    {"type": "finish"},
                ]
            }
        ]
        end = _the_run_end(await _turn_frames(engine))
        assert end["facts"]["stop_reason"] == "end_turn"
        assert end["facts"]["terminal_observed"] is True

    asyncio.run(_run())


def test_a_stream_that_ends_without_any_finish_event_is_not_a_terminal_observation():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "start"}, {"type": "text-delta", "id": "t1", "delta": "partial"}]}]
        end = _the_run_end(await _turn_frames(engine))
        assert end["facts"]["terminal_observed"] is False
        assert end["facts"]["stop_reason"] is None

    asyncio.run(_run())


def test_a_finish_event_without_a_reason_is_not_affirmative_evidence():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "start"}, {"type": "finish"}]}]
        end = _the_run_end(await _turn_frames(engine))
        assert end["facts"]["terminal_observed"] is False
        assert end["facts"]["stop_reason"] is None

    asyncio.run(_run())


def test_a_generic_sse_error_marks_the_turn_failed_whatever_finish_follows():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "error", "errorText": "SDK execution failed"},
                    {"type": "finish", "finishReason": "stop"},
                ]
            }
        ]
        end = _the_run_end(await _turn_frames(engine))
        assert end["facts"]["is_error"] is True
        assert end["facts"]["terminal_observed"] is False
        assert end["facts"]["local_cause"] is None

    asyncio.run(_run())


def test_an_sse_error_after_a_broker_budget_refusal_records_the_budget_cause():
    from app.api.broker_agent_policy import mark_budget_refused

    async def _run():
        engine = FakeEngine()
        chat_id = str(uuid.uuid4())
        engine.turns = [
            {
                "on_turn": lambda: mark_budget_refused(chat_id, "run_budget_exhausted"),
                "pre": [{"type": "error", "errorText": "Something went wrong (KAI-1)"}, {"type": "finish"}],
            }
        ]
        end = _the_run_end(await _turn_frames(engine, chat_id=chat_id))
        assert end["facts"]["local_cause"] == "run_budget_exhausted"
        assert end["facts"]["is_error"] is True

    asyncio.run(_run())


def test_an_http_budget_refusal_records_the_budget_cause():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"status": 429, "body": {"detail": {"code": "run_budget_exhausted"}}}]
        end = _the_run_end(await _turn_frames(engine))
        assert end["facts"]["local_cause"] == "run_budget_exhausted"
        assert end["facts"]["terminal_observed"] is False

    asyncio.run(_run())


def test_an_http_refusal_marks_the_turn_failed():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"status": 500}]
        end = _the_run_end(await _turn_frames(engine))
        assert end["facts"]["is_error"] is True
        assert end["facts"]["terminal_observed"] is False

    asyncio.run(_run())


def test_a_stalled_stream_records_a_crashed_turn():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"raise": httpx.ReadTimeout("no data")}]
        end = _the_run_end(await _turn_frames(engine))
        assert end["facts"]["local_cause"] == "turn_crashed"
        assert end["facts"]["is_error"] is True
        assert end["facts"]["terminal_observed"] is False

    asyncio.run(_run())


def test_a_dropped_connection_records_a_crashed_turn():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"raise": httpx.ReadError("connection reset")}]
        end = _the_run_end(await _turn_frames(engine))
        assert end["facts"]["local_cause"] == "turn_crashed"

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("text", "terminal", "completion", "interrupted"),
    [
        pytest.param("thinking", True, "executor_end", True, id="verified-partial"),
        pytest.param("", True, "executor_end", True, id="verified-before-content"),
        pytest.param("thinking", False, "unverified", False, id="error-only-unverified"),
    ],
)
def test_a_cancelled_turn_records_the_cancel_not_a_failure(text, terminal, completion, interrupted):
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [{"type": "start"}] + ([{"type": "text-delta", "id": "t1", "delta": text}] if text else []),
                "gate": gate,
                "post": [{"type": "error", "errorText": "Aborted"}]
                + ([{"type": "finish", "finishReason": "stop"}] if terminal else []),
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi", "turn_id": "turn-1"})
        for _ in range(2):
            await handle.stdout.readline()
        await _send(handle, {"type": "cancel"})
        await _until(lambda: engine.stop_count)
        gate.set()
        frames = await _drain_until_done(handle)
        await handle.kill()
        end = _the_run_end(frames)
        assert end["facts"]["local_cause"] == "cancel_requested"
        assert end["facts"]["is_error"] is None
        assert next(frame for frame in frames if frame["type"] == "done")["completion"] == completion
        answers = [frame for frame in frames if frame["type"] == "assistant_message"]
        if interrupted:
            assert len(answers) == 1
            assert answers[0]["content"] == text
            assert answers[0].get("interrupted_reason") == "stopped_by_user"
        else:
            assert all("interrupted_reason" not in frame for frame in answers)

    asyncio.run(_run())


def test_a_turn_without_a_manager_turn_id_emits_no_run_end():
    async def _run():
        engine = FakeEngine()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        assert "run_end" not in _types(frames)

    asyncio.run(_run())


def test_kai_compactions_are_counted_from_the_compacting_transitions():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "text-delta", "id": "t1", "delta": _COMPACTING},
                    {"type": "text-delta", "id": "t1", "delta": _COMPACTED},
                    {"type": "text-delta", "id": "t1", "delta": _COMPACTING},
                    {"type": "text-delta", "id": "t1", "delta": _COMPACTED},
                    {"type": "finish", "finishReason": "stop"},
                ]
            }
        ]
        end = _the_run_end(await _turn_frames(engine))
        assert end["compactions"] == 2
        assert end["facts"]["compactions_complete"] is True

    asyncio.run(_run())


def test_kai_compactions_are_a_lower_bound_when_the_stream_ends_without_a_finish():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "start"}, {"type": "text-delta", "id": "t1", "delta": _COMPACTING}]}]
        end = _the_run_end(await _turn_frames(engine))
        assert end["compactions"] == 1
        assert end["facts"]["compactions_complete"] is False

    asyncio.run(_run())


def test_a_pause_in_the_middle_of_a_compaction_leaves_the_count_incomplete():
    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "start"},
                    {"type": "text-delta", "id": "t1", "delta": _COMPACTING},
                    {"type": "message-metadata", "messageMetadata": {"pausedReason": "turn-budget"}},
                ]
            }
        ]
        end = _the_run_end(await _turn_frames(engine))
        assert end["compactions"] == 1
        assert end["facts"]["compactions_complete"] is False

    asyncio.run(_run())


def test_a_turn_paused_by_the_spend_fuse_is_a_budget_end_never_unknown():
    from src.agent_runs import end_reason

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": _turn_paused_for_spend()}]
        end = _the_run_end(await _turn_frames(engine))
        assert end["facts"]["local_cause"] == "turn_spend_fuse"
        assert end["compactions"] == 1
        detail = {**end["facts"], "engine": "kai-agent", "final": True}
        assert end_reason({"status": "succeeded", "end_detail": detail}) == "budget_exhausted"
        assert end_reason({"status": "failed", "error_code": "turn_paused", "end_detail": detail}) == "budget_exhausted"

    asyncio.run(_run())


def _session_repo(surface: Surface, user_email: str = "owner@x") -> MagicMock:
    repo = MagicMock()
    repo.get_session.return_value = SimpleNamespace(surface=surface, user_email=user_email)
    return repo


class _CloseTransport(httpx.AsyncBaseTransport):
    def __init__(self, status: int = 204, exc: BaseException | None = None) -> None:
        self.status, self.exc = status, exc
        self.calls: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.exc is not None:
            raise self.exc
        return httpx.Response(self.status)


def test_pausing_an_api_session_ends_its_engine_sandbox(monkeypatch):
    async def _run():
        import src.repositories as repos

        chat_id = str(uuid.uuid4())
        repo = _session_repo(Surface.API)
        monkeypatch.setattr(repos, "chat_session_repo", lambda: repo)
        transport = _CloseTransport()
        mint_calls: list = []
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory(mint_calls), transport=transport)
        handle = await _spawn(provider, chat_id)
        await provider.pause(handle)
        assert await handle.wait() == 0
        assert len(transport.calls) == 1
        req = transport.calls[0]
        assert req.method == "DELETE"
        assert str(req.url) == f"http://engine:3000/api/chat/{chat_id}/sandbox"
        assert req.headers["Authorization"] == "Bearer tok-1"
        assert mint_calls == [("owner@x", chat_id)]
        repo.get_session.assert_called_once_with(chat_id)

    asyncio.run(_run())


def test_destroying_an_api_session_ends_its_engine_sandbox(monkeypatch):
    async def _run():
        import src.repositories as repos

        chat_id = str(uuid.uuid4())
        monkeypatch.setattr(repos, "chat_session_repo", lambda: _session_repo(Surface.API))
        transport = _CloseTransport()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        await provider.destroy(sandbox_id=f"kai-engine:{chat_id}")
        assert [(r.method, str(r.url)) for r in transport.calls] == [
            ("DELETE", f"http://engine:3000/api/chat/{chat_id}/sandbox")
        ]

    asyncio.run(_run())


def test_retiring_a_conversational_session_ends_its_engine_sandbox(monkeypatch):
    async def _run():
        import src.repositories as repos

        chat_id = str(uuid.uuid4())
        monkeypatch.setattr(repos, "chat_session_repo", lambda: _session_repo(Surface.WEB))
        transport = _CloseTransport()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        await provider.retire_sandbox(chat_id=chat_id)
        assert [(r.method, str(r.url)) for r in transport.calls] == [
            ("DELETE", f"http://engine:3000/api/chat/{chat_id}/sandbox")
        ]

    asyncio.run(_run())


@pytest.mark.parametrize("surface", [Surface.WEB, Surface.SLACK_DM, Surface.SLACK_THREAD, Surface.TEAMS_DM])
def test_a_conversational_session_keeps_its_engine_sandbox(monkeypatch, surface):
    async def _run():
        import src.repositories as repos

        monkeypatch.setattr(repos, "chat_session_repo", lambda: _session_repo(surface))
        transport = _CloseTransport()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        handle = await _spawn(provider)
        await provider.pause(handle)
        await provider.destroy(sandbox_id=handle.sandbox_id)
        assert transport.calls == []

    asyncio.run(_run())


def test_destroy_treats_an_engine_without_the_chat_as_closed(monkeypatch):
    async def _run():
        import src.repositories as repos

        monkeypatch.setattr(repos, "chat_session_repo", lambda: _session_repo(Surface.API))
        transport = _CloseTransport(status=404)
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        await provider.destroy(sandbox_id=f"kai-engine:{uuid.uuid4()}")
        assert len(transport.calls) == 1

    asyncio.run(_run())


@pytest.mark.parametrize(
    "transport",
    [_CloseTransport(status=503), _CloseTransport(exc=httpx.ConnectError("engine down"))],
)
def test_destroy_reports_a_close_that_failed(monkeypatch, transport):
    async def _run():
        import src.repositories as repos

        monkeypatch.setattr(repos, "chat_session_repo", lambda: _session_repo(Surface.API))
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        with pytest.raises(RuntimeError):
            await provider.destroy(sandbox_id=f"kai-engine:{uuid.uuid4()}")

    asyncio.run(_run())


@pytest.mark.parametrize(
    "transport",
    [_CloseTransport(status=503), _CloseTransport(exc=httpx.ConnectError("engine down"))],
)
def test_pause_survives_a_close_that_failed(monkeypatch, transport):
    async def _run():
        import src.repositories as repos

        monkeypatch.setattr(repos, "chat_session_repo", lambda: _session_repo(Surface.API))
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        handle = await _spawn(provider)
        await provider.pause(handle)
        assert await handle.wait() == 0

    asyncio.run(_run())


def test_the_engine_provider_asks_the_manager_to_destroy_on_kill():
    assert KaiEngineProvider.sandbox_outlives_handle is True


def test_pause_closes_with_the_token_the_handle_already_holds(monkeypatch):
    async def _run():
        import src.repositories as repos

        chat_id = str(uuid.uuid4())
        monkeypatch.setattr(repos, "chat_session_repo", lambda: _session_repo(Surface.API))
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "start"}, {"type": "finish"}]}]
        mint_calls: list = []
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory(mint_calls), transport=engine)
        handle = await _spawn(provider, chat_id)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _drain_until_done(handle)
        await provider.pause(handle)
        assert len(mint_calls) == 1
        assert engine.close_requests == [{"chat_id": chat_id, "auth": "Bearer tok-1"}]

    asyncio.run(_run())


def test_a_resume_waits_for_a_close_still_in_flight(monkeypatch):
    async def _run():
        import src.repositories as repos

        chat_id = str(uuid.uuid4())
        monkeypatch.setattr(repos, "chat_session_repo", lambda: _session_repo(Surface.API))
        released = asyncio.Event()
        order: list[str] = []

        class _SlowClose(_CloseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                await released.wait()
                order.append("closed")
                return await super().handle_async_request(request)

        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=_SlowClose())
        closing = asyncio.create_task(provider.destroy(sandbox_id=f"kai-engine:{chat_id}"))
        for _ in range(5):
            await asyncio.sleep(0)

        async def _resume():
            handle = await provider.resume(
                sandbox_id=f"kai-engine:{chat_id}", runner_pid=1, env={"AGNES_USER_EMAIL": "owner@x"}
            )
            order.append("resumed")
            return handle

        resuming = asyncio.create_task(_resume())
        for _ in range(5):
            await asyncio.sleep(0)
        assert order == []
        released.set()
        await closing
        handle = await resuming
        assert order == ["closed", "resumed"]
        await handle.kill()

    asyncio.run(_run())


def test_close_skips_a_session_that_no_longer_exists(monkeypatch):
    async def _run():
        import src.repositories as repos

        missing = MagicMock()
        missing.get_session.return_value = None
        monkeypatch.setattr(repos, "chat_session_repo", lambda: missing)
        transport = _CloseTransport()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        await provider.destroy(sandbox_id=f"kai-engine:{uuid.uuid4()}")
        assert transport.calls == []

    asyncio.run(_run())


def test_destroy_reports_a_session_it_cannot_look_up(monkeypatch):
    async def _run():
        import src.repositories as repos

        broken = MagicMock()
        broken.get_session.side_effect = RuntimeError("db down")
        monkeypatch.setattr(repos, "chat_session_repo", lambda: broken)
        transport = _CloseTransport()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        with pytest.raises(RuntimeError):
            await provider.destroy(sandbox_id=f"kai-engine:{uuid.uuid4()}")
        assert transport.calls == []

    asyncio.run(_run())


@pytest.mark.parametrize("sandbox_id", ["docker:abc"])
def test_close_ignores_a_ref_that_names_no_engine_chat(monkeypatch, sandbox_id):
    async def _run():
        import src.repositories as repos

        repo = _session_repo(Surface.API)
        monkeypatch.setattr(repos, "chat_session_repo", lambda: repo)
        transport = _CloseTransport()
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=transport)
        await provider.destroy(sandbox_id=sandbox_id)
        assert transport.calls == []
        repo.get_session.assert_not_called()

    asyncio.run(_run())


def test_a_history_seed_is_folded_in_before_the_attachment_budget_is_computed(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "_ENGINE_REQUEST_LIMIT_BYTES", 2000)
    monkeypatch.setattr(sandbox_uploads, "_ENGINE_REQUEST_RESERVE_BYTES", 100)
    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 100_000)
    seeds = ["transcript " * 150, None]

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}, {"pre": [{"type": "finish"}]}]
        provider = KaiEngineProvider(
            base_url="http://engine:3000",
            mint=_mint_factory([]),
            transport=engine,
            history_seed=lambda chat_id: seeds.pop(0),
        )
        session_dir, uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        (uploads / "file.txt").write_bytes(b"x" * 1000)

        handle = await provider.spawn(
            workdir=session_dir,
            env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@x"},
            argv=[],
        )
        await _send(handle, {"type": "user_msg", "text": "hi"})
        await _drain_until_done(handle)
        await _send(handle, {"type": "user_msg", "text": "still there?"})
        await _drain_until_done(handle)
        await handle.kill()
        return [r["body"] for r in engine.chat_requests]

    first, second = asyncio.run(_run())
    serialized = json.dumps(first).encode("utf-8")
    assert len(serialized) <= sandbox_uploads._ENGINE_REQUEST_LIMIT_BYTES, (
        "a long history-seed transcript plus an attachment serialized past the engine's request limit — "
        "the attachment budget must be computed from the full seeded message, not the raw one"
    )
    assert [p["filename"] for p in _file_parts(second)] == ["file.txt"], (
        "a file that did not fit the seeded turn's budget must still ride the next one, not vanish"
    )


def test_a_history_seed_is_looked_up_on_every_turn_so_a_later_call_still_hands_off():
    async def _run():
        engine = FakeEngine()
        finish = {"pre": [{"type": "start"}, {"type": "finish"}]}
        engine.turns = [dict(finish), dict(finish), dict(finish)]
        seeds = ["Call transcript", None, None]
        looked_up: list[str] = []

        def _seed(session_id: str) -> str | None:
            looked_up.append(session_id)
            return seeds.pop(0)

        provider = KaiEngineProvider(
            base_url="http://engine:3000", mint=_mint_factory([]), transport=engine, history_seed=_seed
        )
        chat_id = str(uuid.uuid4())
        handle = await _spawn(provider, chat_id)
        for text in ("first", "second", "third"):
            await _send(handle, {"type": "user_msg", "text": text})
            await _drain_until_done(handle)
        await handle.kill()
        return engine, looked_up, chat_id

    engine, looked_up, chat_id = asyncio.run(_run())
    texts = [_text_part(r["body"]) for r in engine.chat_requests]
    assert texts == ["Call transcript\n\nfirst", "second", "third"]
    assert looked_up == [chat_id, chat_id, chat_id]


def test_a_fresh_handle_never_yields_frames_of_a_message_the_previous_handle_started(monkeypatch):
    async def _run():
        import src.repositories as repos

        monkeypatch.setattr(repos, "chat_session_repo", lambda: _session_repo(Surface.WEB))
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [{"type": "start"}, {"type": "text-delta", "id": "a", "delta": "old-runner-text"}],
                "gate": gate,
                "post": [{"type": "text-delta", "id": "a", "delta": "late-old-text"}, {"type": "finish"}],
            },
            {
                "pre": [
                    {"type": "start"},
                    {"type": "text-delta", "id": "b", "delta": "new-runner-text"},
                    {"type": "finish"},
                ]
            },
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        old = await _spawn(provider)
        await _send(old, {"type": "user_msg", "text": "first", "turn_id": "t1"})
        started = [json.loads(await asyncio.wait_for(old.stdout.readline(), 5)) for _ in range(3)]
        await provider.pause(old)
        new = await provider.resume(sandbox_id=old.sandbox_id, runner_pid=old.pid, env={"AGNES_USER_EMAIL": "u@x"})
        await _send(new, {"type": "user_msg", "text": "second", "turn_id": "t2"})
        frames = await _drain_until_done(new)
        gate.set()
        trailing = await _read_trailing(new)
        await new.kill()
        return started, frames, trailing

    started, frames, trailing = asyncio.run(_run())
    assert "old-runner-text" in [f.get("text") for f in started]
    texts = [f.get("text") for f in [*frames, *trailing] if f.get("type") == "token"]
    assert texts == ["new-runner-text"]
    assert not any("old" in json.dumps(f) for f in [*frames, *trailing])


def test_a_docker_born_conversation_runs_on_the_engine_under_its_alias(tmp_path, monkeypatch):
    """After a provider switch to kai-agent, an existing ``chat_<hex>``
    conversation is not a dead handle: the engine sees it under a stable
    uuid alias (``runtime_handoff.engine_chat_key``) in ``body.id`` and in
    every ``/api/chat/{key}/…`` route, while the session JWT is still minted
    for the Agnes id the host keys everything else by."""
    from app.chat.runtime_handoff import engine_chat_key

    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "finish"}]}]
        mint_calls: list = []
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory(mint_calls), transport=engine)
        session_dir, _uploads = _session_dir_with_uploads(tmp_path, monkeypatch)
        chat_id = "chat_ab12cd34ef56"
        handle = await provider.spawn(
            workdir=session_dir, env={"AGNES_SESSION_ID": chat_id, "AGNES_USER_EMAIL": "u@x"}, argv=[]
        )
        assert handle._fail_reason is None
        await _send(handle, {"type": "user_msg", "text": "continue please"})
        await _drain_until_done(handle)
        await handle.kill()

        assert engine.chat_requests[0]["body"]["id"] == engine_chat_key(chat_id)
        assert mint_calls and all(call[1] == chat_id for call in mint_calls)

    asyncio.run(_run())


def test_prepare_uses_the_engine_alias_for_a_docker_born_conversation():
    from app.chat.runtime_handoff import engine_chat_key

    async def _run():
        transport = _PrepareTransport()
        mint_calls: list = []
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory(mint_calls), transport=transport)
        chat_id = "chat_ab12cd34ef56"
        assert await provider.prepare(chat_id=chat_id, user_email="u@x") is True
        assert str(transport.calls[0].url) == f"http://engine:3000/api/chat/{engine_chat_key(chat_id)}/prepare"
        assert mint_calls == [("u@x", chat_id)]

    asyncio.run(_run())


def test_prewarm_waits_for_foreign_runtime_handoff(tmp_path, monkeypatch):
    async def run():
        from app.chat.runtime_handoff import note_native_runtime_entry

        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        mgr = _make_manager(tmp_path, ChatConfig(enabled=True, provider="kai-agent"))
        mgr._provider.provides_own_credentials = True
        mgr._provider.can_prepare = True
        mgr._provider.prepare = AsyncMock()
        session = mgr._repo.create_session(user_email="u@x", surface=Surface.WEB)
        note_native_runtime_entry(session.id)
        assert await mgr.prepare_session(session.id, session.user_email) is False
        mgr._provider.prepare.assert_not_called()

    asyncio.run(run())


def test_a_stop_for_a_turn_that_never_reached_the_engine_lands_before_the_next_queued_turn():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "start"}, {"type": "finish"}]}]
        order: list[str] = []
        real = engine.handle_async_request

        async def _logged(request):
            order.append(request.url.path.rsplit("/", 1)[-1])
            return await real(request)

        engine.handle_async_request = _logged
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        first_bearer = asyncio.Event()
        stop_bearer = asyncio.Event()
        calls = 0

        async def _bearer():
            nonlocal calls
            calls += 1
            if calls == 1:
                await first_bearer.wait()
            elif calls == 2:
                await stop_bearer.wait()
            return "t"

        handle._bearer = _bearer
        await _send(handle, {"type": "user_msg", "text": "a"})
        await _until(lambda: calls == 1)
        await _send(handle, {"type": "user_msg", "text": "b"})
        await _send(handle, {"type": "cancel"})
        await _send(handle, {"type": "cancel"})
        await _until(lambda: calls == 2 and handle._interrupt_epoch == 2)
        first_bearer.set()
        await _until(lambda: handle._turn_stop is not None and handle._turn_stop.settling)
        stop_bearer.set()
        await _until(lambda: "chat" in order)
        await handle.kill()
        assert order[:2] == ["stop", "chat"]
        assert order.count("stop") == 1

    asyncio.run(_run())


def test_a_failed_bearer_for_a_stop_does_not_kill_the_handle_on_the_next_cancel():
    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [{"pre": [{"type": "start"}], "gate": gate, "post": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        real = handle._bearer
        calls = 0

        async def _bearer():
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("mint down")
            return await real()

        handle._bearer = _bearer
        await _send(handle, {"type": "user_msg", "text": "a"})
        await _until(lambda: engine.chat_requests)
        await _send(handle, {"type": "cancel"})
        await _until(lambda: calls >= 2 and handle._turn_stop.task.done())
        await _send(handle, {"type": "cancel"})
        await _until(lambda: engine.stop_count == 1)
        gate.set()
        await _drain_until_done(handle)
        assert not handle._main_task.done()
        await handle.kill()

    asyncio.run(_run())


def test_a_stop_that_overruns_its_budget_is_reaped_before_the_next_turn_and_never_posts(monkeypatch):
    async def _run():
        from app.chat import kai_engine_provider as mod

        monkeypatch.setattr(mod, "_STOP_BUDGET_SECONDS", 0.05)
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "start"}, {"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        first_bearer = asyncio.Event()
        never = asyncio.Event()
        calls = 0

        async def _bearer():
            nonlocal calls
            calls += 1
            if calls == 1:
                await first_bearer.wait()
            elif calls == 2:
                await never.wait()
            return "t"

        handle._bearer = _bearer
        await _send(handle, {"type": "user_msg", "text": "a"})
        await _until(lambda: calls == 1)
        await _send(handle, {"type": "user_msg", "text": "b"})
        await _send(handle, {"type": "cancel"})
        await _until(lambda: calls == 2)
        stop = handle._turn_stop
        first_bearer.set()
        await _until(lambda: engine.chat_requests)
        assert stop.task.done() and stop.closed
        assert engine.stop_count == 0
        await handle.kill()

    asyncio.run(_run())


def test_a_cancel_arriving_while_a_finished_failed_stop_is_settled_starts_no_new_stop():
    async def _run():
        engine = FakeEngine()
        engine.turns = [{"pre": [{"type": "start"}, {"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        first_bearer = asyncio.Event()
        calls = 0

        async def _bearer():
            nonlocal calls
            calls += 1
            mine = calls
            if mine == 1:
                await first_bearer.wait()
            if mine == 2:
                raise RuntimeError("mint down")
            return "t"

        handle._bearer = _bearer
        await _send(handle, {"type": "user_msg", "text": "a"})
        await _until(lambda: calls == 1)
        await _send(handle, {"type": "cancel"})
        await _until(lambda: handle._turn_stop is not None and handle._turn_stop.task.done())
        first_bearer.set()
        await _until(lambda: handle._turn_stop is not None and handle._turn_stop.settling)
        finished = handle._turn_stop
        handle._dispatch({"type": "cancel"})
        assert handle._turn_stop is finished
        await _until(lambda: handle._turn_task is None)
        assert engine.stop_count == 0
        await handle.kill()

    asyncio.run(_run())


def test_a_second_stop_is_posted_when_the_first_stop_post_hangs(monkeypatch):
    async def _run():
        from app.chat import kai_engine_provider as mod

        monkeypatch.setattr(mod, "_STOP_BUDGET_SECONDS", 0.05)
        engine = FakeEngine()
        engine.stop_gate = asyncio.Event()
        gate = asyncio.Event()
        engine.turns = [{"pre": [{"type": "start"}], "gate": gate, "post": [{"type": "finish"}]}]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "a"})
        await _until(lambda: engine.chat_requests)
        await _send(handle, {"type": "cancel"})
        await _until(lambda: engine.stop_count == 1)
        await _until(lambda: handle._turn_stop.task.done())
        await _send(handle, {"type": "cancel"})
        await _until(lambda: engine.stop_count == 2)
        assert engine.stop_count == 2
        engine.stop_gate.set()
        gate.set()
        await handle.kill()

    asyncio.run(_run())


def test_image_data_in_a_tool_output_never_reaches_a_frame_even_with_images_off(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: False if name == "mcp_passthrough_images" else real(name)
    )
    image = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * 64).decode()

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            {
                "pre": [
                    {"type": "tool-input-available", "toolCallId": "call-i", "toolName": "view", "input": {}},
                    {
                        "type": "tool-output-available",
                        "toolCallId": "call-i",
                        "output": {"content": [{"type": "image", "data": image, "mimeType": "image/png"}]},
                    },
                    {"type": "tool-input-available", "toolCallId": "call-s", "toolName": "view", "input": {}},
                    {
                        "type": "tool-output-available",
                        "toolCallId": "call-s",
                        "output": json.dumps({"content": [{"type": "image", "data": image, "mimeType": "image/png"}]}),
                    },
                    {"type": "tool-input-available", "toolCallId": "call-t", "toolName": "view", "input": {}},
                    {"type": "tool-output-available", "toolCallId": "call-t", "output": '{"rows": [1, 2]}  '},
                    {"type": "finish"},
                ]
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        frames = await _drain_until_done(handle)
        await handle.kill()
        results = [f["result"] for f in frames if f["type"] == "tool_result"]
        stripped = {"content": [{"type": "image", "mimeType": "image/png", "omitted": True}]}
        assert [json.loads(result) for result in results[:2]] == [stripped, stripped]
        assert results[2] == '{"rows": [1, 2]}  '
        assert image not in json.dumps(frames)

    asyncio.run(_run())
