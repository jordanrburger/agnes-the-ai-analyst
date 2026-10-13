from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.repositories.improvement_proposals_pg import OPEN_STATUSES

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
        if p["target_id"] == item_id and p["action"] == action and p["status"] in OPEN_STATUSES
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
    assert retire["status"] == "drafted"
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


def test_an_item_with_a_note_and_a_chat_signal_gets_no_proposal_and_a_recheck(store, monkeypatch):
    from src.corporate_memory import checks
    from src.corporate_memory.withdrawal import withdraw_evidence

    monkeypatch.setattr(checks, "get_memory_config", lambda: {"enabled": True, "check_daily_budget_usd": 5.0})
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
    assert result["rechecks"] == {"status": "requested", "item_ids": [item["id"]], "count": 1}
    assert items.get(item["id"])["recheck_requested_at"] is not None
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
    assert after["status"] == "drafted"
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


def test_restoring_by_statement_leaves_evidence_for_other_text_withdrawn(store):
    proposals, _ = store
    proposal = proposals.create(
        action="create",
        subject="fiscal year",
        payload=_payload("Our fiscal year starts in July."),
        evidence=[_kai_evidence(user_id="u2"), _kai_evidence(statement="Our fiscal year starts on 1 July.")],
    )
    proposals.withdraw_evidence_rows(source=KAI, thread_id="conn1/n1")
    restored = proposals.restore_evidence(
        source=KAI, thread_id="conn1/n1", statement="  our fiscal YEAR starts in   july. "
    )
    assert restored == [proposal["id"]]
    state = {e["statement"]: e["withdrawn_at"] for e in proposals.get(proposal["id"])["evidence"]}
    assert state["Our fiscal year starts in July."] is None
    assert state["Our fiscal year starts on 1 July."] is not None
    assert proposals.get(proposal["id"])["support_distinct_users"] == 1


def test_only_proposals_triggered_by_one_note_alone_are_open_withdrawal_proposals(store):
    from src.corporate_memory.improvement_agent import IMPROVEMENT_AGENT_ACTOR

    proposals, _ = store

    def withdrawal(external_id, statement="Our fiscal year starts in July."):
        return {**_kai_evidence(external_id, statement), "evidence_kind": "withdrawal", "signal_kind": None}

    def machine(*evidence):
        return proposals.create(
            action="retire",
            subject="fiscal year",
            payload=_payload("Our fiscal year starts in July."),
            created_by=IMPROVEMENT_AGENT_ACTOR,
            evidence=list(evidence),
        )["id"]

    both = machine(withdrawal("n1"), withdrawal("n2"))
    alone = machine(withdrawal("n1"))
    other_text = machine(withdrawal("n1", statement="Our fiscal year starts on 1 July."))

    def found(thread_id, statement=None):
        return proposals.open_withdrawal_proposals(
            source=KAI, thread_id=thread_id, created_by=IMPROVEMENT_AGENT_ACTOR, statement=statement
        )

    assert both not in found("conn1/n1")
    assert both not in found("conn1/n2")
    assert alone in found("conn1/n1")
    assert other_text in found("conn1/n1")
    assert found("conn1/n1", statement="our fiscal year starts in july.") == [alone]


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


class _Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        return self.replies.pop(0)


def test_a_signal_re_teaching_a_withdrawn_fact_does_not_support_its_retirement(store, monkeypatch):
    import time

    from src.corporate_memory import review
    from src.corporate_memory.improvement_agent import run_improvement
    from src.corporate_memory.withdrawal import withdraw_evidence
    from src.repositories import memory_signals_repo

    monkeypatch.setattr(
        review, "get_memory_config", lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}
    )
    proposals, _ = store
    _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_kai_evidence()])
    (retire_id,) = withdraw_evidence([_kai_signal()])["retire_proposals"]
    before = proposals.get(retire_id)
    assert proposals.open_proposal_with_statement("our fiscal year starts in july.") is None
    memory_signals_repo().record_direct(
        origin="explicit_capture",
        source="chat",
        thread_id="s9",
        user_id="u7",
        subject="fiscal year",
        statement="Our fiscal year starts in July.",
        pii_findings=[],
        confirmed_by_user=True,
        turn_id="t1",
        capture_id="c1",
    )
    create = {
        "action": "create",
        "target_id": "",
        "conflict_item_ids": [],
        "title": "fiscal year",
        "statement": "Our fiscal year starts in July.",
        "domain_ids": ["md_finance"],
        "reason": "new",
    }
    stats = run_improvement(_Scripted(create), deadline=time.monotonic() + 60, direct_only=True)
    (new_id,) = stats["proposal_ids"]
    assert new_id != retire_id
    assert proposals.get(new_id)["action"] == "create"
    after = proposals.get(retire_id)
    assert after["evidence"] == before["evidence"]
    assert after["support_distinct_users"] == before["support_distinct_users"] == 0


