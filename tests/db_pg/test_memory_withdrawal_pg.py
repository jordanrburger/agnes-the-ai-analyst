from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.pg

KAI = "keboola_kai_memory"
T0 = datetime(2026, 10, 1, 10, tzinfo=UTC)
REASON = "its only evidence, a Kai note, was deleted upstream"


@pytest.fixture
def store(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import improvement_proposals_repo, memory_domains_repo, memory_items_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    memory_domains_repo().ensure_seed(domain_id="md_data", slug="data", name="Data")
    return improvement_proposals_repo(), memory_items_repo()


def _payload(statement, domain_ids=("md_finance",)):
    return {
        "title": "fiscal year",
        "statement": statement,
        "entities": [],
        "audience": "all",
        "domain_ids": list(domain_ids),
        "conflict_item_ids": [],
    }


def _kai_signal(external_id="n1", statement="Our fiscal year starts in July."):
    return {"source": KAI, "thread_id": f"conn1/{external_id}", "statement": statement, "conversation_end": T0}


def _kai_evidence(external_id="n1", statement="Our fiscal year starts in July.", user_id=None):
    return {
        "evidence_kind": "signal",
        "source": KAI,
        "thread_id": f"conn1/{external_id}",
        "user_id": user_id,
        "signal_kind": "user_taught",
        "statement": statement,
        "approved_upstream": True,
    }


def _chat_evidence(thread="s1", user_id="u1", statement="Our fiscal year starts in July."):
    return {
        "evidence_kind": "signal",
        "source": "chat",
        "thread_id": thread,
        "user_id": user_id,
        "signal_kind": "user_taught",
        "statement": statement,
    }


def _approve(proposals, *, action, statement, evidence, target_id=None, domain_ids=("md_finance",)):
    from src.corporate_memory.review import decide

    proposal = proposals.create(
        action=action,
        subject="fiscal year",
        payload=_payload(statement, domain_ids),
        target_id=target_id,
        evidence=evidence,
    )
    return decide(proposal["id"], decision="approve", actor_id="admin1")["item"]


def _open_proposals(proposals, item_id, action):
    return [
        p
        for p in proposals.list(limit=None)
        if p["target_id"] == item_id and p["action"] == action and p["status"] in ("unverified", "verified")
    ]


def test_an_item_whose_only_evidence_is_one_note_gets_a_retire_proposal(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    from src.corporate_memory.checks import request_memory_checks
    from src.corporate_memory.improvement_agent import IMPROVEMENT_AGENT_ACTOR

    proposals, items = store
    item = _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_kai_evidence()])
    result = withdraw_evidence([_kai_signal()])
    assert result["withdrawn_evidence"] == 1
    assert result["update_proposals"] == []
    assert result["recheck_items"] == []
    (retire_id,) = result["retire_proposals"]
    assert result["checks"] == request_memory_checks([retire_id])
    retire = proposals.get(retire_id)
    assert retire["action"] == "retire"
    assert retire["target_id"] == item["id"]
    assert retire["status"] == "unverified"
    assert retire["created_by"] == IMPROVEMENT_AGENT_ACTOR
    assert retire["payload"] == {
        "title": "fiscal year",
        "statement": "Our fiscal year starts in July.",
        "reason": REASON,
        "domain_ids": ["md_finance"],
        "conflict_item_ids": [],
        "audience": "all",
    }
    (evidence,) = retire["evidence"]
    assert evidence["evidence_kind"] == "withdrawal"
    assert (evidence["source"], evidence["thread_id"]) == (KAI, "conn1/n1")
    assert evidence["withdrawn_at"] is None
    assert items.get(item["id"])["status"] == "active"


def test_signals_from_the_signal_repository_withdraw_their_evidence(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    from src.repositories import memory_signals_repo

    proposals, items = store
    signals = memory_signals_repo()
    signals.upsert_external(
        source=KAI,
        source_ref="conn1",
        external_id="n1",
        statement="Our fiscal year starts in July.",
        subject="fiscal year",
        pii_findings=[],
        conversation_end=T0,
        approved_upstream=True,
    )
    item = _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_kai_evidence()])
    withdrawn = signals.withdraw_external(source=KAI, source_ref="conn1", external_ids=["n1"])
    result = withdraw_evidence(withdrawn)
    assert len(result["retire_proposals"]) == 1
    assert items.get(item["id"])["status"] == "active"


