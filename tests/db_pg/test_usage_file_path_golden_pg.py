from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "fixtures" / "sessions" / "usage_file_path_golden.json"
CHAT_ID = "c0ffee00-0000-4000-8000-000000000001"
_COPIES = {
    "u1/claude-rich.jsonl": ROOT / "fixtures" / "session_telemetry" / "claude_rich" / "transcript.jsonl",
    "u1/claude-subagent.jsonl": ROOT / "fixtures" / "session_telemetry" / "claude_subagent_tool" / "transcript.jsonl",
    "u1/codex-rollout.jsonl": ROOT / "fixtures" / "codex" / "rollout-turns.jsonl",
    "u1/usage-mixed.jsonl": ROOT / "fixtures" / "sessions" / "usage" / "mixed.jsonl",
}
_EVENT_COLUMNS = (
    "id",
    "session_id",
    "session_file",
    "username",
    "user_id",
    "event_uuid",
    "parent_uuid",
    "event_type",
    "tool_name",
    "skill_name",
    "subagent_type",
    "command_name",
    "is_error",
    "source",
    "ref_id",
    "model",
    "cwd",
    "occurred_at",
    "processor_version",
    "friction_tags",
)
_SUMMARY_COLUMNS = (
    "session_file",
    "session_id",
    "username",
    "user_id",
    "started_at",
    "ended_at",
    "active_seconds",
    "wall_seconds",
    "user_messages",
    "assistant_messages",
    "tool_calls",
    "tool_errors",
    "skill_invocations",
    "subagent_dispatches",
    "mcp_calls",
    "slash_commands",
    "distinct_tools",
    "distinct_skills",
    "primary_model",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "processor_version",
)
_TURN_COLUMNS = (
    "session_file",
    "session_id",
    "user_id",
    "surface",
    "turn_uuid",
    "parent_uuid",
    "model",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "occurred_at",
    "processor_version",
)


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import use_pg

    assert use_pg()
    yield pg_engine_with_schema
    db_pg.dispose()


def _chat_lines() -> list[dict]:
    base = {"sessionId": CHAT_ID, "parentUuid": None}
    return [
        {
            **base,
            "type": "user",
            "uuid": "c-u1",
            "timestamp": "2026-10-01T09:00:00.000Z",
            "message": {"role": "user", "content": "hello"},
        },
        {
            **base,
            "type": "assistant",
            "uuid": "c-a1",
            "parentUuid": "c-u1",
            "timestamp": "2026-10-01T09:00:04.000Z",
            "message": {
                "role": "assistant",
                "model": "claude-opus-5",
                "content": [{"type": "text", "text": "hi"}],
                "usage": {"input_tokens": 7, "output_tokens": 9},
            },
        },
    ]


def _process_all(tmp_path: Path) -> None:
    from services.session_processors.usage import UsageProcessor

    user_dir = tmp_path / "user_sessions" / "u1"
    user_dir.mkdir(parents=True, exist_ok=True)
    sources: list[tuple[str, Path]] = []
    for key, source in _COPIES.items():
        target = tmp_path / "user_sessions" / key
        target.write_text(source.read_text())
        sources.append((key, target))
    chat = user_dir / f"chat-{CHAT_ID}.jsonl"
    chat.write_text("\n".join(json.dumps(line) for line in _chat_lines()) + "\n")
    sources.append((f"u1/chat-{CHAT_ID}.jsonl", chat))
    for key, path in sources:
        UsageProcessor().process_session(path, "alice@example.com", key, None, user_id="u1")


def _rows(engine, table: str, columns: tuple[str, ...], order: str) -> list[dict]:
    with engine.connect() as conn:
        result = conn.execute(sa.text(f"SELECT {', '.join(columns)} FROM {table} ORDER BY {order}")).mappings().all()
    return [dict(r) for r in result]


def _utc(value):
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return str(value)


def _snapshot(engine) -> dict:
    return json.loads(
        json.dumps(
            {
                "usage_events": _rows(engine, "usage_events", _EVENT_COLUMNS, "session_file, id"),
                "usage_session_summary": _rows(engine, "usage_session_summary", _SUMMARY_COLUMNS, "session_file"),
                "usage_turns": _rows(engine, "usage_turns", _TURN_COLUMNS, "session_file, turn_uuid"),
            },
            default=_utc,
            sort_keys=True,
        )
    )


@pytest.mark.skipif(os.environ.get("AGNES_WRITE_USAGE_GOLDEN") != "1", reason="writes the golden snapshot on request")
def test_write_the_golden_snapshot(pg_instance, tmp_path):
    _process_all(tmp_path)
    GOLDEN.write_text(json.dumps(_snapshot(pg_instance), indent=1, sort_keys=True) + "\n")


def test_the_file_path_writes_exactly_the_golden_rows(pg_instance, tmp_path):
    _process_all(tmp_path)
    snapshot = _snapshot(pg_instance)
    assert snapshot["usage_events"] and snapshot["usage_turns"] and len(snapshot["usage_session_summary"]) == 5
    assert snapshot == json.loads(GOLDEN.read_text())


def _count(engine, sql: str) -> int:
    with engine.connect() as conn:
        return conn.execute(sa.text(sql)).scalar_one()


def test_processing_a_file_twice_keeps_every_row_and_sets_no_origin_or_agent(pg_instance, tmp_path):
    _process_all(tmp_path)
    first = _snapshot(pg_instance)
    _process_all(tmp_path)
    assert _snapshot(pg_instance) == first == json.loads(GOLDEN.read_text())
    assert _count(pg_instance, "SELECT count(*) FROM usage_session_summary WHERE origin IS NOT NULL") == 0
    assert _count(pg_instance, "SELECT count(*) FROM usage_turns WHERE agent IS NOT NULL") == 0
    assert _count(pg_instance, "SELECT count(*) FROM usage_session_summary WHERE username IS NULL") == 0
