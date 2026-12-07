from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import sqlalchemy as sa

from src.accounts.moves import move_ref
from src.accounts.references import REFS
from src.repositories.usage_days_pg import UsageDaysPgRepository
from src.repositories.usage_pg import UsagePgRepository
from src.repositories.usage_turns_pg import UsageTurnsPgRepository

REPO_ROOT = Path(__file__).resolve().parents[2]

_REVISION = "261204_usage_days"
_DELTAS_REVISION = "261207_event_day_deltas"
_TABLES = {
    "usage_activity_rows",
    "usage_activity_days",
    "usage_activity_day_sessions",
    "usage_session_days",
    "usage_event_counts",
    "usage_skill_event_counts",
    "usage_days_pending",
    "usage_event_day_deltas",
}


def _summary(session_file: str, started_at: datetime | None, **over):
    row = {
        "session_file": session_file,
        "session_id": session_file,
        "user_id": "u1",
        "username": "alice",
        "started_at": started_at,
        "ended_at": started_at,
    }
    row.update(over)
    return row


def _marks(engine) -> set[tuple]:
    with engine.connect() as conn:
        return {tuple(r) for r in conn.execute(sa.text("SELECT kind, session_key, day FROM usage_days_pending")).all()}


def _clear(engine) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_days_pending"))


def _insert_events(
    conn, session_file: str, stamps: list[datetime], user_id: str | None = "u1", skill: str | None = None
) -> None:
    for i, stamp in enumerate(stamps):
        conn.execute(
            sa.text(
                "INSERT INTO usage_events (id, session_id, session_file, username, event_type, source, "
                "occurred_at, processor_version, user_id, skill_name) "
                "VALUES (:id, :sf, :sf, 'alice', 'tool_use', 'claude_code', :at, 1, :uid, :skill)"
            ),
            {"id": f"{session_file}-{i}", "sf": session_file, "at": stamp, "uid": user_id, "skill": skill},
        )


def _deltas(engine, after: int = 0) -> tuple[int, set[tuple]]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT id, day, who, skill_name, events, skill_events FROM usage_event_day_deltas WHERE id > :a"),
            {"a": after},
        ).all()
    return max([after, *(r[0] for r in rows)]), {tuple(r[1:]) for r in rows}


def _module(revision: str):
    import importlib.util

    path = REPO_ROOT / "migrations" / "versions" / f"{revision}.py"
    spec = importlib.util.spec_from_file_location(f"revision_{revision}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(engine, step) -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            step()


def _reads_equal_today(engine) -> None:
    since = datetime(2026, 11, 1, tzinfo=UTC)
    days, today_path = UsageDaysPgRepository(engine), UsagePgRepository(engine)
    assert days.adoption_events_series(since.date()) == today_path.adoption_events_series(since.date())
    assert days.adoption_kpis(since)["distinct_skills"] == today_path.adoption_kpis(since)["distinct_skills"]


def test_summary_upsert_marks_session_and_day(pg_engine_with_schema):
    repo = UsagePgRepository(pg_engine_with_schema)
    started = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)
    expected = {("session", "u1/a.jsonl", None), ("summary_day", None, date(2026, 12, 1))}
    repo.upsert_summary(_summary("u1/a.jsonl", started), processor_version=1)
    assert _marks(pg_engine_with_schema) == expected
    _clear(pg_engine_with_schema)
    repo.upsert_summary(_summary("u1/a.jsonl", started), processor_version=1)
    assert _marks(pg_engine_with_schema) == expected


def test_summary_without_start_adds_no_day(pg_engine_with_schema):
    UsagePgRepository(pg_engine_with_schema).upsert_summary(_summary("u1/n.jsonl", None), processor_version=1)
    assert _marks(pg_engine_with_schema) == {("session", "u1/n.jsonl", None)}


def test_summary_move_marks_old_and_new_day(pg_engine_with_schema):
    repo = UsagePgRepository(pg_engine_with_schema)
    repo.upsert_summary(_summary("u1/a.jsonl", datetime(2026, 12, 1, 10, tzinfo=UTC)), processor_version=1)
    _clear(pg_engine_with_schema)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text("UPDATE usage_session_summary SET started_at = :at WHERE session_file = 'u1/a.jsonl'"),
            {"at": datetime(2026, 12, 3, 2, tzinfo=UTC)},
        )
    assert _marks(pg_engine_with_schema) == {
        ("session", "u1/a.jsonl", None),
        ("summary_day", None, date(2026, 12, 1)),
        ("summary_day", None, date(2026, 12, 3)),
    }


