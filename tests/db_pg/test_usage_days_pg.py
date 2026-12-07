from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
import sqlalchemy as sa
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.services import usage_stats
from src.repositories import usage_days_pg as days_module
from src.repositories import usage_days_repo, usage_repo, usage_turns_repo
from src.repositories.usage_days_pg import BACKLOG_LIMIT, FAMILIES
from tests.db_pg._schema_replay import url_string
from tests.db_pg.test_usage_surfaces_agree_property import MODELS, USERS, _orphan, _seed, _session

SOURCES = ("usage_turn_days", "usage_turns", "usage_events", "usage_session_summary")
DERIVED = (
    "usage_activity_rows",
    "usage_activity_days",
    "usage_activity_day_sessions",
    "usage_session_days",
    "usage_event_counts",
    "usage_skill_event_counts",
)
WINDOWS = (1, 7, 30, 90)
PROPERTY = settings(
    max_examples=int(os.environ.get("AGNES_PROPERTY_EXAMPLES", "25")),
    deadline=None,
    database=None,
    derandomize=bool(os.environ.get("CI")),
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


@pytest.fixture
def engine(pg_engine_with_schema, monkeypatch, tmp_path) -> Iterator[sa.Engine]:
    import src.db_pg as db_pg

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", url_string(pg_engine_with_schema))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    db_pg.dispose()
    yield db_pg.get_engine()
    db_pg.dispose()


def _wipe(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(f"TRUNCATE {', '.join((*SOURCES, *DERIVED, 'usage_days_pending', 'usage_event_day_deltas'))}")
        )
        conn.execute(sa.text("DELETE FROM session_processor_state WHERE session_file = '__rollup__'"))


def _all_keys(engine) -> list[str]:
    with engine.connect() as conn:
        return [
            r[0]
            for r in conn.execute(
                sa.text("SELECT session_file FROM usage_session_summary UNION SELECT session_file FROM usage_turn_days")
            )
        ]


def _rebuild_from_empty(engine) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {', '.join(DERIVED)}"))
        summary_days = [
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT DISTINCT CAST((started_at AT TIME ZONE 'UTC') AS DATE) FROM usage_session_summary "
                    "WHERE started_at IS NOT NULL"
                )
            )
        ]
        conn.execute(sa.text("DELETE FROM session_processor_state WHERE processor_name = 'usage_days_event_counts'"))
    repo = usage_days_repo()
    repo.refresh_sessions(_all_keys(engine))
    repo.rebuild_session_days(summary_days)
    assert repo._fill_events() == {"done": True, "steps": 1}


def _derived(engine) -> dict[str, list[tuple]]:
    with engine.connect() as conn:
        return {
            table: sorted(
                (tuple(r) for r in conn.execute(sa.text(f"SELECT * FROM {table}"))), key=lambda r: tuple(map(repr, r))
            )
            for table in DERIVED
        }


def _drain() -> None:
    for _ in range(50):
        result = usage_days_repo().apply_pending()
        assert "busy" not in result
        if result["left"] == 0:
            return
    raise AssertionError("pending marks never drained")


def _expected_sums(groups: list[dict], by_day: bool) -> dict[tuple, tuple]:
    out: dict[tuple, list[int]] = {}
    for g in groups:
        head = (g["user_id"], date.fromisoformat(g["day"])) if by_day else (g["user_id"],)
        acc = out.setdefault((*head, g["model"] or None), [0] * 9)
        if g["basis"] in ("turn", "session"):
            counts = (
                g["input"],
                g["output"],
                g["cache_read"],
                g["cache_creation"],
                g["long_prompt"]["input"],
                g["long_prompt"]["output"],
                g["long_prompt"]["cache_read"],
                g["long_prompt"]["cache_creation"],
            )
            for i, value in enumerate(counts):
                acc[i] += value
        acc[8] += g["prompts"]
    return {k: tuple(v) for k, v in out.items()}


def _sums(rows: list[tuple], by_day: bool) -> dict[tuple, tuple]:
    width = 3 if by_day else 2
    return {tuple(r[:width]): tuple(r[width:]) for r in rows}


