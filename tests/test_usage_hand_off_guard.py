from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_session_processor_usage import _fresh_db

FIXTURES = Path(__file__).parent / "fixtures" / "sessions" / "usage"
NAMES = ["simple_bash.jsonl", "subagent.jsonl", "mixed.jsonl", "tool_error.jsonl"]


def _store_must_not_be_touched(*args, **kwargs):
    raise AssertionError("the session store must not be touched on a DuckDB instance")


def _session_id(turns: list[dict], session_key: str) -> str:
    return next((t["sessionId"] for t in turns if t.get("sessionId")), session_key)


@pytest.mark.parametrize("name", NAMES)
def test_a_duckdb_instance_never_touches_the_store(name, tmp_path, monkeypatch):
    from services.session_pipeline.lib import parse_jsonl
    from services.session_processors.usage import UsageProcessor
    from services.session_processors.usage_lib import MarketplaceItemLookup, compute_summary, iter_events, usage_event_rows
    from src.repositories import usage_repo

    conn = _fresh_db(tmp_path, monkeypatch)
    monkeypatch.setattr("src.repositories.client_sessions_repo", _store_must_not_be_touched)
    path = FIXTURES / name
    key = f"u1/{name}"
    UsageProcessor().process_session(path, "alice@example.com", key, conn, user_id="u1")

    turns = parse_jsonl(path)
    rows = usage_event_rows(
        list(iter_events(turns)),
        session_id=_session_id(turns, key),
        session_file=key,
        username="alice@example.com",
        user_id="u1",
        lookup=MarketplaceItemLookup(),
    )
    expected = compute_summary(turns, rows)
    summary = usage_repo().get_session_summary(key)
    assert summary["tool_calls"] == expected["tool_calls"]
    assert summary["input_tokens"] == expected["input_tokens"]
    assert conn.execute("SELECT COUNT(*) FROM usage_events WHERE session_file = ?", [key]).fetchone()[0] == len(rows)
