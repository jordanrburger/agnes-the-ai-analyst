from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def proposals(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo()


def _create(repo, statement="Bench means the is_bench flag."):
    return repo.create(action="create", subject="bench", payload={"statement": statement, "domain_ids": ["d1"]})


def test_a_new_memory_proposal_is_drafted(proposals):
    assert _create(proposals)["status"] == "drafted"


def test_only_memory_proposals_are_drafted():
    from src.repositories.improvement_proposals_pg import initial_status

    assert initial_status("memory") == "drafted"
    assert initial_status("semantic_model") == "unverified"


def test_claim_moves_drafted_to_evaluating_once(proposals):
    first = _create(proposals)
    claimed = proposals.claim_for_evaluation(limit=5)
    assert [p["id"] for p in claimed] == [first["id"]]
    assert proposals.get(first["id"], reader=MemoryReader.organisation())["status"] == "evaluating"
    assert proposals.claim_for_evaluation(limit=5) == []


def test_claim_takes_the_oldest_first_and_no_more_than_the_limit(proposals):
    first = _create(proposals, "First statement.")
    second = _create(proposals, "Second statement.")
    third = _create(proposals, "Third statement.")
    claimed = proposals.claim_for_evaluation(limit=2)
    assert [p["id"] for p in claimed] == [first["id"], second["id"]]
    assert proposals.get(third["id"], reader=MemoryReader.organisation())["status"] == "drafted"


def test_finishing_an_evaluation_after_a_decision_changes_nothing(proposals):
    from src.corporate_memory.review import decide

    proposal = _create(proposals)
    proposals.claim_for_evaluation(limit=1)
    decide(proposal["id"], decision="reject", actor_id="admin1")
    assert proposals.finish_evaluation(proposal["id"], status="verified") is False
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["status"] == "rejected"


def test_finish_moves_an_evaluating_proposal_to_the_verdict(proposals):
    proposal = _create(proposals)
    proposals.claim_for_evaluation(limit=1)
    assert proposals.finish_evaluation(proposal["id"], status="verified") is True
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["status"] == "verified"
    assert proposals.finish_evaluation(proposal["id"], status="unverified") is False


def test_finish_refuses_a_status_that_is_not_a_verdict(proposals):
    proposal = _create(proposals)
    proposals.claim_for_evaluation(limit=1)
    with pytest.raises(ValueError):
        proposals.finish_evaluation(proposal["id"], status="applied")


def test_finish_on_a_shared_connection_rolls_back_with_it(proposals):
    from src.repositories import memory_items_repo

    proposal = _create(proposals)
    proposals.claim_for_evaluation(limit=1)

    class Abort(Exception):
        pass

    with pytest.raises(Abort), memory_items_repo().transaction() as conn:
        assert proposals.finish_evaluation(proposal["id"], status="verified", conn=conn) is True
        raise Abort()
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["status"] == "evaluating"


def test_an_evaluating_proposal_is_still_open_for_review_and_evidence(proposals):
    proposal = _create(proposals)
    proposals.claim_for_evaluation(limit=1)
    added = proposals.add_evidence(
        proposal["id"],
        [{"evidence_kind": "signal", "source": "chat", "thread_id": "t2", "user_id": "u2", "statement": "x"}],
    )
    assert added == 1


def test_requeue_puts_a_checked_proposal_back_in_the_queue(proposals):
    proposal = _create(proposals)
    proposals.claim_for_evaluation(limit=1)
    proposals.finish_evaluation(proposal["id"], status="unverified")
    assert proposals.requeue_for_evaluation(proposal["id"]) is True
    assert proposals.get(proposal["id"], reader=MemoryReader.organisation())["status"] == "drafted"


def test_requeue_leaves_a_decided_or_already_drafted_proposal_alone(proposals):
    from src.corporate_memory.review import decide

    drafted = _create(proposals, "Still drafted.")
    decided = _create(proposals, "Rejected one.")
    decide(decided["id"], decision="reject", actor_id="admin1")
    assert proposals.requeue_for_evaluation(drafted["id"]) is False
    assert proposals.requeue_for_evaluation(decided["id"]) is False
    assert proposals.get(decided["id"], reader=MemoryReader.organisation())["status"] == "rejected"


def test_requeue_can_be_narrowed_to_the_statuses_a_person_may_requeue(proposals):
    evaluating = _create(proposals, "Being checked.")
    proposals.claim_for_evaluation(limit=1)
    assert proposals.requeue_for_evaluation(evaluating["id"], statuses=("unverified", "verified")) is False
    assert proposals.get(evaluating["id"], reader=MemoryReader.organisation())["status"] == "evaluating"
    proposals.finish_evaluation(evaluating["id"], status="verified")
    assert proposals.requeue_for_evaluation(evaluating["id"], statuses=("unverified", "verified")) is True
    assert proposals.get(evaluating["id"], reader=MemoryReader.organisation())["status"] == "drafted"


def test_a_targeted_claim_takes_only_the_named_proposals(proposals):
    older = _create(proposals, "Fiscal year starts in July.")
    named = _create(proposals)
    claimed = proposals.claim_for_evaluation(limit=5, proposal_ids=[named["id"]])
    assert [p["id"] for p in claimed] == [named["id"]]
    assert proposals.get(older["id"], reader=MemoryReader.organisation())["status"] == "drafted"
