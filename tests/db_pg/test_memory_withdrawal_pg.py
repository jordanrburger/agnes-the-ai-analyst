from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from datetime import UTC, datetime

import pytest

from src.repositories.improvement_proposals_pg import OPEN_STATUSES, normalise_statement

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
        "scope": "all",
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
        for p in proposals.list(limit=None, reader=MemoryReader.organisation())
        if p["target_id"] == item_id and p["action"] == action and p["status"] in OPEN_STATUSES
    ]


def test_an_item_whose_only_evidence_is_one_note_gets_a_retire_proposal(store):
    from src.corporate_memory.checks import request_memory_checks
    from src.corporate_memory.improvement_agent import IMPROVEMENT_AGENT_ACTOR
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    item = _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_kai_evidence()])
    result = withdraw_evidence([_kai_signal()])
    assert result["withdrawn_evidence"] == 1
    assert result["update_proposals"] == []
    assert result["recheck_items"] == []
    (retire_id,) = result["retire_proposals"]
    assert result["checks"] == request_memory_checks([retire_id])
    retire = proposals.get(retire_id, reader=MemoryReader.organisation())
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
        "scope": "all",
    }
    (evidence,) = retire["evidence"]
    assert evidence["evidence_kind"] == "withdrawal"
    assert (evidence["source"], evidence["thread_id"]) == (KAI, "conn1/n1")
    assert evidence["withdrawn_at"] is None
    assert items.get(item["id"], reader=MemoryReader.organisation())["status"] == "active"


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
    assert items.get(item["id"], reader=MemoryReader.organisation())["status"] == "active"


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
    assert items.get(item["id"], reader=MemoryReader.organisation())["recheck_requested_at"] is not None
    assert _open_proposals(proposals, item["id"], "retire") == []
    assert items.get(item["id"], reader=MemoryReader.organisation())["status"] == "active"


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
    assert items.get(item["id"], reader=MemoryReader.organisation())["revision"] == 2
    result = withdraw_evidence([_kai_signal(statement="Our fiscal year starts on 1 July.")])
    assert result["retire_proposals"] == []
    assert result["recheck_items"] == []
    (update_id,) = result["update_proposals"]
    assert result["checks"]["proposal_ids"] == [update_id]
    update = proposals.get(update_id, reader=MemoryReader.organisation())
    assert update["action"] == "update"
    assert update["target_id"] == item["id"]
    assert update["payload"]["statement"] == "Our fiscal year starts in July."
    assert update["payload"]["domain_ids"] == ["md_data"]
    (evidence,) = update["evidence"]
    assert evidence["evidence_kind"] == "withdrawal"
    assert (evidence["source"], evidence["thread_id"]) == (KAI, "conn1/n1")
    current = items.get(item["id"], reader=MemoryReader.organisation())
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
    assert items.get(item["id"], reader=MemoryReader.organisation())["status"] == "active"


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
    after = proposals.get(proposal["id"], reader=MemoryReader.organisation())
    assert after["status"] == "drafted"
    assert after["support_distinct_users"] == 1
    withdrawn = [e for e in after["evidence"] if e["source"] == KAI]
    assert len(withdrawn) == 1 and withdrawn[0]["withdrawn_at"] is not None
    assert items.count(reader=MemoryReader.organisation()) == 0


def test_restoring_evidence_clears_the_withdrawal_and_support(store):
    proposals, _ = store
    proposal = proposals.create(
        action="create",
        subject="fiscal year",
        payload=_payload("Our fiscal year starts in July."),
        evidence=[_kai_evidence(user_id="u2")],
    )
    assert proposals.withdraw_evidence_rows(source=KAI, thread_id="conn1/n1") == [proposal["id"]]
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["support_distinct_users"] == 0
    assert proposals.withdraw_evidence_rows(source=KAI, thread_id="conn1/n1") == []
    assert proposals.restore_evidence(source=KAI, thread_id="conn1/n1") == [proposal["id"]]
    restored = proposals.get(proposal["id"], reader=MemoryReader.organisation())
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
    state = {e["statement"]: e["withdrawn_at"] for e in proposals.get(proposal["id"], reader=MemoryReader.organisation())["evidence"]}
    assert state["Our fiscal year starts in July."] is None
    assert state["Our fiscal year starts on 1 July."] is not None
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["support_distinct_users"] == 1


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
            source=KAI, thread_id=thread_id, created_by=IMPROVEMENT_AGENT_ACTOR, statement=statement, reader=MemoryReader.organisation())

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
    assert proposals.get(retire_id, reader=MemoryReader.organisation())["evidence"][0]["withdrawn_at"] is None


