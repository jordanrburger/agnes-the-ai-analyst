from __future__ import annotations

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
    item_id = world.approve("Payroll closes on the 25th.", domains=["md_finance"], audience="group:Finance")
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

    signals = memory_signals_repo().list_signals(kind="user_corrected", limit=10)
    assert [(s["origin"], s["source"], s["thread_id"], s["user_id"]) for s in signals] == [
        ("item_report", "memory_item", item_id, "fin1")
    ]
    assert "returns@example.com" not in signals[0]["statement"]

    run_improvement(_UpdateTheReportedItem(item_id), deadline=time.monotonic() + 60, direct_only=True)
    proposals = [p for p in improvement_proposals_repo().list(limit=10) if p["status"] != "applied"]
    assert [(p["action"], p["target_id"]) for p in proposals] == [("update", item_id)]

    for _ in range(4):
        assert world.client.post(url, json={"note": "again"}, headers=world.headers("fin1")).status_code == 202
    refused = world.client.post(url, json={"note": "again"}, headers=world.headers("fin1"))
    assert (refused.status_code, refused.json()["detail"]) == (429, {"error": "report_limit"})
