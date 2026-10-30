from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import re
import time

import pytest

from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    from src.corporate_memory import review

    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    monkeypatch.setattr(
        review, "get_memory_config", lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}
    )
    w.add_domain("md_company", "company", "Company")
    w.add_domain("md_finance", "finance", "Finance")
    w.add_group("Finance", ["fin1"], ["md_company", "md_finance"])
    w.add_group("Sales", ["sales1"], ["md_company"])
    return w


def _ids(world, user_id, **params):
    response = world.client.get("/api/memory/received", params=params, headers=world.headers(user_id))
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["items"]}


def test_a_person_lists_dismisses_and_restores_what_they_receive(world):
    item_id = world.approve("The returns window is thirty days.", domains=["md_company"], title="returns window")
    listed = _ids(world, "fin1")
    assert list(listed) == [item_id]
    assert listed[item_id]["domain_names"] == ["Company"] and listed[item_id]["dismissed"] is False

    assert world.dismiss("fin1", item_id)["dismissed"] is True
    assert _ids(world, "fin1") == {}
    assert _ids(world, "fin1", include_dismissed=True)[item_id]["dismissed"] is True
    assert list(_ids(world, "sales1")) == [item_id]

    world.restore("fin1", item_id)
    assert list(_ids(world, "fin1")) == [item_id]


def test_an_item_outside_the_callers_audience_is_404(world):
    item_id = world.approve("Payroll closes on the 25th.", domains=["md_finance"], audience=f"group:{world.groups['Finance']}")
    headers = world.headers("sales1")
    assert world.client.put(f"/api/memory/received/{item_id}/dismissal", headers=headers).status_code == 404
    report = world.client.post(f"/api/memory/received/{item_id}/reports", json={"note": "wrong"}, headers=headers)
    assert report.status_code == 404


class _UpdateTheReportedItem:
    def __init__(self, item_id):
        self.item_id = item_id

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        return {
            "action": "update",
            "target_id": self.item_id,
            "conflict_item_ids": [],
            "title": "returns window",
            "statement": "The returns window is fourteen days since March.",
            "domain_ids": ["md_company"],
            "reason": "a person reported the old window",
        }


def test_a_report_becomes_one_correction_and_then_a_proposal_against_the_item(world):
    from src.corporate_memory.improvement_agent import run_improvement
    from src.repositories import improvement_proposals_repo, memory_signals_repo

    item_id = world.approve("The returns window is thirty days.", domains=["md_company"], title="returns window")
    note = "It is fourteen days since March, ask returns@example.com"
    url = f"/api/memory/received/{item_id}/reports"
    response = world.client.post(url, json={"note": note}, headers=world.headers("fin1"))
    assert response.status_code == 202, response.text

    signals = memory_signals_repo().list_signals(kind="user_corrected", limit=10, reader=MemoryReader.organisation())
    assert [(s["origin"], s["source"], s["thread_id"], s["user_id"]) for s in signals] == [
        ("item_report", "memory_item", item_id, "fin1")
    ]
    assert "returns@example.com" not in signals[0]["statement"]

    run_improvement(_UpdateTheReportedItem(item_id), deadline=time.monotonic() + 60, direct_only=True)
    proposals = [p for p in improvement_proposals_repo().list(limit=10, reader=MemoryReader.organisation()) if p["status"] != "applied"]
    assert [(p["action"], p["target_id"]) for p in proposals] == [("update", item_id)]

    for _ in range(4):
        assert world.client.post(url, json={"note": "again"}, headers=world.headers("fin1")).status_code == 202
    refused = world.client.post(url, json={"note": "again"}, headers=world.headers("fin1"))
    assert (refused.status_code, refused.json()["detail"]) == (429, {"error": "report_limit"})


def test_two_people_filing_the_same_report_are_two_supporters(world):
    from src.corporate_memory.improvement_agent import run_improvement
    from src.repositories import improvement_proposals_repo

    item_id = world.approve("The returns window is thirty days.", domains=["md_company"], title="returns window")
    url = f"/api/memory/received/{item_id}/reports"
    for person in ("fin1", "sales1"):
        response = world.client.post(url, json={"note": "It is fourteen days"}, headers=world.headers(person))
        assert response.status_code == 202, response.text

    run_improvement(_UpdateTheReportedItem(item_id), deadline=time.monotonic() + 60, direct_only=True)
    proposals = [p for p in improvement_proposals_repo().list(limit=10, reader=MemoryReader.organisation()) if p["status"] != "applied"]
    assert [p["support_distinct_users"] for p in proposals] == [2]