def _assert_reads_equal_today() -> None:
    days = usage_days_repo()
    today_path = usage_repo()
    today = datetime.now(UTC).date()
    windows = [(usage_stats.period_start(p), None) for p in WINDOWS]
    windows.append((usage_stats.period_start(30), today - timedelta(days=4)))
    for since, until in windows:
        groups = today_path.activity_token_groups(since, until=until)
        for by_day in (False, True):
            assert _sums(days.token_sums(since, until, None, by_day), by_day) == _expected_sums(groups, by_day), (
                since,
                until,
                by_day,
            )
        mine = today_path.activity_token_groups(since, user_ids=["u1"], until=until)
        assert _sums(days.token_sums(since, until, ["u1"], False), False) == _expected_sums(mine, False)
        if until is None:
            assert days.activity_by_day(since) == today_path.summary_activity_by_day(None, since), since


@PROPERTY
@given(sessions=st.lists(_session, max_size=6), orphans=st.lists(_orphan, max_size=2))
def test_window_reads_equal_todays_query(engine, sessions, orphans):
    _wipe(engine)
    _seed("pg", sessions, orphans)
    usage_days_repo().refresh_sessions(_all_keys(engine))
    _assert_reads_equal_today()


_operation = st.one_of(
    st.tuples(st.just("move"), st.integers(0, 9), st.sampled_from((*USERS, None)), st.integers(0, 40)),
    st.tuples(st.just("turns"), st.integers(0, 9), st.integers(0, 3), st.integers(0, 50_000)),
    st.tuples(st.just("delete"), st.integers(0, 9)),
    st.tuples(st.just("share"), st.integers(0, 9), st.sampled_from(USERS)),
    st.tuples(st.just("events"), st.integers(0, 40), st.integers(1, 4), st.booleans()),
    st.tuples(st.just("drop_events"), st.integers(0, 40)),
    st.tuples(
        st.just("apply"),
    ),
)


def _summaries(engine) -> list[dict]:
    with engine.connect() as conn:
        return [
            dict(r._mapping) for r in conn.execute(sa.text("SELECT * FROM usage_session_summary ORDER BY session_file"))
        ]


def _turn_key(summary: dict) -> str:
    name = summary["session_file"].rsplit("/", 1)[-1]
    return name if name == f"chat-{summary['session_id']}.jsonl" else summary["session_file"]


def _apply_operation(engine, op: tuple, step: int) -> None:
    now = datetime.now(UTC) - timedelta(minutes=1)
    summaries = _summaries(engine)
    kind = op[0]
    if kind == "apply":
        usage_days_repo().apply_pending(limit=3)
        return
    if kind in ("events", "drop_events"):
        day = now - timedelta(days=op[1])
        with engine.begin() as conn:
            if kind == "drop_events":
                conn.execute(
                    sa.text("DELETE FROM usage_events WHERE CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) = :d"),
                    {"d": day.date()},
                )
                return
            for n in range(op[2]):
                conn.execute(
                    sa.text(
                        "INSERT INTO usage_events (id, session_id, session_file, username, event_type, source, "
                        "occurred_at, processor_version, user_id, skill_name) "
                        "VALUES (:id, 's', 's.jsonl', :who, 'tool_use', 'claude_code', :at, 1, :uid, :skill)"
                    ),
                    {
                        "id": f"e{step}-{n}",
                        "who": USERS[n % len(USERS)],
                        "uid": None if n % 2 else USERS[n % len(USERS)],
                        "at": day,
                        "skill": f"skill-{n % 2}" if op[3] else None,
                    },
                )
        return
    if not summaries:
        return
    target = summaries[op[1] % len(summaries)]
    if kind == "move":
        started = min(now, now - timedelta(days=op[3]))
        usage_repo().upsert_summary(
            {
                **target,
                "user_id": op[2],
                "username": op[2] or "legacy",
                "started_at": started,
                "ended_at": min(now, started + timedelta(days=1)),
            },
            processor_version=target["processor_version"],
        )
    elif kind == "turns":
        key = _turn_key(target)
        rows = [
            {
                "session_file": key,
                "session_id": target["session_id"],
                "user_id": target["user_id"],
                "surface": "claude_code",
                "turn_uuid": f"{key}#r{step}-{n}",
                "parent_uuid": None,
                "model": MODELS[n % len(MODELS)],
                "input_tokens": op[3] + n,
                "output_tokens": n,
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
                "occurred_at": target["started_at"],
                "processor_version": 10,
                "agent": None,
            }
            for n in range(op[2])
        ]
        with engine.begin() as conn:
            usage_turns_repo().replace_for_session_file_in(
                conn, key, rows, surface="claude_code", user_id=target["user_id"]
            )
    elif kind == "delete":
        with engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM usage_session_summary WHERE session_file = :f"), {"f": target["session_file"]}
            )
    elif kind == "share":
        session_id = target["session_id"]
        usage_repo().upsert_summary(
            {
                **target,
                "session_file": f"{op[2]}-shared{step}/chat-{session_id}.jsonl",
                "user_id": op[2],
                "username": op[2],
            },
            processor_version=target["processor_version"],
        )


