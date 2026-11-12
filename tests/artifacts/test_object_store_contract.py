from __future__ import annotations

import gc
import hashlib
import warnings
from datetime import UTC, datetime, timedelta

import pytest

from src.object_store import PresignNotSupported
from tests.artifacts.contract_backends import CONTRACT_BACKENDS, ContractBackend


def _md5(data: bytes) -> str:
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


@pytest.fixture(
    params=[
        pytest.param(b, id=b.name, marks=pytest.mark.skipif(b.skip_reason is not None, reason=b.skip_reason or ""))
        for b in CONTRACT_BACKENDS
    ]
)
def backend(request) -> ContractBackend:
    return request.param


@pytest.fixture
def store(backend, tmp_path):
    made = backend.make(tmp_path)
    yield made
    for prefix in ("artifacts/", "design-systems/", "other/"):
        for key in list(made.list_keys(prefix)):
            made.delete_object(key)


def test_put_bytes_round_trips_with_its_md5(store):
    data = b"<html>hello</html>"
    store.put_bytes("artifacts/a1/v1/index.html", data, _md5(data))

    assert store.get_bytes("artifacts/a1/v1/index.html") == data
    assert store.head_md5("artifacts/a1/v1/index.html") == _md5(data)
    assert b"".join(store.iter_bytes("artifacts/a1/v1/index.html", 4)) == data


def test_put_file_round_trips(store, tmp_path):
    source = tmp_path / "upload.bin"
    source.write_bytes(b"file-bytes" * 100)
    store.put_file(source, "artifacts/a1/v1/source.md", _md5(source.read_bytes()))

    assert store.get_bytes("artifacts/a1/v1/source.md") == source.read_bytes()
    assert store.head_md5("artifacts/a1/v1/source.md") == _md5(source.read_bytes())


def test_overwrite_replaces_bytes_and_md5(store):
    store.put_bytes("artifacts/a1/v1/index.html", b"old", _md5(b"old"))
    store.put_bytes("artifacts/a1/v1/index.html", b"newer bytes", _md5(b"newer bytes"))

    assert store.get_bytes("artifacts/a1/v1/index.html") == b"newer bytes"
    assert store.head_md5("artifacts/a1/v1/index.html") == _md5(b"newer bytes")


def test_missing_object_semantics(store):
    key = "artifacts/nope/v1/index.html"
    assert store.get_bytes(key) is None
    assert store.head_md5(key) is None
    assert store.open_stream(key) is None
    assert store.last_modified(key) is None
    with pytest.raises(KeyError):
        list(store.iter_bytes(key))


def test_empty_object(store):
    store.put_bytes("artifacts/a1/v1/empty.json", b"", _md5(b""))

    assert store.get_bytes("artifacts/a1/v1/empty.json") == b""
    assert store.head_md5("artifacts/a1/v1/empty.json") == _md5(b"")
    assert b"".join(store.iter_bytes("artifacts/a1/v1/empty.json")) == b""
    stream = store.open_stream("artifacts/a1/v1/empty.json")
    assert stream is not None
    assert b"".join(stream) == b""
    assert list(store.list_keys("artifacts/")) == ["artifacts/a1/v1/empty.json"]


def test_open_stream_yields_bounded_chunks(store):
    data = bytes(range(256)) * 40
    store.put_bytes("artifacts/a1/v1/index.html", data, _md5(data))

    stream = store.open_stream("artifacts/a1/v1/index.html", chunk_size=1000)
    assert stream is not None
    chunks = list(stream)
    assert b"".join(chunks) == data
    assert all(len(chunk) <= 1000 for chunk in chunks)


def test_list_keys_is_prefix_isolated_and_sorted(store):
    for key in ("artifacts/b/v1/index.html", "artifacts/a/v1/index.html", "artifacts-x/k", "design-systems/d/v1/b"):
        store.put_bytes(key, b"x", _md5(b"x"))

    listed = list(store.list_keys("artifacts/"))
    assert listed == ["artifacts/a/v1/index.html", "artifacts/b/v1/index.html"]
    assert list(store.list_keys("artifacts/a/")) == ["artifacts/a/v1/index.html"]
    assert list(store.list_keys("design-systems/")) == ["design-systems/d/v1/b"]
    assert list(store.list_keys("other/")) == []
    assert list(store.list_keys("artifacts/")) == listed
    store.delete_object("artifacts-x/k")


