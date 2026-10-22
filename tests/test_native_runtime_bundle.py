import hashlib
import importlib.util
import io
import json
import tarfile

import pytest

_SPEC = importlib.util.spec_from_file_location("native_bundle", "scripts/ops/agnes-native-runtime-bundle.py")
bundle = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bundle)


def fixture_bundle(tmp_path):
    tag = "agnes-chat-sandbox:native-" + "b" * 64
    config = {
        "architecture": "amd64",
        "os": "linux",
        "config": {"Env": ["MODE=expected"]},
        "rootfs": {"diff_ids": ["sha256:" + "c" * 64]},
    }
    raw = json.dumps(config).encode()
    archive_path = tmp_path / "sandbox.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        for name, content in [
            ("manifest.json", json.dumps([{"Config": "config.json", "RepoTags": [tag]}]).encode()),
            ("config.json", raw),
        ]:
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
    manifest = {
        "sandbox_tag": tag,
        "application_revision": "b" * 40,
        "platform": "linux/amd64",
        "sandbox_contract": "9",
        "sandbox_archive_bytes": archive_path.stat().st_size,
        "sandbox_archive_sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
        "sandbox_config_digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
    }
    (tmp_path / "release.json").write_text(json.dumps(manifest))
    return manifest, config, {"Config": {"Env": ["AGNES_COMMIT_SHA=" + "b" * 40]}}


def test_bundle_verifies_archive_and_loaded_execution_config(tmp_path):
    manifest, config, metadata = fixture_bundle(tmp_path)
    assert bundle.validate_bundle(tmp_path, metadata) == (manifest, config)
    with pytest.raises(ValueError, match="Requested sandbox tag"):
        bundle.validate_bundle(tmp_path, metadata, "agnes-chat-sandbox:custom")
    loaded = {
        "Id": manifest["sandbox_config_digest"],
        "Architecture": "amd64",
        "Os": "linux",
        "Config": config["config"],
        "RootFS": {"Layers": config["rootfs"]["diff_ids"]},
    }
    loaded["Config"] = dict(config["config"], Hostname="", AttachStdin=False, Volumes=None)
    bundle.verify_loaded(loaded, config, manifest["sandbox_config_digest"])
    with pytest.raises(ValueError, match="Loaded sandbox"):
        bundle.verify_loaded(loaded, config, "sha256:" + "d" * 64)
    loaded["Config"] = {"Env": ["MODE=unexpected"]}
    with pytest.raises(ValueError, match="Loaded sandbox"):
        bundle.verify_loaded(loaded, config, manifest["sandbox_config_digest"])


def test_containerd_manifest_identity_requires_verified_saved_config(tmp_path):
    manifest, config, _ = fixture_bundle(tmp_path)
    raw = json.dumps(config).encode()
    config_path = "blobs/sha256/" + manifest["sandbox_config_digest"].split(":", 1)[1]
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as output:
        for name, content in [
            (config_path, raw),
            ("manifest.json", json.dumps([{"Config": config_path, "RepoTags": [manifest["sandbox_tag"]]}]).encode()),
        ]:
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            output.addfile(entry, io.BytesIO(content))
    archive.seek(0)
    assert bundle.saved_config_digest(archive, manifest["sandbox_tag"]) == manifest["sandbox_config_digest"]
    archive.seek(0)
    with pytest.raises(ValueError, match="Saved sandbox"):
        bundle.saved_config_digest(archive, "agnes-chat-sandbox:wrong")
    loaded = {
        "Id": "sha256:" + "a" * 64,
        "Architecture": "amd64",
        "Os": "linux",
        "Config": config["config"],
        "RootFS": {"Layers": config["rootfs"]["diff_ids"]},
    }
    bundle.verify_loaded(
        loaded, config, manifest["sandbox_config_digest"], saved_digest=manifest["sandbox_config_digest"]
    )
    with pytest.raises(ValueError, match="Loaded sandbox"):
        bundle.verify_loaded(loaded, config, manifest["sandbox_config_digest"], saved_digest="sha256:" + "d" * 64)


@pytest.mark.parametrize("corruption", ["archive", "revision"])
def test_bundle_refuses_corrupt_archive_or_wrong_app(tmp_path, corruption):
    _, _, metadata = fixture_bundle(tmp_path)
    if corruption == "archive":
        with (tmp_path / "sandbox.tar.gz").open("ab") as stream:
            stream.write(b"corrupt")
    else:
        metadata["Config"]["Env"] = ["AGNES_COMMIT_SHA=" + "c" * 40]
    with pytest.raises(ValueError):
        bundle.validate_bundle(tmp_path, metadata)
