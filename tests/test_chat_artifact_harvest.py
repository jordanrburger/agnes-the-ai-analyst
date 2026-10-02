"""Turn-end artifact harvest for interactive chat (#2268).

A chat deliverable only ever existed inside the engine's ephemeral sandbox.
Nothing copied it out, so once the idle reaper paused the session the sandbox
went and the Files panel answered "No files here yet" for a conversation that
had just produced a ``.docx`` — the transcript survived, the file did not.

These tests pin the fix at the BEHAVIOR level, not at the wiring:

- a session that produced a file still lists and still downloads that file
  once every trace of the sandbox is gone (the engine 404s everything);
- an unchanged ``outputs/`` dir is never re-read on the next turn (cost);
- a session at its cap stops harvesting and says so, and never deletes an
  artifact it already has;
- a harvest failure never breaks the chat turn it piggybacks on.

Fakes sit at the same seams ``tests/test_agent_artifacts_api.py`` uses: the
sandbox file API (``handle.files.list`` / ``.read``), the object store, and
the artifacts repo factory. No real sandbox, no real engine, no sockets.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.chat.config import ChatConfig
from app.chat.manager import ChatManager, SinkEntry
from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeHandle, FakeWS, _wait_until

CHAT_ID = "chat_harvest0001"
OWNER = {"id": "user_owner", "email": "owner@test.com", "is_admin": False}
OTHER = {"id": "user_other", "email": "other@test.com", "is_admin": False}


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _FakeEntry:
    def __init__(self, name: str, is_dir: bool = False, size: int | None = None, mtime: int | None = None) -> None:
        self.name = name
        self.type = "DIR" if is_dir else "FILE"
        #: The sidecar reports a size AND an mtime on every listing entry (both
        #: free from the tar header); the harvest needs both to skip re-reading
        #: a large unchanged file — mirrored here so this fake behaves like the
        #: provider it stands in for.
        self.size = size
        self.mtime = mtime


class _FakeFiles:
    """The sandbox file API surface the harvest consumes (``.list``/``.read``)."""

    def __init__(self, outputs: dict[str, bytes] | None, *, mtime: float | None = None) -> None:
        self._outputs = dict(outputs) if outputs is not None else None
        self.list_calls: list[str] = []
        self.read_calls: list[str] = []
        # A real listing carries an mtime per file; writing through `write`
        # advances it, exactly as a rewrite inside the sandbox would.
        base = mtime if mtime is not None else time.time() - 3600
        self._mtimes: dict[str, float] = dict.fromkeys(self._outputs or {}, base)

    async def list(self, path: str) -> list[_FakeEntry]:
        self.list_calls.append(path)
        if self._outputs is None:
            raise FileNotFoundError(path)
        return [
            _FakeEntry(
                name,
                size=len(data),
                # None, never 0: "this listing reports no mtime" and "the epoch"
                # are different answers, and the harvest treats them differently.
                mtime=int(self._mtimes[name]) if name in self._mtimes else None,
            )
            for name, data in self._outputs.items()
        ]

    async def read(self, path: str, format: str = "bytes") -> bytes:
        self.read_calls.append(path)
        return self._outputs[path.rsplit("/", 1)[-1]]  # type: ignore[index]

    def write(self, name: str, data: bytes, *, mtime: float | None = None) -> None:
        assert self._outputs is not None
        self._outputs[name] = data
        self._mtimes[name] = mtime if mtime is not None else time.time() + 1


class _FakeStore:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        self.objects[key] = (data, md5)

    def get_bytes(self, key: str):
        entry = self.objects.get(key)
        return entry[0] if entry else None


class _FakeArtifactsRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def create(
        self,
        id,
        session_id,
        agent_id,
        owner_user_id,
        filename,
        object_key,
        size_bytes,
        content_type,
        md5,
        turn_id=None,
    ) -> None:
        self.rows[id] = {
            "id": id,
            "session_id": session_id,
            "agent_id": agent_id,
            "owner_user_id": owner_user_id,
            "filename": filename,
            "object_key": object_key,
            "size_bytes": size_bytes,
            "content_type": content_type,
            "md5": md5,
            "turn_id": turn_id,
            "created_at": datetime.now(UTC),
        }

    def get(self, id):
        return self.rows.get(id)

    def list_for_session(self, session_id):
        return [r for r in self.rows.values() if r["session_id"] == session_id]


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def fake_store(monkeypatch: pytest.MonkeyPatch) -> _FakeStore:
    import app.chat.artifact_harvest as ah

    store = _FakeStore()
    monkeypatch.setattr(ah, "object_store", lambda: store)
    return store


@pytest.fixture
def fake_repo(monkeypatch: pytest.MonkeyPatch) -> _FakeArtifactsRepo:
    import app.chat.artifact_harvest as ah

    repo = _FakeArtifactsRepo()
    monkeypatch.setattr(ah, "agent_artifacts_repo", lambda: repo)
    return repo


def _make_manager(tmp_path: Path, *, provider: str = "docker") -> ChatManager:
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
        agnes_version="0.0.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    sandbox_provider = MagicMock()
    sandbox_provider.spawn = AsyncMock()
    return ChatManager(
        provider=sandbox_provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(
            enabled=True,
            concurrency_per_user=2,
            provider=provider,
            kai_agent_url="http://engine.test",
        ),
    )


def _seat_live(mgr: ChatManager, chat_id: str, email: str, sink, files: _FakeFiles | None):
    from app.chat.manager import LiveSession

    handle = FakeHandle()
    if files is not None:
        handle.files = files  # type: ignore[attr-defined]
    live = LiveSession(
        chat_id=chat_id,
        user_email=email,
        state=SessionState.ACTIVE,
        handle=handle,
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
        surface=Surface.WEB.value,
        sinks=[SinkEntry(participant_email=email, sink=sink)],
    )
    mgr._live[chat_id] = live
    return live


def _stub_owner_lookup(monkeypatch: pytest.MonkeyPatch, user_id: str | None = OWNER["id"]) -> None:
    import app.chat.manager as mgr_mod

    monkeypatch.setattr(mgr_mod, "users_repo", lambda: SimpleNamespace(get_by_email=lambda email: {"id": user_id}))


# ---------------------------------------------------------------------------
# Caps: chat gets its own, per-SESSION budget
# ---------------------------------------------------------------------------


def test_chat_caps_are_their_own_and_larger_than_the_agent_api_defaults() -> None:
    from app.chat.artifact_harvest import (
        CHAT_ARTIFACT_MAX_BYTES,
        CHAT_ARTIFACT_MAX_FILES,
        DEFAULT_ARTIFACT_MAX_BYTES,
        DEFAULT_ARTIFACT_MAX_FILES,
    )

    assert CHAT_ARTIFACT_MAX_BYTES == 100 * 1024 * 1024
    assert CHAT_ARTIFACT_MAX_FILES == 100
    assert CHAT_ARTIFACT_MAX_BYTES > DEFAULT_ARTIFACT_MAX_BYTES
    assert CHAT_ARTIFACT_MAX_FILES > DEFAULT_ARTIFACT_MAX_FILES


def test_budget_counts_what_earlier_turns_already_harvested(fake_repo: _FakeArtifactsRepo) -> None:
    """The cap is per SESSION, not per call — a chat harvests every turn, so a
    per-call cap would let one conversation harvest 100 files per turn."""
    from app.chat.artifact_harvest import CHAT_ARTIFACT_MAX_BYTES, CHAT_ARTIFACT_MAX_FILES, chat_session_budget

    assert chat_session_budget(CHAT_ID) == (CHAT_ARTIFACT_MAX_BYTES, CHAT_ARTIFACT_MAX_FILES)

    fake_repo.create(
        id="a1",
        session_id=CHAT_ID,
        agent_id=None,
        owner_user_id=OWNER["id"],
        filename="deck.pptx",
        object_key=f"agent-artifacts/{CHAT_ID}/deck.pptx",
        size_bytes=1024,
        content_type=None,
        md5="m",
    )
    assert chat_session_budget(CHAT_ID) == (CHAT_ARTIFACT_MAX_BYTES - 1024, CHAT_ARTIFACT_MAX_FILES - 1)


def test_a_session_at_its_file_cap_keeps_a_budget_for_rewrites(
    fake_repo: _FakeArtifactsRepo, caplog: pytest.LogCaptureFixture
) -> None:
    """Devin review round 9: at the cap the budget used to be `None`, which
    stopped the harvest before it could tell a NEW file from a rewrite of one
    the session already has — so the deliverable the user was still correcting
    stayed stale forever. The budget survives with zero room for new names;
    the refusal happens per file, by name, inside the harvest."""
    from app.chat.artifact_harvest import CHAT_ARTIFACT_MAX_FILES, chat_session_budget

    for i in range(CHAT_ARTIFACT_MAX_FILES):
        fake_repo.create(
            id=f"a{i}",
            session_id=CHAT_ID,
            agent_id=None,
            owner_user_id=OWNER["id"],
            filename=f"f{i}.txt",
            object_key=f"agent-artifacts/{CHAT_ID}/f{i}.txt",
            size_bytes=1,
            content_type=None,
            md5="m",
        )
    with caplog.at_level(logging.INFO, logger="app.chat.artifact_harvest"):
        budget = chat_session_budget(CHAT_ID)
    assert budget is not None, "a session at its cap must still be able to replace what it has"
    _remaining_bytes, remaining_files = budget
    assert remaining_files == 0, "no room for a NEW file"
    assert any("cap" in r.message.lower() for r in caplog.records), caplog.text
    # Never eviction: everything harvested earlier is still there.
    assert len(fake_repo.list_for_session(CHAT_ID)) == CHAT_ARTIFACT_MAX_FILES


# ---------------------------------------------------------------------------
# Turn end: the harvest actually runs, and runs cheaply
# ---------------------------------------------------------------------------


def test_turn_end_harvests_the_outputs_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """The behavior the issue asks for: after a turn ends, the deliverable
    exists OUTSIDE the sandbox."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.docx": b"deliverable bytes"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        await mgr._harvest_turn_artifacts(live)

        rows = fake_repo.list_for_session(session.id)
        assert [r["filename"] for r in rows] == ["report.docx"]
        key = f"agent-artifacts/{session.id}/{hashlib.md5(b'deliverable bytes').hexdigest()}/report.docx"
        assert fake_store.objects[key][0] == b"deliverable bytes"

    asyncio.run(_run())


