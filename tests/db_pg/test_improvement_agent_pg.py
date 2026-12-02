from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import time
from datetime import UTC, datetime, timedelta

import pytest

from connectors.llm.exceptions import LLMAuthError, LLMRateLimitError, LLMUnsupportedError
from src.session_analysis.record import SIGNALS_PROMPT_VERSION

pytestmark = pytest.mark.pg

T0 = datetime(2026, 10, 1, 10, tzinfo=UTC)


@pytest.fixture
def store(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.corporate_memory import review

    monkeypatch.setattr(
        review, "get_memory_config", lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}
    )
    from src.repositories import (
        improvement_proposals_repo,
        memory_domains_repo,
        memory_items_repo,
        memory_signals_repo,
        resource_grants_repo,
        user_groups_repo,
    )

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    finance = user_groups_repo().ensure("Finance")
    resource_grants_repo().ensure_grant(finance["id"], "memory_domain", "md_finance")
    return memory_signals_repo(), improvement_proposals_repo(), memory_items_repo()


def _signal(ordinal, statement="Bench means the is_bench flag.", kind="user_taught", user="u1"):
    return {
        "signal_ordinal": ordinal,
        "user_id": user,
        "signal_kind": kind,
        "subject": "definition of bench",
        "statement": statement,
        "evidence_quote": "bench is the is_bench flag",
        "evidence_turn_ids": [2],
        "audience_hint": "org-wide",
        "entities": ["is_bench"],
        "pii_findings": [],
        "model": "m",
    }


def _capture(signals, thread, rows):
    signals.replace_for_conversation(
        source="chat", thread_id=thread, conversation_end=T0, prompt_version=SIGNALS_PROMPT_VERSION, rows=rows
    )


def _unconsumed(signals):
    return signals.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=1000, reader=MemoryReader.organisation())


class Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = 0
        self.schemas = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls += 1
        self.schemas.append(schema_name)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _create(statement="Bench means the is_bench flag."):
    return {
        "action": "create",
        "target_id": "",
        "conflict_item_ids": [],
        "title": "definition of bench",
        "statement": statement,
        "domain_ids": ["md_finance"],
        "reason": "new",
    }


def _no_merge():
    return {"proposal_id": "", "title": "", "statement": "", "reason": "different task"}


def _run(extractor, **kw):
    from src.corporate_memory.improvement_agent import run_improvement

    return run_improvement(extractor, deadline=time.monotonic() + 120, **kw)


def test_a_domain_shared_with_no_one_is_not_proposed(store):
    from src.repositories import memory_domains_repo

    signals, proposals, _ = store
    memory_domains_repo().ensure_seed(domain_id="md_data", slug="data", name="Data")
    _capture(signals, "c1", [_signal(0)])
    _run(Scripted(_create() | {"domain_ids": ["md_data", "md_finance"]}))
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["payload"]["domain_ids"] == ["md_finance"]


def test_a_new_lesson_becomes_one_proposal_with_evidence_and_the_conversation_is_consumed(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0)])
    stats = _run(Scripted(_create()))
    assert (stats["created"], stats["conversations"]) == (1, 1)
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    stored = proposals.get(proposal["id"], reader=MemoryReader.organisation())
    assert stored["action"] == "create"
    assert stored["created_by"] == "improvement-agent"
    assert stored["payload"]["domain_ids"] == ["md_finance"]
    assert stored["evidence"][0]["thread_id"] == "c1"
    assert stored["evidence"][0]["evidence_quote"] == "bench is the is_bench flag"
    assert signals.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation()) == []


def test_the_same_statement_from_another_user_attaches_without_a_model_call(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0, user="u1")])
    _run(Scripted(_create()))
    _capture(signals, "c2", [_signal(0, user="u2")])
    extractor = Scripted()
    stats = _run(extractor)
    assert stats["attached"] == 1 and extractor.calls == 0
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["support_distinct_users"] == 2


def test_the_model_can_attach_a_reworded_lesson_to_an_open_proposal(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0, user="u1")])
    _run(Scripted(_create()))
    open_id = proposals.list(reader=MemoryReader.organisation())[0]["id"]
    _capture(signals, "c2", [_signal(0, statement="Bench = the is_bench flag on assignments.", user="u2")])
    stats = _run(
        Scripted(
            {
                "action": "attach",
                "target_id": open_id,
                "conflict_item_ids": [],
                "title": "bench",
                "statement": "",
                "domain_ids": [],
                "reason": "same",
            }
        )
    )
    assert stats["attached"] == 1
    assert len(proposals.list(reader=MemoryReader.organisation())) == 1
    assert proposals.get(open_id, reader=MemoryReader.organisation())["support_distinct_users"] == 2


def test_knowledge_missing_and_empty_statements_are_skipped_but_consumed(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0, kind="knowledge_missing", statement=""), _signal(1, statement="  ")])
    extractor = Scripted()
    stats = _run(extractor)
    assert stats["skipped"] == 2 and extractor.calls == 0
    assert proposals.list(reader=MemoryReader.organisation()) == []
    assert signals.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation()) == []


def test_a_source_gap_lands_on_source_gaps_as_knowledge_or_as_a_fix_to_make(store):
    signals, proposals, _ = store
    rule = "Exclude stages matching Closed Lost% when counting won deals, because is_won is set wrongly. " + "x " * 60
    _capture(signals, "c1", [_signal(0, kind="source_gap")])
    _capture(signals, "c2", [_signal(0, kind="source_gap", statement="The graph holds a duplicate client.")])
    _capture(signals, "c3", [_signal(0, kind="source_gap", statement="The preview reads the wrong table.")])
    _capture(signals, "c4", [_signal(0, kind="source_gap", user="u2")])
    _capture(signals, "c5", [_signal(0, statement="Fiscal year starts in July.")])
    extractor = Scripted(
        _create(rule),
        {**_create("Duplicate client."), "statement_kind": "finding"},
        {"action": "unusable"},
        _create("Fiscal year starts in July."),
    )
    stats = _run(extractor)
    assert extractor.calls == 4 and stats["source_gaps"] == 3 and stats["held_findings"] == 0
    assert stats["attached"] == 1 and stats["created"] == 1
    [taught] = proposals.list(reader=MemoryReader.organisation())
    assert proposals.get(taught["id"], reader=MemoryReader.organisation())["evidence"][0]["signal_kind"] == "user_taught"
    gaps = [
        proposals.get(g["id"], reader=MemoryReader.organisation())
        for g in proposals.list(target_kind="source_gap", reader=MemoryReader.organisation())
    ]
    by_kind = {kind: [g for g in gaps if g["payload"]["gap_kind"] == kind] for kind in ("knowledge", "fix")}
    [knowledge] = by_kind["knowledge"]
    assert knowledge["status"] == "unverified"
    assert [e["signal_kind"] for e in knowledge["evidence"]] == ["source_gap", "source_gap"]
    assert knowledge["payload"]["statement"].endswith("is set wrongly.")
    assert sorted(g["payload"]["statement"] for g in by_kind["fix"]) == [
        "Duplicate client.",
        "The preview reads the wrong table.",
    ]
    assert _unconsumed(signals) == []


def test_a_lesson_taught_after_a_source_gap_with_the_same_statement_still_reaches_review(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0, kind="source_gap")])
    _run(Scripted(_create()))
    _capture(signals, "c1", [_signal(0), _signal(1, kind="source_gap")])
    stats = _run(Scripted(_create()))
    assert stats["created"] == 1
    [taught] = proposals.list(reader=MemoryReader.organisation())
    assert [e["signal_kind"] for e in proposals.get(taught["id"], reader=MemoryReader.organisation())["evidence"]] == ["user_taught"]
    assert len(proposals.list(target_kind="source_gap", reader=MemoryReader.organisation())) == 1


