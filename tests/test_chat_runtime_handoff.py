"""Cross-runtime conversation handoff — the pure helpers.

A chat's ``sandbox_id`` prefix is the only durable record of which runtime
last ran it (``kai-engine:`` for the engine provider, ``agnes-chatsbx-`` for
the docker provider). When the instance's provider changes, the next spawn
must carry the conversation across: the persisted transcript seeds the new
runtime, and the files Agnes already harvested from the old sandbox are put
back where the new one looks for them.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

from app.chat.runtime_handoff import (
    full_history_markdown,
    is_foreign_runtime_ref,
    restore_harvested_outputs,
    runtime_of_ref,
)


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


class _Store:
    def __init__(self, blobs: dict[str, bytes]):
        self.blobs = blobs
        self.reads: list[str] = []

    def get_bytes(self, key: str) -> bytes | None:
        self.reads.append(key)
        return self.blobs.get(key)


def test_runtime_of_ref_reads_the_provider_prefix():
    assert runtime_of_ref("kai-engine:0b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6a") == "kai-agent"
    assert runtime_of_ref("agnes-chatsbx-chat-ab12cd34-9f8e7d6c") == "docker"
    assert runtime_of_ref(None) is None
    assert runtime_of_ref("parked-sandbox") is None


def test_a_ref_is_foreign_only_when_it_names_another_known_runtime():
    assert is_foreign_runtime_ref("kai-engine:x", current="docker") is True
    assert is_foreign_runtime_ref("agnes-chatsbx-x", current="kai-agent") is True
    assert is_foreign_runtime_ref("agnes-chatsbx-x", current="docker") is False
    assert is_foreign_runtime_ref("kai-engine:x", current="kai-agent") is False
    assert is_foreign_runtime_ref(None, current="docker") is False
    assert is_foreign_runtime_ref("parked-sandbox", current="docker") is False


def test_restore_writes_missing_outputs_and_leaves_matching_ones_alone(tmp_path: Path):
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    (outputs / "old.txt").write_bytes(b"kept")
    before = (outputs / "old.txt").stat().st_mtime_ns
    rows = [
        {"filename": "old.txt", "object_key": "agent-artifacts/s/k1/old.txt", "md5": _md5(b"kept")},
        {"filename": "report.csv", "object_key": "agent-artifacts/s/k2/report.csv", "md5": _md5(b"v1")},
        {"filename": "report.csv", "object_key": "agent-artifacts/s/k3/report.csv", "md5": _md5(b"v2")},
    ]
    store = _Store({r["object_key"]: b for r, b in zip(rows, [b"kept", b"v1", b"v2"], strict=True)})

    restored = restore_harvested_outputs("s", tmp_path, rows=rows, store=store)

    assert restored == ["report.csv"]
    assert (outputs / "report.csv").read_bytes() == b"v2"
    assert (outputs / "old.txt").stat().st_mtime_ns == before
    assert store.reads == ["agent-artifacts/s/k3/report.csv"]


def test_restore_never_writes_outside_the_outputs_dir(tmp_path: Path):
    rows = [{"filename": "../escape.txt", "object_key": "k", "md5": _md5(b"x")}]
    restored = restore_harvested_outputs("s", tmp_path, rows=rows, store=_Store({"k": b"x"}))
    assert not (tmp_path / "escape.txt").exists()
    written = list((tmp_path / "outputs").rglob("*")) if (tmp_path / "outputs").exists() else []
    assert all(p.resolve().is_relative_to((tmp_path / "outputs").resolve()) for p in written)
    assert restored == [p.name for p in written if p.is_file()]


def test_restore_survives_a_missing_object_and_a_failing_store(tmp_path: Path):
    rows = [{"filename": "gone.csv", "object_key": "missing", "md5": "0" * 32}]
    assert restore_harvested_outputs("s", tmp_path, rows=rows, store=_Store({})) == []

    class _Broken:
        def get_bytes(self, key):
            raise OSError("store down")

    assert restore_harvested_outputs("s", tmp_path, rows=rows, store=_Broken()) == []
    assert not (tmp_path / "outputs" / "gone.csv").exists()


def test_full_history_preserves_large_transcripts_and_refuses_explicit_bounds():
    import pytest

    msgs = [SimpleNamespace(role="assistant", content=f"turn {i} " + "x" * 1200) for i in range(2100)]
    text = full_history_markdown(msgs)
    assert "turn 0 " in text
    assert "turn 2099 " in text
    assert len(text) > 2 * 1024 * 1024
    with pytest.raises(ValueError):
        full_history_markdown(msgs, max_chars=1500)
    assert full_history_markdown([]) == ""


def test_engine_generation_reseeds_every_native_visit(tmp_path, monkeypatch):
    from app.chat import runtime_handoff

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    chat_id = "0b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6a"
    assert runtime_handoff.engine_chat_key(chat_id) == chat_id
    runtime_handoff.note_native_runtime_entry(chat_id)
    first = runtime_handoff.engine_chat_key(chat_id)
    assert first != chat_id
    runtime_handoff.note_native_runtime_entry(chat_id)
    assert runtime_handoff.engine_chat_key(chat_id) == first
    assert runtime_handoff.engine_seed_pending(chat_id)
    runtime_handoff.note_engine_runtime_entry(chat_id)
    runtime_handoff.note_engine_answer(chat_id)
    assert not runtime_handoff.engine_seed_pending(chat_id)
    runtime_handoff.note_native_runtime_entry(chat_id)
    assert runtime_handoff.engine_chat_key(chat_id) != first
    assert runtime_handoff.engine_seed_pending(chat_id)


def test_engine_chat_key_passes_a_uuid_through_and_aliases_everything_else():
    """The engine keys chats by uuid; a docker-born ``chat_<hex>`` id gets a
    stable uuid5 alias so the same conversation can continue on the engine
    after a provider switch. The alias is a function of the id alone — no
    stored mapping — so every process derives the same key."""
    import uuid

    from app.chat.runtime_handoff import engine_chat_key

    native = "0b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6a"
    assert engine_chat_key(native) == native
    alias = engine_chat_key("chat_ab12cd34ef56")
    assert alias != "chat_ab12cd34ef56"
    assert str(uuid.UUID(alias)) == alias
    assert engine_chat_key("chat_ab12cd34ef56") == alias
    assert engine_chat_key("chat_ab12cd34ef57") != alias


def test_restore_refuses_a_symlinked_outputs_dir_and_symlinked_targets(tmp_path: Path):
    """The sandbox owns ``/work`` (the bind-mounted session dir) and could
    plant a symlink where the host is about to write. Neither a symlinked
    ``outputs`` directory nor a symlinked file inside it is ever followed."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    victim = elsewhere / "victim.txt"
    victim.write_bytes(b"untouched")

    linked_session = tmp_path / "s-linked-dir"
    linked_session.mkdir()
    (linked_session / "outputs").symlink_to(elsewhere, target_is_directory=True)
    rows = [{"filename": "victim.txt", "object_key": "k", "md5": "0" * 32}]
    assert restore_harvested_outputs("s", linked_session, rows=rows, store=_Store({"k": b"evil"})) == []
    assert victim.read_bytes() == b"untouched"

    linked_file_session = tmp_path / "s-linked-file"
    (linked_file_session / "outputs").mkdir(parents=True)
    (linked_file_session / "outputs" / "victim.txt").symlink_to(victim)
    assert restore_harvested_outputs("s", linked_file_session, rows=rows, store=_Store({"k": b"evil"})) == []
    assert victim.read_bytes() == b"untouched"