def test_helper_scripts_beside_a_deliverable_are_not_harvested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles(
            {"report.docx": b"deliverable", "build_report.py": b"print(1)", "fix.sh": b"echo", "chart.png": b"png"}
        )
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        await mgr._harvest_turn_artifacts(live)

        names = sorted(r["filename"] for r in fake_repo.list_for_session(session.id))
        assert names == ["chart.png", "report.docx"]
        assert len(files.read_calls) == 2

    asyncio.run(_run())


def test_a_script_alone_in_outputs_is_still_harvested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"scrape.py": b"print(1)", "run.sh": b"echo"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        await mgr._harvest_turn_artifacts(live)

        names = sorted(r["filename"] for r in fake_repo.list_for_session(session.id))
        assert names == ["run.sh", "scrape.py"]

    asyncio.run(_run())


def test_turn_end_harvest_stamps_the_live_turn_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Every file a turn-end harvest writes is attributed to the turn that
    produced it, so a reload can re-attach its chip to the right message."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.docx": b"deliverable bytes"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)
        live.turn_id = "turn-1"

        await mgr._harvest_turn_artifacts(live)

        rows = fake_repo.list_for_session(session.id)
        assert [r["turn_id"] for r in rows] == ["turn-1"]

    asyncio.run(_run())


def test_delete_path_harvest_carries_no_turn_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """The session-teardown harvest (`DELETE /api/v1/sessions/{id}`) owns no
    single turn, so it must not invent one."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.docx": b"deliverable bytes"})
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        await mgr.harvest_session_now(session.id)

        rows = fake_repo.list_for_session(session.id)
        assert [r["turn_id"] for r in rows] == [None]

    asyncio.run(_run())


def test_a_large_unchanged_output_is_not_re_read_on_the_next_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Harvesting every turn is only affordable if a big unchanged file costs
    one directory listing, never a re-read + re-upload of its bytes.

    Narrowed from "no unchanged file is ever re-read" (Devin review round 6):
    a file that is skipped unread can never be noticed when the agent rewrites
    it in place, so the free pass now applies only above
    `_CHEAP_REREAD_BYTES`, where the size the listing reports is the evidence.
    Small files are re-read and hashed — see the test below."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        from app.chat.artifact_harvest import _CHEAP_REREAD_BYTES

        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        big = b"x" * (_CHEAP_REREAD_BYTES + 1)
        files = _FakeFiles({"report.docx": big})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        await mgr._harvest_turn_artifacts(live)
        await mgr._harvest_turn_artifacts(live)
        await mgr._harvest_turn_artifacts(live)

        assert len(files.read_calls) == 1, files.read_calls
        assert len(files.list_calls) == 3
        assert len(fake_repo.list_for_session(session.id)) == 1

        # A NEW file on a later turn is still picked up.
        files.write("chart.png", b"png")
        await mgr._harvest_turn_artifacts(live)
        assert {r["filename"] for r in fake_repo.list_for_session(session.id)} == {"report.docx", "chart.png"}
        assert len(files.read_calls) == 2

    asyncio.run(_run())


def test_a_large_same_size_rewrite_is_still_harvested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Devin review round 7: the cheap skip used to key on size alone, so a
    rewrite of a LARGE file that preserved its length was never read again and
    the download served the first version forever. Size is not identity — the
    mtime is what says the file was touched, and both must look unchanged
    before the bytes are trusted."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        from app.chat.artifact_harvest import _CHEAP_REREAD_BYTES

        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        size = _CHEAP_REREAD_BYTES + 64
        files = _FakeFiles({"report.csv": b"a" * size})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        await mgr._harvest_turn_artifacts(live)
        assert len(files.read_calls) == 1

        # Same length, different bytes, touched — as an in-place rewrite is.
        files.write("report.csv", b"b" * size)
        await mgr._harvest_turn_artifacts(live)

        rows = fake_repo.list_for_session(session.id)
        assert len(rows) == 2, "the same-size rewrite was skipped — the download would stay stale"
        keys = [r["object_key"] for r in rows]
        assert fake_store.objects[keys[-1]][0] == b"b" * size
        assert fake_store.objects[keys[0]][0] == b"a" * size

        # Untouched since: the cheap skip applies again and nothing is re-read.
        # The mtime is set back deliberately — a file nobody has touched since
        # the last harvest is exactly what that looks like a minute later, and
        # `_MTIME_SKEW_S` means a just-written file stays "touched" for a few
        # seconds on purpose.
        files._mtimes["report.csv"] = time.time() - 60
        reads = len(files.read_calls)
        await mgr._harvest_turn_artifacts(live)
        assert len(files.read_calls) == reads, "an untouched large file was re-read"
        assert len(fake_repo.list_for_session(session.id)) == 2

    asyncio.run(_run())


def test_a_listing_without_an_mtime_reads_every_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """The cheap skip needs BOTH halves of the change token. A backend whose
    listing reports no mtime (the engine adapter) therefore reads and hashes
    every file, however large — correctness over a free listing, and the cost
    is written down in `harvest_session_artifacts`'s docstring."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        from app.chat.artifact_harvest import _CHEAP_REREAD_BYTES

        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.csv": b"a" * (_CHEAP_REREAD_BYTES + 64)})
        files._mtimes = {}  # a listing that carries no mtime at all
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        await mgr._harvest_turn_artifacts(live)
        await mgr._harvest_turn_artifacts(live)

        assert len(files.read_calls) == 2, "a file with no mtime must be re-read, not trusted"
        assert len(fake_repo.list_for_session(session.id)) == 1, "unchanged bytes must not add a row"

    asyncio.run(_run())