def test_an_update_of_an_existing_item_targets_it(store):
    signals, proposals, items = store
    items.create_item(
        item_id="mem_1",
        title="definition of bench",
        statement="Bench means zero billable hours.",
        entities=[],
        scope="all",
        domain_ids=["md_finance"],
        provenance="proposal",
        proposal_id=None,
        created_by=None,
    )
    _capture(
        signals,
        "c1",
        [_signal(0, statement="Bench means the is_bench flag, not zero billable hours.", kind="user_corrected")],
    )
    _run(
        Scripted(
            {
                "action": "update",
                "target_id": "mem_1",
                "conflict_item_ids": [],
                "title": "definition of bench",
                "statement": "Bench means the is_bench flag.",
                "domain_ids": [],
                "reason": "correction",
            }
        )
    )
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    assert (proposal["action"], proposal["target_id"]) == ("update", "mem_1")
    assert proposal["payload"]["domain_ids"] == ["md_finance"]
    assert items.get("mem_1", reader=MemoryReader.organisation())["revision"] == 1


def test_an_update_that_repeats_the_item_is_not_proposed(store):
    signals, proposals, items = store
    items.create_item(
        item_id="mem_1",
        title="definition of bench",
        statement="Bench means the is_bench flag.",
        entities=[],
        scope="all",
        domain_ids=["md_finance"],
        provenance="proposal",
        proposal_id=None,
        created_by=None,
    )
    _capture(signals, "c1", [_signal(0, kind="user_corrected")])
    stats = _run(
        Scripted(
            {
                "action": "update",
                "target_id": "mem_1",
                "conflict_item_ids": [],
                "title": "definition of bench",
                "statement": "  bench means the IS_BENCH  flag. ",
                "domain_ids": [],
                "reason": "correction",
            }
        )
    )
    filed = proposals.list(reader=MemoryReader.organisation())
    assert (len(filed), stats["same_as_item"]) == (0, 1)


def test_a_hallucinated_target_becomes_a_reviewable_create(store):
    signals, proposals, items = store
    items.create_item(
        item_id="mem_1",
        title="definition of bench",
        statement="Bench means zero billable hours.",
        entities=[],
        scope="all",
        domain_ids=["md_finance"],
        provenance="proposal",
        proposal_id=None,
        created_by=None,
    )
    _capture(signals, "c1", [_signal(0)])
    stats = _run(
        Scripted(
            {
                "action": "retire",
                "target_id": "mem_404",
                "conflict_item_ids": [],
                "title": "x",
                "statement": "",
                "domain_ids": [],
                "reason": "?",
            }
        )
    )
    assert stats["fallbacks"] == 1
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    assert proposal["action"] == "create"
    assert items.get("mem_1", reader=MemoryReader.organisation())["status"] == "active"


def test_a_rate_limit_stops_the_run_without_consuming_the_conversation(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0)])
    stats = _run(Scripted(LLMRateLimitError("slow down")))
    assert stats["stopped_early"] is True
    assert proposals.list(reader=MemoryReader.organisation()) == []
    assert len(signals.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation())) == 1


def test_a_rerun_after_an_interrupted_conversation_writes_no_duplicates(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0), _signal(1, statement="The fiscal year starts in July.")])
    first = _run(Scripted(_create(), LLMRateLimitError("slow down")))
    assert first["created"] == 1 and first["stopped_early"] is True
    second = _run(Scripted(_create("The fiscal year starts in July."), _no_merge()))
    assert second["created"] == 1 and second["skipped"] == 1
    assert len(proposals.list(reader=MemoryReader.organisation())) == 2
    assert signals.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation()) == []


def test_a_recaptured_conversation_only_sends_its_new_lessons_to_the_model(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0)])
    assert _run(Scripted(_create()))["created"] == 1
    signals.replace_for_conversation(
        source="chat",
        thread_id="c1",
        conversation_end=T0 + timedelta(hours=1),
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[_signal(0), _signal(1, statement="The fiscal year starts in July.")],
    )
    assert len(signals.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation())) == 1
    extractor = Scripted(_create("The fiscal year starts in July."), _no_merge())
    stats = _run(extractor)
    assert extractor.schemas == ["memory_improvement", "memory_proposal_combine"]
    assert (stats["created"], stats["skipped"], stats["attached"]) == (1, 1, 0)
    assert len(proposals.list(reader=MemoryReader.organisation())) == 2
    assert signals.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation()) == []


def test_a_spent_deadline_stops_before_calling_the_model(store):
    from src.corporate_memory.improvement_agent import run_improvement

    signals, _, _ = store
    _capture(signals, "c1", [_signal(0)])
    extractor = Scripted()
    stats = run_improvement(extractor, deadline=time.monotonic())
    assert stats["stopped_early"] is True and extractor.calls == 0
    assert len(signals.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation())) == 1


def test_nothing_is_applied_under_the_review_policy(store):
    signals, _, items = store
    _capture(signals, "c1", [_signal(0)])
    stats = _run(Scripted(_create()))
    assert stats["auto_applied"] == 0
    assert items.count(reader=MemoryReader.organisation()) == 0


def test_a_new_proposal_is_a_candidate_for_the_next_signal_in_the_same_run(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0, user="u1")])
    _capture(signals, "c2", [_signal(0, statement="Bench is the is_bench flag.", user="u2")])
    created = _create()
    attach = {
        "action": "attach",
        "target_id": "PLACEHOLDER",
        "conflict_item_ids": [],
        "title": "bench",
        "statement": "",
        "domain_ids": [],
        "reason": "same",
    }

    class AttachToFirst(Scripted):
        def extract_json(self, prompt, *a, **k):
            if self.calls == 1:
                first_id = proposals.list(reader=MemoryReader.organisation())[0]["id"]
                assert f"[proposal {first_id}]" in prompt
                self.replies[0] = {**attach, "target_id": first_id}
            return super().extract_json(prompt, *a, **k)

    stats = _run(AttachToFirst(created, attach))
    assert (stats["created"], stats["attached"]) == (1, 1)
    assert len(proposals.list(reader=MemoryReader.organisation())) == 1


def test_a_closed_proposal_from_the_identical_statement_lookup_falls_through_to_the_model(store, monkeypatch):
    from src.corporate_memory import review
    from src.repositories.improvement_proposals_pg import ImprovementProposalsPgRepository

    signals, proposals, _ = store
    closed = proposals.create(
        action="create",
        subject="churn source",
        payload={
            "title": "churn source",
            "statement": "Churn figures come from churn_monthly.",
            "entities": [],
            "scope": "all",
            "domain_ids": ["md_finance"],
        },
    )
    review.decide(closed["id"], decision="reject", actor_id=None)
    monkeypatch.setattr(
        ImprovementProposalsPgRepository, "open_proposal_with_statement", lambda self, norm, **_: closed["id"]
    )
    _capture(signals, "c1", [_signal(0)])
    extractor = Scripted(_create())
    stats = _run(extractor)
    assert extractor.calls == 1
    assert (stats["created"], stats["attached"]) == (1, 0)
    assert len(proposals.list(reader=MemoryReader.organisation())) == 2
    assert proposals.get(closed["id"], reader=MemoryReader.organisation())["evidence"] == []


