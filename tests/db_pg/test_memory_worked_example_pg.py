from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import time
from datetime import UTC, datetime

import pytest

from src.session_analysis.record import SIGNALS_PROMPT_VERSION
from tests.db_pg._memory_check_util import (
    DraftingExtractor,
    RecordedTurnExecutor,
    check_world,
    grant_everyone,
)

pytestmark = pytest.mark.pg

TAUGHT = "Bench is the is_bench flag in staffing.assignments, not anyone with zero billable hours."
MARKER = "is_bench flag"
RIGHT = "Bench is the is_bench flag: 4 people."
WRONG = "Bench means zero billable hours: 9 people."
T0 = datetime(2026, 10, 1, 10, tzinfo=UTC)


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = check_world(pg_engine_with_schema, monkeypatch, tmp_path)
    w.add_domain("md_staffing", "staffing", "Staffing")
    w.add_group("Finance", ["fin1", "fin2"], ["md_staffing"])
    grant_everyone("md_staffing")
    return w


class RecordedDecision:
    def __init__(self):
        self.calls = 0

    def extract_json(self, **kwargs):
        self.calls += 1
        if self.calls > 1:
            raise AssertionError("the same lesson must attach without a second model call")
        return {
            "action": "create",
            "target_id": "",
            "conflict_item_ids": [],
            "title": "Definition of bench",
            "statement": TAUGHT,
            "domain_ids": ["md_staffing"],
            "reason": "a user taught the definition of bench",
        }


def _teach(thread_id, user_id):
    from src.repositories import memory_signals_repo

    memory_signals_repo().replace_for_conversation(
        source="chat",
        thread_id=thread_id,
        conversation_end=T0,
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[
            {
                "signal_ordinal": 0,
                "user_id": user_id,
                "signal_kind": "user_taught",
                "subject": "definition of bench",
                "statement": TAUGHT,
                "evidence_quote": "bench is the is_bench flag, not zero billable hours",
                "evidence_turn_ids": [2],
                "audience_hint": "org-wide",
                "entities": ["is_bench", "staffing.assignments"],
                "pii_findings": [],
                "model": "recorded",
            }
        ],
    )


def _improve(extractor):
    from src.corporate_memory.improvement_agent import run_improvement

    return run_improvement(extractor, deadline=time.monotonic() + 120)


def _check(executor, extractor):
    from src.corporate_memory.check_runner import Catalog, run_checks

    return run_checks(
        executor=executor,
        extractor=extractor,
        deadline=time.monotonic() + 3600,
        catalog=Catalog(tables=frozenset(), metrics=frozenset()),
    )


def _executor():
    return RecordedTurnExecutor(marker=MARKER, right=RIGHT, wrong=WRONG)


def _the_proposal():
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    [row] = proposals.list(reader=MemoryReader.organisation())
    return proposals.get(row["id"], reader=MemoryReader.organisation())


def _attempts(evaluation_id):
    from src.repositories import memory_checks_repo

    checks = memory_checks_repo()
    return [
        a
        for run in checks.runs_for_evaluation(evaluation_id, reader=MemoryReader.organisation())
        for a in checks.attempts_for_run(run["id"], reader=MemoryReader.organisation())
    ]


def test_the_bench_example_end_to_end(world):
    from app.api.memory import build_agent_bundle
    from app.chat.memory_rules import render_memory_rule_files
    from src.corporate_memory.check_expect import parse_expect
    from src.corporate_memory.check_grading import grade_attempt
    from src.corporate_memory.check_judge import ClaimJudge
    from src.corporate_memory.review import decide
    from src.repositories import improvement_proposals_repo, memory_checks_repo, memory_items_repo

    _teach("teach-1", "fin1")

    stats = _improve(RecordedDecision())
    proposal = _the_proposal()
    assert stats["created"] == 1
    assert (proposal["action"], proposal["status"]) == ("create", "drafted")
    assert proposal["payload"]["domain_ids"] == ["md_staffing"]
    assert proposal["payload"]["scope"] == "all"
    assert [(e["user_id"], e["thread_id"]) for e in proposal["evidence"]] == [("fin1", "teach-1")]

    executor = _executor()
    drafting = DraftingExtractor()
    _check(executor, drafting)
    evaluation = memory_checks_repo().latest_evaluation(proposal["id"], reader=MemoryReader.organisation())
    assert improvement_proposals_repo().get(proposal["id"], reader=MemoryReader.organisation())["status"] == "verified"
    assert (evaluation["status"], evaluation["reason"]) == ("verified", "verified")
    assert (evaluation["baseline_rate"], evaluation["candidate_rate"]) == (0.0, 1.0)
    candidates = [a for a in _attempts(evaluation["id"]) if a["arm"] == "candidate"]
    assert candidates and all(a["overlay_fingerprint"] for a in candidates)
    assert (
        drafting.labels
        == [("corporate_memory", "memory_check_draft", proposal["id"])]
        + [("corporate_memory", "memory_check_grade", None)] * 6
    )
    assert executor.calls == 4

    decided = decide(proposal["id"], decision="approve", actor_id="admin1")
    item = memory_items_repo().get(decided["item"]["id"], reader=MemoryReader.organisation())
    assert item is not None and item["proposal_id"] == proposal["id"]
    [check] = memory_checks_repo().list_checks(item_id=item["id"], reader=MemoryReader.organisation())
    assert check["proposal_id"] == proposal["id"]
    assert check["expectations"]["expected_source"] == {"memory_item": item["id"]}

    bundle = build_agent_bundle({"id": "fin2"})
    assert (item["id"], item["revision"]) in {(i["id"], i["revision"]) for i in bundle["approved"]}
    rules = "\n".join((render_memory_rule_files("fin2@example.com") or {}).values())
    answer = executor.answer_for(rules)
    assert answer == RIGHT
    grade = grade_attempt(
        parse_expect(check["expectations"]),
        answer=answer,
        tool_calls=[],
        tool_results=[],
        delivered_ids=[i["id"] for i in bundle["approved"]],
        question=check["question"],
        judge=ClaimJudge(drafting),
        session_id=None,
    )
    assert grade.passed and grade.grounded is True


def test_the_bench_example_under_auto_policy(world):
    from src.repositories import improvement_proposals_repo, memory_items_repo

    world.config["approval_policy"] = "auto"
    decisions = RecordedDecision()
    _teach("teach-1", "fin1")
    _improve(decisions)
    _teach("teach-2", "fin2")
    stats = _improve(decisions)
    proposal = _the_proposal()
    assert stats["attached"] == 1 and decisions.calls == 1
    assert proposal["support_distinct_users"] == 2
    assert proposal["status"] == "drafted"

    _check(_executor(), DraftingExtractor())
    decided = improvement_proposals_repo().get(proposal["id"], reader=MemoryReader.organisation())
    assert decided["status"] == "applied"
    assert decided["policy_decision"] == "auto"
    assert decided["decided_by"] is None
    [item] = [
        i
        for i in memory_items_repo().list_active_for_delivery(reader=MemoryReader.organisation())
        if i.get("proposal_id") == proposal["id"]
    ]
    assert item["statement"] == TAUGHT