def test_delete_waits_for_an_in_flight_turn_end_harvest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Devin review round 6: deleting right after `done` could overlap the
    background turn-end harvest with the delete's own — duplicate rows, or a
    teardown that truncates the background read. `quiesce_harvests` joins the
    in-flight one and closes the session to new ones before teardown.

    Gated, not slept on: the harvest is parked inside its file read while the
    delete path runs."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.csv": b"deliverable"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        gate = asyncio.Event()
        entered = asyncio.Event()
        real_read = files.read

        async def _gated_read(path: str, format: str = "bytes") -> bytes:
            entered.set()
            await gate.wait()
            return await real_read(path, format)

        files.read = _gated_read  # type: ignore[method-assign]

        mgr._schedule_artifact_harvest(live)  # the turn-end harvest, now parked
        task = mgr._harvest_tasks[session.id]
        await asyncio.wait_for(entered.wait(), timeout=5)

        quiesce = asyncio.create_task(mgr.quiesce_harvests(session.id))
        await asyncio.sleep(0.05)
        assert not quiesce.done(), "the delete path did not wait for the in-flight harvest"

        gate.set()
        await quiesce
        assert task.done()

        # And the session is closed to further turn-end harvests, so a `done`
        # frame landing before `kill()` cannot start one under the teardown.
        mgr._schedule_artifact_harvest(live)
        assert session.id not in mgr._harvest_tasks or mgr._harvest_tasks[session.id] is task

        # The delete's own harvest still runs, and adds nothing new.
        rows_before = len(fake_repo.list_for_session(session.id))
        await mgr.harvest_session_now(session.id)
        assert len(fake_repo.list_for_session(session.id)) == rows_before == 1

    asyncio.run(_run())


def test_shutdown_waits_for_in_flight_harvests_instead_of_tearing_down_under_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Devin review round 6: `_harvest_tasks` sat outside the shutdown drain,
    so a harvest could still be uploading — with its row not yet written —
    while the process tore its storage down. The drain waits for them."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.csv": b"deliverable"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        gate = asyncio.Event()
        entered = asyncio.Event()
        real_read = files.read

        async def _gated_read(path: str, format: str = "bytes") -> bytes:
            entered.set()
            await gate.wait()
            return await real_read(path, format)

        files.read = _gated_read  # type: ignore[method-assign]
        mgr._schedule_artifact_harvest(live)
        task = mgr._harvest_tasks[session.id]
        await asyncio.wait_for(entered.wait(), timeout=5)

        drain = asyncio.create_task(mgr.shutdown())
        await asyncio.sleep(0.05)
        assert not drain.done(), "shutdown did not wait for the in-flight harvest"

        gate.set()
        await drain
        assert task.done() and not task.cancelled()
        assert len(fake_repo.list_for_session(session.id)) == 1, "the harvest's row never landed"

    asyncio.run(_run())


def test_correcting_one_deliverable_does_not_exhaust_the_session_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Devin review round 8: every corrected version added a row and every row
    counted against the per-session cap, so a session that kept fixing ONE
    report ran out after `CHAT_ARTIFACT_MAX_FILES` corrections and silently
    stopped harvesting the very file it was working on. Only the newest
    version of each filename counts now."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        from app.chat.artifact_harvest import CHAT_ARTIFACT_MAX_FILES, chat_session_budget

        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.csv": b"v0"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        # More corrections than the cap has slots, one file throughout.
        versions = CHAT_ARTIFACT_MAX_FILES + 5
        for i in range(versions):
            files.write("report.csv", f"version {i}".encode())
            await mgr._harvest_turn_artifacts(live)

        rows = fake_repo.list_for_session(session.id)
        assert len(rows) == versions, "each correction should be its own version"
        assert {r["filename"] for r in rows} == {"report.csv"}

        budget = chat_session_budget(session.id)
        assert budget is not None, "one file's history exhausted a cap counted in FILES"
        _remaining_bytes, remaining_files = budget
        assert remaining_files == CHAT_ARTIFACT_MAX_FILES - 1, "only the live version should count"

        # And the newest correction is the one a download would serve.
        newest = max(rows, key=lambda r: r["created_at"])
        assert fake_store.objects[newest["object_key"]][0] == f"version {versions - 1}".encode()

    asyncio.run(_run())