def test_withdrawn_evidence_no_longer_counts_as_item_support(store):
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    item = _approve(
        proposals,
        action="create",
        statement="Our fiscal year starts in July.",
        evidence=[_chat_evidence(user_id="u1"), _kai_evidence(user_id="u2")],
    )
    assert items.support_counts([item["id"]], reader=MemoryReader.organisation()) == {item["id"]: 2}
    withdraw_evidence([_kai_signal()])
    assert items.support_counts([item["id"]], reader=MemoryReader.organisation()) == {item["id"]: 1}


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
    before = proposals.get(retire_id, reader=MemoryReader.organisation())
    assert proposals.open_proposal_with_statement("our fiscal year starts in july.", reader=MemoryReader.organisation()) is None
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
    assert proposals.get(new_id, reader=MemoryReader.organisation())["action"] == "create"
    after = proposals.get(retire_id, reader=MemoryReader.organisation())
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
    assert proposals.handled_statements(source=KAI, thread_id="conn1/n3", reader=MemoryReader.organisation()) == set()
    assert proposals.open_proposal_with_statement("our fiscal year starts in july.", reader=MemoryReader.organisation()) is None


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
    assert items.get(item["id"], reader=MemoryReader.organisation())["status"] == "active"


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
        scope="all",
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
    assert proposals.get(update_id, reader=MemoryReader.organisation())["payload"]["statement"] == "Our fiscal year starts in July."
    assert items.get("mem_legacy", reader=MemoryReader.organisation())["status"] == "active"


def test_a_retired_item_is_ignored(store):
    from src.corporate_memory.review import retire_item
    from src.corporate_memory.withdrawal import withdraw_evidence

    proposals, items = store
    item = _approve(proposals, action="create", statement="Our fiscal year starts in July.", evidence=[_kai_evidence()])
    retire_item(item["id"])
    result = withdraw_evidence([_kai_signal()])
    assert result["withdrawn_evidence"] == 1
    assert result["retire_proposals"] == result["update_proposals"] == result["recheck_items"] == []
    assert items.get(item["id"], reader=MemoryReader.organisation())["status"] == "retired"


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
    assert items.get(item["id"], reader=MemoryReader.organisation())["status"] == "active"


FISCAL = "Our fiscal year starts in July."
BENCH = "Bench means the is_bench flag."
BENCH_V4 = "A bench player is one whose is_bench flag is set."


def _signal_row(ordinal, subject, statement, kind="user_taught"):
    return {
        "signal_ordinal": ordinal,
        "user_id": "u1",
        "signal_kind": kind,
        "subject": subject,
        "statement": statement,
        "evidence_quote": statement.lower(),
        "evidence_turn_ids": [1],
        "audience_hint": "org-wide",
        "entities": [],
        "pii_findings": [],
        "model": "m",
    }


def _read(rows, *, version, end=T0, thread="s1"):
    from src.corporate_memory.capture import store_signals
    from src.repositories import memory_signals_repo

    return store_signals(
        memory_signals_repo(),
        source="chat",
        thread_id=thread,
        conversation_end=end,
        prompt_version=version,
        rows=rows,
    )


def _signal_evidence(statement, *, thread="s1", user_id="u1", kind="user_taught"):
    return {
        **_chat_evidence(thread=thread, user_id=user_id, statement=statement),
        "signal_kind": kind,
        "conversation_end": T0,
    }