def test_a_reworded_lesson_whose_proposal_was_rejected_returns_only_when_new_people_teach_it_again(store):
    from src.corporate_memory import review

    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0, user="u1")])
    _run(Scripted(_create()))
    [rejected] = proposals.list(reader=MemoryReader.organisation())
    review.decide(rejected["id"], decision="reject", actor_id=None, note="Bench is not a flag here.")
    after = datetime.now(UTC) + timedelta(hours=1)

    def reteach(thread, user, end):
        reworded = {
            **_signal(0, statement="Bench is the is_bench flag on an assignment.", user=user),
            "subject": "what bench means",
        }
        signals.replace_for_conversation(
            source="chat", thread_id=thread, conversation_end=end, prompt_version=SIGNALS_PROMPT_VERSION, rows=[reworded]
        )

    reteach("c2", "u2", T0)
    reteach("c3", "u3", after)
    extractor = Scripted()
    stats = _run(extractor)
    assert (extractor.calls, stats["matched_rejected"], stats["created"]) == (0, 2, 0)
    assert [p["id"] for p in proposals.list(reader=MemoryReader.organisation())] == [rejected["id"]]
    assert len(proposals.get(rejected["id"], reader=MemoryReader.organisation())["evidence"]) == 3
    assert not _unconsumed(signals)

    reteach("c4", "u4", after)
    assert _run(Scripted(LLMRateLimitError("slow down")))["stopped_early"]
    stats = _run(Scripted(_create("Bench is the is_bench flag on an assignment.")))
    assert (stats["matched_rejected"], stats["reopened_rejected"], stats["created"]) == (0, 1, 1)
    [reopened] = [p for p in proposals.list(reader=MemoryReader.organisation()) if p["id"] != rejected["id"]]
    assert reopened["payload"]["reopens_proposal_id"] == rejected["id"]
    assert "Bench is not a flag here." in reopened["payload"]["reason"]


def test_a_model_attach_to_a_proposal_closed_mid_run_becomes_a_fallback_create(store):
    from src.corporate_memory import review

    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0, user="u1")])
    _run(Scripted(_create()))
    target_id = proposals.list(reader=MemoryReader.organisation())[0]["id"]
    _capture(signals, "c2", [_signal(0, statement="Bench = the is_bench flag on assignments.", user="u2")])

    class RejectThenAttach(Scripted):
        def extract_json(self, prompt, *a, **k):
            review.decide(target_id, decision="reject", actor_id=None)
            return super().extract_json(prompt, *a, **k)

    stats = _run(
        RejectThenAttach(
            {
                "action": "attach",
                "target_id": target_id,
                "conflict_item_ids": [],
                "title": "bench",
                "statement": "",
                "domain_ids": [],
                "reason": "same",
            }
        )
    )
    assert (stats["created"], stats["attached"], stats["fallbacks"]) == (1, 0, 1)
    created = [p for p in proposals.list(reader=MemoryReader.organisation()) if p["id"] != target_id]
    assert len(created) == 1 and created[0]["action"] == "create"
    assert created[0]["status"] == "drafted"
    rejected = proposals.get(target_id, reader=MemoryReader.organisation())
    assert rejected["status"] == "rejected"
    assert len(rejected["evidence"]) == 1
    assert rejected["support_distinct_users"] == 1


def test_an_account_level_model_error_fails_the_run_and_leaves_the_conversation(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0)])
    with pytest.raises(LLMAuthError):
        _run(Scripted(LLMAuthError("revoked")))
    assert proposals.list(reader=MemoryReader.organisation()) == []
    assert [c["thread_id"] for c in _unconsumed(signals)] == ["c1"]


def test_empty_captures_cost_nothing_and_do_not_cap_the_run(store):
    signals, proposals, _ = store
    for n in range(250):
        _capture(signals, f"empty_{n:03d}", [])
    _capture(signals, "with_signal", [_signal(0)])
    extractor = Scripted(_create())
    stats = _run(extractor, max_signals=1)
    assert extractor.calls == 1
    assert (stats["conversations"], stats["created"]) == (251, 1)
    assert _unconsumed(signals) == []
    assert len(proposals.list(reader=MemoryReader.organisation())) == 1


def test_a_failing_conversation_is_skipped_and_the_next_one_is_processed(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0)])
    _capture(signals, "c2", [_signal(0, statement="The fiscal year starts in July.")])
    extractor = Scripted(RuntimeError("bad row"), _create("The fiscal year starts in July."))
    stats = _run(extractor)
    assert stats["failed_conversations"] == 1
    assert (stats["created"], stats["conversations"]) == (1, 1)
    assert [c["thread_id"] for c in _unconsumed(signals)] == ["c1"]
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["evidence"][0]["thread_id"] == "c2"


def test_a_spent_deadline_leaves_later_conversations_untouched(store):
    from src.corporate_memory.improvement_agent import run_improvement

    signals, _, _ = store
    _capture(signals, "c1", [])
    _capture(signals, "c2", [])
    stats = run_improvement(Scripted(), deadline=time.monotonic() - 1)
    assert stats["stopped_early"] is True and stats["conversations"] == 0
    assert len(_unconsumed(signals)) == 2


def test_contact_details_in_the_signal_subject_are_masked_in_the_proposal(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [{**_signal(0), "subject": "bench list from ops@example.com"}])
    _run(Scripted(_create()))
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    assert "ops@example.com" not in proposal["subject"] and "[email]" in proposal["subject"]


def test_the_run_reports_whether_retrieval_used_embeddings(store):
    signals, _, _ = store
    _capture(signals, "c1", [])
    assert _run(Scripted())["uses_embeddings"] is False


def test_a_dismissed_source_gap_holds_back_a_reworded_gap_but_not_a_taught_lesson(store):
    from src.corporate_memory import review

    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0, kind="source_gap", user="u1")])
    _run(Scripted(_create()))
    [gap] = proposals.list(target_kind="source_gap", reader=MemoryReader.organisation())
    review.decide(gap["id"], decision="reject", actor_id=None)
    reworded = {
        **_signal(0, statement="Bench is the is_bench flag on an assignment.", user="u2"),
        "subject": "what bench means",
    }
    _capture(signals, "c2", [{**reworded, "signal_kind": "source_gap"}])
    _capture(signals, "c3", [{**reworded, "user_id": "u3"}])
    stats = _run(Scripted(_create("Bench is the is_bench flag on an assignment.")))
    assert (stats["matched_rejected"], stats["created"], stats["source_gaps"]) == (1, 1, 0)
    assert [p["id"] for p in proposals.list(target_kind="source_gap", reader=MemoryReader.organisation())] == [gap["id"]]


def test_a_provider_rejected_request_fails_only_its_conversation(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0)])
    _capture(signals, "c2", [_signal(0, statement="The fiscal year starts in July.")])
    extractor = Scripted(
        LLMUnsupportedError("request rejected by the provider"), _create("The fiscal year starts in July.")
    )
    stats = _run(extractor)
    assert (stats["failed_conversations"], stats["fallbacks"], stats["created"]) == (1, 0, 1)
    assert [c["thread_id"] for c in _unconsumed(signals)] == ["c1"]
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["evidence"][0]["thread_id"] == "c2"


def test_failing_conversations_are_deferred_and_do_not_starve_a_later_one(store):
    signals, proposals, _ = store
    failing = [f"bad_{n}" for n in range(3)]
    for n, thread in enumerate(failing):
        _capture(signals, thread, [_signal(0, statement=f"Broken lesson number {n}.")])
    _capture(signals, "healthy", [_signal(0, statement="The fiscal year starts in July.")])
    before = {c["thread_id"]: c["updated_at"] for c in _unconsumed(signals)}
    extractor = Scripted(*[RuntimeError("bad row") for _ in failing], _create("The fiscal year starts in July."))
    stats = _run(extractor, max_signals=2)
    assert extractor.calls == 4
    assert (stats["failed_conversations"], stats["created"], stats["conversations"]) == (3, 1, 1)
    after = {c["thread_id"]: c["updated_at"] for c in _unconsumed(signals)}
    assert sorted(after) == failing
    assert all(after[thread] > before[thread] for thread in failing)
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["evidence"][0]["thread_id"] == "healthy"


