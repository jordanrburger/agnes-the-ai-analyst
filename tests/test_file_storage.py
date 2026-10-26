"""Tests for src/file_storage.py — content-addressed corpus file storage.

TDD-first: written before the implementation.
Async helpers use asyncio.run() — no pytest-asyncio dependency.
"""

from __future__ import annotations

import asyncio
import hashlib
import io

import pytest
from fastapi import UploadFile

from src.corpus_allowlist import MAX_UPLOAD_BYTES


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _make_upload(data: bytes, filename: str = "test.txt") -> UploadFile:
    """Construct a minimal UploadFile from raw bytes."""
    return UploadFile(filename=filename, file=io.BytesIO(data))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# store_corpus_file tests
# ---------------------------------------------------------------------------


def test_store_returns_storedfile(tmp_path, monkeypatch):
    """Storing bytes returns a StoredFile with correct fields."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.file_storage import StoredFile, store_corpus_file

    data = b"hello corpus"
    upload = _make_upload(data, "hello.txt")
    result = asyncio.run(store_corpus_file("col_abc123", "hello.txt", upload))

    assert isinstance(result, StoredFile)
    assert result.sha256 == _sha256(data)
    assert result.size_bytes == len(data)
    assert result.ext == ".txt"
    assert result.storage_path.endswith(f"{result.sha256}.txt")


def test_store_writes_file_under_corpus_dir(tmp_path, monkeypatch):
    """File lands at DATA_DIR/file_corpora/<corpus_id>/<sha256>.<ext>."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.file_storage import store_corpus_file

    data = b"corpus content"
    upload = _make_upload(data, "doc.pdf")
    result = asyncio.run(store_corpus_file("col_myid", "doc.pdf", upload))

    expected_path = tmp_path / "file_corpora" / "col_myid" / f"{result.sha256}.pdf"
    assert expected_path.exists()
    assert expected_path.read_bytes() == data