def test_summary_delete_marks_session_and_day(pg_engine_with_schema):
    repo = UsagePgRepository(pg_engine_with_schema)
    repo.upsert_summary(_summary("u1/a.jsonl", datetime(2026, 12, 2, 10, tzinfo=UTC)), processor_version=1)
    _clear(pg_engine_with_schema)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_session_summary WHERE session_file = 'u1/a.jsonl'"))
    assert _marks(pg_engine_with_schema) == {
        ("session", "u1/a.jsonl", None),
        ("summary_day", None, date(2026, 12, 2)),
    }


def test_turn_days_refresh_marks_session(pg_engine_with_schema):
    repo = UsageTurnsPgRepository(pg_engine_with_schema)
    turn = {
        "session_file": "u1/t.jsonl",
        "session_id": "t",
        "user_id": "u1",
        "surface": "claude_code",
        "turn_uuid": "t1",
        "parent_uuid": None,
        "model": "claude-opus-5",
        "input_tokens": 1,
        "output_tokens": 2,
        "cache_read_tokens": 3,
        "cache_creation_tokens": 4,
        "occurred_at": datetime(2026, 12, 1, 10, tzinfo=UTC),
        "processor_version": 10,
        "agent": None,
    }
    with pg_engine_with_schema.begin() as conn:
        repo.replace_for_session_file_in(conn, "u1/t.jsonl", [turn], surface="claude_code", user_id="u1")
    assert ("session", "u1/t.jsonl", None) in _marks(pg_engine_with_schema)
    _clear(pg_engine_with_schema)
    with pg_engine_with_schema.begin() as conn:
        repo.replace_for_session_file_in(conn, "u1/t.jsonl", [], surface="claude_code", user_id="u1")
    assert _marks(pg_engine_with_schema) == {("session", "u1/t.jsonl", None)}


def test_events_write_one_delta_per_day_and_person_per_statement(pg_engine_with_schema):
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_events (id, session_id, session_file, username, event_type, source, "
                "occurred_at, processor_version, user_id) "
                "SELECT 'e' || g, 's', 's.jsonl', 'alice', 'tool_use', 'claude_code', "
                "CASE WHEN g % 2 = 0 THEN CAST(:one AS timestamptz) ELSE CAST(:two AS timestamptz) END, 1, 'u1' "
                "FROM generate_series(1, 500) g"
            ),
            {"one": datetime(2026, 12, 1, 10, tzinfo=UTC), "two": datetime(2026, 12, 2, 10, tzinfo=UTC)},
        )
    assert _deltas(pg_engine_with_schema)[1] == {
        (date(2026, 12, 1), "u1", None, 250, 0),
        (date(2026, 12, 2), "u1", None, 250, 0),
    }
    assert _marks(pg_engine_with_schema) == set()


def test_event_writes_become_deltas_and_reads_stay_exact(pg_engine_with_schema):
    engine = pg_engine_with_schema
    one, two = date(2026, 12, 1), date(2026, 12, 2)
    with engine.begin() as conn:
        _insert_events(conn, "a", [datetime(2026, 12, 1, 10, tzinfo=UTC)] * 2, skill="alpha")
        _insert_events(conn, "b", [datetime(2026, 12, 2, 10, tzinfo=UTC)])
    seen, rows = _deltas(engine)
    assert rows == {(one, "u1", None, 1, 1), (one, None, "alpha", 1, 0), (two, "u1", None, 1, 0)}
    _reads_equal_today(engine)
    steps = (
        (
            "UPDATE usage_events SET user_id = 'u2' WHERE id = 'a-0'",
            {(one, "u1", None, -1, -1), (one, "u2", None, 1, 1)},
        ),
        (
            "UPDATE usage_events SET skill_name = 'beta' WHERE id = 'a-1'",
            {(one, None, "alpha", -1, 0), (one, None, "beta", 1, 0)},
        ),
        ("UPDATE usage_events SET friction_tags = '{\"x\": 1}'", set()),
        (
            "UPDATE usage_events SET skill_name = 'gamma' WHERE id = 'b-0'",
            {(two, "u1", None, 0, 1), (two, None, "gamma", 1, 0)},
        ),
        ("DELETE FROM usage_events WHERE id = 'a-0'", {(one, "u2", None, -1, -1), (one, None, "alpha", -1, 0)}),
    )
    for statement, expected in steps:
        with engine.begin() as conn:
            conn.execute(sa.text(statement))
        seen, rows = _deltas(engine, seen)
        assert rows == expected, statement
        _reads_equal_today(engine)
    result = UsageDaysPgRepository(engine).apply_pending()
    assert result["left"] == 0 and result["event_deltas"] == 13
    assert _deltas(engine)[1] == set()
    _reads_equal_today(engine)
    with engine.connect() as conn:
        people = {
            tuple(r) for r in conn.execute(sa.text("SELECT day, who, events, skill_events FROM usage_event_counts"))
        }
        skills = {
            tuple(r) for r in conn.execute(sa.text("SELECT day, skill_name, events FROM usage_skill_event_counts"))
        }
    assert people == {(one, "u1", 1, 1), (two, "u1", 1, 1)}
    assert skills == {(one, "beta", 1), (two, "gamma", 1)}


