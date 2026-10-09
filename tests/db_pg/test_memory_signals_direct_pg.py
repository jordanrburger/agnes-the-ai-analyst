from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from src.session_analysis.record import SIGNALS_PROMPT_VERSION

pytestmark = pytest.mark.pg

T0 = datetime(2026, 10, 1, 10, tzinfo=UTC)


@pytest.fixture
def repo(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import memory_signals_repo

    return memory_signals_repo()


def _analysed(ordinal=0, statement="Bench means the is_bench flag."):
    return {
        "signal_ordinal": ordinal,
        "user_id": "u1",
        "signal_kind": "user_taught",
        "subject": "definition of bench",
        "statement": statement,
        "evidence_quote": "bench is the is_bench flag",
        "evidence_turn_ids": [2],
        "audience_hint": "org-wide",
        "entities": ["is_bench"],
        "pii_findings": [],
        "model": "m",
    }


def _insert_capture(engine, *, thread="s1", tool_call_id="n1"):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_signals (id, source, thread_id, signal_ordinal, prompt_version, user_id, "
                "signal_kind, subject, statement, origin, turn_id, tool_call_id, confirmed_by_user) VALUES "
                "(:id, 'chat', :thread, 0, 0, 'u1', 'user_taught', 'fiscal year', 'Our fiscal year starts in July.', "
                "'explicit_capture', 't1', :call, true)"
            ),
            {"id": f"msig_{tool_call_id}", "thread": thread, "call": tool_call_id},
        )


def test_two_captures_in_one_turn_are_two_rows(repo, pg_engine_with_schema):
    _insert_capture(pg_engine_with_schema, tool_call_id="n1")
    _insert_capture(pg_engine_with_schema, tool_call_id="n2")
    with pg_engine_with_schema.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM memory_signals")).scalar() == 2


def test_the_same_capture_cannot_be_stored_twice(repo, pg_engine_with_schema):
    _insert_capture(pg_engine_with_schema, tool_call_id="n1")
    with pytest.raises(sa.exc.IntegrityError):
        with pg_engine_with_schema.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO memory_signals (id, source, thread_id, signal_ordinal, prompt_version, "
                    "signal_kind, subject, origin, turn_id, tool_call_id) VALUES "
                    "('msig_dup', 'chat', 's1', 0, 0, 'user_taught', 'x', 'explicit_capture', 't1', 'n1')"
                )
            )


def test_reanalysing_a_conversation_keeps_its_captures(repo, pg_engine_with_schema):
    _insert_capture(pg_engine_with_schema, thread="s1")
    repo.replace_for_conversation(
        source="chat", thread_id="s1", conversation_end=T0, prompt_version=SIGNALS_PROMPT_VERSION, rows=[_analysed()]
    )
    with pg_engine_with_schema.connect() as conn:
        origins = sorted(r[0] for r in conn.execute(sa.text("SELECT origin FROM memory_signals")))
    assert origins == ["explicit_capture", "session_analysis"]


def test_a_conversations_signals_exclude_its_captures(repo, pg_engine_with_schema):
    _insert_capture(pg_engine_with_schema, thread="s1")
    repo.replace_for_conversation(
        source="chat", thread_id="s1", conversation_end=T0, prompt_version=SIGNALS_PROMPT_VERSION, rows=[_analysed()]
    )
    rows = repo.signals_for_conversation(source="chat", thread_id="s1", prompt_version=SIGNALS_PROMPT_VERSION)
    assert [r["origin"] for r in rows] == ["session_analysis"]


def test_purging_a_conversation_deletes_its_captures(repo, pg_engine_with_schema):
    _insert_capture(pg_engine_with_schema, thread="s1")
    assert repo.delete_threads([("chat", "s1")]) == 1
