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


def _one(lab, sql: str, **params):
    with lab.connect() as conn:
        return [dict(r) for r in conn.execute(sa.text(sql), params).mappings().all()]


def test_only_decision_rights_make_an_answer_binding(lab, monkeypatch):
    from src.company_decisions import offers, rights

    assert not [i for i in offers.items_for(_user("teacher")) if "mem_arr" in i.item_ids]
    items = offers.items_for(_user("anna"))
    clash = [i for i in items if i.kind == "rule_vs_definition"]
    assert [i.item_ids for i in clash] == [("mem_arr",)]
    assert [r.statement for r in clash[0].readings] == [DEFINITION, RULE]
    assert not [i for i in items if "mem_renewal" in i.item_ids and i.kind == "rule_vs_definition"]

    monkeypatch.setattr(rights, "user_holds_rights", lambda user_id, domain_id: user_id == "anna")
    card = offers.offer_after_turn(_user("anna"), chat_id="c1", turn_id="t1", text="What was our ARR in October?")
    assert card is not None and card["kind"] == "rule_vs_definition" and card["binding"] is True
    again = offers.offer_after_turn(_user("anna"), chat_id="c1", turn_id="t2", text="And ARR in September?")
    assert again["offer_id"] == card["offer_id"]
    assert offers.offer_after_turn(_user("ben"), chat_id="c2", turn_id="t1", text="How is churn defined?") is None
    ben = offers.offer_after_turn(_user("ben"), chat_id="c3", turn_id="t1", text="Show ARR by segment")
    cara = offers.offer_after_turn(_user("cara"), chat_id="c4", turn_id="t1", text="ARR by region")
    assert ben["binding"] is False

    answered = offers.answer(ben["offer_id"], user=_user("ben"), reading="B")
    assert answered["outcome"] == "answered"
    assert _one(lab, "SELECT id FROM company_decisions") == []
    filed = _one(lab, "SELECT id, status, origin, requested_by FROM decision_requests")
    assert [(r["status"], r["origin"], r["requested_by"]) for r in filed] == [("open", "person", "ben")]
    assert [i for i in offers.items_for(_user("cara")) if i.kind == "rule_vs_definition"]

    settled = offers.answer(card["offer_id"], user=_user("anna"), reading="A")
    assert settled["outcome"] == "settled"
    decisions = _one(lab, "SELECT id, statement, decided_by_user_id, status FROM company_decisions")
    assert [(r["statement"], r["decided_by_user_id"], r["status"]) for r in decisions] == [
        (DEFINITION, "anna", "active")
    ]
    retire = _one(lab, "SELECT id FROM improvement_proposals WHERE action = 'retire' AND target_id = 'mem_arr'")
    assert len(retire) == 1
    closed = _one(lab, "SELECT status, decision_id FROM decision_requests WHERE id = :i", i=filed[0]["id"])
    assert [(r["status"], r["decision_id"]) for r in closed] == [("decided", decisions[0]["id"])]

    disagreed = offers.answer(cara["offer_id"], user=_user("cara"), reading="B")
    assert disagreed["outcome"] == "disagreed"
    review = _one(
        lab,
        "SELECT status, origin, origin_ref FROM decision_requests WHERE id = "
        "(SELECT result_ref FROM decision_offers WHERE id = :o)",
        o=cara["offer_id"],
    )
    assert [(r["status"], r["origin"], r["origin_ref"]) for r in review] == [
        ("open", "decision_review", decisions[0]["id"])
    ]
    assert not [i for i in offers.items_for(_user("cara")) if i.kind == "rule_vs_definition"]


def test_an_open_card_follows_the_topic_and_facts_need_a_curator(lab, monkeypatch):
    from src.company_decisions import offers
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo

    card = offers.offer_after_turn(_user("anna"), chat_id="c1", turn_id="t1", text="ARR for October")
    moved = offers.offer_after_turn(_user("anna"), chat_id="c2", turn_id="t1", text="ARR for November")
    assert moved["offer_id"] == card["offer_id"] and moved["turn_id"] == "t1"
    assert offers.offer_for_chat("c1", _user("anna")) is None

    fact = next(i for i in offers.items_for(_user("ben")) if i.key.startswith("unconfirmed:mem_renewal:"))
    shown = offers.for_link(_user("ben"), fact.public_id)
    assert shown["binding"] is False
    assert offers.answer(shown["offer_id"], user=_user("ben"), reading="no")["outcome"] == "answered"
    assert memory_items_repo().get("mem_renewal", reader=MemoryReader.organisation())["status"] == "active"

    monkeypatch.setattr(offers, "_curated", lambda user_id: None if user_id == "cara" else set())
    curated = offers.for_link(_user("cara"), fact.public_id)
    assert curated["binding"] is True
    assert offers.answer(curated["offer_id"], user=_user("cara"), reading="no")["outcome"] == "settled"
    assert memory_items_repo().get("mem_renewal", reader=MemoryReader.organisation())["status"] != "active"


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
    assert offers.answer(shown["offer_id"], user=_user("cara"), reading="B")["outcome"] == "answered"
    asker = _one(lab, "SELECT kind FROM notifications WHERE user_id = 'anna'")
    assert "decision_offer_answered" in {r["kind"] for r in asker}


