from __future__ import annotations

import os
from unittest.mock import patch

import pytest
import yaml

from app import instance_config as ic
from app.switches import switch_value


@pytest.fixture(autouse=True)
def _fresh_config(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("STATE_DIR", raising=False)
    ic.reset_cache()
    yield
    ic.reset_cache()


def _overlay(tmp_path, data, mode=0o600):
    path = tmp_path / "state" / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.dump(data))
    os.chmod(path, mode)
    return path


def _resolve(static):
    with patch("config.loader.load_instance_config", return_value=static):
        ic.reset_cache()
        return switch_value("artifact_space_reader"), switch_value("artifact_space_map")


def test_old_key_in_static_config_only_switches_on():
    assert _resolve({"features": {"artifact_collection_reader": True, "artifact_collection_map": True}}) == (
        True,
        True,
    )


def test_old_key_in_a_read_only_overlay_switches_on(tmp_path):
    _overlay(tmp_path, {"features": {"artifact_collection_reader": True}}, mode=0o400)
    assert _resolve({}) == (True, False)


def test_overlay_new_false_beats_static_old_true(tmp_path):
    _overlay(tmp_path, {"features": {"artifact_space_reader": False}})
    assert _resolve({"features": {"artifact_collection_reader": True}}) == (False, False)


def test_new_key_wins_over_old_key_in_the_same_layer(tmp_path):
    _overlay(tmp_path, {"features": {"artifact_collection_reader": True, "artifact_space_reader": False}})
    assert _resolve({}) == (False, False)


def test_apply_with_an_old_key_persists_the_new_key(seeded_app, tmp_path):
    client = seeded_app["client"]
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"features": {"artifact_collection_reader": True}}},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert resp.status_code == 200, resp.text
    from app.instance_overlay import overlay_path

    stored = yaml.safe_load(overlay_path().read_text())["features"]
    assert stored["artifact_space_reader"] is True
    assert "artifact_collection_reader" not in stored


def test_configure_rewrites_an_old_overlay_key_as_the_new_name(seeded_app):
    from app.instance_overlay import overlay_path

    path = overlay_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.dump({"features": {"artifact_collection_reader": True}}))
    resp = seeded_app["client"].post(
        "/api/admin/configure",
        json={"data_source": "local"},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert resp.status_code == 200, resp.text
    stored = yaml.safe_load(path.read_text())["features"]
    assert stored["artifact_space_reader"] is True
    assert "artifact_collection_reader" not in stored