def test_a_same_end_recapture_of_a_consumed_conversation_sends_only_the_new_lesson(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0)])
    assert _run(Scripted(_create()))["created"] == 1
    assert _unconsumed(signals) == []
    _capture(signals, "c1", [_signal(0), _signal(1, statement="The fiscal year starts in July.")])
    extractor = Scripted(_create("The fiscal year starts in July."), _no_merge())
    stats = _run(extractor)
    assert extractor.schemas == ["memory_improvement", "memory_proposal_combine"]
    assert (stats["created"], stats["skipped"]) == (1, 1)
    assert len(proposals.list(reader=MemoryReader.organisation())) == 2
    assert _unconsumed(signals) == []


def test_a_team_lesson_keeps_its_audience_hint_in_the_proposal(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [{**_signal(0), "audience_hint": "team"}])
    _run(Scripted(_create()))
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    assert proposal["payload"]["audience_hint"] == "team"
    assert proposal["payload"]["scope"] == "all"


def test_contact_details_in_entities_are_masked_in_the_proposal(store):
    signals, proposals, _ = store
    _capture(signals, "c1", [{**_signal(0), "entities": ["is_bench", "ops@example.com  list"]}])
    _run(Scripted(_create()))
    [proposal] = proposals.list(reader=MemoryReader.organisation())
    entities = proposal["payload"]["entities"]
    assert entities[0] == "is_bench"
    assert "ops@example.com" not in entities[1] and "[email]" in entities[1]
    assert "  " not in entities[1]


def test_candidates_include_every_active_item_and_open_proposal_without_a_cap(store, monkeypatch):
    from src.corporate_memory.retrieval import load_candidates
    from src.repositories.improvement_proposals_pg import ImprovementProposalsPgRepository
    from src.repositories.memory_items_pg import MemoryItemsPgRepository

    _, proposals, items = store
    for n in range(3):
        items.create_item(
            item_id=f"mem_{n}",
            title=f"rule {n}",
            statement=f"Rule number {n}.",
            entities=[],
            scope="all",
            domain_ids=["md_finance"],
            provenance="proposal",
            proposal_id=None,
            created_by=None,
        )
        proposals.create(
            action="create",
            subject=f"lesson {n}",
            payload={"title": f"lesson {n}", "statement": f"Lesson number {n}.", "domain_ids": ["md_finance"]},
        )
    proposals.create(
        action="create",
        subject="held",
        payload={"title": "held", "statement": "As one person.", "domain_ids": [], "suggested_scope": "user:u1"},
    )
    limits = []
    list_items, list_proposals = MemoryItemsPgRepository.list_items, ImprovementProposalsPgRepository.list
    monkeypatch.setattr(
        MemoryItemsPgRepository, "list_items", lambda self, **kw: limits.append(kw["limit"]) or list_items(self, **kw)
    )
    monkeypatch.setattr(
        ImprovementProposalsPgRepository,
        "list",
        lambda self, **kw: limits.append(kw["limit"]) or list_proposals(self, **kw),
    )
    candidates = load_candidates()
    assert set(limits) == {None}
    assert sorted(c.id for c in candidates if c.kind == "item") == ["mem_0", "mem_1", "mem_2"]
    assert len([c for c in candidates if c.kind == "proposal"]) == 3
    assert len(items.list_items(limit=None, reader=MemoryReader.organisation())) == 3 and len(items.list_items(limit=2, reader=MemoryReader.organisation())) == 2
    assert len(proposals.list(limit=None, reader=MemoryReader.organisation())) == 4 and len(proposals.list(limit=2, reader=MemoryReader.organisation())) == 2


def test_a_fix_gap_names_the_metric_its_entities_name_and_only_one(store):
    signals, proposals, _ = store
    from src.repositories import metric_repo

    metric_repo().create(id="finance/churn", name="churn", display_name="Churn", category="finance", sql="SELECT 1")
    metric_repo().create(id="finance/mrr", name="mrr", display_name="MRR", category="finance", sql="SELECT 1")
    gap = {**_signal(0, kind="source_gap", statement="The churn deck still shows last year's targets."), "entities": ["Churn"]}
    both = {**_signal(0, kind="source_gap", statement="Two figures disagree on the board deck."), "entities": ["churn", "MRR"]}
    _capture(signals, "c1", [gap])
    _capture(signals, "c2", [both])
    finding = {**_create("Replace the targets."), "statement_kind": "finding"}
    _run(Scripted(finding, {**finding, "statement": "Reconcile the two figures."}))
    metric_ids = {
        proposals.get(g["id"], reader=MemoryReader.organisation())["payload"]["statement"]: proposals.get(
            g["id"], reader=MemoryReader.organisation()
        )["payload"]["metric_id"]
        for g in proposals.list(target_kind="source_gap", reader=MemoryReader.organisation())
    }
    assert metric_ids == {"Replace the targets.": "finance/churn", "Reconcile the two figures.": None}


def test_a_fix_naming_a_modelled_metric_is_filed_while_its_knowledge_stays_with_the_semantic_layer(store):
    import hashlib
    from datetime import UTC, datetime

    import yaml

    from src.repositories import semantic_model_repo
    from src.semantic.document_validation import SPEC_VERSION
    from tests.test_semantic_addresses import DOC

    signals, proposals, _ = store
    text = yaml.safe_dump(DOC, sort_keys=False)
    semantic_model_repo().upsert(
        id="git/repo-a/retail",
        slug="retail",
        name="retail",
        description=None,
        document=text,
        document_json=DOC,
        spec_version=SPEC_VERSION,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        source="git",
        source_ref="repo-a",
        status="valid",
        validation_errors=None,
        validated_at=datetime.now(UTC),
    )
    fix = {**_signal(0, kind="source_gap", statement="The revenue deck shows last year's figure."), "entities": ["revenue"]}
    rule = {**_signal(0, kind="source_gap", statement="Revenue excludes refunds."), "entities": ["revenue"]}
    _capture(signals, "c1", [fix])
    _capture(signals, "c2", [rule])
    stats = _run(Scripted({**_create("Update the revenue deck."), "statement_kind": "finding"}, _create("Revenue excludes refunds.")))
    assert stats["held_source_gaps"] == 1
    [gap] = proposals.list(target_kind="source_gap", reader=MemoryReader.organisation())
    assert proposals.get(gap["id"], reader=MemoryReader.organisation())["payload"]["gap_kind"] == "fix"


@pytest.fixture
def two_groups(store, monkeypatch):
    from app import instance_config
    from src.repositories import memory_domains_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    real_value = instance_config.get_value

    def value(*keys, **kwargs):
        if keys == ("corporate_memory_v2", "knowledge_groups"):
            return ["Alpha", "Beta"]
        return real_value(*keys, **kwargs)

    monkeypatch.setattr(instance_config, "get_value", value)
    ids = {}
    for name, domain in (("Alpha", "md_alpha"), ("Beta", "md_beta")):
        group = user_groups_repo().ensure(name)
        ids[name] = group["id"]
        memory_domains_repo().ensure_seed(domain_id=domain, slug=domain, name=domain)
        resource_grants_repo().ensure_grant(group["id"], "memory_domain", domain)
    for user, groups in {"alpha_user": ["Alpha"], "beta_user": ["Beta"], "both_user": ["Alpha", "Beta"]}.items():
        for group in groups:
            user_group_members_repo().add_member(user, ids[group], source="admin")
    return ids


