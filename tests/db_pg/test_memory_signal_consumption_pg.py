from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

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


def _row(ordinal, statement="Bench means the is_bench flag."):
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


def _capture(repo, thread="c1", end=T0, rows=None):
    repo.replace_for_conversation(
        source="chat",
        thread_id=thread,
        conversation_end=end,
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[_row(0)] if rows is None else rows,
    )


def test_a_new_capture_is_unconsumed_until_marked(repo):
    _capture(repo)
    pending = repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10)
    assert [(p["source"], p["thread_id"]) for p in pending] == [("chat", "c1")]
    assert (
        repo.mark_consumed(
            source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION, conversation_end=T0
        )
        is True
    )
    assert repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10) == []


def test_an_empty_capture_is_still_offered_once(repo):
    _capture(repo, rows=[])
    assert len(repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10)) == 1
    assert (
        repo.signals_for_conversation(source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION) == []
    )


def test_a_newer_capture_makes_the_conversation_eligible_again(repo):
    _capture(repo)
    repo.mark_consumed(source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION, conversation_end=T0)
    _capture(repo, end=T0 + timedelta(minutes=5), rows=[_row(0), _row(1, "Fiscal year starts in July.")])
    pending = repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10)
    assert [p["thread_id"] for p in pending] == ["c1"]
    signals = repo.signals_for_conversation(source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION)
    assert [s["signal_ordinal"] for s in signals] == [0, 1]


def test_marking_an_outdated_state_does_nothing(repo):
    _capture(repo, end=T0 + timedelta(minutes=5))
    assert (
        repo.mark_consumed(
            source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION, conversation_end=T0
        )
        is False
    )
    assert len(repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10)) == 1


def test_pending_captures_are_not_offered(repo):
    repo.record_incomplete(
        source="chat",
        thread_id="c9",
        conversation_end=T0,
        prompt_version=SIGNALS_PROMPT_VERSION,
        knowledge_signals=[],
        max_attempts=3,
    )
    assert repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10) == []


def test_the_limit_is_respected(repo):
    for i in range(3):
        _capture(repo, thread=f"c{i}")
    assert len(repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=2)) == 2
