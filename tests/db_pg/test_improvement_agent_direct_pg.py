from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import time

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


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
    from src.repositories import improvement_proposals_repo, memory_domains_repo, memory_signals_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    return memory_signals_repo(), improvement_proposals_repo()


class Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = 0

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _create(statement="Our fiscal year starts in July."):
    return {
        "action": "create",
        "target_id": "",
        "conflict_item_ids": [],
        "title": "fiscal year",
        "statement": statement,
        "domain_ids": ["md_finance"],
        "reason": "new",
    }


def _capture(signals, call, *, statement="Our fiscal year starts in July.", user="u1", confirmed=True, thread="s1"):
    return signals.record_direct(
        origin="explicit_capture",
        source="chat",
        thread_id=thread,
        user_id=user,
        subject="fiscal year",
        statement=statement,
        pii_findings=[],
        confirmed_by_user=confirmed,
        turn_id="t1",
        capture_id=call,
    )


def _session_signal(signals, *, thread, statement="Our fiscal year starts in July.", user="u1"):
    from datetime import UTC, datetime

    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    signals.replace_for_conversation(
        source="chat",
        thread_id=thread,
        conversation_end=datetime(2026, 10, 1, tzinfo=UTC),
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[
            {
                "signal_ordinal": 0,
                "user_id": user,
                "signal_kind": "user_taught",
                "subject": "fiscal year",
                "statement": statement,
                "evidence_quote": "fiscal year starts in July",
                "evidence_turn_ids": [2],
                "audience_hint": "org-wide",
                "entities": [],
                "pii_findings": [],
                "model": "m",
            }
        ],
    )


def _run(extractor, **kw):
    from src.corporate_memory.improvement_agent import run_improvement

    return run_improvement(extractor, deadline=time.monotonic() + 60, **kw)


def test_a_direct_signal_becomes_a_proposal_and_is_consumed(store):
    signals, proposals = store
    signal = _capture(signals, "n1")
    stats = _run(Scripted(_create()), direct_only=True)
    assert stats["direct_signals"] == 1 and len(stats["proposal_ids"]) == 1
    proposal = proposals.get(stats["proposal_ids"][0], reader=MemoryReader.organisation())
    assert [(e["source"], e["thread_id"]) for e in proposal["evidence"]] == [("chat", "s1")]
    assert signals.claim_direct(limit=10, lease_seconds=60, max_attempts=3) == []
    with signals._engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT consumed_by_proposal_id FROM memory_signals WHERE id = :id"), {"id": signal["id"]}
        ).first()
    assert row[0] == stats["proposal_ids"][0]


def test_a_signal_withdrawn_after_its_claim_never_becomes_a_proposal(store):
    signals, proposals = store
    signal = _capture(signals, "n1")

    class WithdrawsMidway(Scripted):
        def extract_json(self, *args, **kwargs):
            signals.withdraw_unconsumed([signal["id"]])
            return super().extract_json(*args, **kwargs)

    stats = _run(WithdrawsMidway(_create()), direct_only=True)
    assert stats["proposal_ids"] == []
    with signals._engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM improvement_proposals")).scalar() == 0
    assert signals.claim_direct(limit=10, lease_seconds=60, max_attempts=3) == []


def _two_knowledge_groups(monkeypatch, member: str) -> None:
    from app import instance_config
    from src.repositories import memory_domains_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    real_value = instance_config.get_value

    def value(*keys, **kwargs):
        if keys == ("corporate_memory_v2", "knowledge_groups"):
            return ["Alpha", "Beta"]
        return real_value(*keys, **kwargs)

    monkeypatch.setattr(instance_config, "get_value", value)
    for name, domain in (("Alpha", "md_alpha"), ("Beta", "md_beta")):
        group = user_groups_repo().ensure(name)
        memory_domains_repo().ensure_seed(domain_id=domain, slug=domain, name=domain)
        resource_grants_repo().ensure_grant(group["id"], "memory_domain", domain)
        user_group_members_repo().add_member(member, group["id"], source="admin")


