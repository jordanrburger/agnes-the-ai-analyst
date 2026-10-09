from __future__ import annotations

import pytest

import app.instance_config as ic


def _memory_v2(monkeypatch, on: bool) -> None:
    monkeypatch.setattr(ic, "get_memory_config", lambda: {"enabled": True} if on else None)


@pytest.mark.parametrize("on", [True, False])
def test_legacy_runs_only_while_v2_is_off(monkeypatch, on):
    _memory_v2(monkeypatch, on)
    assert ic.legacy_corporate_memory_enabled() is (not on)


@pytest.mark.parametrize("on", [True, False])
def test_server_config_shows_the_legacy_section_only_while_v2_is_off(seeded_app, monkeypatch, on):
    _memory_v2(monkeypatch, on)
    r = seeded_app["client"].get(
        "/api/admin/server-config", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}
    )
    assert r.status_code == 200
    body = r.json()
    assert ("corporate_memory" in body["editable_sections"]) is (not on)
    assert ("corporate_memory" in body["sections"]) is (not on)
    assert "corporate_memory_v2" in body["editable_sections"]
