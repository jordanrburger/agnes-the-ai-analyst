from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import pytest

from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    return memory_world(pg_engine_with_schema, monkeypatch, tmp_path)


def _delivery(proposal, arm="candidate"):
    from src.corporate_memory.delivery import DeliveryAudience, memory_items_rows_for
    from src.corporate_memory.overlay import CheckDelivery, build_overlay

    overlay = (
        build_overlay([proposal], memory_items_rows_for([proposal.get("target_id")])) if arm == "candidate" else None
    )
    return CheckDelivery(
        session_id="s1",
        arm=arm,
        audience=DeliveryAudience(reader=MemoryReader.member(()), domain_ids=None),
        overlay=overlay,
    )


def _open_update(world, target_id, statement):
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    created = proposals.create(
        action="update",
        subject="bench",
        target_id=target_id,
        payload={"title": "Bench", "statement": statement, "domain_ids": ["md_company"], "scope": "all"},
    )
    proposals.claim_for_evaluation(limit=10)
    return proposals.get(created["id"], reader=MemoryReader.organisation())


def test_an_update_check_sees_the_candidate_revision_and_not_the_current_one(world):
    from app.chat.memory_rules import render_memory_rule_files

    world.add_domain("md_company", "md_company", "md_company")
    item_id = world.approve("BENCH-OLD Bench is anyone with zero billable hours.", domains=["md_company"])
    proposal = _open_update(world, item_id, "BENCH-NEW Bench is the is_bench flag.")
    files = render_memory_rule_files("memory-check-runner@system.local", delivery=_delivery(proposal))
    text = "\n".join(files.values())
    assert "BENCH-NEW" in text and "BENCH-OLD" not in text
    assert ", revision 2_" in text
    baseline = render_memory_rule_files("memory-check-runner@system.local", delivery=_delivery(proposal, "baseline"))
    assert "BENCH-OLD" in "\n".join(baseline.values())


def test_a_retire_check_sees_neither_statement(world):
    from app.chat.memory_rules import render_memory_rule_files
    from src.repositories import improvement_proposals_repo

    world.add_domain("md_company", "md_company", "md_company")
    item_id = world.approve("BENCH-OLD Bench is anyone with zero billable hours.", domains=["md_company"])
    repo = improvement_proposals_repo()
    created = repo.create(action="retire", subject="bench", target_id=item_id, payload={"domain_ids": ["md_company"]})
    repo.claim_for_evaluation(limit=10)
    files = render_memory_rule_files(
        "memory-check-runner@system.local",
        delivery=_delivery(repo.get(created["id"], reader=MemoryReader.organisation())),
    )
    assert "BENCH-OLD" not in "\n".join((files or {}).values())


def test_knowledge_search_sees_the_overlay_too(world):
    from src.corporate_memory.search import search_items

    world.add_domain("md_company", "md_company", "md_company")
    item_id = world.approve("BENCH-OLD Bench is anyone with zero billable hours.", domains=["md_company"])
    proposal = _open_update(world, item_id, "BENCH-NEW Bench is the is_bench flag.")
    delivery = _delivery(proposal)
    hits = search_items(delivery.audience, "bench", k=5, overlay=delivery.overlay)
    assert [h["snippet"][:9] for h in hits] == ["BENCH-NEW"]


def test_a_normal_caller_never_sees_a_candidate(world):
    from app.api.memory import build_agent_bundle

    world.add_domain("md_company", "md_company", "md_company")
    world.add_user("fin1")
    item_id = world.approve("BENCH-OLD Bench is anyone with zero billable hours.", domains=["md_company"])
    _open_update(world, item_id, "BENCH-NEW Bench is the is_bench flag.")
    bundle = build_agent_bundle({"id": "fin1"})
    assert all("BENCH-NEW" not in i["content"] for i in bundle["approved"])


def test_a_candidate_that_widens_a_group_item_to_everyone_reaches_a_non_member(world):
    from app.chat.memory_rules import render_memory_rule_files

    world.add_domain("md_company", "md_company", "md_company")
    group_id = world.add_group("Closed", [], ["md_company"])
    item_id = world.approve(
        "BENCH-OLD Bench is anyone with zero billable hours.", domains=["md_company"], audience=f"group:{group_id}"
    )
    proposal = _open_update(world, item_id, "BENCH-NEW Bench is the is_bench flag.")
    files = render_memory_rule_files("memory-check-runner@system.local", delivery=_delivery(proposal))
    assert "BENCH-NEW" in "\n".join((files or {}).values())
    baseline = render_memory_rule_files("memory-check-runner@system.local", delivery=_delivery(proposal, "baseline"))
    assert "BENCH-OLD" not in "\n".join((baseline or {}).values())