class _ContradictTheReportedItem:
    def __init__(self, item_id, domain_ids=("md_company",), statement="The returns window is fourteen days."):
        self.item_id = item_id
        self.domain_ids = list(domain_ids)
        self.statement = statement

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        assert f"[item {self.item_id}]" in prompt
        return {
            "action": "resolve_conflict",
            "target_id": self.item_id,
            "conflict_item_ids": [],
            "title": "returns window",
            "statement": self.statement,
            "statement_kind": "rule",
            "domain_ids": self.domain_ids,
            "reason": "people reported the item was never right",
        }


def test_an_owner_report_is_their_own_words_and_a_same_correction_joins_its_proposal(world):
    from src.corporate_memory.conflict_owner import statement_author
    from src.corporate_memory.improvement_agent import run_improvement
    from src.repositories import improvement_proposals_repo

    item_id = world.approve("The returns window is thirty days.", domains=["md_company"], title="returns window")
    url = f"/api/memory/received/{item_id}/reports"
    for person, note in (("fin1", "The returns window is fourteen days."), ("sales1", "It was always fourteen days")):
        response = world.client.post(url, json={"note": note}, headers=world.headers(person))
        assert response.status_code == 202, response.text

    run_improvement(_ContradictTheReportedItem(item_id), deadline=time.monotonic() + 60, direct_only=True)
    proposals = [
        p for p in improvement_proposals_repo().list(limit=10, reader=MemoryReader.organisation()) if p["status"] != "applied"
    ]
    assert [(p["action"], p["target_id"], p["support_distinct_users"]) for p in proposals] == [
        ("resolve_conflict", item_id, 2)
    ]
    full = improvement_proposals_repo().get(proposals[0]["id"], reader=MemoryReader.organisation())
    assert statement_author(full) == "fin1"


def test_a_decision_owner_report_never_joins_a_correction_someone_else_wrote(world):
    from src.corporate_memory.conflict_owner import statement_author
    from src.corporate_memory.improvement_agent import run_improvement
    from src.repositories import improvement_proposals_repo, resource_grants_repo

    resource_grants_repo().create(world.groups["Finance"], "decision_domain", "md_company", assigned_by="admin1")
    item_id = world.approve("The returns window is thirty days.", domains=["md_company"], title="returns window")
    url = f"/api/memory/received/{item_id}/reports"
    for person in ("sales1", "fin1"):
        response = world.client.post(url, json={"note": "The returns window is fourteen days."}, headers=world.headers(person))
        assert response.status_code == 202, response.text
        run_improvement(_ContradictTheReportedItem(item_id), deadline=time.monotonic() + 60, direct_only=True)

    proposals = [
        improvement_proposals_repo().get(p["id"], reader=MemoryReader.organisation())
        for p in improvement_proposals_repo().list(limit=10, reader=MemoryReader.organisation())
        if p["status"] != "applied"
    ]
    assert sorted(statement_author(p) for p in proposals) == ["fin1", "sales1"]


def test_only_a_decision_owners_memory_note_keeps_their_words_when_the_model_rewords_it(world, monkeypatch):
    from app.api import agent_memory
    from app.chat import user_memory
    from src.corporate_memory import explicit_capture
    from src.corporate_memory.conflict_owner import decision_owner, statement_author
    from src.corporate_memory.improvement_agent import run_improvement
    from src.repositories import improvement_proposals_repo, resource_grants_repo

    monkeypatch.setattr(explicit_capture, "organization_capture_available", lambda: True)
    monkeypatch.setattr(agent_memory, "organization_capture_available", lambda: True)
    monkeypatch.setattr(user_memory, "chat_user_memory_available", lambda: True)
    monkeypatch.setattr(explicit_capture, "_enqueue", lambda: True)
    resource_grants_repo().create(world.groups["Finance"], "decision_domain", "md_company", assigned_by="admin1")
    for group in ("Finance", "Sales"):
        resource_grants_repo().create(world.groups[group], "chat", "chat", assigned_by="admin1")
    note = "The returns window is fourteen days."
    reworded = "Customers may return items within fourteen days of purchase, not thirty."
    cases = (
        ("fin1", "note", note),
        ("fin1", "report", "No, it is fourteen days."),
        ("sales1", "note", "Returns are accepted for fourteen days."),
        ("fin1", "note", " ".join(["The returns window is fourteen days for every order and every store."] * 4)),
    )
    for n, (person, channel, text) in enumerate(cases):
        item_id = world.approve(f"The returns window is thirty days ({n}).", domains=["md_company"], title="returns")
        if channel == "note":
            response = world.client.post(
                "/api/me/memory/notes",
                json={"content": text, "scope": "organization"},
                headers=world.headers(person),
            )
            assert response.status_code == 201, response.text
        else:
            response = world.client.post(
                f"/api/memory/received/{item_id}/reports", json={"note": text}, headers=world.headers(person)
            )
            assert response.status_code == 202, response.text
        run_improvement(
            _ContradictTheReportedItem(item_id, statement=reworded), deadline=time.monotonic() + 60, direct_only=True
        )

    proposals = [
        improvement_proposals_repo().get(p["id"], reader=MemoryReader.organisation())
        for p in improvement_proposals_repo().list(limit=10, reader=MemoryReader.organisation())
        if p["status"] != "applied"
    ]
    assert sorted(
        (p["payload"]["statement"], statement_author(p) or "", decision_owner(p) or "") for p in proposals
    ) == [
        (reworded, "", ""),
        (reworded, "", ""),
        (reworded, "", ""),
        (note, "fin1", "fin1"),
    ]


