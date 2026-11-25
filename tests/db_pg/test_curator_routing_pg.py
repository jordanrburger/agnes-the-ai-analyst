from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.corporate_memory.curator_routing import DomainProfile, clusters, domain_from_wording, is_question, wording

pytestmark = pytest.mark.pg


def test_statements_of_absence_are_not_questions():
    assert is_question("whether unused vacation days roll into next year")
    assert is_question("meaning of the abbreviation used on shipping labels")
    assert is_question("which warehouses ship on public holidays?")
    assert not is_question("no registered definition for weekly shipment volume")
    assert not is_question("the late delivery threshold is not defined anywhere")
    assert not is_question("the returns definition is missing")


def test_alike_wordings_cluster_together_and_one_domain_must_clearly_win():
    found = clusters(
        {
            "a": [wording("which warehouses count as monitored for nightly checks")],
            "b": [wording("which warehouses constitute the monitored list for nightly checks")],
            "c": [wording("what is the fiscal year start month")],
        }
    )
    assert found == [["a", "b"]]
    chain = {
        "a": [wording("nightly warehouse load timing")],
        "b": [wording("nightly warehouse load timing and invoice approval limits")],
        "c": [wording("invoice approval limits")],
    }
    assert clusters(chain) == [["a", "b", "c"]]
    assert clusters(chain, complete=True) == [["a", "b"]]
    profiles = [
        DomainProfile("finance", (wording("Finance: fiscal year, budgets and invoices"),)),
        DomainProfile("data", (wording("Data platform: warehouses, tables and nightly loads"),)),
    ]
    assert domain_from_wording(["when does the fiscal year start for budgets"], profiles) == "finance"
    assert domain_from_wording(["what colour is the logo"], profiles) is None


@pytest.fixture
def routed_world(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "memory_curator_routing" or real(name))
    from src.repositories import memory_domains_repo

    memory_domains_repo().ensure_seed(domain_id="md_data", slug="data", name="Data")
    return pg_engine_with_schema


def _ask(subject: str, user: str, thread: str) -> None:
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    memory_signals_repo().replace_for_conversation(
        source="chat",
        thread_id=thread,
        conversation_end=datetime(2026, 10, 1, tzinfo=UTC),
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[
            {
                "signal_ordinal": 0,
                "user_id": user,
                "signal_kind": "knowledge_missing",
                "subject": subject,
                "statement": "",
                "evidence_quote": subject,
                "evidence_turn_ids": [1],
                "audience_hint": "org-wide",
                "entities": [],
                "pii_findings": [],
                "model": "m",
            }
        ],
    )


def _gap(title: str, kind: str, threads: list[tuple[str, str]], domain_ids: list[str]) -> str:
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo().create(
        action="create",
        subject=title,
        payload={"title": title, "statement": title, "gap_kind": kind, "domain_ids": domain_ids},
        target_kind="source_gap",
        created_by="improvement-agent",
        evidence=[
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": thread,
                "user_id": user,
                "signal_kind": "source_gap",
                "statement": title,
            }
            for thread, user in threads
        ],
    )["id"]


def test_routing_links_sorts_merges_and_closes(routed_world):
    from src.corporate_memory.open_questions import (
        confirm_suggested_domains,
        count_open_questions,
        list_domain_questions,
        list_open_questions,
    )
    from src.corporate_memory.review import decide
    from src.corporate_memory.source_gap_routing import list_source_gaps, merge_source_gaps

    _ask("which warehouses count as monitored for nightly checks", "u1", "c1")
    _ask("is the fiscal year July to June", "u1", "c2")
    _ask("is the fiscal year July to June", "u2", "c3")
    _ask("no documented owner exists for the parcel table", "u3", "c4")
    gap = _gap("monitored warehouse list missing from the catalogue", "fix", [("c1", "u1")], ["md_data"])
    twin = _gap("monitored warehouse list is missing from the catalogue", "fix", [("c5", "u4")], [])
    other = _gap("fiscal calendar table has no description", "knowledge", [("c9", "u5")], [])

    questions = list_open_questions(include_decided=False, limit=50)
    assert questions[0].subject.startswith("is the fiscal year")
    monitored = next(q for q in questions if "monitored" in q.subject)
    assert monitored.suggested_domain_id == "md_data"
    assert gap in {gap_id for gap_id, _ in monitored.linked_gaps}
    assert not next(q for q in questions if q.subject.startswith("no documented")).is_question
    assert count_open_questions() == 2
    assert list_domain_questions({"md_data"}, limit=50) == []
    assert confirm_suggested_domains([monitored.question_id], actor_id="admin1") == 1
    assert [q.question_id for q in list_domain_questions({"md_data"}, limit=50)] == [monitored.question_id]

    open_gaps = {g.gap_id: g for g in list_source_gaps("open")}
    assert {other_id for other_id, _ in open_gaps[gap].suggested_merges} == {twin}
    assert monitored.question_id in {qid for qid, _ in open_gaps[gap].linked_questions}

    merged = merge_source_gaps([gap, twin], actor_id="admin1")
    assert (merged.people, merged.conversations) == (2, 2)
    resolved = decide(merged.gap_id, decision="approve", actor_id="admin1")
    assert resolved["item"] is None
    assert (resolved["proposal"]["target_kind"], resolved["proposal"]["status"]) == ("source_gap", "applied")
    decide(other, decision="reject", actor_id="admin1")
    assert [g.gap_id for g in list_source_gaps("resolved")] == [merged.gap_id]
    assert [g.gap_id for g in list_source_gaps("dismissed")] == [other]
    assert list_source_gaps("open") == []