def test_the_history_cap_still_stops_an_endlessly_rewritten_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Counting live versions only must not become an unbounded store: the
    whole history is still bounded, just more loosely."""
    _stub_owner_lookup(monkeypatch)

    from app.chat.artifact_harvest import (
        _HISTORY_CAP_MULTIPLIER,
        CHAT_ARTIFACT_MAX_FILES,
        chat_session_budget,
    )

    session_id = "chat_history_cap"
    for i in range(CHAT_ARTIFACT_MAX_FILES * _HISTORY_CAP_MULTIPLIER):
        fake_repo.create(
            id=f"art-{i}",
            session_id=session_id,
            agent_id=None,
            owner_user_id=OWNER["id"],
            filename="report.csv",
            object_key=f"agent-artifacts/{session_id}/{i}/report.csv",
            size_bytes=1,
            content_type="text/csv",
            md5=f"m{i}",
        )

    assert chat_session_budget(session_id) is None, "the history cap never fired"


def test_a_turn_finishing_mid_shutdown_does_not_start_a_new_harvest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Devin review round 8: the drain closed only the sessions that HAD a
    harvest running when it started. A session still answering at that moment
    has none — so its `done` a moment later passed the check and started a
    harvest against a sandbox the drain was already tearing down.

    Every live session is closed up front now. The `done` still arrives; it
    simply harvests nothing."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.csv": b"deliverable"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        # No harvest in flight: this session is mid-answer when shutdown starts.
        assert session.id not in mgr._harvest_tasks

        await mgr.shutdown()

        # The turn's `done` lands during/after the drain.
        mgr._schedule_artifact_harvest(live)
        assert session.id not in mgr._harvest_tasks, "a harvest started against a session the drain tore down"
        assert files.read_calls == [], "the sandbox was read after shutdown began"

    asyncio.run(_run())


def test_shutdown_settles_a_harvest_scheduled_by_the_one_it_was_waiting_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Settling is a loop, not one pass: the harvest the drain waits for can
    itself have a deferred re-run queued behind it, and that re-run must not
    outlive the drain."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.csv": b"deliverable"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        gate = asyncio.Event()
        entered = asyncio.Event()
        real_read = files.read

        async def _gated_read(path: str, format: str = "bytes") -> bytes:
            entered.set()
            await gate.wait()
            return await real_read(path, format)

        files.read = _gated_read  # type: ignore[method-assign]
        mgr._schedule_artifact_harvest(live)
        await asyncio.wait_for(entered.wait(), timeout=5)
        # A second turn ends while that harvest is parked: a re-run is queued.
        mgr._schedule_artifact_harvest(live)
        assert session.id in mgr._harvest_rerun

        drain = asyncio.create_task(mgr.shutdown())
        await asyncio.sleep(0.05)
        gate.set()
        await drain

        assert not mgr._harvest_rerun, "a deferred re-run survived the drain"
        assert all(t.done() for t in mgr._harvest_tasks.values())

    asyncio.run(_run())


def test_shutdown_cancels_a_harvest_that_outlives_the_drain_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """The wait is bounded by the same budget as the rest of the drain: a
    harvest that will not finish must not hold the lifespan open until the
    container SIGKILLs it, which would drain nothing at all."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.csv": b"deliverable"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        never = asyncio.Event()

        async def _wedged_read(path: str, format: str = "bytes") -> bytes:
            await never.wait()
            raise AssertionError("unreachable")

        files.read = _wedged_read  # type: ignore[method-assign]
        mgr._schedule_artifact_harvest(live)
        task = mgr._harvest_tasks[session.id]

        await mgr.shutdown(budget_s=0.1)

        assert task.done(), "the wedged harvest was left running past the drain"

    asyncio.run(_run())


