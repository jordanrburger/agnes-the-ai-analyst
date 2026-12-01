from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.corporate_memory.scope import MemoryReader

pytestmark = pytest.mark.pg


@pytest.fixture
def repo(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo()


def _signal(user, thread, statement="Bench means the is_bench flag."):
    return {
        "evidence_kind": "signal",
        "source": "chat",
        "thread_id": thread,
        "user_id": user,
        "signal_kind": "user_taught",
        "statement": statement,
        "evidence_quote": "bench is the is_bench flag",
        "conversation_end": datetime(2026, 10, 1, tzinfo=UTC),
    }


def _payload(domains=("md_finance",)):
    return {
        "title": "definition of bench",
        "statement": "Bench means the is_bench flag.",
        "entities": ["is_bench"],
        "scope": "all",
        "domain_ids": list(domains),
    }


def test_support_counts_distinct_users_not_conversations(repo):
    proposal = repo.create(
        action="create",
        subject="definition of bench",
        payload=_payload(),
        created_by="improvement-agent",
        evidence=[_signal("u1", "c1"), _signal("u1", "c2")],
    )
    assert proposal["status"] == "drafted"
    assert proposal["support_distinct_users"] == 1
    added = repo.add_evidence(proposal["id"], [_signal("u2", "c3"), _signal("u1", "c1")])
    assert added == 1
    stored = repo.get(proposal["id"], reader=MemoryReader.organisation())
    assert stored["support_distinct_users"] == 2
    assert len(stored["evidence"]) == 3


def test_an_unknown_action_is_refused(repo):
    with pytest.raises(ValueError, match="unknown_action"):
        repo.create(action="merge", subject="s", payload=_payload())


def test_listing_by_domain_hides_unassigned_unless_asked(repo):
    finance = repo.create(action="create", subject="a", payload=_payload(("md_finance",)))
    data = repo.create(action="create", subject="b", payload=_payload(("md_data",)))
    unassigned = repo.create(action="create", subject="c", payload=_payload(()))
    ids = lambda rows: {r["id"] for r in rows}
    assert ids(repo.list(reader=MemoryReader.organisation())) == {finance["id"], data["id"], unassigned["id"]}
    assert ids(repo.list(domain_ids=["md_finance"], include_unassigned=False, reader=MemoryReader.organisation())) == {
        finance["id"]
    }
    assert ids(
        repo.list(status="drafted", domain_ids=["md_data"], include_unassigned=True, reader=MemoryReader.organisation())
    ) == {
        data["id"],
        unassigned["id"],
    }


def test_listing_by_domain_tolerates_a_null_domain_ids_payload(repo):
    payload = _payload()
    payload["domain_ids"] = None
    nulled = repo.create(action="create", subject="d", payload=payload)
    assert nulled["id"] in {
        r["id"]
        for r in repo.list(domain_ids=["md_finance"], include_unassigned=True, reader=MemoryReader.organisation())
    }
    assert nulled["id"] not in {
        r["id"]
        for r in repo.list(domain_ids=["md_finance"], include_unassigned=False, reader=MemoryReader.organisation())
    }


def test_lock_returns_the_row_whatever_its_status(repo):
    proposal = repo.create(action="create", subject="s", payload=_payload())
    from src.repositories import memory_items_repo

    with memory_items_repo().transaction() as conn:
        locked = repo.lock(proposal["id"], conn=conn)
        assert locked["id"] == proposal["id"]
        repo.mark_decided(
            proposal["id"],
            status="rejected",
            decided_by="admin1",
            note="duplicate",
            policy_decision="review",
            payload=locked["payload"],
            directive_findings=[],
            conn=conn,
        )
    with memory_items_repo().transaction() as conn:
        assert repo.lock(proposal["id"], conn=conn)["status"] == "rejected"
        assert repo.lock("prop_missing", conn=conn) is None
    stored = repo.get(proposal["id"], reader=MemoryReader.organisation())
    assert stored["status"] == "rejected"
    assert stored["decided_by"] == "admin1"
    assert stored["decision_note"] == "duplicate"


def _reject(repo, proposal_id):
    with repo._engine.begin() as conn:
        locked = repo.lock(proposal_id, conn=conn)
        repo.mark_decided(
            proposal_id,
            status="rejected",
            decided_by="admin1",
            note=None,
            policy_decision="review",
            payload=locked["payload"],
            directive_findings=[],
            conn=conn,
        )


def _semantic_model_proposal(repo, evidence):
    import sqlalchemy as sa

    proposal_id = "prop_semantic"
    with repo._engine.begin() as conn:
        conn.execute(
            sa.insert(repo._proposals).values(
                id=proposal_id,
                target_kind="semantic_model",
                action="create",
                status="unverified",
                subject="s",
                payload=_payload(),
            )
        )
        repo._insert_evidence(conn, proposal_id, evidence)
    return proposal_id


def test_evidence_is_refused_once_the_proposal_is_decided(repo):
    proposal = repo.create(
        action="create", subject="definition of bench", payload=_payload(), evidence=[_signal("u1", "c1")]
    )
    _reject(repo, proposal["id"])
    with pytest.raises(ValueError, match="proposal_not_open"):
        repo.add_evidence(proposal["id"], [_signal("u2", "c2")])
    stored = repo.get(proposal["id"], reader=MemoryReader.organisation())
    assert len(stored["evidence"]) == 1
    assert stored["support_distinct_users"] == 1


def test_evidence_is_refused_for_a_missing_proposal(repo):
    with pytest.raises(ValueError, match="proposal_not_open"):
        repo.add_evidence("prop_missing", [_signal("u2", "c2")])


def test_handled_statements_are_normalised_per_conversation_whatever_the_status(repo):
    repo.create(
        action="create", subject="a", payload=_payload(), evidence=[_signal("u1", "c1", "  Bench   MEANS the flag. ")]
    )
    closed = repo.create(
        action="create", subject="b", payload=_payload(), evidence=[_signal("u1", "c1", "Fiscal year starts in July.")]
    )
    repo.create(action="create", subject="c", payload=_payload(), evidence=[_signal("u1", "c2", "Other thread.")])
    _reject(repo, closed["id"])
    assert repo.handled_statements(source="chat", thread_id="c1", reader=MemoryReader.organisation()) == {
        "bench means the flag.",
        "fiscal year starts in july.",
    }
    assert repo.handled_statements(source="slack", thread_id="c1", reader=MemoryReader.organisation()) == set()


def test_open_proposal_with_statement_ignores_decided_proposals(repo):
    first = repo.create(
        action="create", subject="a", payload=_payload(), evidence=[_signal("u1", "c1", "Bench  means the FLAG.")]
    )
    assert repo.open_proposal_with_statement("bench means the flag.", reader=MemoryReader.organisation()) == first["id"]
    _reject(repo, first["id"])
    assert repo.open_proposal_with_statement("bench means the flag.", reader=MemoryReader.organisation()) is None
    assert repo.open_proposal_with_statement("something else", reader=MemoryReader.organisation()) is None


def test_semantic_model_proposals_are_invisible_to_the_memory_lookups(repo):
    _semantic_model_proposal(repo, [_signal("u1", "c9", "Revenue excludes tax.")])
    assert repo.handled_statements(source="chat", thread_id="c9", reader=MemoryReader.organisation()) == set()
    assert repo.open_proposal_with_statement("revenue excludes tax.", reader=MemoryReader.organisation()) is None


def test_handled_statements_use_the_python_normalisation_for_non_ascii_text(repo):
    from src.repositories.improvement_proposals_pg import normalise_statement

    statement = "Η ΟΔΟΣ means a\x1fb street."
    repo.create(action="create", subject="a", payload=_payload(), evidence=[_signal("u1", "c1", statement)])
    assert repo.handled_statements(source="chat", thread_id="c1", reader=MemoryReader.organisation()) == {
        normalise_statement(statement)
    }


def test_a_confirmed_capture_is_kept_beside_session_analysis_evidence_of_the_same_thread(repo):
    proposal = repo.create(
        action="create",
        subject="definition of bench",
        payload=_payload(),
        created_by="improvement-agent",
        evidence=[_signal("u1", "c1")],
    )
    confirmed = {**_signal("u1", "c1"), "confirmed_by_user": True}
    assert repo.add_evidence(proposal["id"], [confirmed]) == 1
    assert repo.add_evidence(proposal["id"], [confirmed]) == 0
    assert repo.add_evidence(proposal["id"], [_signal("u1", "c1")]) == 0
    stored = repo.get(proposal["id"], reader=MemoryReader.organisation())
    rows = sorted(stored["evidence"], key=lambda e: e["confirmed_by_user"] is True)
    assert [(e["thread_id"], e["confirmed_by_user"]) for e in rows] == [("c1", None), ("c1", True)]
    assert stored["support_distinct_users"] == 1


def test_cosign_holds_only_for_the_statement_and_domains_it_was_given(repo):
    proposal = repo.create(action="create", subject="s", payload=_payload(("md_finance", "md_sales")))
    statement = proposal["payload"]["statement"]
    assert repo.add_cosign(proposal["id"], "md_sales", {"user_id": "u1"}, statement=statement)
    assert repo.add_cosign(proposal["id"], "md_finance", {"user_id": "u2"}, statement=statement)
    assert not repo.add_cosign(proposal["id"], "md_hr", {"user_id": "u3"}, statement=statement)
    assert not repo.add_cosign(proposal["id"], "md_sales", {"user_id": "u4"}, statement="Something else.")
    stored = repo.get(proposal["id"], reader=MemoryReader.organisation())
    assert stored["payload"]["cosigns"] == {"md_sales": {"user_id": "u1"}, "md_finance": {"user_id": "u2"}}


def test_check_filter_files_a_proposal_waiting_for_a_person_as_the_review_list_shows_it(repo):
    from src.repositories.improvement_proposals_pg import ProposalFacets

    recheck = repo.create(action="update", subject="r", payload={**_payload(), "needs_person": "recheck_failed"})
    budget = repo.create(action="create", subject="b", payload={**_payload(), "needs_person": "budget_too_small"})
    queued = repo.create(action="create", subject="q", payload=_payload())
    reader = MemoryReader.organisation()

    def kinds(*check_kinds):
        return {r["id"] for r in repo.list(reader=reader, facets=ProposalFacets(check_kinds=check_kinds))}

    assert kinds("failed") == {recheck["id"]}
    assert kinds("could_not_check") == {budget["id"]}
    assert kinds("queued") == {queued["id"]}
