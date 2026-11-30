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


def test_decision_cards_share_the_chat_and_weekly_limits(asks, monkeypatch):
    from types import SimpleNamespace

    from src.corporate_memory import question_asks
    from src.repositories import decision_offers_repo

    question = SimpleNamespace(question_id="q9", question_key="q9", subject="s", member_keys=("q9",))
    for name in ("_directory", "load_people", "_domain_ids"):
        monkeypatch.setattr(question_asks, name, lambda *a: None)
    monkeypatch.setattr(question_asks, "question_is_offerable", lambda *a: True)
    monkeypatch.setattr(question_asks, "reaches", lambda *a, **k: True)
    monkeypatch.setattr(question_asks, "wants_offers", lambda user: True)
    monkeypatch.setattr(question_asks, "match", lambda text, candidates, **k: (candidates[0], "lexical"))
    monkeypatch.setattr(question_asks, "_topic_ids", lambda chat_id: frozenset())
    monkeypatch.setattr(question_asks, "_embedder", lambda: None)
    user = {"id": "u1"}

    def card(chat_id: str, surface: str = "web") -> None:
        decision_offers_repo().record(
            item_key=chat_id, item_kind="not_confirmed", subject="s", user_id="u1", surface=surface, chat_id=chat_id
        )

    card("c1")
    assert question_asks.offer_after_turn(user, chat_id="c1", turn_id="t1", text="s") is None
    card("cc", surface="claude_code")
    assert question_asks.eligible_for(user, questions=[question]) == [question]
    card("c2")
    assert question_asks.eligible_for(user, questions=[question]) == []
