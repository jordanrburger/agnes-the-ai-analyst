from __future__ import annotations

import asyncio
import contextlib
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


def _watched_by(*emails: str) -> list[SimpleNamespace]:
    return [SimpleNamespace(participant_email=e, sink=SimpleNamespace(supports_approvals=True)) for e in emails]


def _wait_seconds() -> float:
    [row] = _rows()
    return (row["visible_after"] - row["created_at"]).total_seconds()


def test_a_card_raised_while_the_person_is_in_the_chat_waits_the_in_chat_delay_before_the_inbox(env):
    from app.chat.card_inbox import IN_CHAT_INBOX_DELAY_S

    live = _live(_session(), sinks=_watched_by(ANALYST.upper()))
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    assert IN_CHAT_INBOX_DELAY_S - 30 < _wait_seconds() <= IN_CHAT_INBOX_DELAY_S + 30
    assert _items(env, "needs_you") == [] and _counts(env)["needs_you"] == 0
    _past_grace()
    [item] = _items(env, "needs_you")
    assert item["kind"] == "chat_approval"


@pytest.mark.parametrize(("timeout", "expected"), [(300, 240), (90, 30), (40, 5)])
def test_a_watched_card_reaches_the_inbox_before_it_expires(env, timeout, expected):
    live = _live(_session(), sinks=_watched_by(ANALYST))
    live.frame["timeout_seconds"] = timeout
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    assert expected - 2 < _wait_seconds() <= expected + 2
    [row] = _rows()
    assert row["visible_after"] < row["expires_at"]


def test_someone_else_watching_does_not_delay_the_card_for_the_person_it_asks(env):
    live = _live(_session(), sinks=_watched_by("admin@test.com"))
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    assert _wait_seconds() < 60


def test_a_card_answered_in_the_chat_during_the_delay_never_reaches_the_inbox(env):
    live = _live(_session(), sinks=_watched_by(ANALYST))
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    _drive(inbox, lambda: inbox.card_resolved(live, _resolved(live)))
    [row] = _rows()
    assert row["resolved_at"] < row["visible_after"]
    assert _items(env, "needs_you") == [] and _items(env, "updates") == []
    assert _counts(env)["needs_you"] == 0


@pytest.fixture
def no_leave_grace(monkeypatch):
    import app.chat.card_inbox as card_inbox

    monkeypatch.setattr(card_inbox, "LEAVE_GRACE_S", 0)


def test_leaving_the_chat_shows_the_waiting_card_in_the_inbox_and_an_answer_clears_it(env, no_leave_grace):
    live = _live(_session(), sinks=_watched_by(ANALYST))
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    _drive(inbox, lambda: inbox.cards_if_recipient_absent(live))
    assert _items(env, "needs_you") == []
    live.sinks = []
    _drive(inbox, lambda: inbox.cards_if_recipient_absent(live))
    [item] = _items(env, "needs_you")
    assert item["target_id"].endswith(":approval:appr-1") and _counts(env)["needs_you"] == 1
    _drive(inbox, lambda: inbox.cards_if_recipient_absent(live))
    assert len(_rows()) == 1
    _drive(inbox, lambda: inbox.card_resolved(live, _resolved(live)))
    assert _items(env, "needs_you") == []
    [handled] = _items(env, "updates")
    assert handled["resolved_at"] and handled["needs_you"] is False


def test_leaving_after_answering_or_from_another_chat_shows_nothing(env, no_leave_grace):
    live = _live(_session(), sinks=_watched_by(ANALYST))
    other = _live(_session(), "appr-2", sinks=_watched_by(ANALYST))
    inbox = ChatCardInbox()
    _drive(
        inbox,
        lambda: inbox.card_pending(live, live.frame, ANALYST),
        lambda: inbox.card_pending(other, other.frame, ANALYST),
    )
    _drive(inbox, lambda: inbox.card_resolved(live, _resolved(live)))
    live.sinks = []
    _drive(inbox, lambda: inbox.cards_if_recipient_absent(live))
    assert _items(env, "needs_you") == [] and _items(env, "updates") == []
    assert len(_rows()) == 2


def test_a_page_reload_inside_the_leave_grace_keeps_the_card_out_of_the_inbox(env, no_leave_grace):
    live = _live(_session(), sinks=_watched_by(ANALYST))
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))

    async def reload() -> None:
        sinks, live.sinks = live.sinks, []
        inbox.cards_if_recipient_absent(live)
        inbox.cards_if_recipient_absent(live)
        live.sinks = sinks
        while inbox._tasks:
            await asyncio.gather(*list(inbox._tasks))

    asyncio.run(reload())
    assert _items(env, "needs_you") == []
    assert _wait_seconds() > 60


