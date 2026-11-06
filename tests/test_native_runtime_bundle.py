import base64
import csv
import hashlib
import importlib.util
import io
import json
import os
import shutil
import tarfile
import zipfile
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location("native_bundle", "scripts/ops/agnes-native-runtime-bundle.py")
bundle = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bundle)


def fixture_bundle(tmp_path, *, contract="10", cli_label_sha=None):
    tag = "agnes-chat-sandbox:native-" + "b" * 64
    config = {
        "architecture": "amd64",
        "os": "linux",
        "config": {"Env": ["MODE=expected"]},
        "rootfs": {"diff_ids": ["sha256:" + "c" * 64]},
    }
    cli_artifact = {
        "filename": "agnes_the_ai_analyst-2026.45.0-py3-none-any.whl",
        "version": "2026.45.0",
        "sha256": "a" * 64,
    }
    if contract == "11":
        config["config"]["Labels"] = {
            "agnes.chat-sandbox.contract": contract,
            **{"agnes.cli-wheel." + key: value for key, value in cli_artifact.items()},
        }
        if cli_label_sha is not None:
            config["config"]["Labels"]["agnes.cli-wheel.sha256"] = cli_label_sha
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
        "sandbox_contract": contract,
        "sandbox_archive_bytes": archive_path.stat().st_size,
        "sandbox_archive_sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
        "sandbox_config_digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
    }
    if contract == "11":
        manifest["cli_artifact"] = cli_artifact
    (tmp_path / "release.json").write_text(json.dumps(manifest))
    return manifest, config, {"Config": {"Env": ["AGNES_COMMIT_SHA=" + "b" * 40]}}


@pytest.mark.parametrize("contract", ["9", "10"])
def test_bundle_verifies_archive_and_loaded_execution_config(tmp_path, contract):
    manifest, config, metadata = fixture_bundle(tmp_path, contract=contract)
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


@pytest.mark.parametrize("change", ["match", "manifest_missing", "manifest_hash", "archive_label"])
def test_bundle_contract11_binds_wheel_identity_to_archived_configuration(tmp_path, change):
    manifest, config, metadata = fixture_bundle(
        tmp_path, contract="11", cli_label_sha="b" * 64 if change == "archive_label" else None
    )
    if change == "manifest_missing":
        manifest.pop("cli_artifact")
    elif change == "manifest_hash":
        manifest["cli_artifact"]["sha256"] = "c" * 64
    (tmp_path / "release.json").write_text(json.dumps(manifest))
    if change == "match":
        assert bundle.validate_bundle(tmp_path, metadata) == (manifest, config)
    else:
        with pytest.raises(ValueError, match="CLI identity"):
            bundle.validate_bundle(tmp_path, metadata)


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