class Recording(Scripted):
    def __init__(self, *replies):
        super().__init__(*replies)
        self.prompts = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.prompts.append(prompt)
        return super().extract_json(prompt, max_tokens, json_schema, schema_name, system, timeout_s=timeout_s)


def _lessons(proposals):
    reader = MemoryReader.organisation()
    return {
        row["payload"]["statement"]: row
        for row in (proposals.get(p["id"], reader=reader) for p in proposals.list(reader=reader))
    }


def test_one_groups_lesson_stays_with_it_and_does_not_block_another_groups(store, two_groups):
    signals, proposals, _ = store
    statement = "Revenue excludes intercompany sales."
    _capture(signals, "c1", [_signal(0, statement=statement, user="alpha_user")])
    _capture(signals, "c2", [_signal(0, statement=statement, user="beta_user")])
    extractor = Recording({**_create(statement), "domain_ids": ["md_alpha", "md_beta"]},
                          {**_create(statement), "domain_ids": ["md_beta", "md_alpha"]})
    assert _run(extractor)["created"] == 2

    reader = MemoryReader.organisation()
    rows = [proposals.get(p["id"], reader=reader) for p in proposals.list(reader=reader)]
    by_scope = {row["payload"]["scope"]: row for row in rows}
    alpha, beta = by_scope[f"group:{two_groups['Alpha']}"], by_scope[f"group:{two_groups['Beta']}"]
    assert alpha["payload"]["domain_ids"] == ["md_alpha"]
    assert beta["payload"]["domain_ids"] == ["md_beta"]
    assert alpha["id"] not in extractor.prompts[1]
    assert "md_alpha" not in extractor.prompts[1]


def test_authors_outside_exactly_one_listed_group_follow_the_rule(store, two_groups):
    from src.corporate_memory.policy import policy_decision

    signals, proposals, _ = store
    _capture(signals, "c1", [_signal(0, statement="Both groups say this.", user="both_user")])
    _capture(signals, "c2", [_signal(0, statement="Head office says this.", user="no_group_user")])
    _run(Scripted(_create("Both groups say this."), _create("Head office says this.")))

    lessons = _lessons(proposals)
    several, none = lessons["Both groups say this."], lessons["Head office says this."]
    config = {"approval_policy": "auto", "min_distinct_users": 1, "auto_audience_hints": ["org-wide"]}
    assert several["payload"]["scope"] == none["payload"]["scope"] == "all"
    assert several["payload"]["scope_held"] is True
    assert "scope_held" not in none["payload"]
    assert none["payload"]["outside_listed_groups"] is True
    assert "outside_listed_groups" not in several["payload"]
    assert proposals.open_with_payload_value(
        target_kind="memory", key="outside_listed_groups", value="true", reader=MemoryReader.organisation()
    )
    assert policy_decision({**several, "status": "verified", "support_distinct_users": 5}, config) == "review"
    assert policy_decision({**none, "status": "verified", "support_distinct_users": 5}, config) == "auto"


def test_a_group_lesson_is_checked_and_delivered_to_that_group_only(store, two_groups):
    from src.corporate_memory.candidates import candidate_item_id
    from src.corporate_memory.check_sessions import check_audience
    from src.corporate_memory.delivery import DeliveryAudience, admits, select_items
    from src.corporate_memory.overlay import build_overlay
    from src.corporate_memory.scope import MemoryReader as Reader

    from src.repositories import users_repo

    users_repo().create(id="alpha_user", email="alpha_user@test.com", name="alpha_user")
    scope = f"group:{two_groups['Alpha']}"
    item = {"id": "mem_a", "status": "active", "scope": scope, "domain_ids": ["md_alpha"]}
    audience = check_audience({"scope": scope, "domain_ids": ["md_alpha"]}, domain_ids=frozenset({"md_alpha"}))
    assert audience is not None and admits(audience, item)
    domains = frozenset({"md_alpha"})
    assert admits(DeliveryAudience(reader=Reader.member((two_groups["Alpha"],)), domain_ids=domains), item)
    assert not admits(DeliveryAudience(reader=Reader.member((two_groups["Beta"],)), domain_ids=domains), item)

    proposal = {
        "id": "prop_a",
        "action": "create",
        "subject": "s",
        "status": "open",
        "support_distinct_users": 1,
        "created_at": None,
        "payload": {"title": "t", "statement": "Revenue excludes intercompany sales.", "scope": scope,
                    "domain_ids": ["md_alpha"], "entities": [], "conflict_item_ids": []},
    }
    overlay = build_overlay([proposal], {})
    wanted = {candidate_item_id("prop_a")}
    assert wanted <= {row["id"] for row in select_items(audience, overlay=overlay)}
    other = DeliveryAudience(reader=Reader.member((two_groups["Beta"],)), domain_ids=domains)
    assert not wanted & {row["id"] for row in select_items(other, overlay=overlay)}


def test_a_group_author_cannot_automatically_change_what_everyone_receives(store, two_groups):
    from src.corporate_memory.policy import policy_decision

    signals, proposals, items = store
    items.create_item(
        item_id="mem_shared",
        title="definition of bench",
        statement="Bench means the is_bench flag.",
        entities=[],
        scope="all",
        domain_ids=["md_alpha"],
        provenance="proposal",
        proposal_id=None,
        created_by=None,
    )
    statement = "Bench means the is_bench flag, except in Alpha."
    _capture(signals, "c1", [_signal(0, statement=statement, user="alpha_user")])
    _run(Scripted({**_create(statement), "action": "update", "target_id": "mem_shared", "domain_ids": ["md_alpha"]}))

    lesson = _lessons(proposals)[statement]
    assert lesson["payload"]["scope"] == "all" and lesson["payload"]["scope_held"] is True
    config = {"approval_policy": "auto", "min_distinct_users": 1, "auto_audience_hints": ["org-wide"]}
    assert policy_decision({**lesson, "status": "verified", "support_distinct_users": 5}, config) == "review"


def test_another_groups_restricted_item_never_reaches_the_model(store, two_groups):
    signals, proposals, items = store
    items.create_item(
        item_id="mem_beta_only",
        title="definition of bench",
        statement="Secret Beta rule about bench hours.",
        entities=[],
        scope="all",
        domain_ids=["md_beta"],
        provenance="proposal",
        proposal_id=None,
        created_by=None,
    )
    statement = "Bench hours exclude training."
    _capture(signals, "c1", [_signal(0, statement=statement, user="alpha_user")])
    extractor = Recording({**_create(statement), "domain_ids": ["md_alpha"]})
    _run(extractor)
    assert "mem_beta_only" not in extractor.prompts[0]


def test_an_author_in_several_groups_holds_the_open_proposal_they_repeat(store, two_groups):
    from src.corporate_memory.policy import already_known, policy_decision

    signals, proposals, _ = store
    statement = "Head office and both groups say this."
    _capture(signals, "c1", [_signal(0, statement=statement, user="no_group_user")])
    _run(Scripted(_create(statement)))
    assert "scope_held" not in _lessons(proposals)[statement]["payload"]

    _capture(signals, "c2", [_signal(0, statement=statement, user="both_user")])
    _run(Scripted())
    lesson = _lessons(proposals)[statement]
    assert lesson["payload"]["scope_held"] is True
    config = {"approval_policy": "auto", "min_distinct_users": 1, "settle_unproven": True}
    assert policy_decision({**lesson, "status": "verified", "support_distinct_users": 5}, config) == "review"
    evaluation = {"status": "unverified", "reason": "no_lift", "baseline_rate": 1.0, "candidate_rate": 1.0}
    assert already_known({**lesson, "status": "unverified"}, config, evaluation) is False