@PROPERTY
@given(
    sessions=st.lists(_session, max_size=5),
    orphans=st.lists(_orphan, max_size=1),
    operations=st.lists(_operation, max_size=8),
)
def test_apply_pending_follows_every_write(engine, sessions, orphans, operations):
    _wipe(engine)
    _seed("pg", sessions, orphans)
    _drain()
    for step, op in enumerate(operations):
        _apply_operation(engine, op, step)
    _drain()
    applied = _derived(engine)
    _rebuild_from_empty(engine)
    assert applied == _derived(engine)
    _assert_reads_equal_today()


def _summary(session_file: str, user_id: str | None, started: datetime, ended: datetime, **over) -> dict:
    row = {
        "session_file": session_file,
        "session_id": over.pop("session_id", session_file.rsplit("/", 1)[-1].removesuffix(".jsonl")),
        "username": user_id or "legacy",
        "user_id": user_id,
        "started_at": started,
        "ended_at": ended,
        "user_messages": 2,
        "primary_model": MODELS[0],
        "input_tokens": 1_000,
        "output_tokens": 10,
    }
    row.update(over)
    return row


def _turn_day(conn, session_file: str, user_id: str, day: date, tokens: int) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO usage_turn_days (session_file, user_id, day, model, turns, placed, input_tokens, "
            "output_tokens, cache_read_tokens, cache_creation_tokens, prompts) "
            "VALUES (:f, :u, :d, :m, 1, 1, :t, 0, 0, 0, 1)"
        ),
        {"f": session_file, "u": user_id, "d": day, "m": MODELS[0], "t": tokens},
    )


def test_future_and_stray_days(engine):
    _wipe(engine)
    today = datetime.now(UTC).date()
    started = datetime.combine(today - timedelta(days=3), datetime.min.time(), UTC) + timedelta(hours=10)
    usage_repo().upsert_summary(
        _summary("u1/s.jsonl", "u1", started, started + timedelta(days=1), input_tokens=4_000, output_tokens=0),
        processor_version=13,
    )
    with engine.begin() as conn:
        _turn_day(conn, "u1/s.jsonl", "u1", today - timedelta(days=3), 1_000)
        _turn_day(conn, "u1/s.jsonl", "u1", today, 1_000)
        _turn_day(conn, "u1/s.jsonl", "u1", today + timedelta(days=1), 1_000)
        _turn_day(conn, "u1/s.jsonl", "u1", today - timedelta(days=5), 1_000)
    usage_days_repo().refresh_sessions(["u1/s.jsonl"])
    with engine.connect() as conn:
        stored = {
            r[0]: r[1]
            for r in conn.execute(sa.text("SELECT day, in_range FROM usage_activity_rows WHERE basis = 'turn'"))
        }
    assert stored == {
        today - timedelta(days=3): True,
        today: False,
        today + timedelta(days=1): False,
        today - timedelta(days=5): False,
    }
    days = usage_days_repo()
    one_day = usage_stats.period_start(1)
    assert days.token_sums(one_day, None, None, False) == []
    assert days.token_sums(usage_stats.period_start(7), None, None, False)[0][2] == 3_000
    until = today - timedelta(days=4)
    assert days.token_sums(usage_stats.period_start(30), until, None, False) == []
    _assert_reads_equal_today()


def _activity_days(engine) -> dict[tuple, int]:
    with engine.connect() as conn:
        return {
            (r[0], r[1]): int(r[2])
            for r in conn.execute(sa.text("SELECT user_id, day, prompts FROM usage_activity_days WHERE prompts > 0"))
        }


def test_summary_move_shrinks_the_old_person_day_and_grows_the_new(engine):
    _wipe(engine)
    today = datetime.now(UTC).date()
    first = datetime.combine(today - timedelta(days=2), datetime.min.time(), UTC) + timedelta(hours=9)
    other = usage_days_repo()
    usage_repo().upsert_summary(_summary("u1/a.jsonl", "u1", first, first, user_messages=3), processor_version=13)
    usage_repo().upsert_summary(_summary("u1/b.jsonl", "u1", first, first, user_messages=4), processor_version=13)
    _drain()
    assert _activity_days(engine) == {("u1", today - timedelta(days=2)): 7}
    moved = first + timedelta(days=1)
    usage_repo().upsert_summary(_summary("u1/a.jsonl", "u2", moved, moved, user_messages=3), processor_version=13)
    _drain()
    assert _activity_days(engine) == {("u1", today - timedelta(days=2)): 4, ("u2", today - timedelta(days=1)): 3}
    assert other.activity_by_day(usage_stats.period_start(7)) == usage_repo().summary_activity_by_day(
        None, usage_stats.period_start(7)
    )


