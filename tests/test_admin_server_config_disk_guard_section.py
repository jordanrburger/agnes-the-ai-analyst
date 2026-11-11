from __future__ import annotations

import pytest

import app.instance_config as ic


@pytest.fixture
def isolated_config(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    ic._instance_config = None
    yield
    ic._instance_config = None


@pytest.mark.parametrize(
    ("settings", "status"),
    [
        ({"floor_pct": 100}, 200),
        ({"floor_gib": 1.5, "max_wait_minutes": 30, "alert_reminder_hours": 12}, 200),
        ({"transient_backoff_minutes": [5, 15]}, 200),
        ({"floor_pct": 0}, 422),
        ({"floor_pct": 100.01}, 422),
        ({"floor_gib": True}, 422),
        ({"max_wait_minutes": 0}, 422),
        ({"max_wait_minutes": -1}, 422),
        ({"transient_backoff_minutes": []}, 422),
        ({"transient_backoff_minutes": [5, 0]}, 422),
    ],
)
def test_disk_guard_settings_are_validated_on_save(seeded_app, isolated_config, settings, status):
    response = seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"disk_guard": settings}},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert response.status_code == status, response.text