def test_a_rewritten_output_reaches_the_listing_as_a_new_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Devin review round 6: a later turn overwriting a deliverable used to be
    skipped by name before its bytes were read, so every download served the
    first version forever. Same length on purpose — the size alone cannot tell
    these apart, which is why a small file is hashed rather than trusted."""
    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.csv": b"draft.."})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        await mgr._harvest_turn_artifacts(live)
        files.write("report.csv", b"final!!")  # same length, different bytes
        await mgr._harvest_turn_artifacts(live)

        rows = fake_repo.list_for_session(session.id)
        assert [r["filename"] for r in rows] == ["report.csv", "report.csv"]
        keys = [r["object_key"] for r in rows]
        assert keys[0] != keys[1], "the new version overwrote the old one's bytes"
        assert fake_store.objects[keys[-1]][0] == b"final!!"
        assert fake_store.objects[keys[0]][0] == b"draft.."

        # Nothing changed since: no third row.
        await mgr._harvest_turn_artifacts(live)
        assert len(fake_repo.list_for_session(session.id)) == 2

    asyncio.run(_run())


def test_a_session_at_its_cap_stops_harvesting_and_keeps_what_it_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Overflow policy (owner decision): stop and log — never evict."""
    from app.chat.artifact_harvest import CHAT_ARTIFACT_MAX_FILES

    _stub_owner_lookup(monkeypatch)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        for i in range(CHAT_ARTIFACT_MAX_FILES):
            fake_repo.create(
                id=f"old{i}",
                session_id=session.id,
                agent_id=None,
                owner_user_id=OWNER["id"],
                filename=f"old{i}.txt",
                object_key=f"agent-artifacts/{session.id}/old{i}.txt",
                size_bytes=1,
                content_type=None,
                md5="m",
            )
        files = _FakeFiles({"one-more.docx": b"x"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        await mgr._harvest_turn_artifacts(live)

        rows = fake_repo.list_for_session(session.id)
        assert len(rows) == CHAT_ARTIFACT_MAX_FILES, "an over-cap harvest must not evict earlier artifacts"
        assert all(r["filename"].startswith("old") for r in rows)
        assert files.read_calls == [], "over the cap, nothing is even read"

    asyncio.run(_run())


def test_harvest_failure_never_breaks_the_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """`harvest_session_artifacts` promises it never raises into its caller;
    the new chat call path must keep that promise even when the pieces AROUND
    it (owner lookup, budget read) are the thing that blows up."""
    import app.chat.manager as mgr_mod

    def _boom():
        raise RuntimeError("system db is down")

    monkeypatch.setattr(mgr_mod, "users_repo", _boom)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.docx": b"bytes"})
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        await mgr._harvest_turn_artifacts(live)  # must not raise

    asyncio.run(_run())


def test_the_done_frame_fires_the_harvest_and_the_turn_still_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Wiring, driven through the real pump: the harvest hangs off the turn's
    ``done`` frame, and a harvest that explodes leaves the turn intact."""
    _stub_owner_lookup(monkeypatch)
    calls: list[str] = []

    async def _explode(*args, **kwargs):
        calls.append(args[0])
        raise RuntimeError("object store on fire")

    import app.chat.artifact_harvest as ah

    monkeypatch.setattr(ah, "harvest_session_artifacts", _explode)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        ws = FakeWS()
        live = _seat_live(mgr, session.id, OWNER["email"], ws, _FakeFiles({"report.docx": b"bytes"}))
        pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: any(f.get("type") == "done" for f in ws.sent))
        await _wait_until(lambda: calls == [session.id])
        assert calls == [session.id]
        # The pump is still alive and still delivering after the failed harvest.
        live.handle.emit({"type": "token", "text": "next turn"})
        await _wait_until(lambda: any(f.get("type") == "token" for f in ws.sent))
        assert any(f.get("type") == "token" for f in ws.sent)
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())


def test_a_turn_ending_mid_harvest_is_deferred_not_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Two harvests must never run at once (both would list before either
    wrote its rows and duplicate every artifact) — but the turn whose harvest
    is skipped produced files the in-flight one cannot see, so it has to run
    again afterwards rather than wait for a next turn that may never come."""
    _stub_owner_lookup(monkeypatch)
    started = asyncio.Event()
    release = asyncio.Event()
    runs: list[int] = []

    async def _slow_harvest(*args, **kwargs):
        runs.append(1)
        started.set()
        await release.wait()
        return []

    import app.chat.artifact_harvest as ah

    monkeypatch.setattr(ah, "harvest_session_artifacts", _slow_harvest)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _FakeFiles({"a.txt": b"a"}))

        mgr._schedule_artifact_harvest(live)  # turn 1
        await started.wait()
        mgr._schedule_artifact_harvest(live)  # turn 2, while turn 1 is still in flight
        mgr._schedule_artifact_harvest(live)  # turn 3 — deferrals collapse
        assert runs == [1], "a second harvest must not start concurrently"

        release.set()
        await _wait_until(lambda: len(runs) >= 2)
        assert runs == [1, 1], "the deferred turn is harvested exactly once, not twice"
        await _wait_until(lambda: not mgr._harvest_tasks)

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# kai-agent: the engine's sandbox file routes, shaped as a harvest handle
# ---------------------------------------------------------------------------


def test_engine_files_handle_speaks_the_sandbox_file_api() -> None:
    """The adapter the issue asks for: `handle.files.list/read` over the
    engine's own file routes, translating the sandbox-absolute path the
    harvest uses into the engine's workspace-relative one."""
    from app.chat.artifact_harvest import _entry_type
    from app.chat.kai_engine_files import EngineFilesHandle

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/sandbox/files"):
            assert request.url.params.get("path") == "outputs"
            return httpx.Response(
                200,
                json={
                    "entries": [
                        {"name": "report.docx", "path": "outputs/report.docx", "type": "file", "size": 5},
                        {"name": "scratch", "path": "outputs/scratch", "type": "dir"},
                    ]
                },
            )
        assert request.url.path.endswith("/sandbox/file/download")
        assert request.url.params.get("path") == "outputs/report.docx"
        return httpx.Response(200, content=b"bytes")

    async def _run() -> None:
        handle = EngineFilesHandle(
            base_url="http://engine.test",
            chat_id=CHAT_ID,
            token="jwt",
            max_read_bytes=1024,
            transport=httpx.MockTransport(handler),
        )
        entries = await handle.files.list("/work/outputs")
        assert [(e.name, _entry_type(e)) for e in entries] == [("report.docx", "FILE"), ("scratch", "DIR")]
        assert await handle.files.read("/work/outputs/report.docx", format="bytes") == b"bytes"
        assert all(r.headers["authorization"] == "Bearer jwt" for r in seen)

    asyncio.run(_run())


def test_engine_files_handle_raises_when_there_is_no_outputs_dir() -> None:
    """A 404 listing must raise, because that is how the harvest recognises
    "this run produced nothing" (it catches and returns [])."""
    from app.chat.kai_engine_files import EngineFilesHandle, EngineFilesUnavailable

    async def _run() -> None:
        handle = EngineFilesHandle(
            base_url="http://engine.test",
            chat_id=CHAT_ID,
            token="jwt",
            max_read_bytes=1024,
            transport=httpx.MockTransport(lambda request: httpx.Response(404)),
        )
        with pytest.raises((EngineFilesUnavailable, FileNotFoundError)):
            await handle.files.list("/work/outputs")

    asyncio.run(_run())


def test_an_engine_backed_session_harvests_through_the_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Under ``provider: kai-agent`` there is no host handle with a file API —
    the harvest must go through the engine adapter instead of silently
    skipping exactly the provider the bug was reported on."""
    _stub_owner_lookup(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/sandbox/files"):
            return httpx.Response(
                200,
                json={"entries": [{"name": "deck.pptx", "path": "outputs/deck.pptx", "type": "file", "size": 4}]},
            )
        return httpx.Response(200, content=b"deck")

    import app.chat.kai_engine_files as kef
    from app.api import kai

    monkeypatch.setattr(kai, "mint_engine_session_token", lambda email, chat_id: ("engine-jwt", 0))
    real_cls = kef.EngineFilesHandle
    monkeypatch.setattr(
        kef,
        "EngineFilesHandle",
        lambda **kw: real_cls(**{**kw, "transport": httpx.MockTransport(handler)}),
    )

    async def _run() -> None:
        mgr = _make_manager(tmp_path, provider="kai-agent")
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        # The engine handle has NO file API at all — that is the point.
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), None)

        await mgr._harvest_turn_artifacts(live)

        rows = fake_repo.list_for_session(session.id)
        assert [r["filename"] for r in rows] == ["deck.pptx"]
        key = f"agent-artifacts/{session.id}/{hashlib.md5(b'deck').hexdigest()}/deck.pptx"
        assert fake_store.objects[key][0] == b"deck"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# The Files panel: harvested first, live sandbox as a fallback
# ---------------------------------------------------------------------------


_KAI_CONFIG = SimpleNamespace(provider="kai-agent", kai_agent_url="http://engine.test")


class _FakeChatRepo:
    def __init__(self, sessions: dict[str, str]):
        self._sessions = sessions

    def get_session(self, chat_id: str):
        email = self._sessions.get(chat_id)
        if email is None:
            return None
        # These sessions model a conversation that already ran a turn (that
        # is the whole point of this module: harvesting artifacts a turn
        # produced), so ``sandbox_id`` is set even where the engine handler
        # below then answers 404/unreachable for it — that models the
        # sandbox having existed and since gone away, not a chat the engine
        # has never heard of. The no-sandbox-yet gate itself is unit-tested
        # in tests/test_chat_session_files.py.
        return SimpleNamespace(id=chat_id, user_email=email, sandbox_id=f"kai-engine:{chat_id}")


def _files_app(
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    repo: _FakeArtifactsRepo,
    store: _FakeStore,
    engine_handler,
    owner_email: str = OWNER["email"],
    caller: dict | None = None,
) -> TestClient:
    os.environ["DATA_DIR"] = str(data_dir)

    import app.api.chat_session_files as mod
    from app.api import kai

    monkeypatch.setattr(mod, "_ENGINE_TRANSPORT", httpx.MockTransport(engine_handler))
    monkeypatch.setattr(mod, "agent_artifacts_repo", lambda: repo)
    monkeypatch.setattr(mod, "object_store", lambda: store)
    monkeypatch.setattr(kai, "mint_engine_session_token", lambda email, chat_id: ("jwt", 0))

    app = FastAPI()
    app.include_router(mod.router)
    app.state.chat_repo = _FakeChatRepo({CHAT_ID: owner_email})
    app.state.chat_config = _KAI_CONFIG
    app.dependency_overrides[mod.require_chat_access] = lambda: caller or OWNER
    return TestClient(app)


def _seed_artifact(repo: _FakeArtifactsRepo, store: _FakeStore, name: str, data: bytes, session_id=CHAT_ID) -> None:
    key = f"agent-artifacts/{session_id}/{name}"
    store.put_bytes(key, data, "md5")
    repo.create(
        id=f"art-{name}",
        session_id=session_id,
        agent_id=None,
        owner_user_id=OWNER["id"],
        filename=name,
        object_key=key,
        size_bytes=len(data),
        content_type="application/octet-stream",
        md5="md5",
    )


def _dead_engine(request: httpx.Request) -> httpx.Response:
    """Every engine route 404s — the sandbox this chat ran in is long gone."""
    return httpx.Response(404)


def test_saved_copy_lookup_prefers_the_newest_row(monkeypatch) -> None:
    from app.api import chat_session_files as m

    rows = [
        {"filename": "deck.pptx", "object_key": "k/old", "created_at": "2026-09-01T00:00:00Z", "id": 1},
        {"filename": "deck.pptx", "object_key": "k/new", "created_at": "2026-09-02T00:00:00Z", "id": 2},
    ]
    monkeypatch.setattr(m, "_harvested_rows", lambda chat_id: rows)
    assert m._harvested_row_for_path("chat_x", "outputs/deck.pptx")["object_key"] == "k/new"


def test_a_harvested_file_is_still_listed_after_the_sandbox_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE regression test for #2268: the conversation produced a file, the
    sandbox is gone, and the Files panel must not say "No files here yet"."""
    repo, store = _FakeArtifactsRepo(), _FakeStore()
    _seed_artifact(repo, store, "report.docx", b"the deliverable")
    client = _files_app(tmp_path, monkeypatch, repo=repo, store=store, engine_handler=_dead_engine)

    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files").json()

    assert [f["path"] for f in body["files"]] == ["outputs/report.docx"]
    assert body["files"][0]["size_bytes"] == len(b"the deliverable")
    assert body["supported"] is True


def test_a_harvested_file_still_downloads_after_the_sandbox_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, store = _FakeArtifactsRepo(), _FakeStore()
    _seed_artifact(repo, store, "report.docx", b"the deliverable")
    client = _files_app(tmp_path, monkeypatch, repo=repo, store=store, engine_handler=_dead_engine)

    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "outputs/report.docx"})

    assert resp.status_code == 200, resp.text
    assert resp.content == b"the deliverable"
    assert resp.headers["content-disposition"] == 'attachment; filename="report.docx"'
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_harvested_artifacts_are_session_scoped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another user's session never surfaces its artifacts — the 404 comes
    from the session-ownership check, before any artifact lookup."""
    repo, store = _FakeArtifactsRepo(), _FakeStore()
    _seed_artifact(repo, store, "report.docx", b"secret")
    client = _files_app(
        tmp_path,
        monkeypatch,
        repo=repo,
        store=store,
        engine_handler=_dead_engine,
        owner_email=OTHER["email"],
    )

    assert client.get(f"/api/chat/sessions/{CHAT_ID}/files").status_code == 404
    assert (
        client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "outputs/report.docx"}).status_code
        == 404
    )


def test_a_live_sandbox_still_wins_for_files_it_has(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The live sandbox is a fallback for the listing, not a replacement: a
    file the sandbox still holds keeps its live bytes, and files it never
    harvested (outside ``outputs/``) still show up."""
    repo, store = _FakeArtifactsRepo(), _FakeStore()
    _seed_artifact(repo, store, "report.docx", b"harvested copy")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/sandbox/files"):
            path = request.url.params.get("path")
            if path == "outputs":
                return httpx.Response(
                    200,
                    json={
                        "entries": [{"name": "report.docx", "path": "outputs/report.docx", "type": "file", "size": 99}]
                    },
                )
            if not path:
                return httpx.Response(
                    200,
                    json={
                        "entries": [
                            {"name": "outputs", "path": "outputs", "type": "dir"},
                            {"name": "scratch.txt", "path": "scratch.txt", "type": "file", "size": 3},
                        ]
                    },
                )
            return httpx.Response(404)
        return httpx.Response(200, content=b"live bytes")

    client = _files_app(tmp_path, monkeypatch, repo=repo, store=store, engine_handler=handler)

    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files").json()
    assert {f["path"] for f in body["files"]} == {"outputs/report.docx", "scratch.txt"}
    # No duplicate row for the file that is BOTH live and harvested.
    assert len(body["files"]) == 2
    assert [f for f in body["files"] if f["path"] == "outputs/report.docx"][0]["size_bytes"] == 99

    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "outputs/report.docx"})
    assert resp.content == b"live bytes"


