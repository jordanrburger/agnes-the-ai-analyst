from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import sqlalchemy as sa

from src.accounts.moves import move_ref
from src.accounts.references import REFS
from src.repositories.usage_pg import UsagePgRepository
from src.repositories.usage_turns_pg import UsageTurnsPgRepository

REPO_ROOT = Path(__file__).resolve().parents[2]

_REVISION = "261204_usage_days"
_TABLES = {
    "usage_activity_rows",
    "usage_activity_days",
    "usage_activity_day_sessions",
    "usage_session_days",
    "usage_event_days",
    "usage_event_skill_days",
    "usage_days_pending",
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


def _insert_events(conn, session_file: str, stamps: list[datetime], user_id: str = "u1") -> None:
    for i, stamp in enumerate(stamps):
        conn.execute(
            sa.text(
                "INSERT INTO usage_events (id, session_id, session_file, username, event_type, source, "
                "occurred_at, processor_version, user_id) "
                "VALUES (:id, :sf, :sf, 'alice', 'tool_use', 'claude_code', :at, 1, :uid)"
            ),
            {"id": f"{session_file}-{i}", "sf": session_file, "at": stamp, "uid": user_id},
        )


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


def test_events_mark_each_day_once_per_statement(pg_engine_with_schema):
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
    with pg_engine_with_schema.connect() as conn:
        rows = conn.execute(sa.text("SELECT kind, day FROM usage_days_pending ORDER BY day")).all()
    assert [tuple(r) for r in rows] == [("event_day", date(2026, 12, 1)), ("event_day", date(2026, 12, 2))]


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
    tables = {"usage_session_summary", "usage_turn_days", "usage_events"}
    refs = [r for r in REFS if r.table in tables and r.column == "user_id" and r.policy == "move"]
    assert {r.table for r in refs} == tables
    with pg_engine_with_schema.begin() as conn:
        for ref in refs:
            assert move_ref(conn, ref, "old", "new").moved == 1
    assert _marks(pg_engine_with_schema) == {
        ("session", "old/a.jsonl", None),
        ("summary_day", None, date(2026, 12, 1)),
        ("event_day", None, date(2026, 12, 2)),
    }


def test_delete_by_user_marks(pg_engine_with_schema):
    repo = UsagePgRepository(pg_engine_with_schema)
    repo.upsert_summary(_summary("u1/a.jsonl", datetime(2026, 12, 1, 10, tzinfo=UTC)), processor_version=1)
    with pg_engine_with_schema.begin() as conn:
        _insert_events(conn, "u1/a.jsonl", [datetime(2026, 12, 2, 10, tzinfo=UTC)])
    _clear(pg_engine_with_schema)
    repo.purge_for_user("u1")
    assert _marks(pg_engine_with_schema) == {
        ("session", "u1/a.jsonl", None),
        ("summary_day", None, date(2026, 12, 1)),
        ("event_day", None, date(2026, 12, 2)),
    }


def test_downgrade_removes_triggers_and_tables(pg_engine_with_schema):
    import importlib.util

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = REPO_ROOT / "migrations" / "versions" / f"{_REVISION}.py"
    spec = importlib.util.spec_from_file_location("usage_days_revision", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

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

    def run(step) -> None:
        with pg_engine_with_schema.begin() as conn:
            with Operations.context(MigrationContext.configure(conn)):
                step()

    assert present() == (_TABLES, 9, 9)
    run(module.downgrade)
    try:
        assert present() == (set(), 0, 0)
    finally:
        run(module.upgrade)
    assert present() == (_TABLES, 9, 9)
