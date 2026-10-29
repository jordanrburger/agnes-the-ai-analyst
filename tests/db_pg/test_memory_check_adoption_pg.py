from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import improvement_proposals_repo, memory_checks_repo, memory_domains_repo, memory_items_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    return improvement_proposals_repo(), memory_items_repo(), memory_checks_repo()


def _payload(**overrides):
    base = {
        "title": "definition of bench",
        "statement": "Bench means the is_bench flag.",
        "entities": ["is_bench"],
        "scope": "all",
        "domain_ids": ["md_finance"],
        "conflict_item_ids": [],
    }
    base.update(overrides)
    return base


def _item(items, item_id):
    return items.create_item(
        item_id=item_id,
        title="definition of bench",
        statement="Bench means the is_bench flag.",
        entities=[],
        scope="all",
        domain_ids=["md_finance"],
        provenance="proposal",
        proposal_id=None,
        created_by="u1",
    )


def _check(checks, **kwargs):
    defaults = {
        "question": "Who counts as on bench?",
        "expectations": {
            "must_contain": ["is_bench"],
            "must_not_contain": [],
            "tables": [],
            "metrics": [],
            "expected_source": None,
        },
        "runs_per_check": 3,
        "created_by": "memory-check-runner",
    }
    defaults.update(kwargs)
    return checks.create_check(**defaults)


def _statuses(checks, **scope):
    return sorted(c["status"] for c in checks.list_checks(status=None, **scope, reader=MemoryReader.organisation()))


def test_approving_a_create_gives_the_new_item_its_checks(world):
    from src.corporate_memory.candidates import candidate_item_id
    from src.corporate_memory.review import decide

    proposals, _, checks = world
    proposal = proposals.create(action="create", subject="bench", payload=_payload())
    placeholder = {"memory_item": candidate_item_id(proposal["id"])}
    created = _check(
        checks,
        proposal_id=proposal["id"],
        expectations={
            "must_contain": ["is_bench"],
            "must_not_contain": [],
            "tables": [],
            "metrics": [],
            "expected_source": placeholder,
        },
    )
    assert created["item_id"] is None

    result = decide(proposal["id"], decision="approve", actor_id="admin1")

    item_id = result["item"]["id"]
    adopted = checks.get_check(created["id"], reader=MemoryReader.organisation())
    assert adopted["item_id"] == item_id
    assert adopted["status"] == "active"
    assert adopted["expectations"]["expected_source"] == {"memory_item": item_id}
    assert [c["id"] for c in checks.list_checks(item_id=item_id, reader=MemoryReader.organisation())] == [created["id"]]


def test_approving_an_update_supersedes_the_old_checks(world):
    from src.corporate_memory.review import decide

    proposals, items, checks = world
    _item(items, "mem_1")
    old = _check(checks, item_id="mem_1", origin="authored", question="Old question?")
    proposal = proposals.create(
        action="update",
        subject="bench",
        target_id="mem_1",
        payload=_payload(statement="Bench is anyone under 20% utilisation."),
    )
    fresh = _check(checks, proposal_id=proposal["id"], question="New question?")

    decide(proposal["id"], decision="approve", actor_id="admin1")

    assert checks.get_check(old["id"], reader=MemoryReader.organisation())["status"] == "superseded"
    assert checks.get_check(fresh["id"], reader=MemoryReader.organisation())["status"] == "active"
    assert checks.get_check(fresh["id"], reader=MemoryReader.organisation())["item_id"] == "mem_1"
    assert [c["id"] for c in checks.list_checks(item_id="mem_1", reader=MemoryReader.organisation())] == [fresh["id"]]


def test_approving_a_conflict_retires_the_losers_checks(world):
    from src.corporate_memory.review import decide

    proposals, items, checks = world
    _item(items, "mem_1")
    _item(items, "mem_2")
    target_old = _check(checks, item_id="mem_1", origin="authored", question="Target old?")
    loser_check = _check(checks, item_id="mem_2", origin="authored", question="Loser?")
    proposal = proposals.create(
        action="resolve_conflict",
        subject="bench",
        target_id="mem_1",
        payload=_payload(conflict_item_ids=["mem_1", "mem_2"]),
    )
    fresh = _check(checks, proposal_id=proposal["id"], question="Resolved?")

    decide(proposal["id"], decision="approve", actor_id="admin1")

    assert checks.get_check(loser_check["id"], reader=MemoryReader.organisation())["status"] == "retired"
    assert checks.get_check(target_old["id"], reader=MemoryReader.organisation())["status"] == "superseded"
    assert checks.get_check(fresh["id"], reader=MemoryReader.organisation())["status"] == "active"
    assert checks.get_check(fresh["id"], reader=MemoryReader.organisation())["item_id"] == "mem_1"
    assert checks.list_checks(item_id="mem_2", reader=MemoryReader.organisation()) == []


