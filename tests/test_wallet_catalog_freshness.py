from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.wallet.catalog import CATALOG_SYNC_INTERVAL, catalog_freshness

NOW = datetime(2026, 10, 8, 12, 0, tzinfo=UTC)


def _status(last_success_at):
    return {"last_success_at": last_success_at, "last_failure_at": None, "last_error": None, "item_count": 3}


def test_the_interval_is_one_hour():
    assert CATALOG_SYNC_INTERVAL == timedelta(hours=1)


def test_no_status_or_no_success_is_stale():
    assert catalog_freshness(None, NOW) == (True, 3600)
    assert catalog_freshness(_status(None), NOW) == (True, 3600)


def test_exactly_twice_the_interval_is_still_fresh():
    assert catalog_freshness(_status(NOW - 2 * CATALOG_SYNC_INTERVAL), NOW) == (False, 3600)


def test_one_second_over_twice_the_interval_is_stale():
    at = NOW - 2 * CATALOG_SYNC_INTERVAL - timedelta(seconds=1)
    assert catalog_freshness(_status(at), NOW) == (True, 3600)


def test_a_naive_timestamp_is_read_as_utc():
    naive_fresh = (NOW - timedelta(minutes=30)).replace(tzinfo=None)
    naive_stale = (NOW - timedelta(hours=3)).replace(tzinfo=None)
    assert catalog_freshness(_status(naive_fresh), NOW)[0] is False
    assert catalog_freshness(_status(naive_stale), NOW)[0] is True


def test_a_naive_now_is_read_as_utc():
    aware = NOW - timedelta(minutes=30)
    assert catalog_freshness(_status(aware), NOW.replace(tzinfo=None))[0] is False


def test_the_scheduler_cadence_comes_from_the_interval(monkeypatch):
    import app.switches
    import src.repositories
    from services.scheduler.__main__ import _wallet_catalog_sync_schedule

    monkeypatch.setattr(src.repositories, "use_pg", lambda: True)
    monkeypatch.setattr(app.switches, "switch_value", lambda name: name == "wallet")
    monkeypatch.setattr("src.wallet.catalog.CATALOG_SYNC_INTERVAL", timedelta(hours=3))
    assert _wallet_catalog_sync_schedule() == "every 3h"