def test_markers_are_durable_per_chat_and_contained(tmp_path: Path, monkeypatch):
    """Handoff decisions survive a process restart because they read tiny
    marker files under DATA_DIR, keyed by a validated chat id."""
    from app.chat.runtime_handoff import MARK_ENGINE_SEEDED, MARK_OUTPUTS_RESTORED, mark, marked, unmark

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert marked("chat_ab12cd34ef56", MARK_ENGINE_SEEDED) is False
    mark("chat_ab12cd34ef56", MARK_ENGINE_SEEDED)
    assert marked("chat_ab12cd34ef56", MARK_ENGINE_SEEDED) is True
    assert marked("chat_ab12cd34ef56", MARK_OUTPUTS_RESTORED) is False
    unmark("chat_ab12cd34ef56", MARK_ENGINE_SEEDED)
    assert marked("chat_ab12cd34ef56", MARK_ENGINE_SEEDED) is False
    written = list((tmp_path / "chat_runtime").rglob("*"))
    assert all(p.resolve().is_relative_to((tmp_path / "chat_runtime").resolve()) for p in written)
    assert marked("../escape", MARK_ENGINE_SEEDED) is False
    mark("../escape", MARK_ENGINE_SEEDED)
    assert not (tmp_path / "escape").exists() and not (tmp_path / "chat_runtime" / ".." / "escape").exists()