def test_an_unreachable_engine_degrades_to_harvested_instead_of_502(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An engine outage must not hide files Agnes already holds."""
    repo, store = _FakeArtifactsRepo(), _FakeStore()
    _seed_artifact(repo, store, "report.docx", b"harvested copy")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("engine down")

    client = _files_app(tmp_path, monkeypatch, repo=repo, store=store, engine_handler=handler)

    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200, resp.text
    assert [f["path"] for f in resp.json()["files"]] == ["outputs/report.docx"]

    dl = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "outputs/report.docx"})
    assert dl.status_code == 200
    assert dl.content == b"harvested copy"


def test_an_unreachable_engine_with_nothing_harvested_still_502s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No harvested copy = no honest answer to give; the operator-visible
    failure stays a 502 rather than an empty, reassuring listing."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("engine down")

    client = _files_app(tmp_path, monkeypatch, repo=_FakeArtifactsRepo(), store=_FakeStore(), engine_handler=handler)
    assert client.get(f"/api/chat/sessions/{CHAT_ID}/files").status_code == 502


def test_a_harvested_file_previews_after_the_sandbox_is_gone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, store = _FakeArtifactsRepo(), _FakeStore()
    _seed_artifact(repo, store, "notes.md", b"# heading\n\nbody")
    client = _files_app(tmp_path, monkeypatch, repo=repo, store=store, engine_handler=_dead_engine)

    body = client.get(f"/api/chat/sessions/{CHAT_ID}/files/preview", params={"path": "outputs/notes.md"}).json()
    assert body["kind"] == "text"
    assert "heading" in body["text"]


# ---------------------------------------------------------------------------
# `harvest_session_now` — the ONE helper both the turn end and
# `DELETE /api/v1/sessions/{id}` run (spec 2026-09-15)
# ---------------------------------------------------------------------------


def _stub_owner_lookup_by_email(monkeypatch: pytest.MonkeyPatch, table: dict[str, str | None]) -> None:
    """`users_repo().get_by_email` over an explicit email -> user_id table, so
    a test can prove WHICH email the harvest attributed to."""
    import app.chat.manager as mgr_mod

    def _get_by_email(email: str):
        if email not in table:
            return None
        user_id = table[email]
        return {"id": user_id} if user_id else None

    monkeypatch.setattr(mgr_mod, "users_repo", lambda: SimpleNamespace(get_by_email=_get_by_email))


def test_harvest_session_now_attributes_to_the_session_creator_not_the_live_email(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Alice owns the agent, Bob created the session: the files are Bob's.
    Attribution comes from the SESSION row, never from whoever is live or
    whoever is deleting."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"], OTHER["email"]: OTHER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OTHER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.docx": b"deliverable bytes"})
        # Seat the live entry under a DIFFERENT email than the session's
        # creator — the exact skew the old `live.user_email` attribution got
        # wrong.
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped is None
        assert summary.owner_user_id == OTHER["id"]
        assert summary.agent_id is None
        assert [a["filename"] for a in summary.artifacts] == ["report.docx"]
        assert [r["owner_user_id"] for r in fake_repo.list_for_session(session.id)] == [OTHER["id"]]

    asyncio.run(_run())


def test_harvest_session_now_carries_the_sessions_agent_id_when_there_is_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.API, agent_id="agent-7")
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _FakeFiles({"a.txt": b"x"}))

        summary = await mgr.harvest_session_now(session.id)

        assert summary.agent_id == "agent-7"
        assert [r["agent_id"] for r in fake_repo.list_for_session(session.id)] == ["agent-7"]

    asyncio.run(_run())


def test_harvest_session_now_skips_when_the_creator_has_no_user_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Never fall back to some other identity: no row, no harvest."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: None})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.docx": b"bytes"})
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped == "no_user_row"
        assert summary.artifacts == []
        assert fake_repo.list_for_session(session.id) == []
        assert files.list_calls == []

    asyncio.run(_run())


def test_harvest_session_now_checks_the_object_store_before_reading_the_session_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_repo: _FakeArtifactsRepo
) -> None:
    """An instance with no object store configured must spend no DB read
    per turn — the check runs BEFORE `self._repo.get_session`, so `agent_id`
    on the skip summary is `None` (the session row was never read)."""
    import app.chat.artifact_harvest as ah

    monkeypatch.setattr(ah, "object_store", lambda: None)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)

        def _tripwire(session_id: str):
            raise AssertionError("get_session must not be called when there is no object store")

        monkeypatch.setattr(mgr._repo, "get_session", _tripwire)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped == "no_object_store"
        assert summary.agent_id is None
        assert summary.owner_user_id is None

    asyncio.run(_run())


def test_harvest_session_now_skips_a_session_that_is_not_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Already torn down / never spawned a sandbox — a no-op, never a raise."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped == "not_live"
        assert summary.artifacts == []

    asyncio.run(_run())


def test_harvest_session_now_on_a_session_at_its_cap_takes_rewrites_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """At the cap a NEW file is refused — by name, before its bytes are read —
    while a rewrite of a file the session already has is still harvested
    (Devin review round 9). Nothing already stored is touched either way."""
    from app.chat.artifact_harvest import CHAT_ARTIFACT_MAX_FILES

    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        for i in range(CHAT_ARTIFACT_MAX_FILES):
            fake_repo.create(
                id=f"old{i}",
                session_id=session.id,
                agent_id=None,
                owner_user_id=OWNER["id"],
                filename=f"old{i}.txt",
                object_key=f"agent-artifacts/{session.id}/old{i}.txt",
                size_bytes=1,
                content_type="text/plain",
                md5="d",
            )
        files = _FakeFiles({"new.txt": b"new"})
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped is None, "the harvest must run — it is what tells a rewrite from a new file"
        assert summary.artifacts == [], "a NEW file at the cap is still refused"
        assert files.read_calls == [], "and refused by name, before its bytes are read"
        assert len(fake_repo.list_for_session(session.id)) == CHAT_ARTIFACT_MAX_FILES

        # The file the user is still correcting IS harvested, and the live set
        # does not grow: old0.txt replaces its own earlier version.
        files.write("old0.txt", b"corrected")
        summary2 = await mgr.harvest_session_now(session.id)
        assert [a["filename"] for a in summary2.artifacts] == ["old0.txt"]
        rows = fake_repo.list_for_session(session.id)
        assert len(rows) == CHAT_ARTIFACT_MAX_FILES + 1, "the superseded version is kept, not evicted"
        assert len({r["filename"] for r in rows}) == CHAT_ARTIFACT_MAX_FILES, "the LIVE set did not grow"

    asyncio.run(_run())


def test_the_budget_never_exceeds_what_the_history_ceiling_can_absorb(
    fake_repo: _FakeArtifactsRepo,
) -> None:
    """Devin review round 9: the live remainder says what a session may HOLD,
    the history ceiling what it may have written in total. Handing out the
    live remainder unclamped let one harvest near the ceiling overshoot it by
    a whole budget before the next call noticed."""
    from app.chat.artifact_harvest import (
        _HISTORY_CAP_MULTIPLIER,
        CHAT_ARTIFACT_MAX_FILES,
        chat_session_budget,
    )

    # One row short of the history ceiling, with plenty of LIVE room (every
    # row is a version of the same file).
    for i in range(CHAT_ARTIFACT_MAX_FILES * _HISTORY_CAP_MULTIPLIER - 1):
        fake_repo.create(
            id=f"v{i}",
            session_id=CHAT_ID,
            agent_id=None,
            owner_user_id=OWNER["id"],
            filename="report.csv",
            object_key=f"agent-artifacts/{CHAT_ID}/{i}/report.csv",
            size_bytes=1,
            content_type="text/csv",
            md5=f"m{i}",
        )

    budget = chat_session_budget(CHAT_ID)
    assert budget is not None
    _remaining_bytes, remaining_files = budget
    assert remaining_files == 1, "the budget must not exceed the one row the history ceiling still allows"


def test_live_versions_are_picked_by_the_repositorys_own_order(
    fake_repo: _FakeArtifactsRepo,
) -> None:
    """One harvest writes several rows with the same `created_at`, so the
    budget has to break ties the way the repository does — `(created_at, id)`
    — or it disagrees with what a download serves."""
    from datetime import UTC, datetime

    from app.chat.artifact_harvest import CHAT_ARTIFACT_MAX_BYTES, CHAT_ARTIFACT_MAX_FILES, chat_session_budget

    stamp = datetime(2026, 9, 19, 12, 0, 0, tzinfo=UTC)
    for artifact_id, size in (("a-older", 10), ("b-newer", 4)):
        fake_repo.create(
            id=artifact_id,
            session_id=CHAT_ID,
            agent_id=None,
            owner_user_id=OWNER["id"],
            filename="report.csv",
            object_key=f"agent-artifacts/{CHAT_ID}/{artifact_id}/report.csv",
            size_bytes=size,
            content_type="text/csv",
            md5=artifact_id,
        )
        fake_repo.rows[artifact_id]["created_at"] = stamp  # same instant, as one harvest writes

    remaining_bytes, remaining_files = chat_session_budget(CHAT_ID)  # type: ignore[misc]
    assert remaining_files == CHAT_ARTIFACT_MAX_FILES - 1, "two versions of one file are ONE live file"
    # `b-newer` sorts last on (created_at, id), so 4 bytes are live, not 10.
    assert remaining_bytes == CHAT_ARTIFACT_MAX_BYTES - 4


def test_the_history_ceiling_is_the_one_hard_stop_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """`at_cap` still exists as an outcome — it just means the version history
    ceiling now, not "the live set is full" (round 9)."""
    from app.chat.artifact_harvest import _HISTORY_CAP_MULTIPLIER, CHAT_ARTIFACT_MAX_FILES

    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        for i in range(CHAT_ARTIFACT_MAX_FILES * _HISTORY_CAP_MULTIPLIER):
            fake_repo.create(
                id=f"v{i}",
                session_id=session.id,
                agent_id=None,
                owner_user_id=OWNER["id"],
                filename="report.csv",
                object_key=f"agent-artifacts/{session.id}/{i}/report.csv",
                size_bytes=1,
                content_type="text/csv",
                md5=f"m{i}",
            )
        files = _FakeFiles({"report.csv": b"one more correction"})
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped == "at_cap"
        assert files.list_calls == [], "past the history ceiling nothing is even listed"

    asyncio.run(_run())


def test_a_smaller_rewrite_is_harvested_even_at_the_byte_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """A replacement is charged the DIFFERENCE against the version it
    supersedes, so a rewrite that shrinks a file is harvestable with the byte
    budget already spent."""
    from app.chat.artifact_harvest import CHAT_ARTIFACT_MAX_BYTES

    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        fake_repo.create(
            id="big",
            session_id=session.id,
            agent_id=None,
            owner_user_id=OWNER["id"],
            filename="report.csv",
            object_key=f"agent-artifacts/{session.id}/big/report.csv",
            size_bytes=CHAT_ARTIFACT_MAX_BYTES,
            content_type="text/csv",
            md5="big",
        )
        files = _FakeFiles({"report.csv": b"trimmed"})
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        summary = await mgr.harvest_session_now(session.id)

        assert [a["filename"] for a in summary.artifacts] == ["report.csv"], (
            "a rewrite that shrinks the file must fit — it frees more than it spends"
        )

    asyncio.run(_run())


def test_harvest_session_now_uses_the_engine_adapter_for_a_handle_without_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Under `provider: kai-agent` the live handle has no `.files` at all —
    the shared helper must go through `EngineFilesHandle`, which is precisely
    what the old DELETE-only harvest (reading `live.handle` directly) could
    not do."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/sandbox/files"):
            return httpx.Response(
                200,
                json={"entries": [{"name": "deck.pptx", "path": "outputs/deck.pptx", "type": "file", "size": 4}]},
            )
        return httpx.Response(200, content=b"deck")

    import app.chat.kai_engine_files as kef
    from app.api import kai

    monkeypatch.setattr(kai, "mint_engine_session_token", lambda email, chat_id: ("engine-jwt", 0))
    real_cls = kef.EngineFilesHandle
    monkeypatch.setattr(
        kef,
        "EngineFilesHandle",
        lambda **kw: real_cls(**{**kw, "transport": httpx.MockTransport(handler)}),
    )

    async def _run() -> None:
        mgr = _make_manager(tmp_path, provider="kai-agent")
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), None)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped is None
        assert [a["filename"] for a in summary.artifacts] == ["deck.pptx"]
        key = f"agent-artifacts/{session.id}/{hashlib.md5(b'deck').hexdigest()}/deck.pptx"
        assert fake_store.objects[key][0] == b"deck"

    asyncio.run(_run())


def test_harvest_session_now_never_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """It hangs off a completed turn and off a delete — neither may become an
    error because a harvest blew up."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _FakeFiles({"a.txt": b"x"}))

        async def _explode(*args, **kwargs):
            raise RuntimeError("store exploded")

        import app.chat.artifact_harvest as ah

        monkeypatch.setattr(ah, "harvest_session_artifacts", _explode)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped == "error"
        assert summary.artifacts == []

    asyncio.run(_run())


def test_harvest_session_now_survives_get_session_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """The DB call most likely to fail (an unreachable system DB) must not
    escape `harvest_session_now` — this is what a DELETE route (Task 4) will
    `await` before tearing the sandbox down, and an escaped exception there
    would turn a delete into a 500."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _FakeFiles({"a.txt": b"x"}))

        def _boom(session_id: str):
            raise RuntimeError("system DB unreachable")

        monkeypatch.setattr(mgr._repo, "get_session", _boom)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped == "error"
        assert summary.artifacts == []
        assert summary.agent_id is None
        assert summary.owner_user_id is None

    asyncio.run(_run())


def test_harvest_session_now_skip_reasons_are_all_in_the_closed_vocabulary() -> None:
    """Every literal `_skip(...)` reason `harvest_session_now` can emit must
    be in `HARVEST_SKIP_REASONS` — the reviewer's own check for the closed
    vocabulary the module docstring promises."""
    import inspect

    from app.chat.artifact_harvest import HARVEST_SKIP_REASONS
    from app.chat.manager import ChatManager

    source = inspect.getsource(ChatManager._harvest_session_locked)
    emitted = set(re.findall(r'_skip\(\s*"([a-z_]+)"', source))

    assert emitted, "no _skip(...) calls found — did the method get renamed?"
    assert emitted <= set(HARVEST_SKIP_REASONS), emitted - set(HARVEST_SKIP_REASONS)


def test_turn_end_harvest_still_goes_through_the_shared_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """One code path, not two: the turn-end wrapper must delegate, so a fix in
    the helper reaches both call sites."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _FakeFiles({"a.txt": b"x"}))

        seen: list[str] = []
        real = mgr.harvest_session_now

        async def _spy(session_id: str, *, turn_id: str | None = None):
            seen.append(session_id)
            return await real(session_id, turn_id=turn_id)

        monkeypatch.setattr(mgr, "harvest_session_now", _spy)

        await mgr._harvest_turn_artifacts(live)

        assert seen == [session.id]
        assert [r["filename"] for r in fake_repo.list_for_session(session.id)] == ["a.txt"]

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# PR #2487 review: cross-replica teardown, and two harvests racing each other
# ---------------------------------------------------------------------------


def test_a_forwarded_kill_harvests_on_the_owner_before_tearing_the_sandbox_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """A DELETE landing on a NON-owning replica harvests nothing there (no
    local `LiveSession` — `not_live`) and only forwards a `control:kill`. The
    OWNER must therefore harvest before it destroys the sandbox, or every
    unharvested file in `outputs/` is lost with it."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _FakeFiles({"report.docx": b"deliverable"}))

        killed: list[tuple[str, str]] = []

        async def _spy_kill(chat_id: str, *, reason: str) -> None:
            killed.append((chat_id, reason))
            mgr._live.pop(chat_id, None)

        monkeypatch.setattr(mgr, "kill", _spy_kill)

        await mgr._remote_kill(session.id, reason="agent_api_delete")

        # The row exists, which can only be true if the harvest ran while the
        # session was still live — i.e. BEFORE the kill.
        assert [a["filename"] for a in fake_repo.list_for_session(session.id)] == ["report.docx"]
        assert killed == [(session.id, "agent_api_delete")]

    asyncio.run(_run())


def test_the_inbound_consumer_routes_a_control_kill_through_the_harvesting_path() -> None:
    """The dispatch itself, not just the helper: a `control:kill` entry must
    not reach the bare `kill()` that skips the harvest."""
    import inspect

    from app.chat.manager import ChatManager

    source = inspect.getsource(ChatManager._inbound_consumer_loop)
    assert "await self._remote_kill(chat_id" in source
    assert "await self.kill(chat_id" not in source


def test_two_concurrent_harvests_of_one_session_do_not_duplicate_artifact_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """A delete racing the turn-end harvest: both snapshot `outputs/` before
    either writes its rows, so without a shared per-session gate each inserts
    a row for the same file — a duplicate deliverable that also burns the
    session's file budget."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    class _SlowFiles(_FakeFiles):
        """Listing yields to the loop, so an ungated second caller reliably
        gets inside before the first has written anything."""

        async def list(self, path: str):
            await asyncio.sleep(0.05)
            return await super().list(path)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _SlowFiles({"report.docx": b"deliverable"}))

        await asyncio.gather(
            mgr.harvest_session_now(session.id),
            mgr.harvest_session_now(session.id),
        )

        assert [a["filename"] for a in fake_repo.list_for_session(session.id)] == ["report.docx"]
        # The gate registry is self-cleaning: no entry outlives its callers.
        assert mgr._harvest_gates == {}

    asyncio.run(_run())