def test_a_chat_key_that_becomes_shared_changes_both_sessions(engine):
    _wipe(engine)
    started = datetime.now(UTC) - timedelta(minutes=1)
    usage_repo().upsert_summary(
        _summary("u1/chat-x.jsonl", "u1", started, started, session_id="x", input_tokens=500, output_tokens=0),
        processor_version=13,
    )
    usage_turns_repo().insert_batch(
        [
            {
                "session_file": "chat-x.jsonl",
                "session_id": "x",
                "user_id": "u1",
                "turn_uuid": "x1",
                "model": MODELS[1],
                "input_tokens": 500,
                "occurred_at": started,
            }
        ]
    )
    _drain()
    since = usage_stats.period_start(7)
    assert {r[1] for r in usage_days_repo().token_sums(since, None, None, False)} == {MODELS[1], None}
    usage_repo().upsert_summary(
        _summary("u2/chat-x.jsonl", "u2", started, started, session_id="x", input_tokens=500, output_tokens=0),
        processor_version=13,
    )
    _drain()
    with engine.connect() as conn:
        bases = set(conn.execute(sa.text("SELECT session, basis FROM usage_activity_rows")).fetchall())
    assert bases == {("u1/chat-x.jsonl", "session"), ("u2/chat-x.jsonl", "session")}
    _assert_reads_equal_today()
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_session_summary WHERE session_file = 'u2/chat-x.jsonl'"))
    _drain()
    with engine.connect() as conn:
        bases = set(conn.execute(sa.text("SELECT session, basis FROM usage_activity_rows")).fetchall())
    assert bases == {("u1/chat-x.jsonl", "turn"), ("u1/chat-x.jsonl", "prompt")}
    _assert_reads_equal_today()


def _session_and_event_fixture(engine) -> None:
    now = datetime.now(UTC) - timedelta(minutes=5)
    rows = [
        _summary("u1/a.jsonl", "u1", now, now, active_seconds=60, wall_seconds=90, tool_calls=3, mcp_calls=2),
        _summary("u1/b.jsonl", "u1", now - timedelta(days=3), now, active_seconds=30, skill_invocations=2),
        _summary("old/c.jsonl", None, now - timedelta(days=1), now, username="carol", active_seconds=5),
        _summary("old/d.jsonl", None, now - timedelta(days=10), now, username="carol", user_messages=7),
        _summary("u2/e.jsonl", "u2", now - timedelta(days=20), now, tool_errors=1, tool_calls=4),
        _summary("u2/f.jsonl", "u2", now - timedelta(days=40), now, active_seconds=999),
        _summary("u3/syn.jsonl", "u3", now, now, primary_model="<synthetic>", tool_calls=0, active_seconds=0),
        _summary("u3/syn2.jsonl", "u3", now, now, primary_model="<synthetic>", tool_calls=1, active_seconds=0),
        _summary("x/none.jsonl", "u3", now, now, username=None),
    ]
    for row in rows:
        version = 9 if row["session_file"] == "u1/a.jsonl" else 13
        usage_repo().upsert_summary(row, processor_version=version)
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE usage_session_summary SET username = NULL WHERE session_file = 'x/none.jsonl'"))
        for n in range(12):
            conn.execute(
                sa.text(
                    "INSERT INTO usage_events (id, session_id, session_file, username, event_type, source, "
                    "occurred_at, processor_version, user_id, skill_name) "
                    "VALUES (:id, 's', 's.jsonl', :who, 'tool_use', 'claude_code', :at, 1, :uid, :skill)"
                ),
                {
                    "id": f"ev{n}",
                    "who": ("carol", "u1", "u2")[n % 3],
                    "uid": None if n % 3 == 0 else ("carol", "u1", "u2")[n % 3],
                    "at": now - timedelta(days=n * 3),
                    "skill": ("alpha", "beta", None)[n % 3],
                },
            )


