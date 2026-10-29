from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.integration


@pytest.fixture
def seeded(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import usage_repo

    now = datetime.now(UTC)
    base = {
        "started_at": now - timedelta(minutes=5),
        "ended_at": now,
        "uploaded_at": now,
        "active_seconds": 10,
        "tool_calls": 1,
        "primary_model": "claude-x",
        "input_tokens": 5,
    }
    repo = usage_repo()
    repo.upsert_summary(
        {**base, "session_file": "u1/a.jsonl", "session_id": "a", "username": "a@x"}, processor_version=1
    )
    repo.upsert_summary(
        {
            **base,
            "session_file": "telemetry/b.jsonl",
            "session_id": "b",
            "username": None,
            "user_id": None,
            "origin": "telemetry",
        },
        processor_version=1,
    )
    yield repo
    db_pg.dispose()


def test_an_unassigned_session_is_listed_but_never_counted_as_a_user(seeded):
    repo = seeded
    since = datetime.now(UTC) - timedelta(days=1)
    kpis = repo.sessions_kpis({"since": since, "anchor": "uploaded"})
    assert (kpis["sessions_total"], kpis["distinct_users"]) == (2, 1)
    assert [u["value"] for u in repo.sessions_facets(since)["users"]] == ["a@x"]
    adoption = repo.adoption_kpis(since)
    assert (adoption["sessions"], adoption["active_users"]) == (1, 1)
    assert [u["username"] for u in repo.adoption_top_users(since)] == ["a@x"]


def test_the_digest_session_count_skips_an_unassigned_session(seeded):
    from src.repositories import reports_repo

    now = datetime.now(UTC)
    assert reports_repo().session_count(now - timedelta(days=1), now + timedelta(minutes=1)) == 1
