from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from src.artifacts.store_local import InvalidObjectKey, LocalDiskObjectStore


def _md5(data: bytes) -> str:
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


@pytest.fixture
def store(tmp_path) -> LocalDiskObjectStore:
    return LocalDiskObjectStore(tmp_path / "root", prefix="agnes/artifacts")


def test_keys_map_to_files_under_root_and_prefix(store, tmp_path):
    store.put_bytes("artifacts/a1/v1/index.html", b"hi", _md5(b"hi"))

    assert (tmp_path / "root" / "agnes" / "artifacts" / "artifacts" / "a1" / "v1" / "index.html").read_bytes() == b"hi"
    assert store.can_presign is False


@pytest.mark.parametrize(
    "key",
    ["../escape", "artifacts/../../escape", "/etc/passwd", "artifacts/./x", "artifacts/.hidden", "a\x00b", "a\\b", ""],
)
def test_rejects_keys_that_could_leave_the_root(store, key):
    with pytest.raises(InvalidObjectKey):
        store.put_bytes(key, b"x", _md5(b"x"))
    with pytest.raises(InvalidObjectKey):
        store.get_bytes(key)


def test_rejects_a_symlink_that_escapes_the_root(store, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret")
    base = tmp_path / "root" / "agnes" / "artifacts" / "artifacts"
    base.mkdir(parents=True)
    os.symlink(outside, base / "link")

    with pytest.raises(InvalidObjectKey):
        store.get_bytes("artifacts/link/secret.txt")
    with pytest.raises(InvalidObjectKey):
        store.put_bytes("artifacts/link/new.txt", b"x", _md5(b"x"))
    assert not (outside / "new.txt").exists()
    assert list(store.list_keys("artifacts/")) == []


def test_a_failed_write_keeps_the_old_object_and_leaves_no_temp_file(store, monkeypatch):
    store.put_bytes("artifacts/a1/v1/index.html", b"old", _md5(b"old"))

    def _boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr("src.artifacts.store_local.os.replace", _boom)
    with pytest.raises(OSError):
        store.put_bytes("artifacts/a1/v1/index.html", b"new", _md5(b"new"))
    monkeypatch.undo()

    assert store.get_bytes("artifacts/a1/v1/index.html") == b"old"
    folder = store.root / "agnes" / "artifacts" / "artifacts" / "a1" / "v1"
    assert sorted(p.name for p in folder.iterdir() if p.name.endswith(".part")) == []


def test_temp_and_metadata_files_are_never_listed(store):
    store.put_bytes("artifacts/a1/v1/index.html", b"x", _md5(b"x"))
    folder = store.root / "agnes" / "artifacts" / "artifacts" / "a1" / "v1"
    (folder / ".index.html.abc.part").write_bytes(b"partial")

    assert list(store.list_keys("")) == ["artifacts/a1/v1/index.html"]


def test_head_md5_recomputes_when_the_blob_changed_behind_its_stamp(store):
    store.put_bytes("artifacts/a1/v1/index.html", b"x", _md5(b"x"))
    path = store.root / "agnes" / "artifacts" / "artifacts" / "a1" / "v1" / "index.html"
    path.write_bytes(b"changed out of band")

    assert store.head_md5("artifacts/a1/v1/index.html") == _md5(b"changed out of band")


def test_list_keys_with_a_partial_segment_prefix(store):
    for key in ("artifacts/abc/v1/x", "artifacts/abd/v1/x", "artifacts/b/v1/x"):
        store.put_bytes(key, b"x", _md5(b"x"))

    assert list(store.list_keys("artifacts/ab")) == ["artifacts/abc/v1/x", "artifacts/abd/v1/x"]
    assert list(store.list_keys("artifacts/missing/")) == []


def test_a_key_that_names_a_directory_is_missing(store):
    store.put_bytes("artifacts/a1/v1/index.html", b"x", _md5(b"x"))

    assert store.get_bytes("artifacts/a1") is None
    assert store.head_md5("artifacts/a1") is None
    assert store.last_modified("artifacts/a1") is None


def test_registry_builds_a_local_store(tmp_path, monkeypatch):
    from src.artifacts import store as artifacts_store

    root = tmp_path / "blobs"
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"backend": "local", "root": str(root), "prefix": "agnes/artifacts"},
    )
    artifacts_store.reset_artifacts_object_store_cache()
    try:
        snapshot, _ = artifacts_store.resolve_store()
        built = artifacts_store.artifacts_object_store()
    finally:
        artifacts_store.reset_artifacts_object_store_cache()

    assert snapshot.credentials.source == "none"
    assert isinstance(built, LocalDiskObjectStore)
    assert root.is_dir()
    assert built.root == root.resolve()


