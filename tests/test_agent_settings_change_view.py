from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.api.agent_settings_changes import _routine, change_view
from src.agent_chat_setup.opening import _owner_language


def _row():
    return {
        "id": "c1",
        "agent_id": "a1",
        "owner_user_id": "u1",
        "status": "applied",
        "origin": "person",
        "critical": False,
        "before": {},
        "patch": {"values": {"name": "Biller"}},
        "created_at": datetime(2026, 1, 15, tzinfo=UTC),
    }


def test_change_is_not_undoable_when_the_agent_is_missing_or_deleted():
    assert change_view(_row(), {"id": "a1", "deleted_at": None})["undoable"] is True
    assert change_view(_row(), {"id": "a1", "deleted_at": datetime(2026, 1, 16, tzinfo=UTC)})["undoable"] is False
    assert change_view(_row(), {})["undoable"] is False


@pytest.mark.parametrize(
    ("schedule", "zone_name", "shown", "hidden"),
    [
        ("daily 06:00", "Asia/Tokyo", ["15:00", "Asia/Tokyo"], ["UTC"]),
        ("daily 06:00", "Europe/Prague", ["06:00 UTC", "07:00 Europe/Prague"], []),
        ("cron 0 * * * *", "Asia/Kathmandu", ["UTC"], ["Asia/Kathmandu"]),
        ("every 1h", "Asia/Kathmandu", ["Every hour"], ["every 1h"]),
        ("daily 06:00", "Africa/Casablanca", ["06:00 UTC", "until the clocks change"], []),
        ("cron 30 23 30 * *", "Europe/Prague", ["UTC"], ["Europe/Prague"]),
    ],
)
def test_a_routine_shows_the_owners_local_time_only_where_it_holds(schedule, zone_name, shown, hidden):
    zone = (zone_name, ZoneInfo(zone_name), datetime(2026, 1, 15, 12, 0, tzinfo=UTC))

    text = _routine({"name": "R", "schedule": schedule, "prompt": "p"}, zone)

    assert all(part in text for part in shown), text
    assert not any(part in text for part in hidden), text


def test_setup_language_follows_the_agents_own_greeting_and_job():
    agent = {
        "owner_user_id": "",
        "greeting": "Ahoj, jsem tvůj asistent a pomůžu ti s fakturami.",
        "system_prompt": "Každé ráno zkontroluj faktury a pošli mi shrnutí.",
    }
    assert _owner_language(agent) == "cs"
    english = {"owner_user_id": "", "greeting": "Hello, I am your assistant.", "system_prompt": "Check the invoices."}
    assert _owner_language(english) == "en"
