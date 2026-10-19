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

PAYLOADS = {
    "arm64": b"PK\x03\x04 stand-in for the Apple Silicon Agnes.app",
    "x86_64": b"PK\x03\x04 stand-in for the Intel Agnes.app",
    "lite": b"PK\x03\x04 stand-in for the light Agnes.app",
}
SHAS = {variant: hashlib.sha256(payload).hexdigest() for variant, payload in PAYLOADS.items()}
FILES = {variant: f"Agnes-macOS-{variant}.zip" for variant in PAYLOADS}
NAMES = {variant: f"Agnes-1.6.0-macOS-{variant}.zip" for variant in PAYLOADS}
LEGACY_NAME = "Agnes-1.6.0-macOS.zip"
ARCHITECTURES = {"arm64": ["arm64"], "x86_64": ["x86_64"], "lite": ["arm64", "x86_64"]}
DOWNLOAD = f"/desktop/macos/{SHAS['lite']}/{LEGACY_NAME}"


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


def _metadata(payloads: dict[str, bytes] = PAYLOADS) -> dict:
    return {
        "version": "1.6.0",
        "build_id": "2026.10.18765432109",
        "bundle_version": "18765.432109",
        "source_sha": "a" * 40,
        "min_macos": "14.0",
        "variants": {
            variant: {
                "file": FILES[variant],
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size": len(payload),
                "architectures": ARCHITECTURES[variant],
                "bundled_cli": variant != "lite",
            }
            for variant, payload in payloads.items()
        },
    }


def _bundle(directory, payloads: dict[str, bytes] = PAYLOADS, metadata: dict | None = None) -> None:
    for variant, payload in payloads.items():
        (directory / FILES[variant]).write_bytes(payload)
    (directory / "Agnes-macOS.json").write_text(json.dumps(metadata or _metadata(payloads)))


@pytest.fixture
def client(seeded_app):
    return seeded_app["client"]


