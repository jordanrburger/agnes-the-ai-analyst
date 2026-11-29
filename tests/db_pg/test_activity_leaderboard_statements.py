from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event

from app.services import activity_summary as act
from src.db_pg import get_engine
from src.repositories import user_group_members_repo, user_groups_repo, users_repo, usage_repo

WARM_STATEMENT_BUDGET = 4


def _add_member(index: int, started: datetime) -> None:
    uid = f"member{index}"
    users_repo().create(id=uid, email=f"{uid}@test.com", name=uid)
    group = user_groups_repo().create(name=f"team-{index}", description="")
    user_group_members_repo().add_member(uid, group["id"], source="admin")
    usage_repo().upsert_summary(
        {
            "session_file": f"{uid}/s.jsonl",
            "session_id": f"s-{index}",
            "username": f"{uid}@test.com",
            "user_id": uid,
            "started_at": started,
            "ended_at": started + timedelta(minutes=5),
            "active_seconds": 300,
            "wall_seconds": 300,
            "user_messages": 1,
            "assistant_messages": 1,
            "tool_calls": 1,
            "tool_errors": 0,
            "primary_model": "claude-sonnet-5",
            "input_tokens": 10,
            "output_tokens": 10,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
        },
        processor_version=1,
    )


def _warm_statements(viewer: str) -> list[str]:
    statements: list[str] = []
    engine = get_engine()

    def _count(conn, cursor, statement, parameters, context, executemany):
        statements.append(" ".join(statement.split())[:80])

    event.listen(engine, "before_cursor_execute", _count)
    try:
        act.build_activity_leaderboard(viewer, 30)
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    return statements


def test_warm_leaderboard_statement_count_does_not_grow_with_groups(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("statement count is measured on the Postgres engine")
    monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
    started = datetime.now(timezone.utc) - timedelta(hours=1)
    for i in range(3):
        _add_member(i, started)
    assert act.build_activity_leaderboard("member0", 30)["state"] == "ready"

    few = _warm_statements("member0")
    for i in range(3, 12):
        _add_member(i, started)
    many = _warm_statements("member1")

    assert len(few) == len(many) <= WARM_STATEMENT_BUDGET, (few, many)
