"""How a reminder reads an artifact's expiry (Devin 4113178410).

``expires_at`` is the exclusive instant the artifact stops being valid. A
date-only expiry is stored as the next day's 00:00:00Z, so an instant at
exactly midnight UTC reads as the last valid day; any other instant is shown
as is, with its time — subtracting a microsecond there would name the right
day but hide that it ends mid-day.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.worker.kinds_artifact_expiry import shown_date


def test_midnight_reads_as_the_last_valid_day():
    assert shown_date(datetime(2026, 10, 10, tzinfo=UTC)) == "2026-10-09"
    assert shown_date("2026-10-10T00:00:00+00:00") == "2026-10-09"


def test_a_mid_day_instant_shows_its_exact_time():
    assert shown_date(datetime(2026, 10, 10, 15, 0, tzinfo=UTC)) == "2026-10-10 15:00 UTC"


def test_an_instant_just_after_midnight_is_not_the_previous_day():
    assert shown_date(datetime(2026, 10, 10, 0, 0, 1, tzinfo=UTC)) == "2026-10-10 00:00 UTC"


def test_a_non_utc_offset_is_shown_in_utc():
    assert shown_date("2026-10-10T17:30:00+02:00") == "2026-10-10 15:30 UTC"