def test_an_item_with_a_note_and_a_chat_signal_gets_no_proposal(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    item = _approve(
        proposals,
        action="create",
        statement="Our fiscal year starts in July.",
        evidence=[_kai_evidence(), _chat_evidence()],
    )
    result = withdraw_evidence([_kai_signal()])
    assert result["withdrawn_evidence"] == 1
    assert result["retire_proposals"] == []
    assert result["update_proposals"] == []
    assert result["recheck_items"] == [item["id"]]
    assert result["checks"]["proposal_ids"] == []
    assert _open_proposals(proposals, item["id"], "retire") == []
    assert items.get(item["id"])["status"] == "active"


def test_an_item_refined_by_the_note_gets_an_update_back_to_the_chat_revision(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    item = _approve(
        proposals,
        action="create",
        statement="Our fiscal year starts in July.",
        evidence=[_chat_evidence()],
        domain_ids=("md_data",),
    )
    _approve(
        proposals,
        action="update",
        target_id=item["id"],
        statement="Our fiscal year starts on 1 July.",
        evidence=[_kai_evidence(statement="Our fiscal year starts on 1 July.")],
    )
    assert items.get(item["id"])["revision"] == 2
    result = withdraw_evidence([_kai_signal(statement="Our fiscal year starts on 1 July.")])
    assert result["retire_proposals"] == []
    assert result["recheck_items"] == []
    (update_id,) = result["update_proposals"]
    assert result["checks"]["proposal_ids"] == [update_id]
    update = proposals.get(update_id)
    assert update["action"] == "update"
    assert update["target_id"] == item["id"]
    assert update["payload"]["statement"] == "Our fiscal year starts in July."
    assert update["payload"]["domain_ids"] == ["md_data"]
    (evidence,) = update["evidence"]
    assert evidence["evidence_kind"] == "withdrawal"
    assert (evidence["source"], evidence["thread_id"]) == (KAI, "conn1/n1")
    current = items.get(item["id"])
    assert current["status"] == "active"
    assert current["statement"] == "Our fiscal year starts on 1 July."


def test_withdrawing_twice_does_not_open_a_second_retire(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    item = _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_kai_evidence()])
    first = withdraw_evidence([_kai_signal()])
    assert len(first["retire_proposals"]) == 1
    second = withdraw_evidence([_kai_signal()])
    assert second["withdrawn_evidence"] == 0
    assert second["retire_proposals"] == []
    proposals.restore_evidence(source=KAI, thread_id="conn1/n1")
    third = withdraw_evidence([_kai_signal()])
    assert third["withdrawn_evidence"] == 1
    assert third["retire_proposals"] == []
    assert len(_open_proposals(proposals, item["id"], "retire")) == 1
    assert items.get(item["id"])["status"] == "active"


def test_support_on_an_open_proposal_drops_once_its_evidence_is_withdrawn(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    proposal = proposals.create(
        action="create",
        subject="fiscal year",
        payload=_payload("Our fiscal year starts in July."),
        evidence=[_chat_evidence(user_id="u1"), _kai_evidence(user_id="u2")],
    )
    assert proposal["support_distinct_users"] == 2
    result = withdraw_evidence([_kai_signal()])
    assert result["withdrawn_evidence"] == 1
    assert result["retire_proposals"] == result["update_proposals"] == result["recheck_items"] == []
    after = proposals.get(proposal["id"])
    assert after["status"] == "unverified"
    assert after["support_distinct_users"] == 1
    withdrawn = [e for e in after["evidence"] if e["source"] == KAI]
    assert len(withdrawn) == 1 and withdrawn[0]["withdrawn_at"] is not None
    assert items.count() == 0


def test_restoring_evidence_clears_the_withdrawal_and_support(store):
    proposals, _ = store
    proposal = proposals.create(
        action="create",
        subject="fiscal year",
        payload=_payload("Our fiscal year starts in July."),
        evidence=[_kai_evidence(user_id="u2")],
    )
    assert proposals.withdraw_evidence_rows(source=KAI, thread_id="conn1/n1") == [proposal["id"]]
    assert proposals.get(proposal["id"])["support_distinct_users"] == 0
    assert proposals.withdraw_evidence_rows(source=KAI, thread_id="conn1/n1") == []
    assert proposals.restore_evidence(source=KAI, thread_id="conn1/n1") == [proposal["id"]]
    restored = proposals.get(proposal["id"])
    assert restored["support_distinct_users"] == 1
    assert restored["evidence"][0]["withdrawn_at"] is None
    assert proposals.restore_evidence(source=KAI, thread_id="conn1/n1") == []


def test_withdrawal_evidence_is_not_itself_withdrawn_or_restored(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, _ = store
    _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_kai_evidence()])
    (retire_id,) = withdraw_evidence([_kai_signal()])["retire_proposals"]
    restored = proposals.restore_evidence(source=KAI, thread_id="conn1/n1")
    assert retire_id not in restored
    assert retire_id not in proposals.withdraw_evidence_rows(source=KAI, thread_id="conn1/n1")
    assert proposals.get(retire_id)["evidence"][0]["withdrawn_at"] is None


def test_withdrawn_evidence_no_longer_counts_as_item_support(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    item = _approve(
        proposals,
        action="create",
        statement="Our fiscal year starts in July.",
        evidence=[_chat_evidence(user_id="u1"), _kai_evidence(user_id="u2")],
    )
    assert items.support_counts([item["id"]]) == {item["id"]: 2}
    withdraw_evidence([_kai_signal()])
    assert items.support_counts([item["id"]]) == {item["id"]: 1}


def test_an_unknown_evidence_kind_is_still_refused(store):
    proposals, _ = store
    with pytest.raises(ValueError, match="unknown_evidence_kind"):
        proposals.create(
            action="create",
            subject="x",
            payload=_payload("x"),
            evidence=[{"evidence_kind": "rumour", "statement": "x"}],
        )