def test_deleting_a_persons_events_on_a_day_drops_them_from_the_series(pg_engine_with_schema):
    engine = pg_engine_with_schema
    one = date(2026, 12, 1)
    with engine.begin() as conn:
        _insert_events(conn, "a", [datetime(2026, 12, 1, 10, tzinfo=UTC)] * 2, skill="alpha")
        _insert_events(conn, "b", [datetime(2026, 12, 1, 11, tzinfo=UTC)], user_id="u2")
    days = UsageDaysPgRepository(engine)
    days.apply_pending()
    assert days.adoption_events_series(one)[one]["active_users"] == 2
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_events WHERE user_id = 'u1'"))
    assert days.adoption_events_series(one) == {one: {"active_users": 1, "skill_events": 0}}
    _reads_equal_today(engine)
    days.apply_pending()
    assert days.adoption_events_series(one) == {one: {"active_users": 1, "skill_events": 0}}
    _reads_equal_today(engine)
    with engine.connect() as conn:
        assert {tuple(r) for r in conn.execute(sa.text("SELECT who, events FROM usage_event_counts"))} == {("u2", 1)}
        assert conn.execute(sa.text("SELECT count(*) FROM usage_skill_event_counts")).scalar() == 0


_OLD_MARKER = "usage_days_events"
_OLD_TABLES = ("usage_event_days", "usage_event_skill_days")


def _set_old_marker(conn) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO session_processor_state "
            "(processor_name, session_file, username, processed_at, items_extracted, file_hash) "
            "VALUES (:p, '__rollup__', 'system', now(), 1, NULL) "
            "ON CONFLICT (processor_name, session_file) DO UPDATE SET items_extracted = 1, file_hash = NULL"
        ),
        {"p": _OLD_MARKER},
    )


def _markers(conn) -> set[str]:
    return {
        r[0]
        for r in conn.execute(
            sa.text("SELECT processor_name FROM session_processor_state WHERE session_file = '__rollup__'")
        )
    }


def _existing(conn, names) -> set[str]:
    return {
        r[0]
        for r in conn.execute(
            sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename = ANY(:t)"),
            {"t": list(names)},
        )
    }


def test_the_deltas_migration_keeps_old_tables_and_sends_old_reads_to_the_source(pg_engine_with_schema):
    engine = pg_engine_with_schema
    module = _module(_DELTAS_REVISION)
    _run(engine, module.downgrade)
    try:
        with engine.begin() as conn:
            _insert_events(conn, "a", [datetime(2026, 12, 1, 10, tzinfo=UTC)])
            _set_old_marker(conn)
            UsageDaysPgRepository._set_state(conn, "sessions", True, None)
        assert _marks(engine) == {("event_day", None, date(2026, 12, 1))}
    finally:
        _run(engine, module.upgrade)
    with engine.connect() as conn:
        assert _existing(conn, _OLD_TABLES) == set(_OLD_TABLES)
        old_state = conn.execute(
            sa.text(
                "SELECT items_extracted, file_hash FROM session_processor_state "
                "WHERE processor_name = :p AND session_file = '__rollup__'"
            ),
            {"p": _OLD_MARKER},
        ).one()
        assert tuple(old_state) == (0, f"failed:{datetime.now(UTC).date().isoformat()}")
        assert UsageDaysPgRepository._state(conn, "events") == (False, None)
        assert UsageDaysPgRepository._state(conn, "sessions") == (True, None)
    with engine.begin() as conn:
        _insert_events(conn, "b", [datetime(2026, 12, 2, 10, tzinfo=UTC)])
    assert _deltas(engine)[1] == {(date(2026, 12, 2), "u1", None, 1, 0)}
    assert _marks(engine) == {("event_day", None, date(2026, 12, 1))}
    UsageDaysPgRepository(engine).apply_pending()
    assert _marks(engine) == set()