def test_session_and_event_days_equal_todays_reads(engine):
    _wipe(engine)
    _session_and_event_fixture(engine)
    _rebuild_from_empty(engine)
    days, today_path = usage_days_repo(), usage_repo()
    today = datetime.now(UTC).date()
    for period in (7, 30):
        since = usage_stats.period_start(period)
        assert days.adoption_kpis(since) == today_path.adoption_kpis(since), period
        by_who = lambda rows: sorted(rows, key=lambda r: (str(r["user_id"]), str(r["username"])))  # noqa: E731
        assert by_who(days.adoption_top_users(since, 1000)) == by_who(today_path.adoption_top_users(since, 1000))
        assert days.adoption_top_users(since, 2) == today_path.adoption_top_users(since, 2)
        assert days.adoption_sessions_series(since.date()) == today_path.adoption_sessions_series(since.date())
        assert days.adoption_events_series(since.date()) == today_path.adoption_events_series(since.date())
        key = lambda rows: sorted(rows, key=lambda r: (r["day"], str(r["user_id"]), str(r["username"])))  # noqa: E731
        until = today - timedelta(days=1)
        assert key(days.adoption_session_days(since, until)) == key(today_path.adoption_session_days(since, until))


def test_reads_refuse_a_window_that_is_not_whole_days(engine):
    days = usage_days_repo()
    with pytest.raises(ValueError):
        days.token_sums(usage_stats.period_start(7) + timedelta(hours=1), None, None, False)
    with pytest.raises(ValueError):
        days.adoption_kpis(datetime.now(UTC).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0))


def _set_state(engine, family: str, complete: bool, cursor: str | None) -> None:
    with engine.begin() as conn:
        days_module.UsageDaysPgRepository._set_state(conn, family, complete, cursor)


def _marks(engine, kind: str, n: int, key: str | None = None) -> None:
    column, value = ("session_key", key or "s.jsonl") if kind == "session" else ("day", datetime.now(UTC).date())
    with engine.begin() as conn:
        conn.execute(
            sa.text(f"INSERT INTO usage_days_pending (kind, {column}) SELECT :kind, :v FROM generate_series(1, :n)"),
            {"kind": kind, "v": value, "n": n},
        )


def _deltas(engine, n: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_event_day_deltas (day, who, events) "
                "SELECT CURRENT_DATE, 'u1', 1 FROM generate_series(1, :n)"
            ),
            {"n": n},
        )


def test_ready_needs_marker_and_a_small_backlog_of_its_own_family(engine):
    _wipe(engine)
    days = usage_days_repo()
    assert not days.ready("activity")
    for family in FAMILIES:
        _set_state(engine, family, True, None)
    assert all(days.ready(f) for f in FAMILIES)
    _deltas(engine, BACKLOG_LIMIT)
    assert days.ready("activity") and days.ready("sessions") and not days.ready("events")
    _marks(engine, "session", BACKLOG_LIMIT - 1)
    assert days.ready("activity")
    _marks(engine, "session", 1)
    assert not days.ready("activity") and days.ready("sessions")
    days.mark_incomplete("sessions")
    assert not days.ready("sessions")


def test_apply_pending_deletes_only_what_it_read(engine, monkeypatch):
    _wipe(engine)
    started = datetime.now(UTC) - timedelta(hours=1)
    usage_repo().upsert_summary(_summary("u1/a.jsonl", "u1", started, started), processor_version=13)
    repo = usage_days_repo()
    original = days_module.UsageDaysPgRepository._refresh

    def refresh_then_write(self, conn, keys):
        conn.execute(sa.text("INSERT INTO usage_days_pending (kind, session_key) VALUES ('session', 'late.jsonl')"))
        conn.execute(sa.text("INSERT INTO usage_days_pending (kind, session_key) VALUES ('session', 'u1/a.jsonl')"))
        return original(self, conn, keys)

    monkeypatch.setattr(days_module.UsageDaysPgRepository, "_refresh", refresh_then_write)
    result = repo.apply_pending()
    assert result["sessions"] == 1 and result["summary_days"] == 1 and result["left"] == 2
    with engine.connect() as conn:
        left = conn.execute(sa.text("SELECT kind, session_key FROM usage_days_pending ORDER BY id")).fetchall()
    assert [tuple(r) for r in left] == [("session", "late.jsonl"), ("session", "u1/a.jsonl")]


def test_apply_pending_takes_every_mark_of_a_key_it_reads(engine):
    _wipe(engine)
    _marks(engine, "session", 3, "a.jsonl")
    _marks(engine, "session", 1, "b.jsonl")
    _marks(engine, "session", 2, "a.jsonl")
    result = usage_days_repo().apply_pending(limit=1)
    assert result["sessions"] == 1 and result["marks"] == 5 and result["left"] == 1
    with engine.connect() as conn:
        assert [r[0] for r in conn.execute(sa.text("SELECT session_key FROM usage_days_pending"))] == ["b.jsonl"]