def test_the_asked_person_leaving_shows_the_card_even_while_someone_else_stays(env, no_leave_grace):
    live = _live(_session(), sinks=_watched_by(ANALYST, "admin@test.com"))
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    live.sinks = _watched_by("admin@test.com")
    _drive(inbox, lambda: inbox.cards_if_recipient_absent(live))
    [item] = _items(env, "needs_you")
    assert item["kind"] == "chat_approval"
    assert _items(env, "needs_you", "admin_h") == []


def test_leaving_then_answering_at_once_leaves_no_open_item(env, no_leave_grace):
    live = _live(_session(), sinks=_watched_by(ANALYST))
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    live.sinks = []
    _drive(
        inbox,
        lambda: inbox.cards_if_recipient_absent(live),
        lambda: inbox.card_resolved(live, _resolved(live)),
    )
    assert _items(env, "needs_you") == [] and _counts(env)["needs_you"] == 0


def test_a_card_answered_within_the_grace_never_shows_anywhere(env):
    live = _live(_session())
    inbox = ChatCardInbox()
    _drive(inbox, lambda: inbox.card_pending(live, live.frame, ANALYST))
    _drive(inbox, lambda: inbox.card_resolved(live, _resolved(live, "deny")))
    assert len(_rows()) == 1
    assert _items(env, "needs_you") == [] and _items(env, "updates") == []
    assert _counts(env) == {
        "count": 0,
        "needs_you": 0,
        "needs_you_new": 0,
        "needs_you_badge": 0,
        "needs_fixing": 0,
        "updates_unread": 0,
        "agents_need_you": 0,
    }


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
    assert _counts(env) == {
        "count": 0,
        "needs_you": 0,
        "needs_you_new": 0,
        "needs_you_badge": 0,
        "needs_fixing": 0,
        "updates_unread": 0,
        "agents_need_you": 0,
    }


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


def _drive_facts(facts, *steps) -> None:
    async def run() -> None:
        for step in steps:
            step()
        await facts.close(10)

    asyncio.run(run())


def test_card_facts_keep_event_order_and_the_report_counts_them(env):
    from app.chat.card_facts import ChatCardFacts

    facts = ChatCardFacts()
    raised = datetime.now(UTC) - timedelta(seconds=40)

    def opening(request_id: str, at: datetime = raised):
        return lambda: facts.card_opening("c1", _frame("approval_request", request_id), at)

    def up(request_id: str, at: datetime = raised):
        return lambda: facts.card_raised("c1", _frame("approval_request", request_id), at)

    def down(request_id: str, decision: str, surface: str | None = None):
        frame = _frame("approval_resolved", request_id, decision=decision, remembered=request_id == "remembered")
        return lambda: facts.card_resolved("c1", frame, lambda card: surface)

    def auto(request_id: str):
        return lambda: facts.card_unattended("c1", request_id)

    _drive_facts(
        facts,
        *(step for rid in ("a", "open", "later", "sent") for step in (opening(rid), up(rid))),
        up("lost", raised - timedelta(hours=1)),
        down("a", "allow", "iphone"),
        down("a", "ended"),
        down("later", "timeout", "web"),
        down("sent", "ended", "web"),
        opening("early"),
        down("early", "deny", "web"),
        up("early"),
        opening("nobody"),
        auto("nobody"),
        up("nobody"),
        down("nobody", "allow"),
        down("remembered", "allow_session"),
        down("robot", "unattended"),
        down("junk", "whatever"),
    )

    rows = _facts("c1")
    assert set(rows) == {"a", "open", "lost", "later", "early", "sent"}
    assert (rows["a"]["outcome"], rows["a"]["resolved_surface"]) == ("approved", "iphone")
    assert rows["early"]["outcome"] == "denied" and rows["early"]["raised_at"] == raised
    assert (rows["later"]["outcome"], rows["later"]["resolved_surface"]) == ("timed_out", None)
    assert rows["sent"]["outcome"] is None
    assert rows["open"]["outcome"] is None and rows["open"]["deadline"] == raised + timedelta(seconds=600)

    from src.repositories import chat_card_facts_repo

    ended = {"session_id": "c1", "request_id": "open", "kind": "approval", "resolved_at": datetime.now(UTC)}
    chat_card_facts_repo().record_outcome(**ended, outcome="ended", resolved_surface=None)
    chat_card_facts_repo().record_outcome(**ended, outcome="approved", resolved_surface="web")
    chat_card_facts_repo().record_outcome(**ended, outcome="ended", resolved_surface=None)
    assert _facts("c1")["open"]["outcome"] == "approved"

    url = "/api/admin/cards/report"
    assert env["c"].get(url, headers=env["analyst_h"]).status_code == 403
    report = env["c"].get(url, headers=env["admin_h"]).json()
    [kind] = report["kinds"]
    assert (kind["raised"], kind["answered_by_people"], kind["pending"], kind["unknown"]) == (6, 3, 1, 1)
    assert 39 <= kind["median_seconds"] <= 120
    counted = {(o["outcome"], o["surface"]): o["cards"] for o in report["outcomes"]}
    assert counted == {
        ("approved", "iphone"): 1,
        ("approved", "web"): 1,
        ("denied", "web"): 1,
        ("timed_out", None): 1,
        ("pending", None): 1,
        ("unknown", None): 1,
    }