def test_two_prefixes_on_one_store_do_not_see_each_other(tmp_path):
    from src.artifacts.store_local import LocalDiskObjectStore

    one = LocalDiskObjectStore(tmp_path / "shared", prefix="one")
    two = LocalDiskObjectStore(tmp_path / "shared", prefix="two")
    one.put_bytes("artifacts/a/v1/index.html", b"1", _md5(b"1"))

    assert two.get_bytes("artifacts/a/v1/index.html") is None
    assert list(two.list_keys("")) == []
    assert list(one.list_keys("")) == ["artifacts/a/v1/index.html"]


def test_list_keys_pages_beyond_a_thousand(backend, store):
    if not backend.large_listing:
        pytest.skip("large listing runs only where it is cheap")
    keys = sorted(f"artifacts/p/v1/{i:05d}.json" for i in range(1205))
    for key in keys:
        store.put_bytes(key, b"{}", _md5(b"{}"))

    assert list(store.list_keys("artifacts/")) == keys


def test_last_modified_is_aware_utc_and_recent(store):
    store.put_bytes("artifacts/a1/v1/index.html", b"x", _md5(b"x"))

    modified = store.last_modified("artifacts/a1/v1/index.html")
    assert modified is not None
    assert modified.tzinfo is not None
    assert modified.utcoffset() == timedelta(0)
    assert abs(datetime.now(UTC) - modified) < timedelta(minutes=5)


def test_delete_is_idempotent(store):
    store.put_bytes("artifacts/a1/v1/index.html", b"x", _md5(b"x"))

    store.delete_object("artifacts/a1/v1/index.html")
    store.delete_object("artifacts/a1/v1/index.html")
    store.delete_object("artifacts/never/v1/index.html")

    assert store.get_bytes("artifacts/a1/v1/index.html") is None
    assert store.head_md5("artifacts/a1/v1/index.html") is None
    assert list(store.list_keys("artifacts/")) == []


def _no_resource_warning(action) -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        action()
        gc.collect()
    assert not [w for w in caught if issubclass(w.category, ResourceWarning)]


def test_iter_bytes_releases_the_object_on_early_break(store):
    data = b"y" * 10_000
    store.put_bytes("artifacts/a1/v1/index.html", data, _md5(data))

    def _read_one_chunk() -> None:
        iterator = store.iter_bytes("artifacts/a1/v1/index.html", 100)
        for _chunk in iterator:
            break
        iterator.close()
        del iterator

    _no_resource_warning(_read_one_chunk)
    store.delete_object("artifacts/a1/v1/index.html")
    assert store.get_bytes("artifacts/a1/v1/index.html") is None


def test_open_stream_releases_the_object_when_closed_unread(store):
    store.put_bytes("artifacts/a1/v1/index.html", b"z" * 5000, _md5(b"z" * 5000))

    def _open_and_close() -> None:
        stream = store.open_stream("artifacts/a1/v1/index.html", chunk_size=100)
        assert stream is not None
        stream.close()
        del stream

    _no_resource_warning(_open_and_close)


def test_presign_follows_the_capability(store):
    store.put_bytes("artifacts/a1/v1/index.html", b"x", _md5(b"x"))

    if store.can_presign:
        url = store.presign_get("artifacts/a1/v1/index.html", 60)
        assert url.startswith(("http://", "https://"))
    else:
        with pytest.raises(PresignNotSupported):
            store.presign_get("artifacts/a1/v1/index.html", 60)


def test_iter_range_reads_only_the_requested_bytes(store):
    key = "artifacts/a1/assets/h/1"
    data = bytes(range(256)) * 40
    store.put_bytes(key, data, _md5(data))

    assert b"".join(store.iter_range(key, 0, 0, 4)) == data[:1]
    assert b"".join(store.iter_range(key, 100, 4195, 1000)) == data[100:4196]
    pieces = list(store.iter_range(key, 100, 4195, 1000))
    assert max(len(piece) for piece in pieces) <= 1000
    assert b"".join(store.iter_range(key, 10000, 50_000_000, 64)) == data[10000:]
    assert b"".join(store.iter_range(key, len(data) - 1, len(data) - 1)) == data[-1:]


def test_iter_range_past_the_end_is_empty_and_missing_raises(store):
    key = "artifacts/a1/assets/h/1"
    data = b"x" * 100
    store.put_bytes(key, data, _md5(data))

    assert b"".join(store.iter_range(key, 5000, 6000)) == b""
    with pytest.raises(KeyError):
        list(store.iter_range("artifacts/a1/assets/none/1", 0, 10))
