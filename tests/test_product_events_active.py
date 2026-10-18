from __future__ import annotations

from datetime import UTC, datetime

from src.product_events.active import ACTIVE_WEEK_SQL, active_people_by_week, is_active_week


def _ev(**kw):
    return {"actor_kind": "person", "person_id": "p1", "ok": True, "trigger": None, "attrs": {}, **kw}


def test_boundaries():
    assert is_active_week([_ev(event="chat.answer_ended")])
    assert not is_active_week([_ev(event="chat.answer_ended", ok=False)])
    assert not is_active_week([_ev(event="chat.answer_ended", ok=None)])
    assert not is_active_week([_ev(event="chat.message_sent")])
    assert is_active_week([_ev(event="agent.run_ended", trigger="manual")])
    assert not is_active_week([_ev(event="agent.run_ended", trigger="schedule")])
    assert not is_active_week([_ev(event="agent.run_ended", trigger="manual", ok=False)])
    assert is_active_week([_ev(event="tool.called")])
    assert is_active_week([_ev(event="tool.called", attrs={"reported_by": None})])
    assert not is_active_week([_ev(event="tool.called", actor_kind="agent")])
    assert not is_active_week([_ev(event="tool.called", attrs={"reported_by": "client"})])
    assert is_active_week([_ev(event="session.ended", attrs={"turns": 1})])
    assert not is_active_week([_ev(event="session.ended", attrs={"turns": 0})])
    assert not is_active_week([_ev(event="session.ended", attrs={})])
    assert not is_active_week([_ev(event="artifact.opened", actor_kind="anonymous", person_id=None)])
    assert not is_active_week([_ev(event="artifact.created", person_id=None)])
    assert is_active_week([_ev(event="artifact.edited")])


def test_sql_and_predicate_agree_on_the_signal_list():
    for event in (
        "chat.answer_ended",
        "artifact.created",
        "artifact.edited",
        "agent.run_ended",
        "session.ended",
        "tool.called",
    ):
        assert f"'{event}'" in ACTIVE_WEEK_SQL
    assert "coalesce(attrs->>'reported_by', 'server') = 'server'" in ACTIVE_WEEK_SQL


def test_active_people_are_counted_once_per_instance_and_iso_week():
    def at(year, month, day):
        return datetime(year, month, day, 23, 30, tzinfo=UTC)

    events = [
        _ev(event="chat.answer_ended", instance="a", occurred_at=at(2026, 12, 31)),
        _ev(event="artifact.created", instance="a", occurred_at=at(2027, 1, 1)),
        _ev(event="artifact.created", instance="a", person_id="p2", occurred_at=at(2027, 1, 1)),
        _ev(event="artifact.created", instance="a", occurred_at=at(2027, 1, 4)),
        _ev(event="artifact.created", instance="b", occurred_at=at(2027, 1, 1)),
        _ev(event="chat.message_sent", instance="b", occurred_at=at(2027, 1, 4)),
    ]
    assert active_people_by_week(events) == {("a", "2026-53"): 2, ("a", "2027-01"): 1, ("b", "2026-53"): 1}
