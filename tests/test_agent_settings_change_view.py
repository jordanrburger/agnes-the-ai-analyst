from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.api.agent_settings_changes import _routine, change_view
from src.agent_chat_setup.opening import _owner_language

PRAGUE = ("Europe/Prague", ZoneInfo("Europe/Prague"), datetime(2026, 1, 15, 12, 0, tzinfo=UTC))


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


def test_change_is_not_undoable_when_the_agent_is_missing_or_deleted(monkeypatch):
    monkeypatch.setattr("app.api.agent_settings_changes._names_for", lambda values, owner_id: {})
    live = change_view(_row(), {"id": "a1", "deleted_at": None})
    assert live["undoable"] is True
    gone = change_view(_row(), {"id": "a1", "deleted_at": datetime(2026, 1, 16, tzinfo=UTC)})
    assert gone["undoable"] is False
    missing = change_view(_row(), {})
    assert missing["undoable"] is False


def test_routine_without_a_zone_keeps_the_utc_expression():
    item = {"name": "Morning", "schedule": "daily 06:00", "prompt": "Brief me."}
    assert _routine(item) == "Morning (daily 06:00 UTC): Brief me."


def test_routine_shows_the_schedule_in_the_owners_zone():
    item = {"name": "Morning", "schedule": "daily 06:00", "prompt": "Brief me."}
    assert _routine(item, PRAGUE) == "Morning (Every day at 07:00 Europe/Prague): Brief me."


def test_routine_falls_back_to_utc_when_local_time_cannot_say_it_exactly():
    item = {"name": "Monthly", "schedule": "cron 30 23 30 * *", "prompt": "Close the books."}
    shown = _routine(item, PRAGUE)
    assert "Europe/Prague" not in shown
    assert "UTC" in shown


def test_setup_language_follows_the_agents_own_greeting_and_job():
    agent = {
        "owner_user_id": "",
        "greeting": "Ahoj, jsem tvůj asistent a pomůžu ti s fakturami.",
        "system_prompt": "Každé ráno zkontroluj faktury a pošli mi shrnutí.",
    }
    assert _owner_language(agent) == "cs"
    english = {"owner_user_id": "", "greeting": "Hello, I am your assistant.", "system_prompt": "Check the invoices."}
    assert _owner_language(english) == "en"