def test_a_prompt_bump_withdraws_evidence_for_a_lesson_it_no_longer_finds(store):
    from src.repositories import audit_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    proposals, items = store
    v3, v4 = SIGNALS_PROMPT_VERSION - 1, SIGNALS_PROMPT_VERSION
    _read([_signal_row(0, "fiscal year", FISCAL), _signal_row(1, "definition of bench", BENCH)], version=v3)
    item = _approve(proposals, action="create", statement=FISCAL, evidence=[_signal_evidence(FISCAL)])
    bench = proposals.create(
        action="create",
        subject="bench",
        payload=_payload(BENCH),
        evidence=[_signal_evidence(BENCH), _signal_evidence(BENCH, thread="s2", user_id="u2")],
    )
    assert bench["support_distinct_users"] == 2

    _read([_signal_row(0, "Definition of  bench", BENCH_V4)], version=v4)

    bench_after = proposals.get(bench["id"], reader=MemoryReader.organisation())
    assert bench_after["support_distinct_users"] == 2
    repointed = next(e for e in bench_after["evidence"] if e["thread_id"] == "s1")
    assert (repointed["statement"], repointed["withdrawn_at"]) == (BENCH_V4, None)
    (retire,) = _open_proposals(proposals, item["id"], "retire")
    assert retire["payload"]["reason"].startswith("its only evidence, a lesson from a conversation, was not found")
    assert items.get(item["id"], reader=MemoryReader.organisation())["status"] == "active"
    (applied,) = [p for p in proposals.list(limit=None, reader=MemoryReader.organisation()) if p["status"] == "applied"]
    assert applied["support_distinct_users"] == 0
    assert proposals.get(applied["id"], reader=MemoryReader.organisation())["evidence"][0]["withdrawn_at"] is not None
    rows, _ = audit_repo().query(action="memory.evidence_superseded", limit=10)
    assert {row["resource"] for row in rows} == {
        f"improvement_proposal:{bench['id']}",
        f"improvement_proposal:{applied['id']}",
    }

    _read([_signal_row(0, "Definition of  bench", BENCH_V4)], version=v4)
    assert len(_open_proposals(proposals, item["id"], "retire")) == 1
    rows, _ = audit_repo().query(action="memory.evidence_superseded", limit=10)
    assert len(rows) == 2


def test_a_reread_that_misses_a_lesson_still_quoted_in_the_conversation_keeps_its_evidence(store):
    from src.corporate_memory.capture import store_signals
    from src.corporate_memory.withdrawal import quoted_in
    from src.repositories import audit_repo, memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION, Message

    proposals, items = store
    v3, v4 = SIGNALS_PROMPT_VERSION - 1, SIGNALS_PROMPT_VERSION
    warehouse, short = "The warehouse refreshes at 6 am.", "Answer yes."
    _read(
        [
            _signal_row(0, "fiscal year", FISCAL),
            _signal_row(1, "definition of bench", BENCH),
            _signal_row(2, "warehouse", warehouse),
            _signal_row(3, "short", short),
        ],
        version=v3,
    )
    item = _approve(
        proposals,
        action="create",
        statement=FISCAL,
        evidence=[{**_signal_evidence(FISCAL), "evidence_quote": "our fiscal year   starts in July."}],
    )

    def open_with(statement, quote):
        evidence = {**_signal_evidence(statement), "evidence_quote": quote}
        return proposals.create(action="create", subject=statement, payload=_payload(statement), evidence=[evidence])

    bench = open_with(BENCH, "bench means the is_bench flag")
    kept_open = open_with(warehouse, "the warehouse refreshes at 6 am")
    too_short = open_with(short, "yes")
    conversation = [
        Message(role="user", content="Remember this: Our  Fiscal Year starts in july. The warehouse refreshes at 6 AM."),
        Message(role="assistant", content="Noted: bench means the is_bench flag. Yes."),
        Message(role="user", content="yes"),
    ]

    store_signals(
        memory_signals_repo(),
        source="chat",
        thread_id="s1",
        conversation_end=T0,
        prompt_version=v4,
        rows=[_signal_row(0, "something else", "Revenue is booked net of VAT.")],
        still_quoted=quoted_in(conversation, min_chars=20),
    )

    def evidence(proposal_id):
        return proposals.get(proposal_id, reader=MemoryReader.organisation())["evidence"][0]

    (applied,) = [p for p in proposals.list(limit=None, reader=MemoryReader.organisation()) if p["status"] == "applied"]
    assert (evidence(applied["id"])["withdrawn_at"], evidence(applied["id"])["kept_reason"]) == (
        None,
        "quote_in_conversation",
    )
    assert proposals.get(applied["id"], reader=MemoryReader.organisation())["support_distinct_users"] == 1
    assert _open_proposals(proposals, item["id"], "retire") == []
    assert _open_proposals(proposals, item["id"], "update") == []
    assert evidence(kept_open["id"])["withdrawn_at"] is None
    assert evidence(bench["id"])["withdrawn_at"] is not None
    assert evidence(too_short["id"])["withdrawn_at"] is not None
    unbacked = proposals.unbacked_evidence(limit=10, reader=MemoryReader.organisation())
    assert (unbacked["count"], unbacked["kept_by_quote"]) == (0, 2)
    rows, _ = audit_repo().query(action="memory.evidence_kept", limit=10)
    assert sorted((row["resource"], row["params"]["kept"]) for row in rows) == sorted(
        [(f"improvement_proposal:{applied['id']}", 1), (f"improvement_proposal:{kept_open['id']}", 1)]
    )