def test_approving_a_retirement_retires_every_check(world):
    from src.corporate_memory.review import decide

    proposals, items, checks = world
    _item(items, "mem_1")
    existing = _check(checks, item_id="mem_1", origin="authored", question="Existing?")
    proposal = proposals.create(action="retire", subject="bench", target_id="mem_1", payload=_payload())
    own = _check(checks, proposal_id=proposal["id"], question="Own?")

    decide(proposal["id"], decision="approve", actor_id="admin1")

    assert checks.get_check(existing["id"], reader=MemoryReader.organisation())["status"] == "retired"
    assert checks.get_check(own["id"], reader=MemoryReader.organisation())["status"] == "retired"
    assert checks.list_checks(item_id="mem_1", reader=MemoryReader.organisation()) == []
    assert checks.list_checks(proposal_id=proposal["id"], reader=MemoryReader.organisation()) == []


def test_rejecting_retires_the_proposals_checks(world):
    from src.corporate_memory.review import decide

    proposals, items, checks = world
    _item(items, "mem_1")
    untouched = _check(checks, item_id="mem_1", origin="authored", question="Untouched?")
    proposal = proposals.create(
        action="update", subject="bench", target_id="mem_1", payload=_payload(statement="Something else.")
    )
    own = _check(checks, proposal_id=proposal["id"], question="Own?")

    decide(proposal["id"], decision="reject", actor_id="admin1", note="no")

    assert checks.get_check(own["id"], reader=MemoryReader.organisation())["status"] == "retired"
    assert checks.get_check(own["id"], reader=MemoryReader.organisation())["item_id"] is None
    assert checks.get_check(untouched["id"], reader=MemoryReader.organisation())["status"] == "active"


def test_a_failed_apply_adopts_nothing(world):
    from src.corporate_memory.review import ReviewError, decide

    proposals, items, checks = world
    _item(items, "mem_1")
    old = _check(checks, item_id="mem_1", origin="authored", question="Old?")
    items.retire("mem_1")
    proposal = proposals.create(
        action="update",
        subject="bench",
        target_id="mem_1",
        payload=_payload(statement="Bench is anyone under 20% utilisation."),
    )
    fresh = _check(checks, proposal_id=proposal["id"], question="New?")

    with pytest.raises(ReviewError) as excinfo:
        decide(proposal["id"], decision="approve", actor_id="admin1")

    assert excinfo.value.code == "target_not_active"
    assert checks.get_check(fresh["id"], reader=MemoryReader.organisation())["item_id"] is None
    assert checks.get_check(fresh["id"], reader=MemoryReader.organisation())["status"] == "active"
    assert checks.get_check(old["id"], reader=MemoryReader.organisation())["status"] == "active"
    assert _statuses(checks, proposal_id=proposal["id"]) == ["active"]


def test_an_update_leaves_the_checks_of_items_named_in_its_conflict_ids_active(world):
    from src.corporate_memory.review import decide

    proposals, items, checks = world
    _item(items, "mem_1")
    _item(items, "mem_2")
    bystander = _check(checks, item_id="mem_2", origin="authored", question="Bystander?")
    proposal = proposals.create(
        action="update",
        subject="bench",
        target_id="mem_1",
        payload=_payload(statement="Bench is anyone under 20% utilisation.", conflict_item_ids=["mem_2"]),
    )
    _check(checks, proposal_id=proposal["id"], question="New?")

    decide(proposal["id"], decision="approve", actor_id="admin1")

    assert items.get("mem_2", reader=MemoryReader.organisation())["status"] == "active"
    assert checks.get_check(bystander["id"], reader=MemoryReader.organisation())["status"] == "active"


def test_an_update_without_checks_keeps_the_targets_existing_checks(world):
    from src.corporate_memory.review import decide

    proposals, items, checks = world
    _item(items, "mem_1")
    existing = _check(checks, item_id="mem_1", origin="authored", question="Existing?")
    proposal = proposals.create(
        action="update",
        subject="bench",
        target_id="mem_1",
        payload=_payload(statement="Bench is anyone under 20% utilisation."),
    )

    decide(proposal["id"], decision="approve", actor_id="admin1")

    assert checks.get_check(existing["id"], reader=MemoryReader.organisation())["status"] == "active"
    assert [c["id"] for c in checks.list_checks(item_id="mem_1", reader=MemoryReader.organisation())] == [
        existing["id"]
    ]


def test_auto_applying_a_proposal_adopts_its_checks(world, monkeypatch, pg_engine_with_schema):
    import sqlalchemy as sa

    from src.corporate_memory import review

    proposals, _, checks = world
    monkeypatch.setattr(
        review,
        "get_memory_config",
        lambda: {"enabled": True, "approval_policy": "auto", "min_distinct_users": 1},
    )
    proposal = proposals.create(
        action="create",
        subject="bench",
        payload=_payload(),
        evidence=[
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": "c1",
                "user_id": "u1",
                "statement": "Bench means the is_bench flag.",
            }
        ],
    )
    created = _check(checks, proposal_id=proposal["id"])
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text("UPDATE improvement_proposals SET status = 'verified' WHERE id = :id"), {"id": proposal["id"]}
        )

    result = review.auto_apply_if_allowed(proposal["id"])

    assert result["proposal"]["policy_decision"] == "auto"
    adopted = checks.get_check(created["id"], reader=MemoryReader.organisation())
    assert adopted["item_id"] == result["item"]["id"]
    assert adopted["status"] == "active"
