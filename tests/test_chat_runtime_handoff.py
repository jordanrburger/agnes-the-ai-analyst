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
    assert (outputs / "report.csv").read_bytes() == b"v2"  # the newest harvested version wins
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


def test_full_history_keeps_the_newest_turns_in_order_within_the_bound():
    msgs = [
        SimpleNamespace(role="user" if i % 2 == 0 else "assistant", content=f"turn {i} " + "x" * 100) for i in range(40)
    ]
    text = full_history_markdown(msgs, max_chars=1500)
    assert len(text) <= 1500 + 200  # header allowance
    assert "turn 39" in text
    assert "turn 0" not in text
    assert text.index("turn 38") < text.index("turn 39")
    assert full_history_markdown([], max_chars=1500) == ""