def test_the_card_report_reads_one_snapshot(env):
    from sqlalchemy import event

    from src.db_pg import get_engine
    from src.repositories import chat_card_facts_repo

    since = datetime.now(UTC) - timedelta(days=1)
    card = {"session_id": "c3", "kind": "approval", "raised_at": datetime.now(UTC), "deadline": None}
    repo = chat_card_facts_repo()
    raced: list[int] = []

    def between(conn, cursor, statement, *args):
        if "FROM chat_card_facts" in statement and not raced:
            raced.append(1)
            threading.Thread(target=lambda: repo.record_raised(**card, request_id="late")).start()
            for _ in range(100):
                if _facts("c3"):
                    break
                threading.Event().wait(0.05)

    engine = get_engine()
    event.listen(engine, "after_cursor_execute", between)
    try:
        report = repo.report(since, since)
    finally:
        event.remove(engine, "after_cursor_execute", between)
    assert set(_facts("c3")) == {"late"}
    assert report["kinds"] == [] and report["outcomes"] == []


def test_card_report_push_counts_stop_at_the_ledger_retention(env):
    _sql(
        "INSERT INTO push_devices (id, user_id, token_jti, topic, environment, device_token) "
        "VALUES ('d1', :u, 'j', 't', 'sandbox', 'ab')",
        u=env["analyst"]["id"],
    )
    for delivery_id, created, sent in (("recent", 40, 3), ("stale", 40, 40), ("unsent", 3, None)):
        _sql(
            "INSERT INTO push_deliveries (id, event_key, kind, user_id, device_id, binding_generation, session_id, "
            "created_at, sent_at, first_opened_at) VALUES (:id, :id, 'approval', :u, 'd1', 1, 's', :created, :sent, :sent)",
            id=delivery_id,
            u=env["analyst"]["id"],
            created=datetime.now(UTC) - timedelta(days=created),
            sent=None if sent is None else datetime.now(UTC) - timedelta(days=sent),
        )
    report = env["c"].get("/api/admin/cards/report?days=90", headers=env["admin_h"]).json()
    assert report["pushes"] == [{"kind": "approval", "sent": 1, "opened": 1}]


def test_card_facts_never_fail_the_card_and_are_pruned_even_when_the_audit_prune_fails(env, monkeypatch):
    import app.chat.card_facts as card_facts
    import src.audit_retention as audit_retention
    import src.repositories as repositories

    old = datetime.now(UTC) - timedelta(days=400)

    def raise_old() -> None:
        facts = card_facts.ChatCardFacts()
        _drive_facts(facts, lambda: facts.card_raised("c2", _frame("question_request", "q"), old))

    raise_old()
    assert audit_retention.prune_card_facts(0) == 0 and set(_facts("c2")) == {"q"}

    def failing(**kwargs):
        raise RuntimeError("audit prune failed")

    with monkeypatch.context() as broken_audit:
        broken_audit.setattr(audit_retention, "prune_audit_log", failing)
        with contextlib.suppress(RuntimeError):
            env["c"].post("/api/admin/run-audit-prune", headers=env["admin_h"])
    assert _facts("c2") == {}

    def broken():
        raise RuntimeError("database is gone")

    monkeypatch.setattr(repositories, "chat_card_facts_repo", broken)
    raise_old()
    assert audit_retention.prune_card_facts(10) == 0


def test_stuck_card_fact_writes_are_bounded_and_skipped_without_postgres(monkeypatch):
    import app.chat.card_facts as card_facts

    release = threading.Event()
    threads: set[str] = set()

    def stuck(method, fields):
        threads.add(threading.current_thread().name)
        release.wait(10)

    monkeypatch.setattr(card_facts, "_write", stuck)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    facts = card_facts.ChatCardFacts()
    for i in range(card_facts.MAX_WRITES + 10):
        facts.card_raised("c", _frame("approval_request", str(i)), datetime.now(UTC))
    assert len(facts._writes) == card_facts.MAX_WRITES
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    other = card_facts.ChatCardFacts()
    other.card_raised("c", _frame("approval_request", "x"), datetime.now(UTC))
    assert not other._writes
    release.set()
    asyncio.run(facts.close(10))
    assert len(threads) == 1
