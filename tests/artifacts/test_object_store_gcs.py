import os
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app import startup_guards as sg
from app.instance_config import effective_download_mode
from src.artifacts import store as store_module
from src.artifacts import store_probe
from src.artifacts.store_gcs import GcsObjectStore
from tests.artifacts.gcs_fake import FakeClient
from src.object_store import PresignNotSupported


@pytest.fixture
def client():
    return FakeClient()


@pytest.fixture
def store(client):
    return GcsObjectStore(bucket="b", prefix="agnes/artifacts", client=client)


def test_bytes_round_trip_and_prefix_layout(store, client):
    store.put_bytes("a/1.html", b"hello", "abc")
    assert "agnes/artifacts/a/1.html" in client.objects
    assert store.get_bytes("a/1.html") == b"hello"
    assert store.head_md5("a/1.html") == "abc"


def test_put_file_stamps_md5(store, tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"data")
    store.put_file(path, "x/f.bin", "md5value")
    assert store.get_bytes("x/f.bin") == b"data"
    assert store.head_md5("x/f.bin") == "md5value"


def test_missing_object_semantics(store):
    assert store.get_bytes("nope") is None
    assert store.head_md5("nope") is None
    assert store.open_stream("nope") is None
    assert store.last_modified("nope") is None
    with pytest.raises(KeyError):
        next(store.iter_bytes("nope"))
    store.delete_object("nope")


def test_delete_removes_object(store):
    store.put_bytes("k", b"1", "m")
    store.delete_object("k")
    assert store.get_bytes("k") is None


def test_list_keys_strips_prefix_and_isolates_prefixes(client):
    one = GcsObjectStore(bucket="b", prefix="one", client=client)
    two = GcsObjectStore(bucket="b", prefix="two", client=client)
    one.put_bytes("a/x", b"1", "m")
    one.put_bytes("b/y", b"1", "m")
    two.put_bytes("a/x", b"2", "m")
    assert sorted(one.list_keys("")) == ["a/x", "b/y"]
    assert list(one.list_keys("a/")) == ["a/x"]
    assert list(two.list_keys("")) == ["a/x"]
    assert one.get_bytes("a/x") == b"1"


def test_an_empty_listing_prefix_stays_inside_the_store_prefix(client):
    one = GcsObjectStore(bucket="b", prefix="one", client=client)
    neighbour = GcsObjectStore(bucket="b", prefix="one-other", client=client)
    one.put_bytes("a/x", b"1", "m")
    neighbour.put_bytes("file", b"2", "m")
    assert list(one.list_keys("")) == ["a/x"]
    assert list(neighbour.list_keys("")) == ["file"]


def test_a_prefix_with_repeated_slashes_lists_keys_relative_to_it(client):
    store = GcsObjectStore(bucket="b", prefix="/one//two/", client=client)
    store.put_bytes("_probe/abc", b"1", "m")
    assert store.prefix == "one/two"
    assert list(store.list_keys("")) == ["_probe/abc"]
    assert list(store.list_keys("_probe/")) == ["_probe/abc"]


def test_stream_is_chunked_and_closes_reader(store, client):
    store.put_bytes("big", b"x" * 100, "m")
    chunks = list(store.open_stream("big", chunk_size=30))
    assert [len(c) for c in chunks] == [30, 30, 30, 10]
    assert client.readers[-1].closed


def test_iter_bytes_closes_on_early_break(store, client):
    store.put_bytes("big", b"x" * 100, "m")
    stream = store.iter_bytes("big", chunk_size=10)
    next(stream)
    stream.close()
    assert client.readers[-1].closed
    assert client.readers[-1].reads == 1


def test_last_modified_is_tz_aware_utc(store, client):
    store.put_bytes("k", b"1", "m")
    name = "agnes/artifacts/k"
    data, metadata, _ = client.objects[name]
    client.objects[name] = (data, metadata, datetime(2026, 1, 1, 12, 0))
    assert store.last_modified("k") == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    client.objects[name] = (data, metadata, datetime(2026, 1, 1, 14, 0, tzinfo=timezone(timedelta(hours=2))))
    assert store.last_modified("k") == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def test_cannot_presign_and_downloads_stream(store, monkeypatch):
    assert store.can_presign is False
    with pytest.raises(PresignNotSupported):
        store.presign_get("k")
    monkeypatch.setattr("app.instance_config.get_value", lambda *a, **k: "redirect")
    assert effective_download_mode(store) == "stream"


def test_identity_from_credentials(store):
    assert store.identity == "agnes-vm@proj.iam.gserviceaccount.com"
    store._client._credentials.service_account_email = "default"
    assert store.identity is None


GCS_CFG = {"backend": "gcs", "bucket": "pubs", "endpoint_url": None, "prefix": "agnes/artifacts", "region": None}


@pytest.fixture
def gcs_config(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: dict(GCS_CFG))
    store_module.reset_artifacts_object_store_cache()
    store_probe.reset_probe_cache()
    yield
    store_module.reset_artifacts_object_store_cache()
    store_probe.reset_probe_cache()