def test_kept_evidence_is_reconciled_again_by_later_rereads(store):
    from src.corporate_memory.capture import store_signals
    from src.corporate_memory.withdrawal import quoted_in
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION, Message

    proposals, _ = store
    v3, v4 = SIGNALS_PROMPT_VERSION - 1, SIGNALS_PROMPT_VERSION
    _read([_signal_row(0, "fiscal year", FISCAL)], version=v3)
    item = _approve(
        proposals,
        action="create",
        statement=FISCAL,
        evidence=[{**_signal_evidence(FISCAL), "evidence_quote": "our fiscal year starts in July"}],
    )
    still_quoted = quoted_in([Message(role="user", content="Our fiscal year starts in July.")], min_chars=20)

    def reread(rows, *, recapture):
        store_signals(
            memory_signals_repo(),
            source="chat",
            thread_id="s1",
            conversation_end=T0,
            prompt_version=v4,
            rows=rows,
            recapture=recapture,
            still_quoted=still_quoted,
        )
        (applied,) = [
            p for p in proposals.list(limit=None, reader=MemoryReader.organisation()) if p["status"] == "applied"
        ]
        return proposals.get(applied["id"], reader=MemoryReader.organisation())["evidence"][0]

    first = reread([], recapture=False)
    assert (first["withdrawn_at"], first["kept_reason"], first["kept_subject"]) == (
        None,
        "quote_in_conversation",
        "fiscal year",
    )
    assert reread([], recapture=True)["kept_reason"] == "quote_in_conversation"
    assert proposals.unbacked_evidence(limit=10, reader=MemoryReader.organisation())["kept_by_quote"] == 1
    found = reread([_signal_row(0, "Fiscal year", "The fiscal year begins on July 1.")], recapture=True)
    assert (found["statement"], found["withdrawn_at"], found["kept_reason"]) == (
        "The fiscal year begins on July 1.",
        None,
        None,
    )
    assert proposals.unbacked_evidence(limit=10, reader=MemoryReader.organisation())["kept_by_quote"] == 0
    assert _open_proposals(proposals, item["id"], "retire") == []


def test_a_prompt_bump_keeps_rejected_and_source_gap_proposals_where_they_are(store):
    from src.corporate_memory.review import decide
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    proposals, _ = store
    gap_v3, gap_v4 = "Nobody knows where churn is defined.", "Churn has no documented definition."
    _read(
        [_signal_row(0, "fiscal year", FISCAL), _signal_row(1, "churn source", gap_v3, kind="source_gap")],
        version=SIGNALS_PROMPT_VERSION - 1,
    )
    rejected = proposals.create(
        action="create", subject="fiscal year", payload=_payload(FISCAL), evidence=[_signal_evidence(FISCAL)]
    )
    decide(rejected["id"], decision="reject", actor_id="admin1")
    gap = proposals.create(
        action="create",
        subject="churn source",
        payload=_payload(gap_v3),
        target_kind="source_gap",
        evidence=[_signal_evidence(gap_v3, kind="source_gap")],
    )

    _read([_signal_row(0, "churn source", gap_v4, kind="source_gap")], version=SIGNALS_PROMPT_VERSION)

    rejected_after, gap_after = proposals.get(rejected["id"], reader=MemoryReader.organisation()), proposals.get(gap["id"], reader=MemoryReader.organisation())
    assert rejected_after["status"] == "rejected"
    assert rejected_after["evidence"][0]["withdrawn_at"] is not None
    assert (gap_after["target_kind"], gap_after["status"]) == ("source_gap", gap["status"])
    assert gap_after["evidence"][0]["statement"] == gap_v4
    assert gap_after["support_distinct_users"] == 1