def test_store_idempotent_same_content(tmp_path, monkeypatch):
    """Uploading the same content twice returns the same path (idempotent)."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.file_storage import store_corpus_file

    data = b"idempotent test bytes"
    result1 = asyncio.run(store_corpus_file("col_1", "file.txt", _make_upload(data, "file.txt")))
    result2 = asyncio.run(store_corpus_file("col_1", "file.txt", _make_upload(data, "file.txt")))

    assert result1.sha256 == result2.sha256
    assert result1.storage_path == result2.storage_path


def test_identical_bytes_in_two_collections_never_share_a_storage_path(tmp_path, monkeypatch):
    """Blobs are content-addressed *within* a corpus dir, never globally —
    the same bytes uploaded to two collections produce two files at two
    distinct paths.

    This is the invariant `corpus_files.count_by_storage_path(corpus_id,
    storage_path)` rests on: because a `storage_path` string is reachable
    only from rows in the corpus whose directory it lives under, a
    corpus-scoped reference count is exact, and the unlink in
    `_upsert_corpus_file` / `_purge_file_row` can never remove a blob another
    collection still points at. Flattening the layout would silently make
    that count wrong and start deleting shared blobs, so pin it here (raised
    as a question in review on #1652)."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from pathlib import Path

    from src.file_storage import store_corpus_file

    data = b"the very same bytes"
    a = asyncio.run(store_corpus_file("col_a", "doc.txt", _make_upload(data, "doc.txt")))
    b = asyncio.run(store_corpus_file("col_b", "doc.txt", _make_upload(data, "doc.txt")))

    assert a.sha256 == b.sha256, "content addressing still keys on the digest"
    assert a.storage_path != b.storage_path, "a blob path must be reachable from exactly one corpus"
    assert Path(a.storage_path).parent != Path(b.storage_path).parent
    assert Path(a.storage_path).exists() and Path(b.storage_path).exists()


def test_store_raises_on_oversize(tmp_path, monkeypatch):
    """Uploading a file exceeding MAX_UPLOAD_BYTES raises HTTPException 413."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from fastapi import HTTPException

    from src.file_storage import store_corpus_file

    # Construct an UploadFile that is exactly cap+1 bytes.
    cap = MAX_UPLOAD_BYTES
    oversized = b"x" * (cap + 1)
    upload = _make_upload(oversized, "big.pdf")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(store_corpus_file("col_x", "big.pdf", upload))

    assert exc_info.value.status_code == 413


class _InspectingUpload(UploadFile):
    def __init__(self, data: bytes, filename: str, corpus_dir):
        super().__init__(filename=filename, file=io.BytesIO(data))
        self.corpus_dir = corpus_dir
        self.reads = 0
        self.part_sizes_seen: list[int] = []

    async def read(self, size: int = -1) -> bytes:
        self.reads += 1
        if self.reads > 2:
            self.part_sizes_seen = [p.stat().st_size for p in self.corpus_dir.glob("*.part")]
        return await super().read(size)


def test_store_streams_to_disk_while_reading(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.file_storage import _CHUNK, store_corpus_file

    corpus_dir = tmp_path / "file_corpora" / "col_stream"
    corpus_dir.mkdir(parents=True)
    data = b"y" * (_CHUNK * 4)
    upload = _InspectingUpload(data, "big.bin", corpus_dir)

    result = asyncio.run(store_corpus_file("col_stream", "big.bin", upload))

    assert upload.part_sizes_seen
    assert max(upload.part_sizes_seen) >= _CHUNK
    assert result.sha256 == _sha256(data)
    assert not list(corpus_dir.glob("*.part"))


def test_store_leaves_no_part_file_after_oversize(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from fastapi import HTTPException

    from src.file_storage import store_corpus_file

    upload = _make_upload(b"x" * (MAX_UPLOAD_BYTES + 1), "big.pdf")
    with pytest.raises(HTTPException):
        asyncio.run(store_corpus_file("col_part", "big.pdf", upload))

    corpus_dir = tmp_path / "file_corpora" / "col_part"
    assert not list(corpus_dir.iterdir())


def test_store_accepts_exactly_the_cap_and_rejects_one_more(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.file_storage.MAX_UPLOAD_BYTES", 100)
    from fastapi import HTTPException

    from src.file_storage import store_corpus_file

    ok = asyncio.run(store_corpus_file("col_cap", "a.bin", _make_upload(b"a" * 100, "a.bin")))
    assert ok.size_bytes == 100

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(store_corpus_file("col_cap", "b.bin", _make_upload(b"b" * 101, "b.bin")))
    assert exc_info.value.status_code == 413

    corpus_dir = tmp_path / "file_corpora" / "col_cap"
    assert [p.name for p in corpus_dir.iterdir()] == [f"{ok.sha256}.bin"]


def test_store_bytes_uses_a_unique_temp_path_per_call(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import file_storage

    seen = []
    original = file_storage._new_tmp_path

    def recording(directory):
        path = original(directory)
        seen.append(path)
        return path

    monkeypatch.setattr(file_storage, "_new_tmp_path", recording)
    file_storage.store_corpus_bytes("col_b", "a.bin", b"first")
    file_storage.store_corpus_bytes("col_b", "b.bin", b"second")

    assert len(seen) == 2 and seen[0] != seen[1]
    assert not list((tmp_path / "file_corpora" / "col_b").glob("*.part"))


def test_store_bytes_removes_temp_file_when_rename_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from pathlib import Path

    from src import file_storage

    def boom(self, target):
        raise OSError("rename failed")

    monkeypatch.setattr(Path, "replace", boom)
    with pytest.raises(OSError):
        file_storage.store_corpus_bytes("col_b", "a.bin", b"data")

    assert not list((tmp_path / "file_corpora" / "col_b").iterdir())


class _FailingUpload(UploadFile):
    def __init__(self, error: BaseException):
        super().__init__(filename="f.bin", file=io.BytesIO(b""))
        self.error = error
        self.reads = 0

    async def read(self, size: int = -1) -> bytes:
        self.reads += 1
        if self.reads == 1:
            return b"partial"
        raise self.error


def test_store_read_failure_propagates_and_leaves_no_part(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.file_storage import store_corpus_file

    upload = _FailingUpload(RuntimeError("socket closed"))
    with pytest.raises(RuntimeError, match="socket closed"):
        asyncio.run(store_corpus_file("col_fail", "f.bin", upload))

    assert not list((tmp_path / "file_corpora" / "col_fail").iterdir())


def test_store_cancellation_leaves_no_part(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.file_storage import store_corpus_file

    upload = _FailingUpload(asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(store_corpus_file("col_cancel", "f.bin", upload))

    assert not list((tmp_path / "file_corpora" / "col_cancel").iterdir())


def test_store_rename_failure_leaves_no_part(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from pathlib import Path

    from src.file_storage import store_corpus_file

    def boom(self, target):
        raise OSError("rename failed")

    monkeypatch.setattr(Path, "replace", boom)
    with pytest.raises(OSError, match="rename failed"):
        asyncio.run(store_corpus_file("col_ren", "f.bin", _make_upload(b"data", "f.bin")))

    assert not list((tmp_path / "file_corpora" / "col_ren").iterdir())


def test_store_sweeps_stale_part_files_and_keeps_fresh_ones(tmp_path, monkeypatch):
    import os
    import time

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import file_storage
    from src.file_storage import store_corpus_bytes, store_corpus_file

    monkeypatch.setattr(file_storage, "_last_sweep", {})
    corpus_dir = tmp_path / "file_corpora" / "col_sweep"
    corpus_dir.mkdir(parents=True)
    stale = corpus_dir / "dead.part"
    fresh = corpus_dir / "live.part"
    stale.write_bytes(b"x")
    fresh.write_bytes(b"y")
    old = time.time() - 2 * 24 * 60 * 60
    os.utime(stale, (old, old))

    asyncio.run(store_corpus_file("col_sweep", "a.txt", _make_upload(b"data", "a.txt")))

    assert not stale.exists()
    assert fresh.exists()

    stale.write_bytes(b"x")
    os.utime(stale, (old, old))
    store_corpus_bytes("col_sweep", "b.txt", b"third")

    assert stale.exists()

    monkeypatch.setattr(file_storage, "_last_sweep", {})
    store_corpus_bytes("col_sweep", "b.txt", b"other")

    assert not stale.exists()
    assert fresh.exists()


def test_failed_sweep_scan_is_retried_on_the_next_store(tmp_path, monkeypatch):
    from pathlib import Path

    from src import file_storage

    monkeypatch.setattr(file_storage, "_last_sweep", {})
    real_glob = Path.glob
    calls = {"n": 0}

    def flaky_glob(self, pattern):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("transient")
        return real_glob(self, pattern)

    monkeypatch.setattr(Path, "glob", flaky_glob)

    file_storage._sweep_stale_parts(tmp_path)
    assert tmp_path not in file_storage._last_sweep

    file_storage._sweep_stale_parts(tmp_path)
    assert calls["n"] == 2
    assert tmp_path in file_storage._last_sweep


def test_sweep_cache_drops_entries_older_than_the_interval(tmp_path, monkeypatch):
    from src import file_storage

    gone = tmp_path / "deleted_collection"
    live = tmp_path / "live_collection"
    gone.mkdir()
    live.mkdir()
    monkeypatch.setattr(file_storage, "_last_sweep", {gone: -file_storage._SWEEP_INTERVAL_SECONDS * 2})

    file_storage._sweep_stale_parts(live)

    assert gone not in file_storage._last_sweep
    assert live in file_storage._last_sweep


def test_store_leaves_no_part_file_after_empty_upload(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from fastapi import HTTPException

    from src.file_storage import store_corpus_file

    with pytest.raises(HTTPException):
        asyncio.run(store_corpus_file("col_part", "e.txt", _make_upload(b"", "e.txt")))

    corpus_dir = tmp_path / "file_corpora" / "col_part"
    assert not list(corpus_dir.iterdir())


def test_store_reupload_leaves_single_blob(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.file_storage import store_corpus_file

    data = b"same bytes"
    asyncio.run(store_corpus_file("col_re", "a.txt", _make_upload(data, "a.txt")))
    asyncio.run(store_corpus_file("col_re", "a.txt", _make_upload(data, "a.txt")))

    corpus_dir = tmp_path / "file_corpora" / "col_re"
    assert [p.name for p in corpus_dir.iterdir()] == [f"{_sha256(data)}.txt"]


def test_store_raises_on_empty_file(tmp_path, monkeypatch):
    """Uploading an empty file raises HTTPException 400."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from fastapi import HTTPException

    from src.file_storage import store_corpus_file

    upload = _make_upload(b"", "empty.txt")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(store_corpus_file("col_x", "empty.txt", upload))

    assert exc_info.value.status_code == 400


def test_store_path_traversal_safe(tmp_path, monkeypatch):
    """Filename with path-traversal sequences does not escape the corpus dir."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.file_storage import store_corpus_file

    data = b"traversal test"
    # A malicious filename with path components — the stored file must still
    # land inside the corpus directory regardless.
    upload = _make_upload(data, "../../etc/passwd.txt")
    result = asyncio.run(store_corpus_file("col_x", "../../etc/passwd.txt", upload))

    stored = tmp_path / "file_corpora" / "col_x" / f"{result.sha256}.txt"
    assert stored.exists(), "file must be stored under the corpus directory"
    # The storage_path must be inside DATA_DIR/file_corpora/
    assert "file_corpora" in result.storage_path
    assert ".." not in result.storage_path


# ---------------------------------------------------------------------------
# delete_corpus_file tests
# ---------------------------------------------------------------------------


def test_delete_removes_existing_file(tmp_path, monkeypatch):
    """delete_corpus_file removes a file that exists."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.file_storage import delete_corpus_file

    target = tmp_path / "file_corpora" / "col_x"
    target.mkdir(parents=True)
    f = target / "abc123.txt"
    f.write_bytes(b"content")

    delete_corpus_file(str(f))
    assert not f.exists()


def test_delete_noop_on_missing_file(tmp_path, monkeypatch):
    """delete_corpus_file does not raise when the file is already gone."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.file_storage import delete_corpus_file

    neighbour = tmp_path / "kept.txt"
    neighbour.write_text("x")

    assert delete_corpus_file(str(tmp_path / "nonexistent.txt")) is None
    assert neighbour.read_text() == "x"