def test_a_withdrawn_signal_leaves_no_scope_hold_on_the_proposal_it_matches(store, monkeypatch):
    from src.corporate_memory import improvement_agent
    from src.corporate_memory.policy import SCOPE_HELD_KEY

    signals, proposals = store
    _capture(signals, "n1", user="u1", thread="s1")
    [proposal_id] = _run(Scripted(_create()), direct_only=True)["proposal_ids"]
    _two_knowledge_groups(monkeypatch, "both_user")
    late = _capture(signals, "n2", user="both_user", thread="s2")
    attach = improvement_agent._Run._attach

    def withdrawn_first(self, target, signal):
        if signal["id"] == late["id"]:
            signals.withdraw_unconsumed([late["id"]])
        return attach(self, target, signal)

    monkeypatch.setattr(improvement_agent._Run, "_attach", withdrawn_first)
    assert _run(Scripted(), direct_only=True)["proposal_ids"] == []
    proposal = proposals.get(proposal_id, reader=MemoryReader.organisation())
    assert SCOPE_HELD_KEY not in proposal["payload"]
    assert [e["thread_id"] for e in proposal["evidence"]] == ["s1"]

    _capture(signals, "n3", user="both_user", thread="s3")
    _run(Scripted(), direct_only=True)
    proposal = proposals.get(proposal_id, reader=MemoryReader.organisation())
    assert proposal["payload"][SCOPE_HELD_KEY] is True
    assert sorted(e["thread_id"] for e in proposal["evidence"]) == ["s1", "s3"]


def test_two_facts_from_one_turn_become_two_proposals(store):
    signals, proposals = store
    _capture(signals, "n1", statement="Our fiscal year starts in July.")
    _capture(signals, "n2", statement="Test orders never count as revenue.")
    stats = _run(Scripted(_create(), _create("Test orders never count as revenue.")), direct_only=True)
    assert stats["direct_signals"] == 2 and len(stats["proposal_ids"]) == 2


def test_unconfirmed_evidence_does_not_count_as_support(store):
    signals, proposals = store
    _capture(signals, "n1", user="u1", confirmed=True, thread="s1")
    _capture(signals, "n2", user="u2", confirmed=False, thread="s2")
    stats = _run(Scripted(_create()), direct_only=True)
    proposal = proposals.get(stats["proposal_ids"][0], reader=MemoryReader.organisation())
    assert len(proposal["evidence"]) == 2
    assert proposal["support_distinct_users"] == 1


def test_two_runs_never_decide_the_same_direct_signal(store):
    signals, _ = store
    _capture(signals, "n1")
    first = signals.claim_direct(limit=10, lease_seconds=60, max_attempts=3)
    second = signals.claim_direct(limit=10, lease_seconds=60, max_attempts=3)
    assert len(first) == 1 and second == []


def test_an_expired_claim_is_retried_and_gives_up_after_max_attempts(store):
    signals, _ = store
    _capture(signals, "n1")
    for _ in range(3):
        claimed = signals.claim_direct(limit=10, lease_seconds=0, max_attempts=3)
        assert len(claimed) == 1
        signals.release_direct(claimed[0]["id"], claimed_until=claimed[0]["claimed_until"])
    assert signals.claim_direct(limit=10, lease_seconds=0, max_attempts=3) == []


def test_a_failed_decision_releases_the_claim(store):
    signals, _ = store
    _capture(signals, "n1")
    stats = _run(Scripted(RuntimeError("boom")), direct_only=True)
    assert stats["proposal_ids"] == []
    assert len(signals.claim_direct(limit=10, lease_seconds=60, max_attempts=3)) == 1


def test_a_stopped_run_releases_the_claim(store):
    from connectors.llm.exceptions import LLMRateLimitError

    signals, _ = store
    _capture(signals, "n1")
    stats = _run(Scripted(LLMRateLimitError("slow down")), direct_only=True)
    assert stats["stopped_early"] is True and stats["proposal_ids"] == []
    assert len(signals.claim_direct(limit=10, lease_seconds=60, max_attempts=3)) == 1