def test_each_group_finds_its_own_open_proposal_of_the_same_statement(store, two_groups):
    signals, proposals, _ = store
    statement = "Revenue excludes intercompany sales."
    _capture(signals, "c1", [_signal(0, statement=statement, user="alpha_user")])
    _capture(signals, "c2", [_signal(0, statement=statement, user="beta_user")])
    _run(Scripted(_create(statement), _create(statement)))
    _capture(signals, "c3", [_signal(0, statement=statement, user="beta_user2")])
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member("beta_user2", two_groups["Beta"], source="admin")
    stats = _run(Scripted())
    assert stats["attached"] == 1 and stats["created"] == 0


def test_a_deleted_group_is_no_longer_checkable(store, two_groups):
    from src.corporate_memory.check_sessions import AUDIENCE_GROUP_UNAVAILABLE, not_checkable_reason

    assert not_checkable_reason({"scope": "group:no_such_group"}) == AUDIENCE_GROUP_UNAVAILABLE


def test_the_outside_group_warning_follows_who_joined_and_their_current_groups(store, two_groups):
    from src.corporate_memory.loop_health import authors_outside_listed_groups
    from src.repositories import user_group_members_repo

    signals, proposals, _ = store
    statement = "Head office says this too."
    _capture(signals, "c1", [_signal(0, statement=statement, user="both_user")])
    _run(Scripted(_create(statement)))
    assert "outside_listed_groups" not in _lessons(proposals)[statement]["payload"]
    assert authors_outside_listed_groups() == 0

    _capture(signals, "c2", [_signal(0, statement=statement, user="no_group_user")])
    _run(Scripted())
    assert _lessons(proposals)[statement]["payload"]["outside_listed_groups"] is True
    assert authors_outside_listed_groups() == 1

    user_group_members_repo().add_member("no_group_user", two_groups["Alpha"], source="admin")
    assert authors_outside_listed_groups() == 0


@pytest.fixture
def team_groups(store, monkeypatch):
    from app import switches
    from src.repositories import (
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "memory_team_hint_scope" or real(name))
    ids = {}
    for name, domain in (("Sales", "md_sales"), ("Support", "md_support"), ("All staff", "md_staff")):
        group = user_groups_repo().ensure(name)
        ids[name] = group["id"]
        memory_domains_repo().ensure_seed(domain_id=domain, slug=domain, name=domain)
        resource_grants_repo().ensure_grant(group["id"], "memory_domain", domain)
    members = {
        "sales_user": ["Sales", "All staff"],
        "sales_user2": ["Sales", "All staff"],
        "multi_user": ["Sales", "Support", "All staff"],
        "lone_user": ["All staff"],
    }
    for user, groups in members.items():
        users_repo().create(id=user, email=f"{user}@test.com", name=user)
        for group in groups:
            user_group_members_repo().add_member(user, ids[group], source="admin")
    return ids


def _team(ordinal, statement, user):
    return {**_signal(ordinal, statement=statement, user=user), "audience_hint": "team"}


def test_a_team_lesson_reaches_only_its_authors_one_group(store, team_groups):
    from src.corporate_memory.check_sessions import check_audience
    from src.corporate_memory.delivery import DeliveryAudience, admits
    from src.corporate_memory.scope import MemoryReader as Reader

    signals, proposals, _ = store
    team, wide = "Sales renewals fall on the first.", "Bench means the is_bench flag."
    _capture(signals, "c1", [_team(0, team, "sales_user")])
    _capture(signals, "c2", [_signal(0, statement=wide, user="sales_user")])
    _run(Scripted({**_create(team), "domain_ids": ["md_sales"]}, _create(wide)))

    lessons = _lessons(proposals)
    scope = f"group:{team_groups['Sales']}"
    assert lessons[team]["payload"]["scope"] == scope
    assert lessons[team]["payload"]["team_hint_group"] == {"id": team_groups["Sales"], "name": "Sales"}
    assert "scope_held" not in lessons[team]["payload"]
    assert lessons[wide]["payload"]["scope"] == "all" and "team_hint_group" not in lessons[wide]["payload"]

    audience = check_audience({"scope": scope, "domain_ids": ["md_sales"]}, domain_ids=frozenset({"md_sales"}))
    assert audience is not None
    item = {"id": "mem_s", "status": "active", "scope": scope, "domain_ids": ["md_sales"]}
    domains = frozenset({"md_sales"})
    assert admits(DeliveryAudience(reader=Reader.member((team_groups["Sales"],)), domain_ids=domains), item)
    assert not admits(DeliveryAudience(reader=Reader.member((team_groups["Support"],)), domain_ids=domains), item)


def test_a_team_lesson_from_an_author_in_several_groups_waits_unless_one_group_holds_its_domain(
    store, team_groups, pg_engine_with_schema, monkeypatch
):
    import sqlalchemy as sa

    from src.corporate_memory import review
    from src.corporate_memory.policy import policy_decision
    from src.repositories import resource_grants_repo

    signals, proposals, items = store
    several, alone, picked = "Escalations go to the duty lead.", "Tickets close after a week.", "Quotes need sign-off."
    _capture(signals, "c1", [_team(0, several, "multi_user")])
    _capture(signals, "c2", [_team(0, alone, "lone_user")])
    _capture(signals, "c3", [_team(0, picked, "multi_user")])
    _run(Scripted(_create(several), _create(alone), {**_create(picked), "domain_ids": ["md_sales"]}))

    lessons = _lessons(proposals)
    held, everyone, kept = lessons[several]["payload"], lessons[alone]["payload"], lessons[picked]["payload"]
    assert held["scope"] == everyone["scope"] == "all"
    assert held["scope_held"] is True
    assert held["team_hint_choices"] == [
        {"id": team_groups["Sales"], "name": "Sales"},
        {"id": team_groups["Support"], "name": "Support"},
    ]
    assert not {"scope_held", "team_hint_choices", "team_hint_group"} & set(everyone)
    assert kept["scope"] == f"group:{team_groups['Sales']}" and "scope_held" not in kept
    assert kept["team_hint_group"]["rule"] == "domain_group" and kept["team_hint_group"]["reason"]
    config = {"approval_policy": "auto", "min_distinct_users": 1, "auto_audience_hints": ["org-wide", "team"]}
    assert policy_decision({**lessons[several], "status": "verified", "support_distinct_users": 5}, config) == "review"
    assert policy_decision({**lessons[alone], "status": "verified", "support_distinct_users": 5}, config) == "auto"
    assert policy_decision({**lessons[picked], "status": "verified"}, config) == "auto"
    _capture(signals, "c4", [_team(0, picked, "multi_user")])
    assert _run(Scripted())["attached"] == 1
    review.decide(lessons[picked]["id"], decision="reject", actor_id=None, note="not ours")
    _capture(signals, "c5", [_team(0, picked, "multi_user")])
    assert _run(Scripted())["matched_rejected"] == 1

    resource_grants_repo().ensure_grant(team_groups["Support"], "memory_domain", "md_finance")
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text("UPDATE improvement_proposals SET status = 'verified' WHERE id = :id"),
            {"id": lessons[several]["id"]},
        )
    monkeypatch.setattr(review, "get_memory_config", lambda: {"enabled": True, **config})
    monkeypatch.setitem(review._sweep_cursor, "after", None)
    assert review.sweep_verified()["applied"] == 0
    rechecked = proposals.get(lessons[several]["id"], reader=MemoryReader.organisation())
    assert rechecked["status"] == "drafted" and rechecked["payload"]["scope"] == f"group:{team_groups['Support']}"