def test_apply_pending_waits_for_the_lock_then_reports_busy(engine, monkeypatch):
    monkeypatch.setattr(days_module, "APPLY_LOCK_TIMEOUT", "200ms")
    with engine.begin() as conn:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": days_module.ADVISORY_LOCK})
        assert usage_days_repo().apply_pending() == {"busy": 1}
    assert "busy" not in usage_days_repo().apply_pending()


def _run_backfill(limit: int = 10) -> list[dict]:
    results = []
    for _ in range(limit):
        results.append(usage_days_repo().backfill_step(20.0))
        if results[-1] == {"complete": True}:
            return results
    raise AssertionError(results)


def test_backfill_marks_complete_only_when_compare_is_clean(engine, monkeypatch):
    _wipe(engine)
    _session_and_event_fixture(engine)
    _drain()
    usage_turns_repo().insert_batch(
        [
            {
                "session_file": "u1/a.jsonl",
                "session_id": "a",
                "user_id": "u1",
                "turn_uuid": "a1",
                "model": MODELS[0],
                "input_tokens": 1_000,
                "output_tokens": 10,
                "occurred_at": datetime.now(UTC) - timedelta(minutes=5),
            }
        ]
    )
    _drain()
    monkeypatch.setattr(days_module, "FILL_SLICE", 2)
    repo = usage_days_repo()
    first = repo.backfill_step(20.0)
    assert set(first["filled"]) == set(FAMILIES) and all(v["done"] for v in first["filled"].values())
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE usage_activity_days SET prompts = prompts + 1"))
        conn.execute(sa.text("UPDATE usage_session_days SET sessions = sessions + 1 WHERE who = 'carol'"))
    second = repo.backfill_step(20.0)
    assert second["compared"]["events"] == "complete"
    assert second["compared"]["activity"] and second["compared"]["activity"] != "complete"
    assert second["compared"]["sessions"] and second["compared"]["sessions"] != "complete"
    assert [f for f in FAMILIES if repo.ready(f)] == ["events"]
    failed = f"failed:{datetime.now(UTC).date().isoformat()}"
    assert repo.backfill_step(20.0) == {"waiting": {"activity": failed, "sessions": failed}}
    yesterday = f"failed:{(datetime.now(UTC).date() - timedelta(days=1)).isoformat()}"
    for family in ("activity", "sessions"):
        _set_state(engine, family, False, yesterday)
    _run_backfill()
    assert all(repo.ready(f) for f in FAMILIES)
    assert repo.compare("activity") == repo.compare("sessions") == repo.compare("events") == []


def test_backfill_compares_only_below_the_family_backlog(engine):
    _wipe(engine)
    _set_state(engine, "events", False, "compare")
    for family in ("activity", "sessions"):
        _set_state(engine, family, True, None)
    _deltas(engine, BACKLOG_LIMIT)
    assert usage_days_repo().backfill_step(20.0) == {"waiting": {"events": "compare"}}
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_event_day_deltas"))
    assert usage_days_repo().backfill_step(20.0) == {"compared": {"events": "complete"}}


def _many_people(engine, people: int) -> None:
    now = datetime.now(UTC) - timedelta(hours=2)
    for n in range(people):
        usage_repo().upsert_summary(_summary(f"p{n}/s.jsonl", f"p{n}", now, now), processor_version=13)


def test_compare_ignores_what_is_still_pending_up_to_a_share(engine):
    _wipe(engine)
    _many_people(engine, 60)
    _drain()
    _run_backfill()
    repo = usage_days_repo()
    usage_repo().upsert_summary(
        _summary("p1/new.jsonl", "p1", datetime.now(UTC) - timedelta(minutes=1), datetime.now(UTC)),
        processor_version=13,
    )
    assert repo.compare("activity") == []
    usage_repo().upsert_summary(
        _summary("p2/new.jsonl", "p2", datetime.now(UTC) - timedelta(minutes=1), datetime.now(UTC)),
        processor_version=13,
    )
    assert repo.compare("activity") == [f"{days_module.TOO_MUCH_PENDING}: 2 of 58"]
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_days_pending"))
    assert repo.compare("activity") and repo.compare("sessions")
    assert not [d for d in repo.compare("activity") if d.startswith(days_module.TOO_MUCH_PENDING)]


