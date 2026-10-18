from __future__ import annotations

import hashlib
import json

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from app import instance_config
from app.api import desktop_artifacts
from app.secrets import _state_dir

ZIP_BYTES = b"PK\x03\x04 a stand-in for the packaged Agnes.app"
SHA = hashlib.sha256(ZIP_BYTES).hexdigest()
DOWNLOAD = f"/desktop/macos/{SHA}/Agnes-1.6.0-macOS.zip"


def _switch(monkeypatch, on: bool) -> None:
    monkeypatch.setattr(instance_config, "_instance_config", None)
    monkeypatch.setattr(instance_config, "_overlay_cache_fingerprint", None)
    overlay_path = _state_dir() / "instance.yaml"
    overlay_path.parent.mkdir(parents=True, exist_ok=True)
    overlay = (yaml.safe_load(overlay_path.read_text()) if overlay_path.exists() else None) or {}
    overlay.setdefault("features", {})["desktop_app_download"] = on
    overlay_path.write_text(yaml.safe_dump(overlay))


@pytest.fixture
def dist(tmp_path, monkeypatch):
    directory = tmp_path / "desktop-dist"
    directory.mkdir()
    monkeypatch.setattr(desktop_artifacts, "_dist_dir", lambda: directory)
    return directory


def _bundle(directory, payload: bytes = ZIP_BYTES, sha256: str = SHA) -> None:
    (directory / "Agnes-macOS.zip").write_bytes(payload)
    metadata = {
        "version": "1.6.0",
        "build_id": "2026.10.18765432109",
        "bundle_version": "18765.432109",
        "source_sha": "a" * 40,
        "sha256": sha256,
        "size": len(payload),
        "architectures": ["arm64", "x86_64"],
        "min_macos": "14.0",
    }
    (directory / "Agnes-macOS.json").write_text(json.dumps(metadata))


@pytest.fixture
def client(seeded_app):
    return seeded_app["client"]


@pytest.fixture
def headers(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


def test_a_signed_in_person_downloads_the_bundled_build(client, headers, dist, monkeypatch):
    _switch(monkeypatch, True)
    _bundle(dist)

    latest = client.get("/api/desktop/macos/latest", headers=headers)
    assert latest.status_code == 200
    assert latest.headers["cache-control"] == "private, no-store"
    body = latest.json()
    assert body["available"] is True
    assert (body["sha256"], body["size"], body["download_path"]) == (SHA, len(ZIP_BYTES), DOWNLOAD)
    assert body["architectures"] == ["arm64", "x86_64"]

    download = client.get(body["download_path"], headers=headers)
    assert download.status_code == 200
    assert download.content == ZIP_BYTES
    assert download.headers["content-type"] == "application/zip"
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["cache-control"] == "private, no-store"


def test_the_switch_off_and_a_missing_credential_are_refused(client, headers, dist, monkeypatch):
    _bundle(dist)
    for path in ("/api/desktop/macos/latest", DOWNLOAD):
        anonymous = client.get(path)
        assert anonymous.status_code == 401
        assert anonymous.headers["cache-control"] == "private, no-store"

    _switch(monkeypatch, False)
    for path in ("/api/desktop/macos/latest", DOWNLOAD):
        refused = client.get(path, headers=headers)
        assert (refused.status_code, refused.json()["detail"]) == (404, "desktop_app_download_disabled")
        assert refused.headers["cache-control"] == "private, no-store"


def test_an_image_without_the_app_reports_it_unavailable(client, headers, dist, monkeypatch):
    _switch(monkeypatch, True)

    latest = client.get("/api/desktop/macos/latest", headers=headers)
    assert latest.status_code == 200
    assert (latest.json()["available"], latest.json()["reason"]) == (False, "not_bundled")
    download = client.get(DOWNLOAD, headers=headers)
    assert (download.status_code, download.json()["detail"]) == (404, "desktop_app_unavailable")


def test_another_builds_digest_is_never_served(client, headers, dist, monkeypatch):
    _switch(monkeypatch, True)
    _bundle(dist)

    other = client.get(f"/desktop/macos/{'b' * 64}/Agnes-1.6.0-macOS.zip", headers=headers)
    assert (other.status_code, other.json()["detail"]) == (404, "desktop_app_build_not_found")


def _cli_against(monkeypatch, client, token: str, config_dir) -> None:
    import cli.client

    def forward(request: httpx.Request) -> httpx.Response:
        upstream = client.request(
            request.method, request.url.raw_path.decode(), headers=dict(request.headers), content=request.read()
        )
        headers = [(k, v) for k, v in upstream.headers.items() if k not in ("content-encoding", "content-length")]
        return httpx.Response(upstream.status_code, headers=headers, content=upstream.content)

    real_init = httpx.Client.__init__

    def init_with_app_transport(self, *args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(forward)
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", init_with_app_transport)
    monkeypatch.setattr(cli.client, "_SHARED_CLIENT", None)
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("AGNES_SERVER", "http://testserver")
    monkeypatch.setenv("AGNES_TOKEN", token)
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")


def test_the_cli_saves_a_verified_download(client, seeded_app, dist, monkeypatch, tmp_path):
    from cli.main import app

    _switch(monkeypatch, True)
    _bundle(dist)
    _cli_against(monkeypatch, client, seeded_app["analyst_token"], tmp_path / "cli-config")
    target = tmp_path / "out"
    target.mkdir()

    result = CliRunner().invoke(app, ["desktop", "download", "--to", str(target), "--json"])

    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert (report["sha256"], report["version"]) == (SHA, "1.6.0")
    assert (target / "Agnes-1.6.0-macOS.zip").read_bytes() == ZIP_BYTES
    assert sorted(p.name for p in target.iterdir()) == ["Agnes-1.6.0-macOS.zip"]


def test_a_checksum_mismatch_keeps_the_existing_file(client, seeded_app, dist, monkeypatch, tmp_path):
    from cli.main import app

    _switch(monkeypatch, True)
    _bundle(dist, payload=bytes(reversed(ZIP_BYTES)), sha256=SHA)
    _cli_against(monkeypatch, client, seeded_app["analyst_token"], tmp_path / "cli-config")
    destination = tmp_path / "Agnes.zip"
    destination.write_bytes(b"the copy already on this computer")

    result = CliRunner().invoke(app, ["desktop", "download", "--to", str(destination)])

    assert result.exit_code == 1
    assert destination.read_bytes() == b"the copy already on this computer"
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".Agnes")) == []