def test_evidence_from_outside_the_team_holds_the_proposal_and_never_widens_it(store, team_groups):
    signals, proposals, _ = store
    statement = "Sales renewals fall on the first."
    _capture(signals, "c1", [_team(0, statement, "sales_user")])
    _run(Scripted({**_create(statement), "domain_ids": ["md_sales"]}))
    _capture(signals, "c2", [_signal(0, statement=statement, user="sales_user2")])
    _run(Scripted())
    assert "scope_held" not in _lessons(proposals)[statement]["payload"]

    _capture(signals, "c3", [_signal(0, statement=statement, user="lone_user")])
    stats = _run(Scripted())
    payload = _lessons(proposals)[statement]["payload"]
    assert stats["attached"] == 1
    assert payload["scope"] == f"group:{team_groups['Sales']}" and payload["scope_held"] is True


def test_team_support_does_not_count_toward_automatically_approving_an_org_wide_proposal(
    store, team_groups, monkeypatch
):
    from app import switches
    from src.corporate_memory.policy import counted_support, policy_decision

    signals, proposals, _ = store
    statement = "Tickets close after a week."
    config = {"approval_policy": "auto", "min_distinct_users": 2, "auto_audience_hints": ["org-wide", "team"]}
    _capture(signals, "c1", [_signal(0, statement=statement, user="lone_user")])
    _run(Scripted(_create(statement)))
    _capture(signals, "c2", [_team(0, statement, "sales_user")])
    assert _run(Scripted())["attached"] == 1

    lesson = _lessons(proposals)[statement]
    assert lesson["payload"]["scope"] == "all" and "scope_held" not in lesson["payload"]
    assert lesson["payload"]["team_hinted_evidence"] == [["chat", "c2"]]
    assert (lesson["support_distinct_users"], counted_support(lesson)) == (2, 1)
    assert counted_support({**lesson, "payload": {**lesson["payload"], "scope": "group:g"}}) == 2
    assert policy_decision({**lesson, "status": "verified"}, config) == "review"
    withdrawn = {**lesson, "evidence": [{**e, "withdrawn_at": T0} for e in lesson["evidence"]]}
    assert counted_support(withdrawn) == 0

    _capture(signals, "c3", [_signal(0, statement=statement, user="sales_user2")])
    _run(Scripted())
    lesson = _lessons(proposals)[statement]
    assert counted_support(lesson) == 2
    assert policy_decision({**lesson, "status": "verified"}, config) == "auto"
    on = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name != "memory_team_hint_scope" and on(name))
    assert counted_support({**lesson, "support_distinct_users": 3}) == 3


def test_listed_knowledge_groups_decide_a_team_lesson(store, two_groups, monkeypatch):
    from app import switches
    from src.repositories import user_group_members_repo, user_groups_repo

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "memory_team_hint_scope" or real(name))
    gamma = user_groups_repo().ensure("Gamma")
    user_group_members_repo().add_member("gamma_user", gamma["id"], source="admin")
    signals, proposals, _ = store
    _capture(signals, "c1", [_team(0, "Gamma closes on Fridays.", "gamma_user")])
    _capture(signals, "c2", [_team(0, "Alpha closes on Mondays.", "alpha_user")])
    alpha = {**_create("Alpha closes on Mondays."), "domain_ids": ["md_alpha"]}
    _run(Scripted(_create("Gamma closes on Fridays."), alpha))

    lessons = _lessons(proposals)
    assert lessons["Gamma closes on Fridays."]["payload"]["scope"] == "all"
    assert "team_hint_group" not in lessons["Gamma closes on Fridays."]["payload"]
    assert lessons["Alpha closes on Mondays."]["payload"]["scope"] == f"group:{two_groups['Alpha']}"
    assert "team_hint_group" not in lessons["Alpha closes on Mondays."]["payload"]


@pytest.mark.parametrize("guard_on", [True, False], ids=["guard_on", "guard_off"])
def test_a_lesson_naming_an_agreed_metric_waits_for_a_person_and_reaches_the_metric_owner(store, monkeypatch, guard_on):
    from app import switches
    from src.corporate_memory.policy import policy_decision
    from src.grant_scopes import EVERYONE
    from src.repositories import memory_domains_repo, metric_repo, resource_grants_repo, user_groups_repo

    signals, proposals, _ = store
    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: guard_on if name == "memory_defined_term_guard" else real(name)
    )
    metric_repo().create(
        id="finance/revenue", name="revenue", display_name="Revenue", category="finance", sql="SELECT 1", grain="day"
    )
    memory_domains_repo().ensure_seed(domain_id="md_all", slug="all", name="All")
    everyone = user_groups_repo().ensure("Everyone")
    resource_grants_repo().ensure_grant(everyone["id"], "memory_domain", "md_all", scope=EVERYONE)
    statement = "The sales team excludes refunds from revenue."
    _capture(signals, "c1", [{**_signal(0, statement=statement, kind="user_corrected"), "entities": ["Revenue"]}])
    extractor = Scripted({**_create(statement), "domain_ids": ["md_all", "md_finance"]})
    stats = _run(extractor)
    assert stats["created"] == 1
    reader = MemoryReader.organisation()
    [lesson] = [proposals.get(row["id"], reader=reader) for row in proposals.list(reader=reader)]
    gaps = [proposals.get(row["id"], reader=reader) for row in proposals.list(target_kind="source_gap", reader=reader)]
    config = {"approval_policy": "auto", "min_distinct_users": 1, "auto_audience_hints": ["org-wide"]}
    verified = {**lesson, "status": "verified", "support_distinct_users": 5}
    if guard_on:
        assert lesson["payload"]["defined_terms"] == ["Revenue"]
        assert lesson["payload"]["domain_ids"] == ["md_finance"]
        assert policy_decision(verified, config) == "review"
        assert [gap["payload"]["metric_id"] for gap in gaps] == ["finance/revenue"]
    else:
        assert "defined_terms" not in lesson["payload"]
        assert lesson["payload"]["domain_ids"] == ["md_all", "md_finance"]
        assert gaps == []


def _guard_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "memory_defined_term_guard" or real(name))


def _revenue_definition(monkeypatch) -> None:
    from src.grant_scopes import EVERYONE
    from src.repositories import memory_domains_repo, metric_repo, resource_grants_repo, user_groups_repo

    memory_domains_repo().ensure_seed(domain_id="md_all", slug="all", name="All")
    everyone = user_groups_repo().ensure("Everyone")
    resource_grants_repo().ensure_grant(everyone["id"], "memory_domain", "md_all", scope=EVERYONE)
    _guard_on(monkeypatch)
    metric_repo().create(
        id="finance/revenue", name="revenue", display_name="Revenue", category="finance", sql="SELECT 1", grain="day"
    )


def _attach_connection_peak(monkeypatch, extractor) -> int:
    import sqlalchemy as sa

    from src.corporate_memory import improvement_agent
    from src.db_pg import get_engine

    pool = get_engine().pool
    window: dict[str, int] = {}
    attach = improvement_agent._Run._attach

    def measured(self, proposal_id, signal):
        window.update(base=pool.checkedout(), peak=pool.checkedout(), open=1)
        try:
            return attach(self, proposal_id, signal)
        finally:
            window["open"] = 0

    def checkout(*_args):
        if window.get("open"):
            window["peak"] = max(window["peak"], pool.checkedout())

    monkeypatch.setattr(improvement_agent._Run, "_attach", measured)
    sa.event.listen(pool, "checkout", checkout)
    try:
        _run(extractor)
    finally:
        sa.event.remove(pool, "checkout", checkout)
    assert "base" in window
    return window["peak"] - window["base"]