def test_compare_until_checks_settled_days_only(engine):
    _wipe(engine)
    _session_and_event_fixture(engine)
    _drain()
    _run_backfill()
    repo = usage_days_repo()
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE usage_session_days SET prompts = prompts + 1 WHERE day = :d"),
            {"d": datetime.now(UTC).date()},
        )
    assert repo.compare("sessions", days=(7,), until=yesterday) == []
    assert repo.compare("sessions", days=(7,))
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE usage_session_days SET prompts = prompts + 1 WHERE day = :d"),
            {"d": datetime.now(UTC).date() - timedelta(days=3)},
        )
    assert repo.compare("sessions", days=(7,), until=yesterday)
    for family in ("activity", "events"):
        assert repo.compare(family, days=(7,), until=yesterday) == []


def test_sessions_starting_after_the_window_end(engine):
    _wipe(engine)
    tomorrow = datetime.combine(datetime.now(UTC).date() + timedelta(days=1), datetime.min.time(), UTC)
    started = tomorrow + timedelta(hours=3)
    usage_repo().upsert_summary(
        _summary("u1/later.jsonl", "u1", started, started + timedelta(days=2), user_messages=4),
        processor_version=13,
    )
    usage_repo().upsert_summary(
        _summary("u2/later.jsonl", "u2", started, started, user_messages=6, input_tokens=700, output_tokens=0),
        processor_version=13,
    )
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_turn_days (session_file, user_id, day, model, turns, placed, input_tokens, "
                "output_tokens, cache_read_tokens, cache_creation_tokens, prompts) "
                "VALUES ('u2/later.jsonl', 'u2', :d, :m, 1, 1, 700, 0, 0, 0, NULL)"
            ),
            {"d": tomorrow.date(), "m": MODELS[1]},
        )
    _drain()
    days, today_path = usage_days_repo(), usage_repo()
    for period in (1, 7, 30):
        since = usage_stats.period_start(period)
        groups = today_path.activity_token_groups(since)
        assert groups and {g["basis"] for g in groups} == {"session", "prompt"}
        assert _sums(days.token_sums(since, None, None, False), False) == _expected_sums(groups, False)
        assert _sums(days.token_sums(since, None, None, True), True) == _expected_sums(groups, True)
        assert days.activity_by_day(since) == today_path.summary_activity_by_day(None, since)
    _assert_reads_equal_today()


def test_stored_rows_are_bounded(engine):
    _wipe(engine)
    started = datetime.now(UTC) - timedelta(days=3)
    usage_repo().upsert_summary(
        _summary("u1/forever.jsonl", "u1", started, datetime(9999, 12, 30, tzinfo=UTC)), processor_version=13
    )
    _drain()
    with engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT count(*) FROM usage_activity_rows")).scalar()
    assert 0 < rows <= 731 + 3 + 1
    _assert_reads_equal_today()


def test_events_are_inserted_in_multi_row_statements(engine):
    _wipe(engine)
    at = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    rows = [
        {
            "id": f"e{n}",
            "session_id": "s",
            "session_file": "s.jsonl",
            "username": "u1",
            "event_type": "tool_use",
            "source": "claude_code",
            "occurred_at": at,
            "user_id": "u1",
        }
        for n in range(2_500)
    ]
    usage_repo().upsert_events(rows + rows[:10], processor_version=1)
    with engine.connect() as conn:
        deltas = conn.execute(sa.text("SELECT count(*), SUM(events) FROM usage_event_day_deltas")).one()
        events = conn.execute(sa.text("SELECT count(*) FROM usage_events")).scalar()
    assert events == 2_500
    assert 1 <= deltas[0] <= 3 and deltas[1] == 2_500


def test_reset_all_deletes_events_in_batches_and_takes_them_off_their_days(engine, monkeypatch):
    from src.repositories import usage_pg

    _wipe(engine)
    _session_and_event_fixture(engine)
    with engine.begin() as conn:
        days = {
            tuple(r)
            for r in conn.execute(
                sa.text("SELECT CAST((occurred_at AT TIME ZONE 'UTC') AS DATE), -count(*) FROM usage_events GROUP BY 1")
            )
        }
        conn.execute(sa.text("DELETE FROM usage_event_day_deltas"))
    monkeypatch.setattr(usage_pg, "_EVENT_DELETE_ROWS", 5)
    out = usage_repo().reset_all()
    assert out["events"] == 12
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM usage_events")).scalar() == 0
        taken = {
            tuple(r)
            for r in conn.execute(
                sa.text("SELECT day, SUM(events) FROM usage_event_day_deltas WHERE who IS NOT NULL GROUP BY day")
            )
        }
    assert taken == days


