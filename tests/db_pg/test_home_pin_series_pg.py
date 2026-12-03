from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa

from src.repositories.home_pins_pg import HomePinsPgRepository


def test_an_app_series_is_stored_read_back_and_cleared(pg_engine_at_head):
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, name) VALUES ('u1', 'u1@example.com', 'U One')"),
        )
    repo = HomePinsPgRepository(pg_engine_at_head)
    pin, _ = repo.add("u1", "finance", "revenue", limit=8, kind="app")
    series = [["2026-10", 10.0], ["2026-11", 30.0]]
    now = datetime(2026, 12, 3, tzinfo=UTC)
    repo.record_attempt(pin["id"], now=now, app_id="a", source="s", value=30.0, previous=10.0, series=series)
    assert repo.get_value(pin["id"])["series"] == series
    repo.record_attempt(pin["id"], now=now, app_id="a", source="s", value=5.0)
    assert repo.get_value(pin["id"])["series"] is None
    repo.record_attempt(pin["id"], now=now, app_id="a", source="s", value=30.0, series=series)
    repo.record_attempt(pin["id"], now=now, app_id="a", source="s", error="no_access", clear=True)
    assert repo.get_value(pin["id"])["series"] is None
