from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg.test_usage_file_path_golden_pg import GOLDEN, _count, _process_all, _snapshot, pg_instance  # noqa: F401
from tests.session_telemetry_fixtures import fixture_dir

pytestmark = pytest.mark.integration

CLAUDE_RICH = "e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7"


def _own_named_file(tmp_path: Path) -> tuple[Path, str]:
    directory = tmp_path / "user_sessions" / "u1"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{CLAUDE_RICH}.jsonl"
    target.write_text((fixture_dir("claude_rich") / "transcript.jsonl").read_text())
    return target, f"u1/{CLAUDE_RICH}.jsonl"


def _process(path: Path, key: str) -> None:
    from services.session_processors.usage import UsageProcessor

    UsageProcessor().process_session(path, "alice@example.com", key, None, user_id="u1")


def _expected(path: Path, key: str):
    from services.session_pipeline.lib import parse_jsonl
    from services.session_processors.usage_lib import (
        MarketplaceItemLookup,
        compute_summary,
        iter_events,
        usage_event_rows,
    )

    turns = parse_jsonl(path)
    rows = usage_event_rows(
        list(iter_events(turns)),
        session_id=CLAUDE_RICH,
        session_file=key,
        username="alice@example.com",
        user_id="u1",
        lookup=MarketplaceItemLookup(),
    )
    return compute_summary(turns, rows), rows


def _assert_todays_rows(engine, path: Path, key: str) -> None:
    summary, rows = _expected(path, key)
    with engine.connect() as conn:
        stored = conn.execute(
            sa.text(
                "select tool_calls, input_tokens, output_tokens, assistant_messages, origin "
                "from usage_session_summary where session_file = :k"
            ),
            {"k": key},
        ).one()
        ids = set(conn.execute(sa.text("select id from usage_events where session_file = :k"), {"k": key}).scalars())
    assert tuple(stored) == (
        summary["tool_calls"],
        summary["input_tokens"],
        summary["output_tokens"],
        summary["assistant_messages"],
        None,
    )
    assert ids == {row["id"] for row in rows}
    assert _count(engine, "select count(*) from usage_turns where session_file = '" + key + "'") > 0


def test_a_session_with_no_telemetry_takes_todays_path_and_writes_nothing_to_the_store(pg_instance, tmp_path):
    path, key = _own_named_file(tmp_path)
    _process(path, key)
    _assert_todays_rows(pg_instance, path, key)
    assert _count(pg_instance, "select count(*) from client_sessions") == 0
    assert _count(pg_instance, "select count(*) from client_session_events") == 0
    assert _count(pg_instance, "select count(*) from jobs where kind = 'client-session-projection'") == 0


def test_a_store_that_fails_leaves_todays_rows(pg_instance, tmp_path, monkeypatch):
    def broken():
        raise RuntimeError("store down")

    monkeypatch.setattr("src.repositories.client_sessions_repo", broken)
    path, key = _own_named_file(tmp_path)
    _process(path, key)
    _assert_todays_rows(pg_instance, path, key)


def test_the_golden_rows_are_still_what_the_file_path_writes(pg_instance, tmp_path):
    import json

    _process_all(tmp_path)
    assert _snapshot(pg_instance) == json.loads(GOLDEN.read_text())