class _UpdateTheItem:
    def __init__(self, item_id, statement):
        self.item_id = item_id
        self.statement = statement

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        assert f"[item {self.item_id}]" in prompt
        return {
            "action": "update",
            "target_id": self.item_id,
            "conflict_item_ids": [],
            "title": "returns window",
            "statement": self.statement,
            "statement_kind": "rule",
            "domain_ids": ["md_company"],
            "reason": "the window changed",
        }


def test_only_a_decision_owners_confirmed_update_applies_in_their_words_under_auto(world, monkeypatch):
    from app.api import agent_memory
    from app.chat import user_memory
    from src.corporate_memory import explicit_capture, review
    from src.corporate_memory.improvement_agent import run_improvement
    from src.repositories import improvement_proposals_repo, memory_items_repo, resource_grants_repo

    monkeypatch.setattr(
        review, "get_memory_config", lambda: {"enabled": True, "approval_policy": "auto", "min_distinct_users": 2}
    )
    monkeypatch.setattr(explicit_capture, "organization_capture_available", lambda: True)
    monkeypatch.setattr(agent_memory, "organization_capture_available", lambda: True)
    monkeypatch.setattr(user_memory, "chat_user_memory_available", lambda: True)
    monkeypatch.setattr(explicit_capture, "_enqueue", lambda: True)
    resource_grants_repo().create(world.groups["Finance"], "decision_domain", "md_company", assigned_by="admin1")
    for group in ("Finance", "Sales"):
        resource_grants_repo().create(world.groups[group], "chat", "chat", assigned_by="admin1")
    reworded = "Customers may now return items within fourteen days, having moved from thirty."
    note = "The returns window is fourteen days."
    long_note = " ".join(["The returns window is fourteen days for every order and every store."] * 4)
    proposals = improvement_proposals_repo()
    outcome = []
    cases = (
        ("fin1", "note", note, reworded),
        ("sales1", "note", "Returns are accepted for fourteen days.", reworded),
        ("fin1", "note", long_note, reworded),
        ("fin1", "report", note, note),
    )
    for n, (person, channel, text, model_statement) in enumerate(cases):
        item_id = world.approve(f"The returns window is thirty days ({n}).", domains=["md_company"], title="returns")
        if channel == "note":
            response = world.client.post(
                "/api/me/memory/notes", json={"content": text, "scope": "organization"}, headers=world.headers(person)
            )
            assert response.status_code == 201, response.text
        else:
            response = world.client.post(
                f"/api/memory/received/{item_id}/reports", json={"note": text}, headers=world.headers(person)
            )
            assert response.status_code == 202, response.text
        run_improvement(_UpdateTheItem(item_id, model_statement), deadline=time.monotonic() + 60, direct_only=True)
        [proposal] = proposals.open_for_item(item_id, reader=MemoryReader.organisation())
        assert proposals.claim_for_evaluation(limit=1, proposal_ids=[proposal["id"]])
        assert proposals.finish_evaluation(proposal["id"], status="verified")
        applied = review.auto_apply_if_allowed(proposal["id"])
        item = memory_items_repo().get(item_id, reader=MemoryReader.organisation())
        outcome.append((proposal["payload"]["statement"], applied and applied["proposal"]["decided_by"], item["statement"]))

    assert outcome == [
        (note, "fin1", note),
        (reworded, None, "The returns window is thirty days (1)."),
        (reworded, None, "The returns window is thirty days (2)."),
        (note, None, "The returns window is thirty days (3)."),
    ]