def test_a_headless_turn_harvest_racing_a_delete_does_not_duplicate_artifact_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """The headless one-shot path harvests on its own (`app/chat/headless.py`
    ::`_harvest_after_turn`, with its own `agent_api_artifact_*` caps and its
    own explicit attribution) — the SAME `done` frame also fires the manager's
    turn-end harvest, and a delete can land on top. All of them must queue
    behind one per-session gate, or each lists `outputs/` before any has
    written its rows and files the same deliverable twice."""
    from app.chat.headless import _harvest_after_turn

    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    class _SlowFiles(_FakeFiles):
        async def list(self, path: str):
            await asyncio.sleep(0.05)
            return await super().list(path)

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.API)
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _SlowFiles({"report.csv": b"one,two"}))

        await asyncio.gather(
            _harvest_after_turn(mgr, session.id, None, OWNER["id"]),
            mgr.harvest_session_now(session.id),
        )

        assert [a["filename"] for a in fake_repo.list_for_session(session.id)] == ["report.csv"]
        assert mgr._harvest_gates == {}

    asyncio.run(_run())


def test_the_headless_harvest_holds_the_managers_gate() -> None:
    """One entry point for the mutex, not a second private copy: the headless
    harvest must reach it through `ChatManager.harvest_gate`."""
    import inspect

    from app.chat import headless

    assert "harvest_gate" in inspect.getsource(headless._harvest_after_turn)
    assert 'getattr(manager, "harvest_gate", None)' in inspect.getsource(headless._harvest_gate)
