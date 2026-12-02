from __future__ import annotations

import pytest

from tests.db_pg import test_brain_pages_sync_pg as sync_tests
from tests.db_pg.test_brain_pages_comments_pg import pages  # noqa: F401

pytestmark = pytest.mark.pg

world = sync_tests.world

REFUSED = "Our CFO's salary is 300k."
BANK_HOLIDAYS = "Bank holidays move the close by one day."


def _learned(w, user: str):
    return w.client.get("/api/brain-pages/learned", headers=w.headers(user))


def _refuse() -> None:
    from src.corporate_memory.review import decide
    from src.repositories import improvement_proposals_repo

    proposal = improvement_proposals_repo().create(
        action="create",
        subject="salary",
        target_id=None,
        payload={
            "title": "salary",
            "statement": REFUSED,
            "entities": [],
            "scope": "all",
            "domain_ids": ["md_company"],
            "conflict_item_ids": [],
        },
    )
    decide(proposal["id"], decision="reject", actor_id="admin1", note="Personal data.")
    held = improvement_proposals_repo().create(
        action="create",
        subject="held",
        target_id=None,
        payload={
            "title": "held",
            "statement": "Found answering as one person.",
            "entities": [],
            "scope": "all",
            "suggested_scope": "user:reader1",
            "admin_only": True,
            "domain_ids": [],
            "conflict_item_ids": [],
        },
    )
    decide(held["id"], decision="reject", actor_id=None, note="Not for them.")
    shared = improvement_proposals_repo().create(
        action="create",
        subject="shared",
        target_id=None,
        payload={
            "title": "Bank holidays",
            "statement": BANK_HOLIDAYS,
            "entities": [],
            "scope": "all",
            "suggested_scope": "user:reader1",
            "admin_only": True,
            "domain_ids": [],
            "conflict_item_ids": [],
        },
    )
    decide(shared["id"], decision="approve", actor_id=None, note="Seen in Jan's answer.", edits={"scope": "all"})


def test_learned_page_shows_what_each_viewer_may_read(pages, monkeypatch):  # noqa: F811
    assert _learned(pages, "reader1").status_code == 404
    sync_tests._switches(monkeypatch, brain_learned_page=True)
    _refuse()

    reader = _learned(pages, "reader1")
    assert reader.status_code == 200, reader.text
    body = reader.json()
    facts = {e["item_id"]: e for e in body["events"]}
    revenue = facts[pages.ids["revenue"]]
    assert revenue["kind"] == "learned"
    assert revenue["page"] and revenue["page"]["url"]
    assert revenue["can_undo"] is False
    assert pages.ids["payroll"] not in facts
    assert pages.ids["bonus"] not in facts
    assert body["sees_refused"] is False and body["week"]["refused"] is None
    assert [e["reason"] for e in body["events"] if e["fact"] == BANK_HOLIDAYS] == [None]
    assert all(e["kind"] != "refused" for e in body["events"])

    monkeypatch.setattr("src.corporate_memory.review.may_use_persona", lambda actor, persona: False)
    admin = _learned(pages, "admin1").json()
    refused = [e for e in admin["events"] if e["kind"] == "refused"]
    assert [(e["fact"], e["reason"]) for e in refused] == [(REFUSED, "Personal data.")]
    assert [e["reason"] for e in admin["events"] if e["fact"] == BANK_HOLIDAYS] == [None]
    assert admin["week"]["refused"] == 1
    assert next(e for e in admin["events"] if e["item_id"] == pages.ids["revenue"])["can_undo"] is True
    assert len(admin["daily"]) == 14 and sum(d["learned"] for d in admin["daily"]) == admin["week"]["learned"]
    assert body["questions"] == [] and body["improvements"] is None
    assert admin["improvements"] == {"questions_shared": 0, "questions_single": 0, "missing_data": 0}