def test_withdrawal_evidence_does_not_mark_a_statement_handled(store):
    proposals, _ = store
    proposals.create(
        action="retire",
        subject="fiscal year",
        payload=_payload("Our fiscal year starts in July."),
        target_id="mem_x",
        evidence=[{"evidence_kind": "withdrawal", "source": KAI, "thread_id": "conn1/n3", "statement": "Our fiscal year starts in July."}],
    )
    assert proposals.handled_statements(source=KAI, thread_id="conn1/n3") == set()
    assert proposals.open_proposal_with_statement("our fiscal year starts in july.") is None


def test_no_revert_is_opened_when_the_supported_text_is_already_current(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    item = _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_chat_evidence()])
    _approve(
        proposals,
        action="update",
        target_id=item["id"],
        statement="Our  fiscal year starts in JULY.",
        evidence=[_kai_evidence(statement="Our fiscal year starts in July.")],
    )
    result = withdraw_evidence([_kai_signal()])
    assert result["update_proposals"] == []
    assert result["retire_proposals"] == []
    assert result["recheck_items"] == [item["id"]]
    assert items.get(item["id"])["status"] == "active"


def test_checks_run_for_committed_proposals_when_a_later_signal_fails(store, monkeypatch):
    from src.corporate_memory import withdrawal

    proposals, items = store
    item = _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_kai_evidence()])
    calls = []
    monkeypatch.setattr(withdrawal, "request_memory_checks", lambda ids: calls.append(list(ids)) or {})
    real = type(proposals).withdraw_evidence_rows

    def failing(self, *, source, thread_id, statement=None, conn=None):
        if thread_id == "conn1/boom":
            raise RuntimeError("boom")
        return real(self, source=source, thread_id=thread_id, statement=statement, conn=conn)

    monkeypatch.setattr(type(proposals), "withdraw_evidence_rows", failing)
    with pytest.raises(RuntimeError, match="boom"):
        withdrawal.withdraw_evidence([_kai_signal(), _kai_signal(external_id="boom")])
    (retire,) = _open_proposals(proposals, item["id"], "retire")
    assert calls == [[retire["id"]]]


def test_a_revision_without_a_proposal_counts_as_live_support(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    items.create_item(
        item_id="mem_legacy",
        title="fiscal year",
        statement="Our fiscal year starts in July.",
        entities=[],
        audience="all",
        domain_ids=["md_finance"],
        provenance="legacy",
        proposal_id=None,
        created_by="u1",
    )
    _approve(
        proposals,
        action="update",
        target_id="mem_legacy",
        statement="Our fiscal year starts on 1 July.",
        evidence=[_kai_evidence(statement="Our fiscal year starts on 1 July.")],
    )
    result = withdraw_evidence([_kai_signal()])
    assert result["retire_proposals"] == []
    (update_id,) = result["update_proposals"]
    assert proposals.get(update_id)["payload"]["statement"] == "Our fiscal year starts in July."
    assert items.get("mem_legacy")["status"] == "active"


def test_a_retired_item_is_ignored(store):
    from src.corporate_memory.review import retire_item
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    item = _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_kai_evidence()])
    retire_item(item["id"])
    result = withdraw_evidence([_kai_signal()])
    assert result["withdrawn_evidence"] == 1
    assert result["retire_proposals"] == result["update_proposals"] == result["recheck_items"] == []
    assert items.get(item["id"])["status"] == "retired"


def test_an_open_retire_by_someone_else_blocks_a_new_one(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    item = _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_kai_evidence()])
    proposals.create(
        action="retire",
        subject="fiscal year",
        payload=_payload("Our fiscal year starts in July."),
        target_id=item["id"],
        created_by="reviewer",
    )
    result = withdraw_evidence([_kai_signal()])
    assert result["retire_proposals"] == []
    assert len(_open_proposals(proposals, item["id"], "retire")) == 1
    assert items.get(item["id"])["status"] == "active"