@pytest.fixture
def headers(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


def test_a_signed_in_person_downloads_every_variant_and_the_legacy_name_serves_the_light_one(
    client, headers, dist, monkeypatch
):
    _switch(monkeypatch, True)
    _bundle(dist)

    latest = client.get("/api/desktop/macos/latest", headers=headers)
    assert latest.status_code == 200
    assert latest.headers["cache-control"] == "private, no-store"
    body = latest.json()
    assert body["available"] is True
    assert (body["sha256"], body["size"], body["filename"], body["download_path"]) == (
        SHAS["lite"],
        len(PAYLOADS["lite"]),
        LEGACY_NAME,
        DOWNLOAD,
    )
    assert [v["id"] for v in body["variants"]] == ["arm64", "x86_64", "lite"]
    assert {v["id"]: v["architectures"] for v in body["variants"]} == ARCHITECTURES
    assert {v["id"]: v["bundled_cli"] for v in body["variants"]} == {"arm64": True, "x86_64": True, "lite": False}

    for variant in body["variants"]:
        assert variant["download_path"] == f"/desktop/macos/{variant['sha256']}/{variant['filename']}"
        assert variant["filename"] == NAMES[variant["id"]]
        download = client.get(variant["download_path"], headers=headers)
        assert download.status_code == 200
        assert download.content == PAYLOADS[variant["id"]]
        assert download.headers["content-type"] == "application/zip"
        assert download.headers["content-disposition"].startswith("attachment;")
        assert download.headers["cache-control"] == "private, no-store"

    legacy = client.get(DOWNLOAD, headers=headers)
    assert legacy.status_code == 200
    assert legacy.content == PAYLOADS["lite"]
    assert LEGACY_NAME in legacy.headers["content-disposition"]


def test_only_an_exact_filename_and_digest_pair_of_this_build_is_served(client, headers, dist, monkeypatch):
    _switch(monkeypatch, True)
    _bundle(dist)

    refused = [
        f"/desktop/macos/{SHAS['arm64']}/{NAMES['x86_64']}",
        f"/desktop/macos/{SHAS['x86_64']}/{NAMES['arm64']}",
        f"/desktop/macos/{SHAS['arm64']}/{LEGACY_NAME}",
        f"/desktop/macos/{SHAS['lite']}/{NAMES['arm64']}",
        f"/desktop/macos/{'b' * 64}/{NAMES['arm64']}",
        f"/desktop/macos/{SHAS['arm64']}/Agnes-1.6.0-macOS-other.zip",
        f"/desktop/macos/{SHAS['arm64']}/Agnes-macOS-arm64.zip",
    ]
    for path in refused:
        response = client.get(path, headers=headers)
        assert (response.status_code, response.json()["detail"]) == (404, "desktop_app_build_not_found"), path


def test_metadata_that_is_not_exactly_three_valid_variants_is_unusable(client, headers, dist, monkeypatch):
    _switch(monkeypatch, True)

    def without(variant):
        metadata = _metadata()
        del metadata["variants"][variant]
        return metadata

    def altered(variant, **changes):
        metadata = _metadata()
        metadata["variants"][variant].update(changes)
        return metadata

    legacy_shape = _metadata()
    legacy_shape.pop("variants")
    legacy_shape.update(sha256=SHAS["lite"], size=len(PAYLOADS["lite"]), architectures=["arm64", "x86_64"])
    extra = _metadata()
    extra["variants"]["other"] = dict(extra["variants"]["lite"])
    bad_metadata = [
        without("arm64"),
        without("lite"),
        legacy_shape,
        extra,
        altered("arm64", file="../Agnes-macOS-arm64.zip"),
        altered("arm64", file=FILES["x86_64"]),
        altered("x86_64", architectures=["arm64"]),
        altered("lite", architectures=["arm64"]),
        altered("lite", bundled_cli=True),
        altered("arm64", bundled_cli=False),
        altered("arm64", sha256="A" * 64),
        altered("arm64", size=0),
        altered("arm64", size=len(PAYLOADS["arm64"]) + 1),
        altered("x86_64", size=True),
    ]
    for metadata in bad_metadata:
        for stale in dist.glob("*"):
            stale.unlink()
        _bundle(dist, metadata=metadata)
        latest = client.get("/api/desktop/macos/latest", headers=headers)
        assert latest.status_code == 200
        assert (latest.json()["available"], latest.json()["reason"]) == (False, "invalid_metadata"), metadata

    (dist / FILES["arm64"]).unlink()
    _bundle(dist, payloads={"x86_64": PAYLOADS["x86_64"], "lite": PAYLOADS["lite"]}, metadata=_metadata())
    missing_zip = client.get("/api/desktop/macos/latest", headers=headers)
    assert (missing_zip.json()["available"], missing_zip.json()["reason"]) == (False, "invalid_metadata")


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


def _saved(result, target):
    assert result.exit_code == 0, result.output
    assert len(list(target.iterdir())) == 1
    return next(target.iterdir())


def test_the_cli_saves_the_variant_for_this_mac_and_lite_on_request(client, seeded_app, dist, monkeypatch, tmp_path):
    from cli.commands import desktop
    from cli.main import app

    _switch(monkeypatch, True)
    _bundle(dist)
    _cli_against(monkeypatch, client, seeded_app["analyst_token"], tmp_path / "cli-config")

    cases = [
        ("arm64", [], "arm64"),
        ("x86_64", [], "x86_64"),
        ("arm64", ["--lite"], "lite"),
        ("x86_64", ["--lite"], "lite"),
    ]
    for host, flags, expected in cases:
        monkeypatch.setattr(desktop, "_host_architecture", lambda host=host: host)
        target = tmp_path / f"out-{host}-{expected}"
        target.mkdir()
        result = CliRunner().invoke(app, ["desktop", "download", "--to", str(target), "--json", *flags])
        saved = _saved(result, target)
        assert saved.name == NAMES[expected]
        assert saved.read_bytes() == PAYLOADS[expected]
        report = json.loads(result.stdout)
        assert (report["sha256"], report["variant"], report["version"]) == (SHAS[expected], expected, "1.6.0")


def test_a_translated_intel_cli_on_an_apple_silicon_mac_gets_the_apple_silicon_app(monkeypatch):
    from cli.commands import desktop

    monkeypatch.setattr(desktop.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(desktop, "_proc_translated", lambda: True)
    assert desktop._host_architecture() == "arm64"
    monkeypatch.setattr(desktop, "_proc_translated", lambda: False)
    assert desktop._host_architecture() == "x86_64"
    monkeypatch.setattr(desktop.platform, "machine", lambda: "arm64")
    assert desktop._host_architecture() == "arm64"
    monkeypatch.setattr(desktop.platform, "machine", lambda: "riscv64")
    assert desktop._host_architecture() is None


def test_an_older_server_is_used_as_is_and_a_malformed_variant_list_is_refused():
    from cli.commands import desktop

    old_server = {"available": True, "sha256": "c" * 64, "size": 5, "download_path": "/x"}
    assert desktop._select_variant(old_server, lite=False, architecture="arm64") == (old_server, None)
    assert desktop._select_variant(old_server, lite=True, architecture="arm64") == (old_server, None)

    entry = {
        "id": "arm64",
        "architectures": ["arm64"],
        "bundled_cli": True,
        "size": 5,
        "sha256": "c" * 64,
        "filename": NAMES["arm64"],
        "download_path": f"/desktop/macos/{'c' * 64}/{NAMES['arm64']}",
    }
    chosen, variant = desktop._select_variant({"variants": [entry]}, lite=False, architecture="arm64")
    assert (chosen, variant) == (entry, "arm64")
    for variants in ("arm64", [], [entry], [{**entry, "size": "5"}], [{**entry, "sha256": "short"}], [{"id": 3}], None):
        with pytest.raises(desktop._DownloadRefused):
            desktop._select_variant({"variants": variants}, lite=False, architecture="x86_64")
    with pytest.raises(desktop._DownloadRefused):
        desktop._select_variant({"variants": [entry]}, lite=False, architecture=None)


def test_a_checksum_mismatch_keeps_the_existing_file(client, seeded_app, dist, monkeypatch, tmp_path):
    from cli.commands import desktop
    from cli.main import app

    _switch(monkeypatch, True)
    _bundle(dist)
    (dist / FILES["arm64"]).write_bytes(bytes(reversed(PAYLOADS["arm64"])))
    monkeypatch.setattr(desktop, "_host_architecture", lambda: "arm64")
    _cli_against(monkeypatch, client, seeded_app["analyst_token"], tmp_path / "cli-config")
    destination = tmp_path / "Agnes.zip"
    destination.write_bytes(b"the copy already on this computer")

    result = CliRunner().invoke(app, ["desktop", "download", "--to", str(destination)])

    assert result.exit_code == 1
    assert destination.read_bytes() == b"the copy already on this computer"
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".Agnes")) == []