def test_old_code_running_after_the_upgrade_changes_nothing_the_new_code_reads(pg_engine_with_schema):
    engine = pg_engine_with_schema
    with engine.begin() as conn:
        _insert_events(conn, "a", [datetime(2026, 12, 1, 10, tzinfo=UTC)], skill="alpha")
    days = UsageDaysPgRepository(engine)
    days.backfill_step(20.0)
    days.apply_pending()

    def snapshot() -> tuple:
        with engine.connect() as conn:
            return (
                UsageDaysPgRepository._state(conn, "events"),
                sorted(tuple(r) for r in conn.execute(sa.text("SELECT * FROM usage_event_counts"))),
                sorted(tuple(r) for r in conn.execute(sa.text("SELECT * FROM usage_skill_event_counts"))),
                days.adoption_events_series(date(2026, 12, 1)),
            )

    before = snapshot()
    assert before[0] == (False, "compare") and before[1]
    with engine.begin() as conn:
        _set_old_marker(conn)
        conn.execute(sa.text("TRUNCATE usage_event_days, usage_event_skill_days"))
        conn.execute(
            sa.text("INSERT INTO usage_event_days (day, who, events, skill_events) VALUES ('2026-12-01', 'u1', 7, 7)")
        )
        conn.execute(
            sa.text(
                "UPDATE session_processor_state SET items_extracted = 0, file_hash = 'compare' "
                "WHERE processor_name = :p AND session_file = '__rollup__'"
            ),
            {"p": _OLD_MARKER},
        )
    assert snapshot() == before


def test_account_merge_marks_both_people(pg_engine_with_schema):
    repo = UsagePgRepository(pg_engine_with_schema)
    repo.upsert_summary(
        _summary("old/a.jsonl", datetime(2026, 12, 1, 10, tzinfo=UTC), user_id="old"), processor_version=1
    )
    with pg_engine_with_schema.begin() as conn:
        _insert_events(conn, "old/a.jsonl", [datetime(2026, 12, 2, 10, tzinfo=UTC)], user_id="old")
        conn.execute(
            sa.text(
                "INSERT INTO usage_turn_days (session_file, user_id, day, model, turns, placed, input_tokens, "
                "output_tokens, cache_read_tokens, cache_creation_tokens) "
                "VALUES ('old/a.jsonl', 'old', '2026-12-01', 'm', 1, 1, 1, 1, 1, 1)"
            )
        )
    _clear(pg_engine_with_schema)
    seen = _deltas(pg_engine_with_schema)[0]
    tables = {"usage_session_summary", "usage_turn_days", "usage_events"}
    refs = [r for r in REFS if r.table in tables and r.column == "user_id" and r.policy == "move"]
    assert {r.table for r in refs} == tables
    with pg_engine_with_schema.begin() as conn:
        for ref in refs:
            assert move_ref(conn, ref, "old", "new").moved == 1
    assert _marks(pg_engine_with_schema) == {
        ("session", "old/a.jsonl", None),
        ("summary_day", None, date(2026, 12, 1)),
    }
    assert _deltas(pg_engine_with_schema, seen)[1] == {
        (date(2026, 12, 2), "old", None, -1, 0),
        (date(2026, 12, 2), "new", None, 1, 0),
    }


def test_delete_by_user_marks(pg_engine_with_schema):
    repo = UsagePgRepository(pg_engine_with_schema)
    repo.upsert_summary(_summary("u1/a.jsonl", datetime(2026, 12, 1, 10, tzinfo=UTC)), processor_version=1)
    with pg_engine_with_schema.begin() as conn:
        _insert_events(conn, "u1/a.jsonl", [datetime(2026, 12, 2, 10, tzinfo=UTC)])
    _clear(pg_engine_with_schema)
    seen = _deltas(pg_engine_with_schema)[0]
    repo.purge_for_user("u1")
    assert _marks(pg_engine_with_schema) == {
        ("session", "u1/a.jsonl", None),
        ("summary_day", None, date(2026, 12, 1)),
    }
    assert _deltas(pg_engine_with_schema, seen)[1] == {(date(2026, 12, 2), "u1", None, -1, 0)}


def test_downgrade_removes_triggers_and_tables(pg_engine_with_schema):
    module = _module(_REVISION)
    deltas = _module(_DELTAS_REVISION)

    def present() -> tuple[set[str], int, int]:
        with pg_engine_with_schema.connect() as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename = ANY(:t)"),
                    {"t": sorted(_TABLES)},
                )
            }
            triggers = conn.execute(
                sa.text("SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'trg_usage_days_%' AND NOT tgisinternal")
            ).scalar()
            functions = conn.execute(
                sa.text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'usage_days_mark_%'")
            ).scalar()
        return tables, int(triggers or 0), int(functions or 0)

    assert present() == (_TABLES, 9, 9)
    _run(pg_engine_with_schema, deltas.downgrade)
    _run(pg_engine_with_schema, module.downgrade)
    try:
        assert present() == (set(), 0, 0)
    finally:
        _run(pg_engine_with_schema, module.upgrade)
        _run(pg_engine_with_schema, deltas.upgrade)
    assert present() == (_TABLES, 9, 9)
