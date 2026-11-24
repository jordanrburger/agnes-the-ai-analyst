from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

DEFINITION = "Annual Recurring Revenue. MRR multiplied by 12."
RULE = "Compute ARR as account.current_mrr × 12 rather than from arr_contracted."


@pytest.fixture
def lab(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    with pg_engine_with_schema.begin() as conn:
        for user_id in ("teacher", "anna", "ben", "cara"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name) VALUES (:i, :e, :n)"),
                {"i": user_id, "e": f"{user_id}@example.com", "n": user_id.title()},
            )
    from src.company_decisions import open_items
    from src.repositories import glossary_repo, memory_items_repo

    glossary_repo().create(id="g_arr", term="ARR", definition=DEFINITION)
    memory_items_repo().create_item(
        item_id="mem_arr",
        title="ARR source: current MRR instead of contracted ARR",
        statement=RULE,
        entities=["ARR"],
        scope="all",
        domain_ids=[],
        provenance="proposal",
        proposal_id=None,
        created_by="teacher",
    )
    memory_items_repo().create_item(
        item_id="mem_renewal",
        title="Renewal values use ARR",
        statement="Value renewals and opportunities in ARR, not the order total.",
        entities=["ARR"],
        scope="all",
        domain_ids=[],
        provenance="proposal",
        proposal_id=None,
        created_by="teacher",
    )
    monkeypatch.setattr(open_items, "approval_policy", lambda: "auto")
    return pg_engine_with_schema


def _user(user_id: str) -> dict:
    from src.repositories import users_repo

    return users_repo().get_by_id(user_id)


def test_arr_clash_is_offered_settled_once_and_reaches_the_next_person(lab):
    from src.company_decisions import offers

    items = offers.items_for(_user("anna"))
    clash = [i for i in items if i.kind == "rule_vs_definition"]
    assert [i.item_ids for i in clash] == [("mem_arr",)]
    assert [r.statement for r in clash[0].readings] == [DEFINITION, RULE]
    assert not [i for i in items if "mem_renewal" in i.item_ids and i.kind == "rule_vs_definition"]

    card = offers.offer_after_turn(_user("anna"), chat_id="c1", turn_id="t1", text="What was our ARR in October?")
    assert card is not None and card["kind"] == "rule_vs_definition"
    again = offers.offer_after_turn(_user("anna"), chat_id="c1", turn_id="t2", text="And ARR in September?")
    assert again["offer_id"] == card["offer_id"]
    assert offers.offer_after_turn(_user("ben"), chat_id="c2", turn_id="t1", text="How is churn defined?") is None
    late = offers.offer_after_turn(_user("ben"), chat_id="c3", turn_id="t1", text="Show ARR by segment")

    settled = offers.answer(card["offer_id"], user=_user("anna"), reading="A")
    assert settled["outcome"] == "settled"
    rows = lab.connect().execute(sa.text("SELECT statement, decided_by_user_id, status FROM company_decisions")).all()
    assert [(r.statement, r.decided_by_user_id, r.status) for r in rows] == [(DEFINITION, "anna", "active")]
    retire = (
        lab.connect()
        .execute(
            sa.text("SELECT count(*) FROM improvement_proposals WHERE action = 'retire' AND target_id = 'mem_arr'")
        )
        .scalar()
    )
    assert retire == 1

    assert not [i for i in offers.items_for(_user("cara")) if i.kind == "rule_vs_definition"]
    disagreed = offers.answer(late["offer_id"], user=_user("ben"), reading="B")
    assert disagreed["outcome"] == "disagreed"


def test_weekly_limit_and_not_me(lab):
    from src.company_decisions import offers
    from src.repositories import decision_offers_repo

    repo = decision_offers_repo()
    for n in range(3):
        repo.record(
            item_key=f"k{n}", item_kind="not_confirmed", subject="s", user_id="cara", surface="web", chat_id=f"x{n}"
        )
    assert offers.eligible(_user("cara")) == []
    assert offers.eligible(_user("cara"), now=datetime.now(UTC) + timedelta(days=8)) != []

    card = offers.offer_after_turn(_user("ben"), chat_id="c9", turn_id="t1", text="ARR this quarter")
    offers.not_me(card["offer_id"], user=_user("ben"))
    keys = {i.key for i in offers.eligible(_user("ben"), now=datetime.now(UTC) + timedelta(days=8))}
    assert card and offers.items_for(_user("ben")) and not [k for k in keys if k.startswith("clash:mem_arr")]
    counts = repo.counts_since(datetime.now(UTC) - timedelta(days=1))
    assert counts["shown"] == 4 and counts["not_me"] == 1


def test_an_ask_reaches_the_colleague_in_their_next_conversation(lab, monkeypatch):
    from src.artifacts import share_notify
    from src.company_decisions import offers
    from src.repositories import decision_offers_repo

    monkeypatch.setattr(share_notify, "send_user_chat", lambda user_id, text: "not_linked")
    card = offers.offer_after_turn(_user("anna"), chat_id="c1", turn_id="t1", text="ARR for the board deck")
    sent = offers.ask(card["offer_id"], user=_user("anna"), target_id="cara", note="Board deck needs one number")
    assert sent["sent_to"] == {"name": "Cara", "channel": "conversation"}

    for n in range(3):
        decision_offers_repo().record(
            item_key=f"k{n}", item_kind="not_confirmed", subject="s", user_id="cara", surface="web", chat_id=f"x{n}"
        )
    shown = offers.offer_after_turn(_user("cara"), chat_id="c7", turn_id="t1", text="What is on my plate today?")
    assert shown["asked_by"] == "Anna" and shown["note"] == "Board deck needs one number"
    assert offers.offer_after_turn(_user("cara"), chat_id="c8", turn_id="t1", text="And tomorrow?") is None
    assert offers.answer(shown["offer_id"], user=_user("cara"), reading="B")["outcome"] == "settled"
