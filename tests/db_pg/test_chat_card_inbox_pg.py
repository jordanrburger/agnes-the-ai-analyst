from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app.chat.card_inbox import ChatCardInbox
from app.chat.types import Surface

_BASE = "/api/notifications"
ANALYST = "analyst@test.com"


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("the inbox is Postgres-only")
    from src.repositories import users_repo

    return {
        "c": seeded_app_both["client"],
        "analyst": users_repo().get_by_email(ANALYST),
        "admin": users_repo().get_by_email("admin@test.com"),
        "analyst_h": {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
        "admin_h": {"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
    }


def _session() -> str:
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email=ANALYST, surface=Surface.WEB).id


def _live(chat_id: str, request_id: str = "appr-1", **overrides) -> SimpleNamespace:
    frame = {"type": "approval_request", "request_id": request_id, "timeout_seconds": 600}
    values = {
        "chat_id": chat_id,
        "surface": "web",
        "channel_seat": False,
        "pending_approvals": {request_id: frame},
        "pending_questions": {},
        "frame": frame,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _drive(inbox: ChatCardInbox, *steps) -> None:
    async def run() -> None:
        for step in steps:
            step()
        while inbox._tasks:
            await asyncio.gather(*list(inbox._tasks))

    asyncio.run(run())


def _resolved(live, decision="allow"):
    return {"type": "approval_resolved", "request_id": live.frame["request_id"], "decision": decision}


def _sql(statement: str, **params) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text(statement), params)


def _rows() -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(sa.text("SELECT * FROM notifications WHERE kind LIKE 'chat_%'")).mappings().all()
    return [dict(r) for r in rows]


def _items(env, section: str, who: str = "analyst_h") -> list[dict]:
    return env["c"].get(f"{_BASE}?section={section}", headers=env[who]).json()["items"]


def _counts(env, who: str = "analyst_h") -> dict:
    counts = env["c"].get(f"{_BASE}/unread-count", headers=env[who]).json()
    counts.pop("needs_you_new_as_of")
    return counts


def _past_grace() -> None:
    _sql("UPDATE notifications SET visible_after = now() - interval '1 second' WHERE kind LIKE 'chat_%'")


def test_a_pending_card_shows_in_needs_you_after_the_grace_for_the_person_driving_the_turn_only(env):
    chat_id = _session()
    live = _live(chat_id)
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    assert _items(env, "needs_you") == [] and _counts(env)["needs_you"] == 0
    _past_grace()
    [item] = _items(env, "needs_you")
    assert item["kind"] == "chat_approval" and item["needs_you"] is True
    assert item["target_type"] == "chat_card" and item["target_id"] == f"{chat_id}:approval:appr-1"
    assert item["url"] == f"/chat?session={chat_id}" and item["title"]
    assert _counts(env)["needs_you"] == 1 and _counts(env)["needs_you_new"] == 1
    assert _items(env, "needs_you", "admin_h") == []
    _drive(inbox, lambda: inbox.card_resolved(live, _resolved(live)))
    assert _items(env, "needs_you") == []
    [handled] = _items(env, "updates")
    assert handled["target_id"] == item["target_id"] and handled["resolved_at"] and handled["needs_you"] is False
    assert _counts(env)["updates_unread"] == 0


def test_a_card_answered_within_the_grace_never_shows_anywhere(env):
    live = _live(_session())
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    _drive(inbox, lambda: inbox.card_resolved(live, _resolved(live, "deny")))
    assert len(_rows()) == 1
    assert _items(env, "needs_you") == [] and _items(env, "updates") == []
    assert _counts(env) == {"count": 0, "needs_you": 0, "needs_you_new": 0, "updates_unread": 0}


def test_a_close_racing_the_insert_leaves_no_open_item_and_a_close_first_writes_nothing(env, monkeypatch):
    import app.notifications as notifications

    original = notifications.record_in_inbox
    started, release = threading.Event(), threading.Event()

    def slow_record(*args, **kwargs):
        started.set()
        release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(notifications, "record_in_inbox", slow_record)
    live = _live(_session())
    inbox = ChatCardInbox()

    async def race() -> None:
        inbox.card_pending(live, live.frame, ANALYST)
        await asyncio.to_thread(started.wait, 10)
        inbox.card_resolved(live, _resolved(live, "cancelled"))
        release.set()
        while inbox._tasks:
            await asyncio.gather(*list(inbox._tasks))

    asyncio.run(race())
    [row] = _rows()
    assert row["resolved_at"] is not None and row["resolution"]

    monkeypatch.setattr(notifications, "record_in_inbox", original)
    other = _live(_session(), "appr-2")
    _drive(
        inbox,
        lambda: inbox.card_pending(other, other.frame, ANALYST),
        lambda: inbox.card_resolved(other, _resolved(other)),
    )
    _drive(inbox, lambda: inbox.card_pending(other, other.frame, ANALYST))
    assert [r["target_id"] for r in _rows()] == [row["target_id"]]


def test_an_answer_seen_within_the_grace_stays_hidden_even_when_its_insert_lands_after_the_grace(env, monkeypatch):
    import app.chat.card_inbox as card_inbox
    import app.notifications as notifications

    created = datetime.now(UTC) - timedelta(seconds=30)
    clock = iter([created, created + timedelta(seconds=1)])
    monkeypatch.setattr(card_inbox, "_now", lambda: next(clock))
    original = notifications.record_in_inbox
    started, release = threading.Event(), threading.Event()

    def slow_record(*args, **kwargs):
        started.set()
        release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(notifications, "record_in_inbox", slow_record)
    live = _live(_session())
    inbox = ChatCardInbox()

    async def run() -> None:
        inbox.card_pending(live, live.frame, ANALYST)
        await asyncio.to_thread(started.wait, 10)
        inbox.card_resolved(live, _resolved(live))
        release.set()
        while inbox._tasks:
            await asyncio.gather(*list(inbox._tasks))

    asyncio.run(run())
    [row] = _rows()
    assert row["resolved_at"] < row["visible_after"] < datetime.now(UTC)
    assert _items(env, "needs_you") == [] and _items(env, "updates") == []
    assert _counts(env)["needs_you"] == 0


def test_a_closed_card_is_not_written_again_after_many_other_cards_close(env, monkeypatch):
    import app.chat.card_inbox as card_inbox

    live = _live(_session())
    inbox = ChatCardInbox()
    _drive(
        inbox, lambda: inbox.card_pending(live, live.frame, ANALYST), lambda: inbox.card_resolved(live, _resolved(live))
    )
    monkeypatch.setattr(card_inbox, "close_card", lambda *args: None)

    def flood() -> None:
        for n in range(5000):
            inbox.card_resolved(live, {"type": "approval_resolved", "request_id": f"other-{n}"})

    _drive(inbox, flood)
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    assert _rows() == []


def test_a_second_close_never_shortens_how_long_a_closed_card_stays_closed(env, monkeypatch):
    import app.chat.card_inbox as card_inbox

    start = datetime.now(UTC)
    now = {"at": start}
    monkeypatch.setattr(card_inbox, "_now", lambda: now["at"])
    live = _live(_session())
    live.frame["timeout_seconds"] = 7200
    inbox = ChatCardInbox()
    _drive(
        inbox, lambda: inbox.card_pending(live, live.frame, ANALYST), lambda: inbox.card_resolved(live, _resolved(live))
    )
    _drive(inbox, lambda: inbox.card_resolved(live, _resolved(live, "cancelled")))
    now["at"] = start + timedelta(minutes=31)
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    assert _rows() == []


def test_an_expired_card_leaves_the_list_and_every_count_and_is_not_an_unread_update(env):
    live = _live(_session())
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    _sql(
        "UPDATE notifications SET visible_after = now() - interval '2 hours', "
        "expires_at = now() - interval '1 second' WHERE kind LIKE 'chat_%'"
    )
    assert _items(env, "needs_you") == [] and _items(env, "updates") == []
    assert _counts(env) == {"count": 0, "needs_you": 0, "needs_you_new": 0, "updates_unread": 0}


def test_no_item_for_a_channel_seat_or_the_api_surface(env):
    inbox = ChatCardInbox()
    seat = _live(_session(), channel_seat=True)
    api = _live(_session(), "appr-3", surface=Surface.API.value)
    _drive(
        inbox,
        lambda: inbox.card_pending(seat, seat.frame, ANALYST),
        lambda: inbox.card_pending(api, api.frame, ANALYST),
    )
    assert _rows() == []


def test_the_observer_is_a_quiet_no_op_without_postgres(state_backend, seeded_app_both):
    if state_backend == "pg":
        pytest.skip("covers the DuckDB backend")
    live = _live(_session())
    inbox = ChatCardInbox()
    _drive(
        inbox, lambda: inbox.card_pending(live, live.frame, ANALYST), lambda: inbox.card_resolved(live, _resolved(live))
    )
    assert inbox._tasks == set()


def _facts(chat_id: str) -> dict:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(sa.text("SELECT * FROM chat_card_facts WHERE session_id = :s"), {"s": chat_id}).mappings()
        return {row["request_id"]: dict(row) for row in rows}


def _frame(kind: str, request_id: str, **fields) -> dict:
    return {"type": kind, "request_id": request_id, "timeout_seconds": 600, **fields}


def test_card_facts_keep_the_first_outcome_in_either_order_and_the_report_counts_them(env):
    from app.chat.card_facts import ChatCardFacts

    facts = ChatCardFacts()
    raised = datetime.now(UTC) - timedelta(seconds=40)

    def up(request_id: str, at: datetime = raised):
        return lambda: facts.card_raised("c1", _frame("approval_request", request_id), at)

    def down(request_id: str, decision: str, surface: str | None = None):
        frame = _frame("approval_resolved", request_id, decision=decision)
        return lambda: facts.card_resolved("c1", frame, lambda card: surface)

    def auto(request_id: str):
        return lambda: facts.card_unattended("c1", request_id)

    _drive(facts, up("a"), up("open"), up("lost", raised - timedelta(hours=1)), up("later"))
    _drive(facts, down("a", "allow", "iphone"), down("early", "deny", "web"), down("later", "timeout", "web"))
    _drive(facts, down("a", "cancelled"), up("early"), auto("nobody"))
    _drive(facts, up("nobody"), down("nobody", "allow"), down("robot", "unattended"), down("junk", "whatever"))

    rows = _facts("c1")
    assert set(rows) == {"a", "open", "lost", "later", "early"}
    assert (rows["a"]["outcome"], rows["a"]["resolved_surface"]) == ("approved", "iphone")
    assert rows["early"]["outcome"] == "denied" and rows["early"]["raised_at"] == raised
    assert (rows["later"]["outcome"], rows["later"]["resolved_surface"]) == ("timed_out", None)
    assert rows["open"]["outcome"] is None and rows["open"]["deadline"] == raised + timedelta(seconds=600)

    url = "/api/admin/cards/report"
    assert env["c"].get(url, headers=env["analyst_h"]).status_code == 403
    report = env["c"].get(url, headers=env["admin_h"]).json()
    [kind] = report["kinds"]
    assert (kind["raised"], kind["answered_by_people"], kind["pending"], kind["unknown"]) == (5, 2, 1, 1)
    assert 39 <= kind["median_seconds"] <= 120
    counted = {(o["outcome"], o["surface"]): o["cards"] for o in report["outcomes"]}
    assert counted == {
        ("approved", "iphone"): 1,
        ("denied", "web"): 1,
        ("timed_out", None): 1,
        ("pending", None): 1,
        ("unknown", None): 1,
    }


def test_card_facts_never_fail_the_card_and_are_pruned_with_the_audit_log(env, monkeypatch):
    import src.repositories as repositories
    from app.chat.card_facts import ChatCardFacts
    from src.audit_retention import prune_card_facts

    facts = ChatCardFacts()
    old = datetime.now(UTC) - timedelta(days=20)
    _drive(facts, lambda: facts.card_raised("c2", _frame("question_request", "q"), old))
    assert prune_card_facts(0) == 0 and prune_card_facts(30) == 0
    assert prune_card_facts(10) == 1 and _facts("c2") == {}

    def broken():
        raise RuntimeError("database is gone")

    monkeypatch.setattr(repositories, "chat_card_facts_repo", broken)
    _drive(facts, lambda: facts.card_raised("c2", _frame("question_request", "q"), old))
    assert prune_card_facts(10) == 0