def test_a_re_read_of_a_longer_conversation_leaves_earlier_evidence_alone(store):
    from datetime import timedelta

    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    proposals, _ = store
    _read([_signal_row(0, "fiscal year", FISCAL)], version=SIGNALS_PROMPT_VERSION - 1)
    proposal = proposals.create(
        action="create", subject="fiscal year", payload=_payload(FISCAL), evidence=[_signal_evidence(FISCAL)]
    )

    _read([], version=SIGNALS_PROMPT_VERSION, end=T0 + timedelta(hours=1))

    after = proposals.get(proposal["id"], reader=MemoryReader.organisation())
    assert after["evidence"][0]["withdrawn_at"] is None
    assert after["support_distinct_users"] == 1


def _captured_and_consumed(proposals, monkeypatch):
    from src.corporate_memory import capture
    from src.repositories import memory_signals_repo
    from src.session_analysis.extract import extract_facets
    from tests.corporate_memory.test_capture import FACETS_REPLY, SIGNAL_REPLY, Sequenced, _record

    monkeypatch.setattr(capture, "get_memory_config", lambda: {"enabled": True, "keep_unchanged_capture": True})
    record = _record()
    facets = extract_facets(record, Sequenced(FACETS_REPLY), model="m", knowledge_signals=True, personal_signals=True)
    assert capture.capture_memory_signals(facets, Sequenced(SIGNAL_REPLY), model="m") is capture.CaptureStatus.STORED
    proposal = proposals.create(
        action="create",
        subject="bench",
        payload=_payload(SIGNAL_REPLY["statement"]),
        evidence=[
            {
                **_chat_evidence(thread=record.thread_id, user_id=record.user_id, statement=SIGNAL_REPLY["statement"]),
                "signal_kind": "user_corrected",
                "conversation_end": record.conversation_end,
            }
        ],
    )
    repo = memory_signals_repo()
    (conversation,) = repo.unconsumed_conversations(
        prompt_version=capture.SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation()
    )
    signal_ids = {
        s["id"]
        for s in repo.signals_for_conversation(
            source="chat",
            thread_id=record.thread_id,
            prompt_version=capture.SIGNALS_PROMPT_VERSION,
            reader=MemoryReader.organisation(),
        )
    }
    assert repo.mark_consumed(
        source="chat",
        thread_id=record.thread_id,
        prompt_version=capture.SIGNALS_PROMPT_VERSION,
        updated_at=conversation["updated_at"],
        proposal_ids={signal_id: proposal["id"] for signal_id in signal_ids},
    )
    return record, facets, proposal


def _memory_state():
    import sqlalchemy as sa

    from src import db_pg

    with db_pg.get_engine().connect() as conn:
        return {
            table: [tuple(row) for row in conn.execute(sa.text(f"SELECT * FROM {table} ORDER BY 1, 2, 3"))]
            for table in ("memory_signals", "memory_signal_captures", "improvement_proposal_evidence")
        }


def test_reading_an_unchanged_conversation_again_keeps_its_signals_evidence_and_consumed_state(store, monkeypatch):
    from src.corporate_memory import capture
    from src.session_analysis.extract import extract_facets
    from tests.corporate_memory.test_capture import FACETS_REPLY, Sequenced

    proposals, _ = store
    record, _, _ = _captured_and_consumed(proposals, monkeypatch)
    before = _memory_state()
    reread = extract_facets(record, Sequenced(FACETS_REPLY), model="m", knowledge_signals=True, personal_signals=True)
    never = Sequenced()

    assert capture.capture_memory_signals(reread, never, model="m") is capture.CaptureStatus.STALE

    assert never.calls == 0
    assert _memory_state() == before


def test_an_analyst_session_read_again_at_the_same_end_is_still_captured(store, monkeypatch):
    from dataclasses import replace

    from src.corporate_memory import capture
    from src.repositories import memory_signals_repo
    from src.session_analysis.extract import extract_facets
    from tests.corporate_memory.test_capture import FACETS_REPLY, SIGNAL_REPLY, Sequenced, _record

    monkeypatch.setattr(capture, "get_memory_config", lambda: {"enabled": True, "keep_unchanged_capture": True})
    record = replace(_record(), source="analyst", user_id=None)
    reworded = "Bench is whoever has the is_bench flag set in staffing assignments."
    for reply in (SIGNAL_REPLY, {**SIGNAL_REPLY, "statement": reworded}):
        facets = extract_facets(record, Sequenced(FACETS_REPLY), model="m", knowledge_signals=True)
        assert capture.capture_memory_signals(facets, Sequenced(reply), model="m") is capture.CaptureStatus.STORED

    stored = memory_signals_repo().signals_for_conversation(
        source="analyst",
        thread_id=record.thread_id,
        prompt_version=capture.SIGNALS_PROMPT_VERSION,
        reader=MemoryReader.organisation(),
    )
    assert [s["statement"] for s in stored if s["signal_kind"] == "user_corrected"] == [reworded]


