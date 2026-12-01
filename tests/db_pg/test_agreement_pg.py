from __future__ import annotations

import pytest

from src.corporate_memory.scope import MemoryReader

pytestmark = pytest.mark.pg

STORED = "Refunds are accepted within 14 days."
THIRTY = "Refunds are accepted within 30 days."
NINETY = "Refunds are accepted within 90 days."


@pytest.fixture
def store(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg
    from src.corporate_memory import autopilot

    db_pg.dispose()
    db_pg.get_engine()
    monkeypatch.setattr(autopilot, "autopilot_on", lambda: True)
    from src.repositories import improvement_proposals_repo, memory_items_repo

    items = memory_items_repo()
    items.create_item(
        item_id="mem_refunds",
        title="refund window",
        statement=STORED,
        entities=[],
        scope="all",
        domain_ids=[],
        provenance="proposal",
        proposal_id=None,
        created_by="u_stored",
    )
    return improvement_proposals_repo(), items


class Grouping:
    def __init__(self, versions, during=None):
        self.versions = versions
        self.during = during
        self.calls = 0

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls += 1
        if self.during is not None:
            self.during()
        return {"versions": self.versions}


def _said(user, statement, thread):
    return {
        "evidence_kind": "signal",
        "source": "chat",
        "thread_id": thread,
        "user_id": user,
        "signal_kind": "user_corrected",
        "statement": statement,
    }


def _conflict(proposals, statement, *evidence, other_versions=()):
    from src.corporate_memory.agreement import SCREENED_STATEMENT_KEY

    return proposals.create(
        action="resolve_conflict",
        subject="refund window",
        target_id="mem_refunds",
        payload={
            "title": "refund window",
            "statement": statement,
            "scope": "all",
            "domain_ids": [],
            "conflict_item_ids": [],
            SCREENED_STATEMENT_KEY: statement,
            "other_versions": list(other_versions),
        },
        evidence=list(evidence),
    )


def _two_versions(proposals):
    thirty = _conflict(
        proposals,
        THIRTY,
        _said("u_a", THIRTY, "t_a"),
        _said("u_b", "The refund window is 30 days.", "t_b"),
        _said("u_e", THIRTY, "t_e"),
        _said("u_c", NINETY, "t_c"),
        other_versions=[{"user_id": "u_c", "statement": NINETY}, {"user_id": "u_gone", "statement": NINETY}],
    )
    ninety = _conflict(proposals, NINETY, _said("u_d", NINETY, "t_d"))
    versions = [
        {"statement": THIRTY, "people": ["u_a", "u_b", "u_e"], "proposals": [thirty["id"]], "stored": False},
        {"statement": NINETY, "people": ["u_c", "u_d", "u_gone"], "proposals": [ninety["id"]], "stored": False},
    ]
    return thirty, ninety, versions


def test_the_version_more_people_said_is_applied_and_only_its_backers_stand_behind_it(store):
    from src.corporate_memory.agreement import AGREEMENT_KEY, _stored_people, settle_by_agreement

    proposals, items = store
    thirty, ninety, versions = _two_versions(proposals)
    outcome = settle_by_agreement("mem_refunds", model=lambda: Grouping(versions))
    assert outcome is not None and outcome.applied == thirty["id"] and outcome.closed == (ninety["id"],)
    assert outcome.people == 3 and outcome.stored == 1
    item = items.get("mem_refunds", reader=MemoryReader.organisation())
    assert item["statement"] == THIRTY and item["revision"] == 2
    org = MemoryReader.organisation()
    applied = proposals.get(thirty["id"], reader=org)
    lost = proposals.get(ninety["id"], reader=org)
    assert applied["status"] == "applied" and applied["decided_by"] == "agnes-autopilot"
    assert sorted(user for user, _ in applied["payload"][AGREEMENT_KEY]["backers"]) == ["u_a", "u_b", "u_e"]
    assert lost["status"] == "rejected" and lost["payload"][AGREEMENT_KEY]["lost_to"] == thirty["id"]
    assert _stored_people("mem_refunds", THIRTY) == {"u_a", "u_b", "u_e"}


def test_a_fact_a_person_settled_in_review_is_left_to_people(store):
    from src.corporate_memory.agreement import settle_by_agreement
    from src.corporate_memory.review import decide

    proposals, items = store
    earlier = _conflict(proposals, NINETY, _said("u_x", NINETY, "t_x"))
    decide(earlier["id"], decision="reject", actor_id="admin1", note="14 days is right")
    _, _, versions = _two_versions(proposals)
    grouping = Grouping(versions)
    assert settle_by_agreement("mem_refunds", model=lambda: grouping) is None
    assert grouping.calls == 0
    assert items.get("mem_refunds", reader=MemoryReader.organisation())["statement"] == STORED


def test_a_fact_that_changed_while_the_versions_were_counted_is_not_overwritten(store):
    from src.corporate_memory.agreement import settle_by_agreement
    from src.corporate_memory.review import decide

    proposals, items = store
    thirty, _, versions = _two_versions(proposals)
    newer = proposals.create(
        action="update",
        subject="refund window",
        target_id="mem_refunds",
        payload={"title": "refund window", "statement": "Refunds are accepted within 45 days.", "scope": "all"},
    )

    def change():
        decide(newer["id"], decision="approve", actor_id="admin1")

    assert settle_by_agreement("mem_refunds", model=lambda: Grouping(versions, during=change)) is None
    item = items.get("mem_refunds", reader=MemoryReader.organisation())
    assert item["statement"] == "Refunds are accepted within 45 days."
    assert proposals.get(thirty["id"], reader=MemoryReader.organisation())["status"] != "applied"


def test_an_unchanged_tie_is_not_grouped_again(store):
    from src.corporate_memory.agreement import settle_by_agreement

    proposals, _ = store
    thirty = _conflict(proposals, THIRTY, _said("u_a", THIRTY, "t_a"), _said("u_b", THIRTY, "t_b"))
    ninety = _conflict(proposals, NINETY, _said("u_c", NINETY, "t_c"), _said("u_d", NINETY, "t_d"))
    versions = [
        {"statement": THIRTY, "people": ["u_a", "u_b"], "proposals": [thirty["id"]], "stored": False},
        {"statement": NINETY, "people": ["u_c", "u_d"], "proposals": [ninety["id"]], "stored": False},
    ]
    grouping = Grouping(versions)
    assert settle_by_agreement("mem_refunds", model=lambda: grouping) is None
    assert settle_by_agreement("mem_refunds", model=lambda: grouping) is None
    assert grouping.calls == 1