def test_registry_selects_gcs_with_adc_label(gcs_config):
    snapshot, backend = store_module.resolve_store()
    assert snapshot.backend == "gcs"
    assert snapshot.credentials.source == "adc"
    assert snapshot.credentials.access_key is None
    built = backend.build(dict(snapshot.settings), snapshot.credentials)
    assert isinstance(built, GcsObjectStore)
    assert built._client is None
    assert built.prefix == "agnes/artifacts"


def test_build_refuses_without_library(gcs_config, monkeypatch):
    monkeypatch.setattr("src.artifacts.store_gcs.gcs_library_available", lambda: False)
    snapshot, backend = store_module.resolve_store()
    with pytest.raises(store_module.ArtifactsStoreUnavailable, match="google-cloud-storage"):
        backend.build(dict(snapshot.settings), snapshot.credentials)


def test_gcs_requires_bucket(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: None)
    with pytest.raises(store_module.ArtifactsStoreUnavailable):
        store_module.resolve_store()
    with pytest.raises(store_module.ArtifactsStoreUnavailable):
        store_module.BACKENDS["gcs"].validate({"bucket": ""})


def _guard_env(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: dict(GCS_CFG))
    monkeypatch.setattr(sg, "_use_pg", lambda: True)


def test_startup_guard_gcs_needs_library_not_boto3(monkeypatch):
    _guard_env(monkeypatch)
    monkeypatch.setattr("src.object_store.boto3", None)
    sg.validate_artifacts()


def test_startup_guard_gcs_refuses_without_library(monkeypatch):
    _guard_env(monkeypatch)
    monkeypatch.setattr("src.artifacts.store_gcs.gcs_library_available", lambda: False)
    with pytest.raises(sg.DeploymentConfigError, match="google-cloud-storage"):
        sg.validate_artifacts()


def test_probe_reports_effective_identity(gcs_config, client):
    gcs = GcsObjectStore(bucket="pubs", prefix="p", client=client)
    result = store_probe.probe_store(lambda settings, creds: gcs)
    assert result["ok"] is True
    assert result["backend"] == "gcs"
    assert result["credential_source"] == "adc:agnes-vm@proj.iam.gserviceaccount.com"


def test_probe_falls_back_to_adc_label(gcs_config, client):
    client._credentials.service_account_email = "default"
    gcs = GcsObjectStore(bucket="pubs", prefix="p", client=client)
    result = store_probe.probe_store(lambda settings, creds: gcs)
    assert result["credential_source"] == "adc"


def gcs_store_factory(bucket: str, prefix: str):
    return GcsObjectStore(bucket=bucket, prefix=prefix)


@pytest.mark.skipif(not os.environ.get("AGNES_TEST_GCS_BUCKET"), reason="AGNES_TEST_GCS_BUCKET not set")
def test_real_gcs_round_trip():
    prefix = f"agnes-test/{uuid.uuid4().hex}"
    real = gcs_store_factory(os.environ["AGNES_TEST_GCS_BUCKET"], prefix)
    try:
        real.put_bytes("a/b.txt", b"payload", "md5x")
        assert real.get_bytes("a/b.txt") == b"payload"
        assert real.head_md5("a/b.txt") == "md5x"
        assert b"".join(real.open_stream("a/b.txt")) == b"payload"
        assert list(real.list_keys("")) == ["a/b.txt"]
        assert real.last_modified("a/b.txt").tzinfo is not None
        assert real.get_bytes("missing") is None
    finally:
        real.delete_object("a/b.txt")
    assert real.head_md5("a/b.txt") is None


def test_blob_deleted_after_the_existence_check_surfaces_as_key_error(store, client):
    store.put_bytes("gone", b"x", "m")
    stream = store.iter_bytes("gone")
    del client.objects["agnes/artifacts/gone"]
    with pytest.raises(KeyError):
        next(stream)


def test_timeout_reaches_the_reader(client):
    timed = GcsObjectStore(bucket="b", prefix="p", client=client, timeout_s=7.0)
    timed.put_bytes("k", b"abc", "m")
    assert b"".join(timed.open_stream("k")) == b"abc"
    assert client.open_kwargs[-1].get("timeout") == 7.0


def test_gcs_validate_warns_once_for_ignored_settings(caplog):
    store_module._GCS_IGNORED_WARNED.clear()
    with caplog.at_level("WARNING"):
        store_module.BACKENDS["gcs"].validate({"bucket": "b", "endpoint_url": "http://x", "region": "r"})
        store_module.BACKENDS["gcs"].validate({"bucket": "b", "endpoint_url": "http://x", "region": "r"})
    assert len([r for r in caplog.records if "ignored" in r.getMessage()]) == 1
    caplog.clear()
    store_module._GCS_IGNORED_WARNED.clear()
    with caplog.at_level("WARNING"):
        store_module.BACKENDS["gcs"].validate({"bucket": "b"})
    assert not caplog.records
