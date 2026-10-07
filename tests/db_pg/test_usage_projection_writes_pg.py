from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa


@pytest.fixture
def usage(pg_engine_with_schema):
    from src.repositories.usage_pg import UsagePgRepository

    return UsagePgRepository(pg_engine_with_schema)


def _summary(**over) -> dict:
    row = {
        "session_file": "telemetry/s1.jsonl",
        "session_id": "s1",
        "username": "a@x",
        "user_id": "u1",
        "started_at": datetime(2026, 10, 5, tzinfo=UTC),
        "input_tokens": 3,
    }
    row.update(over)
    return row


def _event(event_id: str, session_file: str) -> dict:
    return {
        "id": event_id,
        "session_id": "s1",
        "session_file": session_file,
        "username": "a@x",
        "user_id": "u1",
        "event_type": "tool_use",
        "tool_name": "Bash",
        "source": "builtin",
        "occurred_at": datetime(2026, 10, 5, tzinfo=UTC),
    }


def _one(engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(sa.text(sql), params).scalar()


def test_a_summary_keeps_its_origin_when_a_later_write_sends_none(usage, pg_engine_with_schema):
    usage.upsert_summary(_summary(origin="telemetry"), processor_version=13)
    usage.upsert_summary(_summary(input_tokens=9), processor_version=13)
    assert _one(pg_engine_with_schema, "select origin from usage_session_summary") == "telemetry"
    assert _one(pg_engine_with_schema, "select input_tokens from usage_session_summary") == 9


def test_a_file_summary_has_no_origin(usage, pg_engine_with_schema):
    usage.upsert_summary(_summary(session_file="u1/f.jsonl"), processor_version=13)
    assert _one(pg_engine_with_schema, "select origin from usage_session_summary") is None


def test_a_summary_may_have_no_user(usage, pg_engine_with_schema):
    usage.upsert_summary(_summary(username=None, user_id=None), processor_version=13)
    assert _one(pg_engine_with_schema, "select count(*) from usage_session_summary where username is null") == 1


def test_upsert_summary_in_writes_inside_the_callers_transaction(usage, pg_engine_with_schema):
    with pytest.raises(RuntimeError):
        with pg_engine_with_schema.begin() as conn:
            usage.upsert_summary_in(conn, _summary(origin="telemetry"), processor_version=13)
            raise RuntimeError("abort")
    assert _one(pg_engine_with_schema, "select count(*) from usage_session_summary") == 0


def test_replace_events_in_drops_the_files_stale_rows_and_leaves_others(usage, pg_engine_with_schema):
    usage.upsert_events([_event("stale", "telemetry/s1.jsonl"), _event("other", "u1/f.jsonl")], processor_version=13)
    with pg_engine_with_schema.begin() as conn:
        assert (
            usage.replace_events_in(
                conn, "telemetry/s1.jsonl", [_event("fresh", "telemetry/s1.jsonl")], processor_version=13
            )
            == 1
        )
    with pg_engine_with_schema.connect() as conn:
        ids = sorted(r[0] for r in conn.execute(sa.text("select id from usage_events")))
    assert ids == ["fresh", "other"]