def test_capture_on_request_still_replaces_an_unchanged_conversations_signals(store, monkeypatch):
    from src.corporate_memory import capture
    from tests.corporate_memory.test_capture import SIGNAL_REPLY, Sequenced

    proposals, _ = store
    record, facets, proposal = _captured_and_consumed(proposals, monkeypatch)
    reworded = "Bench is whoever has the is_bench flag set in staffing assignments."

    status = capture.retry_capture(
        record,
        [ref.to_dict() for ref in facets.knowledge_signals],
        Sequenced({**SIGNAL_REPLY, "statement": reworded}),
        model="m",
        recapture=True,
    )

    assert status is capture.CaptureStatus.STORED
    after = proposals.get(proposal["id"], reader=MemoryReader.organisation())
    assert [(e["statement"], e["withdrawn_at"]) for e in after["evidence"]] == [(reworded, None)]


def test_a_re_read_onto_withdrawn_wording_restores_it_instead_of_losing_the_support(store):
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    proposals, _ = store
    _read([_signal_row(0, "definition of bench", BENCH)], version=SIGNALS_PROMPT_VERSION - 1)
    proposal = proposals.create(
        action="create",
        subject="bench",
        payload=_payload(BENCH),
        evidence=[_signal_evidence(BENCH), _signal_evidence(BENCH_V4)],
    )
    proposals.withdraw_evidence_rows(source="chat", thread_id="s1", statement=BENCH_V4)

    _read([_signal_row(0, "definition of bench", BENCH_V4)], version=SIGNALS_PROMPT_VERSION)

    after = proposals.get(proposal["id"], reader=MemoryReader.organisation())
    live = [e["statement"] for e in after["evidence"] if e["withdrawn_at"] is None]
    assert live == [BENCH_V4]
    assert after["support_distinct_users"] == 1


def test_a_re_read_carries_a_new_kind_or_teacher_onto_unchanged_wording(store):
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    proposals, _ = store
    _read([_signal_row(0, "definition of bench", BENCH)], version=SIGNALS_PROMPT_VERSION - 1)
    proposal = proposals.create(
        action="create", subject="bench", payload=_payload(BENCH), evidence=[_signal_evidence(BENCH)]
    )

    _read(
        [_signal_row(0, "bench flag", BENCH, kind="user_corrected") | {"user_id": "u2"}],
        version=SIGNALS_PROMPT_VERSION,
    )

    (evidence,) = proposals.get(proposal["id"], reader=MemoryReader.organisation())["evidence"]
    assert (evidence["signal_kind"], evidence["user_id"], evidence["withdrawn_at"]) == ("user_corrected", "u2", None)


def test_a_re_read_keeps_a_lesson_on_its_own_kind_when_a_source_gap_shares_its_wording(store):
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    proposals, _ = store
    _read([_signal_row(0, "definition of bench", BENCH)], version=SIGNALS_PROMPT_VERSION - 1)
    proposal = proposals.create(
        action="create", subject="bench", payload=_payload(BENCH), evidence=[_signal_evidence(BENCH)]
    )

    _read(
        [_signal_row(0, "bench flag", BENCH), _signal_row(1, "bench source", BENCH, kind="source_gap")],
        version=SIGNALS_PROMPT_VERSION,
    )

    after = proposals.get(proposal["id"], reader=MemoryReader.organisation())
    assert [e["signal_kind"] for e in after["evidence"]] == ["user_taught"]
    assert after["support_distinct_users"] == 1