def test_direct_only_leaves_conversation_signals_for_the_scheduled_run(store):
    from datetime import UTC, datetime

    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    signals, _ = store
    signals.replace_for_conversation(
        source="chat",
        thread_id="c9",
        conversation_end=datetime(2026, 10, 1, tzinfo=UTC),
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[
            {
                "signal_ordinal": 0,
                "user_id": "u1",
                "signal_kind": "user_taught",
                "subject": "definition of bench",
                "statement": "Bench means the is_bench flag.",
                "evidence_quote": "bench is the is_bench flag",
                "evidence_turn_ids": [2],
                "audience_hint": "org-wide",
                "entities": [],
                "pii_findings": [],
                "model": "m",
            }
        ],
    )
    extractor = Scripted()
    stats = _run(extractor, direct_only=True)
    assert extractor.calls == 0 and stats["conversations"] == 0


def _consumed_proposal(signals, signal_id):
    with signals._engine.connect() as conn:
        return conn.execute(
            sa.text("SELECT consumed_by_proposal_id FROM memory_signals WHERE id = :id"), {"id": signal_id}
        ).scalar()


def _attempts(signals, signal_id):
    with signals._engine.connect() as conn:
        return conn.execute(sa.text("SELECT attempts FROM memory_signals WHERE id = :id"), {"id": signal_id}).scalar()


def test_a_signal_attaching_to_a_proposal_touched_in_the_same_run_records_it(store):
    signals, _ = store
    first = _capture(signals, "n1", user="u1", thread="s1")
    second = _capture(signals, "n2", user="u2", thread="s2")
    stats = _run(Scripted(_create()), direct_only=True)
    assert len(stats["proposal_ids"]) == 1
    assert _consumed_proposal(signals, first["id"]) == stats["proposal_ids"][0]
    assert _consumed_proposal(signals, second["id"]) == stats["proposal_ids"][0]


def test_a_run_that_stops_before_deciding_does_not_spend_an_attempt(store):
    from connectors.llm.exceptions import LLMRateLimitError

    signals, _ = store
    signal = _capture(signals, "n1")
    for _ in range(4):
        stats = _run(Scripted(LLMRateLimitError("slow down")), direct_only=True)
        assert stats["stopped_early"] is True
    assert _attempts(signals, signal["id"]) == 0
    assert len(signals.claim_direct(limit=10, lease_seconds=60, max_attempts=3)) == 1


def test_an_account_level_error_releases_refunds_and_reraises(store):
    from connectors.llm.exceptions import LLMAuthError

    signals, _ = store
    signal = _capture(signals, "n1")
    with pytest.raises(LLMAuthError):
        _run(Scripted(LLMAuthError("bad key")), direct_only=True)
    assert _attempts(signals, signal["id"]) == 0
    assert len(signals.claim_direct(limit=10, lease_seconds=60, max_attempts=3)) == 1


def test_a_failed_decision_keeps_its_attempt(store):
    signals, _ = store
    signal = _capture(signals, "n1")
    _run(Scripted(RuntimeError("boom")), direct_only=True)
    assert _attempts(signals, signal["id"]) == 1


def test_a_stale_claim_cannot_consume_or_release_a_signal_another_run_reclaimed(store):
    signals, _ = store
    signal = _capture(signals, "n1")
    stale = signals.claim_direct(limit=10, lease_seconds=0, max_attempts=3)[0]
    fresh = signals.claim_direct(limit=10, lease_seconds=60, max_attempts=3)[0]
    assert fresh["claimed_until"] != stale["claimed_until"]
    assert signals.mark_direct_consumed(signal["id"], claimed_until=stale["claimed_until"], proposal_id=None) is False
    assert signals.release_direct(signal["id"], claimed_until=stale["claimed_until"]) is None
    assert _consumed_proposal(signals, signal["id"]) is None
    assert signals.claim_direct(limit=10, lease_seconds=60, max_attempts=3) == []
    assert signals.mark_direct_consumed(signal["id"], claimed_until=fresh["claimed_until"], proposal_id=None) is True


