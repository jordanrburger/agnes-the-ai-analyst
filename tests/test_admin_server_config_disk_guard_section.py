from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.admin import _validate_disk_guard_section


@pytest.mark.parametrize(
    "settings",
    [
        {"floor_pct": 100},
        {"floor_gib": 1.5, "max_wait_minutes": 30, "alert_reminder_hours": 12},
        {"transient_backoff_minutes": [5, 15]},
        {"transient_backoff_minutes": "5, 15"},
    ],
)
def test_valid_disk_guard_settings_are_accepted(settings):
    assert _validate_disk_guard_section({"disk_guard": settings}) is None


@pytest.mark.parametrize(
    "settings",
    [
        {"floor_pct": 0},
        {"floor_pct": 100.01},
        {"floor_gib": True},
        {"max_wait_minutes": 0},
        {"max_wait_minutes": -1},
        {"max_wait_minutes": 5.0},
        {"transient_backoff_minutes": []},
        {"transient_backoff_minutes": [5, 0]},
    ],
)
def test_invalid_disk_guard_settings_are_refused_with_422(settings):
    with pytest.raises(HTTPException) as refusal:
        _validate_disk_guard_section({"disk_guard": settings})
    assert refusal.value.status_code == 422