def test_registry_refuses_a_root_that_is_a_file(tmp_path):
    from src.artifacts.store import BACKENDS, ArtifactsStoreUnavailable

    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(ArtifactsStoreUnavailable):
        BACKENDS["local"].validate({"backend": "local", "root": str(blocker), "prefix": "p"})
    with pytest.raises(ArtifactsStoreUnavailable):
        BACKENDS["local"].validate({"backend": "local", "root": "", "prefix": "p"})


def test_registry_reports_a_root_it_cannot_create_as_unavailable(tmp_path, monkeypatch):
    from src.artifacts import store as artifacts_store
    from src.artifacts.store_probe import probe_store

    blocker = tmp_path / "file"
    blocker.write_text("x")
    root = blocker / "blobs"
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"backend": "local", "root": str(root), "prefix": "p"},
    )
    artifacts_store.reset_artifacts_object_store_cache()
    try:
        with pytest.raises(artifacts_store.ArtifactsStoreUnavailable, match="artifacts.object_store.root"):
            artifacts_store.artifacts_object_store()
        probed = probe_store()
    finally:
        artifacts_store.reset_artifacts_object_store_cache()

    assert probed["error"] == "misconfigured"
    assert probed["error_class"] == "ArtifactsStoreUnavailable"


def test_local_config_needs_no_bucket_and_defaults_under_data_dir(tmp_path, monkeypatch):
    from app import instance_config as ic

    monkeypatch.delenv("AGNES_ARTIFACTS_OBJECT_STORE_BUCKET", raising=False)
    monkeypatch.delenv("AGNES_ARTIFACTS_OBJECT_STORE_PREFIX", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        ic, "get_value", lambda *k, default=None: "local" if k == ("artifacts", "object_store", "backend") else default
    )

    assert ic.artifacts_object_store_config() == {
        "backend": "local",
        "root": str(Path(tmp_path) / "artifacts-store"),
        "prefix": "agnes/artifacts",
    }


def test_local_config_reads_the_root_per_call(tmp_path, monkeypatch):
    from app import instance_config as ic

    values = {("artifacts", "object_store", "backend"): "local", ("artifacts", "object_store", "root"): "/srv/a"}
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: values.get(k, default))
    assert ic.artifacts_object_store_config()["root"] == "/srv/a"
    values[("artifacts", "object_store", "root")] = "/srv/b"
    assert ic.artifacts_object_store_config()["root"] == "/srv/b"


def test_sweep_stale_parts_removes_only_old_hidden_part_files(tmp_path):
    import os
    import time

    store = LocalDiskObjectStore(tmp_path / "s", prefix="p")
    store.put_bytes("artifacts/a/v1/index.html", b"x", "m")
    directory = store.root / "p" / "artifacts" / "a" / "v1"
    stale = directory / ".index.html.deadbeef.part"
    fresh = directory / ".index.html.cafef00d.part"
    stale.write_bytes(b"half")
    fresh.write_bytes(b"half")
    past = time.time() - 10_000
    os.utime(stale, (past, past))

    assert store.sweep_stale_parts(3600) == 1
    assert not stale.exists()
    assert fresh.exists()
    assert store.get_bytes("artifacts/a/v1/index.html") == b"x"


def test_the_main_host_answers_a_typed_503_for_a_root_it_cannot_create(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import artifacts
    from app.auth.dependencies import get_current_user
    from src.artifacts import store as artifacts_store

    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"backend": "local", "root": str(blocker / "blobs"), "prefix": "p"},
    )
    for factory in ("artifacts_repo", "artifact_comments_repo", "design_systems_repo"):
        monkeypatch.setattr(f"src.repositories.{factory}", lambda: object())
    app = FastAPI()
    app.include_router(artifacts.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": "someone"}
    artifacts_store.reset_artifacts_object_store_cache()
    try:
        response = TestClient(app).get("/api/artifacts/tags")
    finally:
        artifacts_store.reset_artifacts_object_store_cache()

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["error"] == "storage_unavailable"