def test_unattributed_counts_survive_a_username_equal_to_a_user_id(engine):
    _wipe(engine)
    now = datetime.now(UTC) - timedelta(minutes=5)
    usage_repo().upsert_summary(
        _summary("a/1.jsonl", "bob", now, now, username="x", user_messages=3), processor_version=13
    )
    usage_repo().upsert_summary(
        _summary("b/2.jsonl", None, now, now, username="bob", user_messages=5), processor_version=13
    )
    _drain()
    day = now.date()
    series = usage_days_repo().adoption_sessions_series(day)
    assert series == usage_repo().adoption_sessions_series(day)
    assert (series[day]["unattributed_prompts"], series[day]["unattributed_tokens"]) == (5, 1_010)
    assert usage_days_repo().compare("sessions", days=(1,)) == []


def _settled_people(engine, people: int) -> None:
    started = datetime.now(UTC) - timedelta(days=3)
    for n in range(people):
        usage_repo().upsert_summary(_summary(f"q{n}/old.jsonl", f"q{n}", started, started), processor_version=13)
    _drain()
    _run_backfill()


def test_a_session_starting_today_does_not_reach_settled_days(engine):
    _wipe(engine)
    _settled_people(engine, 3)
    repo = usage_days_repo()
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    now = datetime.now(UTC)
    usage_repo().upsert_summary(_summary("q1/new.jsonl", "q1", now, now), processor_version=13)
    assert repo.compare("activity", days=(7,), until=yesterday) == []
    real, coverage = days_module.split_coverage(repo.compare("activity"))
    assert real == [] and coverage
    older = now - timedelta(days=3)
    usage_repo().upsert_summary(_summary("q2/late.jsonl", "q2", older, older), processor_version=13)
    real, coverage = days_module.split_coverage(repo.compare("activity", days=(7,), until=yesterday))
    assert real == [] and coverage


def test_the_build_keeps_a_family_in_compare_while_only_coverage_is_missing(engine, monkeypatch):
    _wipe(engine)
    monkeypatch.setattr(days_module.UsageDaysPgRepository, "drain_pending", lambda self: {"left": 0})
    _settled_people(engine, 3)
    _set_state(engine, "activity", False, "compare")
    older = datetime.now(UTC) - timedelta(days=3)
    usage_repo().upsert_summary(_summary("q1/late.jsonl", "q1", older, older), processor_version=13)
    repo = usage_days_repo()
    assert repo.backfill_step(20.0) == {"compared": {"activity": "pending"}}
    with engine.connect() as conn:
        assert days_module.UsageDaysPgRepository._state(conn, "activity") == (False, "compare")
    _drain()
    assert repo.backfill_step(20.0) == {"compared": {"activity": "complete"}}
    assert repo.ready("activity")


def test_the_build_drains_pending_marks_before_it_compares(engine):
    _wipe(engine)
    _settled_people(engine, 3)
    _set_state(engine, "activity", False, "compare")
    older = datetime.now(UTC) - timedelta(days=3)
    usage_repo().upsert_summary(_summary("q1/late.jsonl", "q1", older, older), processor_version=13)
    repo = usage_days_repo()
    assert repo.backfill_step(20.0) == {"compared": {"activity": "complete"}}
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM usage_days_pending")).scalar() == 0


def test_the_events_fill_takes_every_delta_and_equals_the_source(engine):
    _wipe(engine)
    _session_and_event_fixture(engine)
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO usage_event_counts (day, who, events, skill_events) VALUES ('2020-01-01', 'x', 5, 0)")
        )
        assert conn.execute(sa.text("SELECT count(*) FROM usage_event_day_deltas")).scalar() > 0
    for family in ("activity", "sessions"):
        _set_state(engine, family, True, None)
    _set_state(engine, "events", False, "next:2026-11-01")
    repo = usage_days_repo()
    assert repo.backfill_step(20.0) == {"filled": {"events": {"done": True, "steps": 1}}}
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM usage_event_day_deltas")).scalar() == 0
        for table, select in (
            ("usage_event_counts", days_module._EVENT_DAY_SELECT),
            ("usage_skill_event_counts", days_module._EVENT_SKILL_DAY_SELECT),
        ):
            source = {tuple(r) for r in conn.execute(sa.text(select.format(source=days_module._EVENTS_ALL)))}
            assert {tuple(r) for r in conn.execute(sa.text(f"SELECT * FROM {table}"))} == source
    assert repo.backfill_step(20.0) == {"compared": {"events": "complete"}}
    assert repo.ready("events")