def _cli_artifacts():
    spec = importlib.util.spec_from_file_location(
        "sandbox_cli_artifact", "app/initial_workspace_default/docker-sandbox/cli_artifact.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cli_build_input_selects_exact_wheel_and_changes_with_same_version_bytes(tmp_path):
    module = _cli_artifacts()
    source = tmp_path / "dist"
    source.mkdir()
    target = tmp_path / "input"
    context = tmp_path / "context"
    context.mkdir()
    shutil.copyfile(module.__file__, context / "cli_artifact.py")
    spec = importlib.util.spec_from_file_location("native_release", "scripts/ci/build_native_runtime_release.py")
    release = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(release)
    assert module.prepare(source, target) is None
    assert release.prepare_cli_artifact(context, source) is None
    wheel = source / "agnes_the_ai_analyst-2026.45.0-py3-none-any.whl"
    for body in ("first", "same-version-different-bytes"):
        with zipfile.ZipFile(wheel, "w") as output:
            output.writestr(
                "agnes_the_ai_analyst-2026.45.0.dist-info/METADATA",
                "Name: agnes-the-ai-analyst\nVersion: 2026.45.0\n",
            )
            output.writestr("cli/main.py", body)
        value = module.prepare(source, target)
        assert value == {
            "filename": wheel.name,
            "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
            "version": "2026.45.0",
        }
        assert (target / wheel.name).read_bytes() == wheel.read_bytes()
        assert json.loads((target / "artifact.json").read_text()) == value
        assert release.prepare_cli_artifact(context, source) == value
        assert (context / "cli-wheel" / wheel.name).read_bytes() == wheel.read_bytes()


@pytest.mark.parametrize(
    "change",
    [
        "none",
        "expected_hash",
        "module",
        "record",
        "marker",
        "entrypoint",
        "shadow",
        "marker_parent",
        "owner",
        "symlink",
        "unhashed",
        "configuration",
        "interpreter",
        "writable_prefix",
        "writable_after_verification",
    ],
)
def test_cli_installed_identity_verifies_package_content_and_falls_back(tmp_path, monkeypatch, change):
    module = _cli_artifacts()
    prefix = tmp_path / "prefix"
    layout = module.prefix_layout(prefix)
    scripts = Path(layout["scripts"])
    purelib = Path(layout["purelib"])
    scripts.mkdir(parents=True)
    purelib.mkdir(parents=True)
    (prefix / "pyvenv.cfg").write_text("include-system-site-packages = true\n")
    interpreter = scripts / "python"
    interpreter.write_bytes(b"controlled interpreter identity")
    interpreter.chmod(0o755)
    monkeypatch.setattr(module.sys, "executable", str(interpreter))
    files = {
        "cli/__init__.py": b"raise RuntimeError('package must not be imported')\n",
        "cli/main.py": b"def main(): pass\n",
        "app/__init__.py": b"",
        "agnes_the_ai_analyst-2026.45.0.dist-info/METADATA": b"Name: agnes-the-ai-analyst\nVersion: 2026.45.0\n",
        "agnes_the_ai_analyst-2026.45.0.dist-info/entry_points.txt": b"[console_scripts]\nagnes = cli.main:main\n",
    }
    for name, data in files.items():
        path = purelib / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    executable = scripts / "agnes"
    executable.write_bytes(b"#!/usr/bin/env python3\nfrom cli.main import main\nmain()\n")
    executable.chmod(0o755)
    record = purelib / "agnes_the_ai_analyst-2026.45.0.dist-info/RECORD"
    with record.open("w", newline="") as output:
        writer = csv.writer(output)
        for name, data in files.items():
            writer.writerow(
                [
                    name,
                    "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("="),
                    len(data),
                ]
            )
        data = executable.read_bytes()
        writer.writerow(
            [
                os.path.relpath(executable, purelib),
                "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("="),
                len(data),
            ]
        )
        writer.writerow([str(record.relative_to(purelib)), "", ""])
    monkeypatch.setattr(module.sys, "prefix", str(prefix))
    monkeypatch.setattr(module.sysconfig, "get_path", lambda name: str(scripts if name == "scripts" else purelib))
    monkeypatch.syspath_prepend(str(purelib))
    monkeypatch.setenv("PATH", str(scripts))
    artifact = {
        "filename": "agnes_the_ai_analyst-2026.45.0-py3-none-any.whl",
        "sha256": "a" * 64,
        "version": "2026.45.0",
    }
    if change == "unhashed":
        body = list(csv.reader(record.read_text().splitlines()))
        body[0][1] = ""
        with record.open("w", newline="") as output:
            csv.writer(output).writerows(body)
    identity = module.installation_record(artifact)
    marker = tmp_path / "installed.json"
    marker.write_text(json.dumps(identity))
    marker.chmod(0o444)
    expected = artifact["sha256"]
    if change == "expected_hash":
        expected = "b" * 64
    elif change == "module":
        (purelib / "cli/main.py").write_text("changed same-version module")
    elif change == "record":
        record.write_text("changed record")
    elif change == "marker":
        marker.chmod(0o666)
    elif change == "entrypoint":
        executable.write_text("different wrapper")
    elif change == "shadow":
        shadow = tmp_path / "shadow"
        shadow.mkdir()
        (shadow / "cli.py").write_text("raise RuntimeError('must not run')")
        monkeypatch.syspath_prepend(str(shadow))
    elif change == "marker_parent":
        marker.parent.chmod(0o777)
    elif change == "symlink":
        path = purelib / "cli/main.py"
        path.unlink()
        target = purelib / "same-content.py"
        target.write_bytes(files["cli/main.py"])
        path.symlink_to(target)
    elif change == "configuration":
        (prefix / "pyvenv.cfg").write_text("include-system-site-packages = false\n")
    elif change == "interpreter":
        (scripts / "python").write_bytes(b"different interpreter")
    elif change == "writable_prefix":
        purelib.chmod(0o777)
    elif change == "writable_after_verification":
        assert module.verify_installed(expected, marker=marker, owner=os.getuid(), prefix=prefix) is True
        (purelib / "cli").chmod(0o777)
    assert module.verify_installed(expected, marker=marker, owner=os.getuid() + (change == "owner"), prefix=prefix) is (
        change == "none"
    )
