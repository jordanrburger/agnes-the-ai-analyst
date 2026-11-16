from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


@pytest.fixture
def asks(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u1', 'u1@example.com', 'U One')"))
    from src.repositories import memory_question_asks_repo

    return memory_question_asks_repo()


def _ask(repo, key: str, channel: str = "chat", chat_id: str | None = None, **fields):
    return repo.record(
        question_id=key, question_key=key, subject=key, user_id="u1", channel=channel, chat_id=chat_id, **fields
    )


def test_counts_expiry_and_one_offer_per_chat(asks):
    first = _ask(asks, "q1", chat_id="c1")
    assert _ask(asks, "q2", chat_id="c1") is None
    second = _ask(asks, "q3", chat_id="c2")
    _ask(asks, "q4", channel="inbox", routed_as="curator")
    asks.settle(first["id"], user_id="u1", outcome="answered")
    assert asks.settle(first["id"], user_id="u1", outcome="not_me") is None
    assert [row["id"] for row in asks.expire_before(datetime.now(UTC) + timedelta(seconds=1), channel="chat")] == [
        second["id"]
    ]
    assert asks.get(second["id"])["outcome"] == "expired"
    since = datetime.now(UTC) - timedelta(days=7)
    assert asks.counts_since(since, channel="chat") == {
        "asked": 2,
        "answered": 1,
        "not_me": 0,
        "dismissed": 0,
        "expired": 1,
        "open": 0,
    }
    assert asks.counts_since(since, channel="inbox")["open"] == 1