def test_attaching_with_a_definition_hold_takes_one_connection(store, monkeypatch):
    signals, proposals, _ = store
    statement = "Revenue excludes refunds."
    _capture(signals, "c1", [_signal(0, statement=statement)])
    _run(Scripted({**_create(statement), "domain_ids": ["md_all", "md_finance"]}))
    _revenue_definition(monkeypatch)
    _capture(signals, "c2", [{**_signal(0, statement=statement, user="u2"), "entities": ["Revenue"]}])
    assert _attach_connection_peak(monkeypatch, Scripted()) <= 1
    assert _lessons(proposals)[statement]["payload"]["defined_terms"] == ["Revenue"]


def test_attaching_that_supersedes_kept_evidence_takes_one_connection_and_audits_after(store, monkeypatch):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import audit_repo

    signals, proposals, _ = store
    statement = "Revenue excludes refunds."
    _revenue_definition(monkeypatch)
    earlier = {
        "evidence_kind": "signal",
        "source": "chat",
        "thread_id": "c1",
        "user_id": "u1",
        "signal_kind": "user_taught",
        "statement": "Revenue leaves refunds out.",
        "evidence_quote": "revenue leaves refunds out",
        "conversation_end": T0 - timedelta(hours=1),
    }
    payload = {**_create(statement), "domain_ids": ["md_all", "md_finance"], "scope": "all", "entities": []}
    other = {**earlier, "thread_id": "c0", "user_id": "u0", "statement": statement, "evidence_quote": "excludes"}
    proposal = proposals.create(action="create", subject="revenue", payload=payload, evidence=[other, earlier])
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE improvement_proposal_evidence SET kept_reason = 'quote_in_conversation'"
                " WHERE proposal_id = :p AND thread_id = 'c1'"
            ),
            {"p": proposal["id"]},
        )
    _capture(signals, "c1", [{**_signal(0, statement=statement), "entities": ["Revenue"]}])
    assert _attach_connection_peak(monkeypatch, Scripted()) <= 1
    stored = proposals.get(proposal["id"], reader=MemoryReader.organisation())
    live = sorted((e["thread_id"], e["statement"], e["kept_reason"]) for e in stored["evidence"] if not e["withdrawn_at"])
    assert live == [("c0", statement, None), ("c1", statement, None)]
    assert stored["payload"]["defined_terms"] == ["Revenue"]
    rows, _ = audit_repo().query(action="memory.evidence_superseded", limit=10)
    assert [row["resource"] for row in rows] == [f"improvement_proposal:{proposal['id']}"]


def test_a_lesson_naming_a_definition_brings_its_hold_to_the_open_proposal_it_joins(store, monkeypatch):
    from src.corporate_memory.policy import already_known, policy_decision
    from src.grant_scopes import EVERYONE
    from src.repositories import memory_domains_repo, metric_repo, resource_grants_repo, user_groups_repo

    signals, proposals, _ = store
    memory_domains_repo().ensure_seed(domain_id="md_all", slug="all", name="All")
    everyone = user_groups_repo().ensure("Everyone")
    resource_grants_repo().ensure_grant(everyone["id"], "memory_domain", "md_all", scope=EVERYONE)
    statement = "Revenue excludes refunds."
    _capture(signals, "c1", [_signal(0, statement=statement)])
    _run(Scripted({**_create(statement), "domain_ids": ["md_all", "md_finance"]}))
    assert "defined_terms" not in _lessons(proposals)[statement]["payload"]

    _guard_on(monkeypatch)
    metric_repo().create(
        id="finance/revenue", name="revenue", display_name="Revenue", category="finance", sql="SELECT 1", grain="day"
    )
    _capture(signals, "c2", [{**_signal(0, statement=statement, user="u2"), "entities": ["Revenue"]}])
    _run(Scripted())
    lesson = _lessons(proposals)[statement]
    assert lesson["payload"]["defined_terms"] == ["Revenue"]
    assert lesson["payload"]["domain_ids"] == ["md_finance"]
    reader = MemoryReader.organisation()
    gaps = [proposals.get(row["id"], reader=reader) for row in proposals.list(target_kind="source_gap", reader=reader)]
    assert [gap["payload"]["metric_id"] for gap in gaps] == ["finance/revenue"]
    config = {"approval_policy": "auto", "min_distinct_users": 1, "settle_unproven": True}
    verified = {**lesson, "status": "verified", "support_distinct_users": 5}
    assert policy_decision(verified, config) == "review"
    unproven = {**lesson, "status": "unverified"}
    evaluation = {"status": "unverified", "reason": "no_lift", "baseline_rate": 1.0, "candidate_rate": 1.0}
    assert already_known(unproven, config, evaluation) is False


def test_every_lesson_waits_for_a_person_when_definitions_cannot_be_read(store, monkeypatch):
    from src import repositories
    from src.corporate_memory.policy import policy_decision
    from src.corporate_memory.source_gaps import DEFINITIONS_UNREADABLE

    signals, proposals, _ = store
    _guard_on(monkeypatch)

    def unreadable():
        raise RuntimeError("definitions unavailable")

    monkeypatch.setattr(repositories, "metric_repo", unreadable)
    statement = "Fiscal year starts in July."
    _capture(signals, "c1", [_signal(0, statement=statement)])
    _run(Scripted(_create(statement)))
    lesson = _lessons(proposals)[statement]
    assert lesson["payload"]["defined_terms"] == [DEFINITIONS_UNREADABLE]
    config = {"approval_policy": "auto", "min_distinct_users": 1}
    assert policy_decision({**lesson, "status": "verified", "support_distinct_users": 5}, config) == "review"


def test_one_improvement_run_at_a_time_holds_a_conversation(store):
    signals, _proposals, _items = store
    with signals.conversation_claim(source="chat", thread_id="t1") as first:
        with signals.conversation_claim(source="chat", thread_id="t1") as second:
            with signals.conversation_claim(source="chat", thread_id="t2") as other:
                assert (first, second, other) == (True, False, True)
    with signals.conversation_claim(source="chat", thread_id="t1") as again:
        assert again


def test_a_contradiction_read_as_a_source_gap_becomes_one_memory_conflict_that_later_reports_join(store):
    signals, proposals, items = store
    items.create_item(
        item_id="mem_1",
        title="battery warranty",
        statement="The battery warranty is 3 years.",
        entities=[],
        scope="all",
        domain_ids=["md_finance"],
        provenance="proposal",
        proposal_id=None,
        created_by=None,
    )

    def conflict(statement):
        return {
            "action": "resolve_conflict",
            "target_id": "mem_1",
            "conflict_item_ids": [],
            "title": "battery warranty",
            "statement": statement,
            "domain_ids": [],
            "reason": "contradicts the stored warranty",
        }

    _capture(signals, "c1", [_signal(0, kind="source_gap", statement="The battery warranty is 2 years.", user="u1")])
    _run(Scripted(conflict("The battery warranty is 2 years.")))
    _capture(signals, "c2", [_signal(0, kind="user_corrected", statement="Warranty: 18 months.", user="u2")])
    stats = _run(Scripted(conflict("The battery warranty is 18 months.")))

    reader = MemoryReader.organisation()
    assert proposals.list(target_kind="source_gap", reader=reader) == []
    [row] = proposals.list(reader=reader)
    joined = proposals.get(row["id"], reader=reader)
    assert (joined["target_kind"], joined["action"], joined["target_id"]) == ("memory", "resolve_conflict", "mem_1")
    assert sorted(e["user_id"] for e in joined["evidence"]) == ["u1", "u2"]
    assert [v["statement"] for v in joined["payload"]["other_versions"]] == ["The battery warranty is 18 months."]
    assert (stats["joined_conflicts"], stats["conflict_versions"]) == (1, 1)
