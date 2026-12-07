from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.services import usage_stats
from app.worker import kinds_usage_turn_days_check as job
from src import llm_pricing
from src.repositories.usage_pg import UsagePgRepository
from src.repositories.usage_turns_pg import UsageTurnsPgRepository

NOW = datetime.now(UTC)
SINCE = NOW - timedelta(days=30)


@pytest.fixture
def repos(pg_engine_with_schema, monkeypatch):
    usage = UsagePgRepository(pg_engine_with_schema)
    turns = UsageTurnsPgRepository(pg_engine_with_schema)
    monkeypatch.setattr(job, "usage_turns_repo", lambda: turns)
    monkeypatch.setattr(job, "use_pg", lambda: True)
    return usage, turns


def _summary(session_file: str, user_id: str, tokens: int) -> dict:
    started = NOW - timedelta(days=2)
    return {
        "session_file": session_file,
        "session_id": session_file.rsplit("/", 1)[-1],
        "username": user_id,
        "user_id": user_id,
        "started_at": started,
        "ended_at": started + timedelta(minutes=5),
        "active_seconds": 300,
        "wall_seconds": 300,
        "user_messages": 1,
        "assistant_messages": 1,
        "tool_calls": 0,
        "tool_errors": 0,
        "primary_model": "claude-sonnet-5",
        "input_tokens": tokens,
        "output_tokens": tokens,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
    }


def _turn(session_file: str, user_id: str, tokens: int) -> dict:
    return {
        "session_file": session_file,
        "session_id": session_file.rsplit("/", 1)[-1],
        "user_id": user_id,
        "surface": "claude_code",
        "turn_uuid": "t1",
        "model": "claude-sonnet-5",
        "input_tokens": tokens,
        "output_tokens": tokens,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "occurred_at": NOW - timedelta(days=2),
    }


def _seed(usage, turns) -> None:
    usage.upsert_summary(_summary("u1/with-turns.jsonl", "u1", 10), processor_version=1)
    turns.insert_batch([_turn("u1/with-turns.jsonl", "u1", 10)])
    usage.upsert_summary(_summary("u2/no-turns.jsonl", "u2", 20), processor_version=1)
    usage.upsert_summary(_summary("u3/differs.jsonl", "u3", 99), processor_version=1)
    turns.insert_batch([_turn("u3/differs.jsonl", "u3", 5)])


def _key(rows: list[dict]) -> list:
    return sorted(rows, key=repr)


def test_marker_removes_the_lookup_arm(repos):
    usage, turns = repos
    before, _ = usage._active_session_days(SINCE)
    assert before.index("CROSS JOIN LATERAL (") < before.index("turn_totals AS")
    turns.mark_turn_rollup_complete()
    after, _ = usage._active_session_days(SINCE)
    assert "CROSS JOIN LATERAL (" not in after[: after.index("turn_totals AS")]


def test_result_is_unchanged_with_the_marker(repos):
    usage, turns = repos
    _seed(usage, turns)
    before = usage.activity_token_groups(SINCE)
    assert before
    turns.mark_turn_rollup_complete()
    assert _key(usage.activity_token_groups(SINCE)) == _key(before)


def test_check_job_rolls_up_missing_files_then_marks_complete(repos, pg_engine_with_schema):
    usage, turns = repos
    _seed(usage, turns)
    before = usage.activity_token_groups(SINCE)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_turn_days WHERE session_file = 'u1/with-turns.jsonl'"))
    assert job.run_usage_turn_days_check({}) == {"complete": True, "rolled_up": 1}
    assert turns.turn_rollup_complete()
    with pg_engine_with_schema.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT count(*) FROM usage_turn_days WHERE session_file = 'u1/with-turns.jsonl'")
        ).scalar_one()
    assert rows == 1
    assert _key(usage.activity_token_groups(SINCE)) == _key(before)
    assert job.run_usage_turn_days_check({}) == {"complete": True}


def test_price_is_resolved_once_per_model(monkeypatch):
    calls: list = []
    real = llm_pricing.resolve_price

    def counting(model, *args, **kwargs):
        calls.append(model)
        return real(model, *args, **kwargs)

    monkeypatch.setattr(llm_pricing, "resolve_price", counting)
    rows = [
        {
            "user_id": "u",
            "session": f"s{i}",
            "basis": "turn",
            "model": "claude-sonnet-5" if i % 2 else "claude-opus-5",
            "turns": 1,
            "input_tokens": 10,
            "output_tokens": 10,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
            "prompts": 0,
        }
        for i in range(50)
    ]
    usage_stats._fold(rows)
    assert len(calls) <= 2