def test_an_unanswered_ask_closes_after_two_weeks(lab, monkeypatch):
    from src.artifacts import share_notify
    from src.company_decisions import offers

    monkeypatch.setattr(share_notify, "send_user_chat", lambda user_id, text: "not_linked")
    card = offers.offer_after_turn(_user("anna"), chat_id="c1", turn_id="t1", text="ARR for the board deck")
    offers.ask(card["offer_id"], user=_user("anna"), target_id="cara")
    later = datetime.now(UTC) + timedelta(days=15)
    shown = offers.offer_after_turn(_user("cara"), chat_id="c7", turn_id="t1", text="Plan my week", now=later)
    assert shown is None
    asks = _one(lab, "SELECT outcome FROM decision_offers WHERE user_id = 'cara' AND asked_by = 'anna'")
    assert [r["outcome"] for r in asks] == ["closed"]
    told = _one(lab, "SELECT body FROM notifications WHERE user_id = 'anna' AND kind = 'decision_offer_answered'")
    assert ["two weeks" in r["body"] for r in told] == [True]


def test_conflict_answers_combine_into_one_tally(lab):
    from src.company_decisions import offers
    from src.repositories import decision_offers_repo

    repo = decision_offers_repo()
    answers = (
        ("ben", "A", "conflict:p1:old"),
        ("teacher", "B", "conflict:p1:old"),
        ("ben", "B", "conflict:p1:new"),
        ("cara", "A", "conflict:p1:new"),
    )
    for user_id, reading, key in answers:
        row = repo.record(item_key=key, item_kind="two_answers", subject="s", user_id=user_id, surface="link")
        repo.settle(row["id"], user_id=user_id, outcome="answered", reading=reading, result_ref="drq_1")
    context = offers._with_tally("Decide which holds.", "drq_1", "conflict:p1:new", _user("anna"), "B")
    again = offers._with_tally(context, "drq_1", "conflict:p1:new", _user("anna"), "B")
    assert again == context
    assert context.startswith("Decide which holds.")
    assert context.endswith("A (1): Cara\nB (2): Ben, Anna")


def test_a_conflict_answer_after_an_edit_reaches_reviewers_with_the_new_statement(lab, tmp_path, monkeypatch):
    from app import instance_config
    from src.company_decisions import offers
    from src.repositories import improvement_proposals_repo

    monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "instance.yaml").write_text("company_decisions:\n  enabled: true\n")
    instance_config.reset_cache()
    assert instance_config.get_company_decisions_enabled()
    proposals = improvement_proposals_repo()
    detail = " Count each renewal line once, net of credits, in the month it renews." * 20
    first = "Value renewals at the contracted ARR on the renewal date." + detail
    conflict = proposals.create(
        action="resolve_conflict",
        subject="Renewal values",
        target_id="mem_renewal",
        payload={
            "title": "Renewal values",
            "entities": [],
            "scope": "all",
            "conflict_item_ids": [],
            "statement": first,
        },
        created_by="improvement-agent",
        status="verified",
    )
    card = offers.for_link(
        _user("ben"), next(i for i in offers.items_for(_user("ben")) if i.kind == "two_answers").public_id
    )
    assert offers.answer(card["offer_id"], user=_user("ben"), reading="B")["outcome"] == "answered"
    before = _one(lab, "SELECT id, origin, context FROM decision_requests")
    assert len(before) == 1 and "B (1): Ben" in before[0]["context"]
    assert f"Full wording of B: {first}" in before[0]["context"] and len(before[0]["context"]) <= 4000
    assert before[0]["origin"] == "memory_conflict"

    edited = "Value renewals at the invoiced ARR on the renewal date." + detail
    proposals.set_payload_value(conflict["id"], "statement", edited)
    fresh = next(i for i in offers.items_for(_user("cara")) if i.kind == "two_answers")
    assert fresh.readings[1].statement == edited
    card = offers.for_link(_user("cara"), fresh.public_id)
    assert offers.answer(card["offer_id"], user=_user("cara"), reading="B")["outcome"] == "answered"
    after = _one(lab, "SELECT id, origin, readings, context FROM decision_requests WHERE id <> :i", i=before[0]["id"])
    assert len(after) == 1 and after[0]["origin"] == "person"
    assert any(edited.startswith(r["statement"].rstrip("…")) for r in after[0]["readings"] if r["label"] == "B")
    assert f"Full wording of B: {edited}" in after[0]["context"] and len(after[0]["context"]) <= 4000
    assert "B (1): Cara" in after[0]["context"]
    untouched = _one(lab, "SELECT context FROM decision_requests WHERE id = :i", i=before[0]["id"])
    assert untouched[0]["context"] == before[0]["context"]


def test_long_readings_each_keep_their_share_of_the_request():
    from src.company_decisions import offers
    from src.company_decisions.open_items import OpenItem, Reading

    a, b = "a " * 900, "b " * 900
    item = OpenItem(
        key="k", kind="two_answers", subject="s", question="q", readings=(Reading("A", a, ""), Reading("B", b, ""))
    )
    context = offers._with_full_wording("Decide.", item)
    assert "Full wording of A: a a" in context and "Full wording of B: b b" in context
    assert len(context) <= len("Decide.") + offers.FULL_WORDING_MAX
    assert offers._with_full_wording(context, item) == context
