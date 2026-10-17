from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import time

import pytest

pytestmark = pytest.mark.pg

SOURCE = "keboola_kai_memory"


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
        resource_source_tags_repo,
        user_groups_repo,
    )

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    memory_domains_repo().ensure_seed(domain_id="md_sales", slug="sales", name="Sales")
    sales = user_groups_repo().ensure("Sales")
    resource_grants_repo().ensure_grant(sales["id"], "memory_domain", "md_sales")
    return memory_signals_repo(), improvement_proposals_repo(), memory_items_repo(), resource_source_tags_repo()


class Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        return self.replies.pop(0)


def _decision(**overrides):
    base = {
        "action": "create",
        "target_id": "",
        "conflict_item_ids": [],
        "title": "fiscal year",
        "statement": "Our fiscal year starts in July.",
        "domain_ids": ["md_sales"],
        "reason": "new",
    }
    base.update(overrides)
    return base


def _note(signals, *, ref="conn1", external_id="n1", statement="Our fiscal year starts in July."):
    from datetime import UTC, datetime

    signals.upsert_external(
        source=SOURCE,
        source_ref=ref,
        external_id=external_id,
        statement=statement,
        subject="fiscal year",
        pii_findings=[],
        conversation_end=datetime(2026, 10, 1, tzinfo=UTC),
        approved_upstream=True,
    )


def _run(extractor):
    from src.corporate_memory.improvement_agent import run_improvement

    return run_improvement(extractor, deadline=time.monotonic() + 60, direct_only=True)


def test_a_kai_note_takes_the_domain_its_connection_is_tagged_to(store):
    signals, proposals, _, tags = store
    tags.create(resource_type="memory_domain", resource_id="md_finance", source_id="conn1")
    tags.create(resource_type="semantic_model", resource_id="model_1", source_id="conn1")
    _note(signals)
    stats = _run(Scripted(_decision(domain_ids=["md_sales"])))
    proposal = proposals.get(stats["proposal_ids"][0], reader=MemoryReader.organisation())
    assert proposal["payload"]["domain_ids"] == ["md_finance"]
    assert proposal["payload"]["approved_upstream"] is True


def test_the_evidence_of_a_kai_note_is_marked_approved_upstream(store):
    signals, proposals, _, tags = store
    tags.create(resource_type="memory_domain", resource_id="md_finance", source_id="conn1")
    _note(signals)
    stats = _run(Scripted(_decision()))
    proposal = proposals.get(stats["proposal_ids"][0], reader=MemoryReader.organisation())
    assert [e["approved_upstream"] for e in proposal["evidence"]] == [True]
    assert proposal["evidence"][0]["thread_id"] == "conn1/n1"


def test_a_connection_with_no_domain_tag_leaves_the_domain_list_empty(store):
    signals, proposals, _, _ = store
    _note(signals)
    stats = _run(Scripted(_decision(domain_ids=["md_sales"])))
    assert proposals.get(stats["proposal_ids"][0], reader=MemoryReader.organisation())["payload"]["domain_ids"] == []


def test_another_connections_tag_does_not_apply(store):
    signals, proposals, _, tags = store
    tags.create(resource_type="memory_domain", resource_id="md_finance", source_id="conn2")
    _note(signals)
    stats = _run(Scripted(_decision()))
    assert proposals.get(stats["proposal_ids"][0], reader=MemoryReader.organisation())["payload"]["domain_ids"] == []


def test_a_session_signal_keeps_the_model_domain_and_is_not_marked_approved(store):
    signals, proposals, _, tags = store
    tags.create(resource_type="memory_domain", resource_id="md_finance", source_id="conn1")
    signals.record_direct(
        origin="explicit_capture",
        source="chat",
        thread_id="conn1",
        user_id="u1",
        subject="fiscal year",
        statement="Our fiscal year starts in July.",
        pii_findings=[],
        confirmed_by_user=True,
        turn_id="t1",
        capture_id="n1",
    )
    stats = _run(Scripted(_decision(domain_ids=["md_sales"])))
    proposal = proposals.get(stats["proposal_ids"][0], reader=MemoryReader.organisation())
    assert proposal["payload"]["domain_ids"] == ["md_sales"]
    assert "approved_upstream" not in proposal["payload"]


def test_a_kai_note_attached_to_an_open_proposal_leaves_its_payload_unchanged(store):
    signals, proposals, _, tags = store
    tags.create(resource_type="memory_domain", resource_id="md_finance", source_id="conn1")
    signals.record_direct(
        origin="explicit_capture",
        source="chat",
        thread_id="conn1",
        user_id="u1",
        subject="fiscal year",
        statement="Our fiscal year starts in July.",
        pii_findings=[],
        confirmed_by_user=True,
        turn_id="t1",
        capture_id="n1",
    )
    stats = _run(Scripted(_decision(domain_ids=["md_sales"])))
    proposal_id = stats["proposal_ids"][0]
    snapshot = proposals.get(proposal_id, reader=MemoryReader.organisation())["payload"]
    _note(signals)
    _run(Scripted())
    proposal = proposals.get(proposal_id, reader=MemoryReader.organisation())
    assert proposal["payload"] == snapshot
    assert "approved_upstream" not in proposal["payload"]
    assert proposal["payload"]["domain_ids"] == ["md_sales"]
    assert len(proposal["evidence"]) == 2
    kai = [e for e in proposal["evidence"] if e["thread_id"] == "conn1/n1"]
    assert len(kai) == 1 and kai[0]["approved_upstream"] is True


def test_a_kai_note_that_contradicts_an_item_becomes_a_resolve_conflict_proposal(store):
    signals, proposals, items, tags = store
    tags.create(resource_type="memory_domain", resource_id="md_finance", source_id="conn1")
    for item_id, statement in (
        ("mem_1", "Our fiscal year starts in January."),
        ("mem_2", "Our fiscal year starts in April."),
    ):
        items.create_item(
            item_id=item_id,
            title="fiscal year",
            statement=statement,
            entities=[],
            scope="all",
            domain_ids=["md_finance"],
            provenance="proposal",
            proposal_id=None,
            created_by=None,
        )
    _note(signals)
    stats = _run(
        Scripted(
            _decision(
                action="resolve_conflict",
                target_id="mem_1",
                conflict_item_ids=["mem_2"],
                domain_ids=[],
            )
        )
    )
    proposal = proposals.get(stats["proposal_ids"][0], reader=MemoryReader.organisation())
    assert (proposal["action"], proposal["target_id"]) == ("resolve_conflict", "mem_1")
    assert proposal["payload"]["conflict_item_ids"] == ["mem_2"]
    assert proposal["payload"]["approved_upstream"] is True