def test_a_lost_claim_is_not_counted_as_consumed(store, monkeypatch, caplog):
    import logging

    signals, _ = store
    signal = _capture(signals, "n1")
    monkeypatch.setattr(type(signals), "mark_direct_consumed", lambda self, *args, **kwargs: False)
    with caplog.at_level(logging.WARNING, logger="src.corporate_memory.improvement_agent"):
        stats = _run(Scripted(_create()), direct_only=True)
    assert stats["direct_signals"] == 0
    assert _consumed_proposal(signals, signal["id"]) is None
    assert f"direct signal {signal['id']} was claimed by another run" in caplog.text


def test_a_signal_that_runs_out_of_attempts_is_reported(store, caplog):
    import logging

    signals, _ = store
    signal = _capture(signals, "n1")
    exhausted = []
    with caplog.at_level(logging.WARNING, logger="src.corporate_memory.improvement_agent"):
        for _ in range(3):
            exhausted.append(_run(Scripted(RuntimeError("boom")), direct_only=True)["direct_exhausted"])
    assert exhausted == [0, 0, 1]
    assert f"direct signal {signal['id']} gave up after 3 attempts" in caplog.text


def test_an_unconfirmed_capture_does_not_hide_a_later_confirmed_one_in_the_same_thread(store):
    signals, proposals = store
    _capture(signals, "n1", user="u1", confirmed=False, thread="s1")
    first = _run(Scripted(_create()), direct_only=True)
    proposal_id = first["proposal_ids"][0]
    assert proposals.get(proposal_id, reader=MemoryReader.organisation())["support_distinct_users"] == 0
    confirmed = _capture(signals, "n2", user="u1", confirmed=True, thread="s1")
    extractor = Scripted()
    second = _run(extractor, direct_only=True)
    assert extractor.calls == 0 and second["attached"] == 1
    assert _consumed_proposal(signals, confirmed["id"]) == proposal_id
    proposal = proposals.get(proposal_id, reader=MemoryReader.organisation())
    assert sorted(e["confirmed_by_user"] for e in proposal["evidence"]) == [False, True]
    assert proposal["support_distinct_users"] == 1


def test_an_unconfirmed_capture_does_not_hide_a_session_analysis_signal_in_the_same_thread(store):
    signals, proposals = store
    _capture(signals, "n1", user="u1", confirmed=False, thread="s1")
    proposal_id = _run(Scripted(_create()), direct_only=True)["proposal_ids"][0]
    _session_signal(signals, thread="s1")
    stats = _run(Scripted())
    assert stats["attached"] == 1
    assert proposals.get(proposal_id, reader=MemoryReader.organisation())["support_distinct_users"] == 1


def test_a_confirmed_capture_is_decided_afresh_after_its_thread_evidence_was_rejected(store):
    from src.corporate_memory.review import decide

    signals, proposals = store
    _session_signal(signals, thread="s1")
    rejected_id = _run(Scripted(_create()))["proposal_ids"][0]
    decide(rejected_id, decision="reject", actor_id="admin1")
    assert proposals.get(rejected_id, reader=MemoryReader.organisation())["status"] == "rejected"
    confirmed = _capture(signals, "n1", user="u1", confirmed=True, thread="s1")
    extractor = Scripted(_create())
    stats = _run(extractor, direct_only=True)
    assert extractor.calls == 1 and stats["created"] == 1 and stats["skipped"] == 0
    [new_id] = stats["proposal_ids"]
    assert new_id != rejected_id
    assert proposals.get(new_id, reader=MemoryReader.organisation())["payload"]["reopens_proposal_id"] == rejected_id
    assert _consumed_proposal(signals, confirmed["id"]) == new_id
    assert [(e["thread_id"], e["confirmed_by_user"]) for e in proposals.get(new_id, reader=MemoryReader.organisation())["evidence"]] == [("s1", True)]