def test_an_owner_report_joins_a_correction_the_owner_path_could_never_settle(world):
    from src.corporate_memory.improvement_agent import run_improvement
    from src.repositories import improvement_proposals_repo, resource_grants_repo

    for domain_id in ("md_company", "md_finance"):
        resource_grants_repo().create(world.groups["Finance"], "decision_domain", domain_id, assigned_by="admin1")
    item_id = world.approve("The returns window is thirty days.", domains=["md_company"], title="returns window")
    url = f"/api/memory/received/{item_id}/reports"
    for person in ("sales1", "fin1"):
        response = world.client.post(url, json={"note": "The returns window is fourteen days."}, headers=world.headers(person))
        assert response.status_code == 202, response.text
        run_improvement(
            _ContradictTheReportedItem(item_id, ["md_company", "md_finance"]),
            deadline=time.monotonic() + 60,
            direct_only=True,
        )

    proposals = [
        p for p in improvement_proposals_repo().list(limit=10, reader=MemoryReader.organisation()) if p["status"] != "applied"
    ]
    assert [p["support_distinct_users"] for p in proposals] == [2]


class _UpdateWhicheverItemIsReported:
    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        item_id = re.search(r"existing memory item \[item ([^\]]+)\]", prompt).group(1)
        return {
            "action": "update",
            "target_id": item_id,
            "conflict_item_ids": [],
            "title": "outdated",
            "statement": "This is outdated.",
            "statement_kind": "rule",
            "domain_ids": ["md_company"],
            "reason": "a person reported it",
        }


def test_the_same_note_on_two_items_never_joins_one_items_proposal(world):
    from src.corporate_memory.improvement_agent import run_improvement
    from src.repositories import improvement_proposals_repo

    first = world.approve("The returns window is thirty days.", domains=["md_company"], title="returns window")
    second = world.approve("Invoices are due in sixty days.", domains=["md_company"], title="invoice terms")
    for person, item_id in (("fin1", first), ("sales1", second)):
        response = world.client.post(
            f"/api/memory/received/{item_id}/reports", json={"note": "This is outdated."}, headers=world.headers(person)
        )
        assert response.status_code == 202, response.text

    run_improvement(_UpdateWhicheverItemIsReported(), deadline=time.monotonic() + 60, direct_only=True)
    proposals = [
        p for p in improvement_proposals_repo().list(limit=10, reader=MemoryReader.organisation()) if p["status"] != "applied"
    ]
    assert sorted((p["target_id"], p["support_distinct_users"]) for p in proposals) == sorted([(first, 1), (second, 1)])

    again = world.client.post(
        f"/api/memory/received/{second}/reports", json={"note": "This is outdated."}, headers=world.headers("fin1")
    )
    assert again.status_code == 202, again.text
    run_improvement(_UpdateWhicheverItemIsReported(), deadline=time.monotonic() + 60, direct_only=True)
    proposals = [
        p for p in improvement_proposals_repo().list(limit=10, reader=MemoryReader.organisation()) if p["status"] != "applied"
    ]
    assert sorted((p["target_id"], p["support_distinct_users"]) for p in proposals) == sorted([(first, 1), (second, 2)])


def test_only_conversations_count_as_teaching_an_item(world):
    from src.corporate_memory.review import decide
    from src.repositories import improvement_proposals_repo, memory_items_repo

    def signal(source, thread_id, user_id):
        return {
            "evidence_kind": "signal",
            "source": source,
            "thread_id": thread_id,
            "user_id": user_id,
            "statement": "The fiscal year starts in July.",
        }

    proposal = improvement_proposals_repo().create(
        action="create",
        subject="fiscal year",
        payload={
            "title": "fiscal year",
            "statement": "The fiscal year starts in July.",
            "entities": [],
            "audience": "all",
            "domain_ids": ["md_company"],
            "conflict_item_ids": [],
        },
        evidence=[
            signal("chat", "chat-1", "fin1"),
            signal("keboola_kai_memory", "conn-1/note-1", "fin1"),
            signal("chat", "note:mem-note-1", "sales1"),
            signal("memory_item", "mem_x", "sales1"),
        ],
    )
    item_id = decide(proposal["id"], decision="approve", actor_id="admin1")["item"]["id"]
    assert memory_items_repo().conversation_counts([item_id], reader=MemoryReader.organisation()) == {item_id: 1}