def test_open_proposals_whose_evidence_lost_its_signal_are_listed_for_review(store):
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    proposals, _items = store
    _read([_signal_row(0, "fiscal year", FISCAL)], version=SIGNALS_PROMPT_VERSION)
    backed = proposals.create(
        action="create",
        subject="fiscal",
        payload=_payload(FISCAL),
        evidence=[_signal_evidence("  our FISCAL year   starts in July. ")],
    )
    unbacked = proposals.create(
        action="create", subject="bench", payload=_payload(BENCH), evidence=[_signal_evidence(BENCH)]
    )
    _approve(proposals, action="create", statement=BENCH_V4, evidence=[_signal_evidence(BENCH_V4)])
    proposals.create(
        action="create",
        subject="churn source",
        payload=_payload("Churn lives in the old CRM."),
        target_kind="source_gap",
        evidence=[_signal_evidence("Churn lives in the old CRM.", kind="source_gap")],
    )

    found = proposals.unbacked_evidence(limit=10, reader=MemoryReader.organisation())

    assert found == {
        "count": 1,
        "proposals": [{"id": unbacked["id"], "subject": "bench", "status": "drafted"}],
        "kept_by_quote": 0,
    }
    assert backed["id"] not in {row["id"] for row in found["proposals"]}


RELEASE_EARLY = "A release ticket is done only once the feature is live for the customer."
RELEASE_LATER = "A release ticket stays open until the customer rollout has happened."
RELEASE_QUOTE = "a release ticket is only done once it is live for the customer"


def _earlier_captures_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "memory_reconcile_earlier_captures" else real(name)
    )


def _analyst_capture(rows, *, end, still_quoted=None):
    from src.corporate_memory.capture import store_signals
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    return store_signals(
        memory_signals_repo(),
        source="analyst",
        thread_id="a1",
        conversation_end=end,
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=rows,
        still_quoted=still_quoted,
    )


def _analyst_evidence(statement, *, end, quote):
    return {
        **_chat_evidence(thread="a1", statement=statement),
        "source": "analyst",
        "conversation_end": end,
        "evidence_quote": quote,
    }


def _live(proposals, proposal_id):
    evidence = proposals.get(proposal_id, reader=MemoryReader.organisation())["evidence"]
    return [e for e in evidence if e["withdrawn_at"] is None]


def test_two_captures_of_a_growing_analyst_session_leave_one_backed_evidence_row(store, monkeypatch):
    from datetime import timedelta

    from src.corporate_memory.evidence_attach import attach_evidence
    from src.corporate_memory.withdrawal import quoted_in
    from src.repositories import audit_repo
    from src.session_analysis.record import Message

    _earlier_captures_on(monkeypatch)
    proposals, _ = store
    first, second = T0, T0 + timedelta(minutes=36)
    _analyst_capture([{**_signal_row(0, "release ticket done", RELEASE_EARLY), "evidence_quote": RELEASE_QUOTE}], end=first)
    proposal = proposals.create(
        action="create",
        subject="release done",
        payload=_payload(RELEASE_EARLY),
        evidence=[_analyst_evidence(RELEASE_EARLY, end=first, quote=RELEASE_QUOTE)],
    )
    conversation = [Message(role="user", content=f"Note: {RELEASE_QUOTE}. And keep it open until rollout.")]

    _analyst_capture(
        [_signal_row(0, "release ticket open until rollout", RELEASE_LATER)],
        end=second,
        still_quoted=quoted_in(conversation, min_chars=20),
    )
    (kept,) = _live(proposals, proposal["id"])
    assert kept["kept_reason"] == "quote_in_conversation"

    attach_evidence(proposal["id"], [_analyst_evidence(RELEASE_LATER, end=second, quote=RELEASE_LATER.lower())])

    (live,) = _live(proposals, proposal["id"])
    assert (live["statement"], live["conversation_end"], live["kept_reason"]) == (RELEASE_LATER, second, None)
    unbacked = proposals.unbacked_evidence(limit=10, reader=MemoryReader.organisation())
    assert (unbacked["count"], unbacked["kept_by_quote"]) == (0, 0)
    rows, _ = audit_repo().query(action="memory.evidence_superseded", limit=10)
    assert [(row["resource"], row["params"]["withdrawn"], row["params"]["reason"]) for row in rows] == [
        (f"improvement_proposal:{proposal['id']}", 1, "a later capture of the same conversation backs this proposal")
    ]


