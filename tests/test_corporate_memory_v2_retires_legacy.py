from __future__ import annotations

import pytest

import app.instance_config as ic


@pytest.mark.parametrize("on", [True, False])
def test_server_config_has_no_legacy_section_whether_v2_is_on_or_off(seeded_app, monkeypatch, on):
    monkeypatch.setattr(ic, "get_memory_config", lambda: {"enabled": True} if on else None)
    r = seeded_app["client"].get(
        "/api/admin/server-config", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}
    )
    assert r.status_code == 200
    body = r.json()
    assert "corporate_memory" not in body["editable_sections"]
    assert "corporate_memory" not in body["sections"]
    assert "corporate_memory_v2" in body["editable_sections"]