def test_a_later_capture_repoints_only_the_same_wording_and_leaves_a_same_subject_correction_to_the_agent(
    store, monkeypatch
):
    from datetime import timedelta

    from src.corporate_memory.evidence_attach import attach_evidence

    _earlier_captures_on(monkeypatch)
    proposals, _ = store
    first, second = T0, T0 + timedelta(hours=1)
    _analyst_capture(
        [_signal_row(0, "release ticket done", RELEASE_EARLY), _signal_row(1, "fiscal year", FISCAL)], end=first
    )

    def open_with(statement):
        evidence = _analyst_evidence(statement, end=first, quote=statement.lower())
        return proposals.create(action="create", subject=statement, payload=_payload(statement), evidence=[evidence])

    corrected, same = open_with(RELEASE_EARLY), open_with(FISCAL)

    _analyst_capture(
        [_signal_row(0, "Release ticket  done", RELEASE_LATER), _signal_row(1, "fiscal year start", FISCAL)],
        end=second,
    )
    attach_evidence(same["id"], [_analyst_evidence(FISCAL, end=second, quote=FISCAL.lower())])

    assert _live(proposals, corrected["id"]) == []
    (live,) = _live(proposals, same["id"])
    assert (live["statement"], live["conversation_end"]) == (FISCAL, second)
    assert len(proposals.get(same["id"], reader=MemoryReader.organisation())["evidence"]) == 1
    handled = proposals.handled_statements(
        source="analyst", thread_id="a1", include_unconfirmed=False, target_kind="memory", reader=MemoryReader.organisation()
    )
    assert normalise_statement(RELEASE_LATER) not in handled


def test_a_later_capture_never_revives_a_withdrawn_row_its_new_wording_lands_on(store, monkeypatch):
    from datetime import timedelta

    _earlier_captures_on(monkeypatch)
    proposals, _ = store
    first, second = T0, T0 + timedelta(hours=1)
    _analyst_capture([_signal_row(0, "fiscal year", FISCAL)], end=first)
    confirmed = {**_analyst_evidence(FISCAL, end=first, quote=FISCAL.lower()), "confirmed_by_user": True}
    proposal = proposals.create(action="create", subject="fiscal", payload=_payload(FISCAL), evidence=[confirmed])
    proposals.withdraw_evidence_rows(source="analyst", thread_id="a1", statement=FISCAL)
    proposals.add_evidence(proposal["id"], [_analyst_evidence(FISCAL, end=first, quote=FISCAL.lower())])

    _analyst_capture([{**_signal_row(0, "fiscal year", FISCAL), "confirmed_by_user": True}], end=second)

    evidence = proposals.get(proposal["id"], reader=MemoryReader.organisation())["evidence"]
    assert len(evidence) == 2
    assert all(e["withdrawn_at"] is not None for e in evidence)
    assert proposals.unbacked_evidence(limit=10, reader=MemoryReader.organisation())["count"] == 0


def test_a_later_capture_withdraws_lost_evidence_and_leaves_other_proposals_from_the_thread_alone(store, monkeypatch):
    from datetime import timedelta

    from src.corporate_memory.evidence_attach import attach_evidence
    from src.corporate_memory.withdrawal import quoted_in
    from src.session_analysis.record import Message

    _earlier_captures_on(monkeypatch)
    proposals, _ = store
    first, second = T0, T0 + timedelta(hours=1)
    warehouse = "The warehouse refreshes at 6 am."
    _analyst_capture(
        [
            _signal_row(0, "fiscal year", FISCAL),
            _signal_row(1, "bench", BENCH),
            {**_signal_row(2, "release ticket done", RELEASE_EARLY), "evidence_quote": RELEASE_QUOTE},
        ],
        end=first,
    )

    def open_with(statement, quote):
        evidence = _analyst_evidence(statement, end=first, quote=quote)
        return proposals.create(action="create", subject=statement, payload=_payload(statement), evidence=[evidence])

    lost = open_with(BENCH, "bench means the is_bench flag")
    unchanged = open_with(FISCAL, FISCAL.lower())
    quoted = open_with(RELEASE_EARLY, RELEASE_QUOTE)
    conversation = [Message(role="user", content=f"Our fiscal year starts in July. Also {RELEASE_QUOTE}.")]

    _analyst_capture(
        [_signal_row(0, "fiscal year", FISCAL), _signal_row(1, "warehouse", warehouse)],
        end=second,
        still_quoted=quoted_in(conversation, min_chars=20),
    )
    attach_evidence(unchanged["id"], [_analyst_evidence(warehouse, end=second, quote=warehouse.lower())])

    assert _live(proposals, lost["id"]) == []
    assert [(e["statement"], e["conversation_end"]) for e in _live(proposals, unchanged["id"])] == [
        (FISCAL, second),
        (warehouse, second),
    ]
    (kept,) = _live(proposals, quoted["id"])
    assert (kept["kept_reason"], kept["conversation_end"]) == ("quote_in_conversation", first)
