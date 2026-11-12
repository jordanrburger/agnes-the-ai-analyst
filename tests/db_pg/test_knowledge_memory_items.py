from __future__ import annotations

import pytest

from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg

URL = "/api/knowledge/memory-items"


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    from src.corporate_memory import review

    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    monkeypatch.setattr(
        review, "get_memory_config", lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}
    )
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: True)
    monkeypatch.setattr("app.instance_config.get_company_decisions_enabled", lambda: True)
    w.add_domain("md_company", "company", "Company")
    w.add_domain("md_finance", "finance", "Finance")
    w.add_domain("md_data", "data", "Data")
    w.add_group("Finance", ["fin1"], ["md_company", "md_finance"])
    w.add_group("Sales", ["sales1"], ["md_company"])
    w.add_group("Data team", ["data1"], ["md_company", "md_data"])
    w.add_group("Data curators", ["cur1"], ["md_company"])
    from src.repositories import resource_grants_repo

    resource_grants_repo().create(w.groups["Data curators"], "memory_domain_curation", "md_data", assigned_by="admin1")
    return w


def _list(world, user_id=None):
    headers = world.admin_headers if user_id is None else world.headers(user_id)
    response = world.client.get(URL, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    return body, {item["id"]: item for item in body["items"]}


def _conflict(target_id, other_id, *, action="resolve_conflict"):
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo().create(
        action=action,
        subject="Clash",
        target_id=target_id,
        payload={
            "title": "Clash",
            "statement": "The newer wording of the rule.",
            "entities": [],
            "scope": "all",
            "domain_ids": ["md_data"],
            "conflict_item_ids": [other_id],
        },
    )["id"]


def test_a_member_sees_only_what_reaches_them_and_what_they_dismissed(world):
    open_item = world.approve("Returns take thirty days.", domains=["md_company"], title="Returns")
    finance_only = world.approve(
        "Payroll closes on the 25th.",
        domains=["md_finance"],
        audience=f"group:{world.groups['Finance']}",
        title="Payroll",
    )
    gone = world.approve("Old rule.", domains=["md_company"], title="Old rule")
    world.retire(gone)
    body, listed = _list(world, "sales1")
    assert body["role"] == "member" and body["curated_domain_ids"] == []
    assert list(listed) == [open_item]
    assert listed[open_item]["reaches_me"] is True and listed[open_item]["domain_names"] == ["Company"]
    assert finance_only not in listed and gone not in listed
    world.dismiss("sales1", open_item)
    _, after = _list(world, "sales1")
    assert after[open_item]["dismissed"] is True
    _, fin = _list(world, "fin1")
    assert set(fin) == {open_item, finance_only} and fin[open_item]["dismissed"] is False


def test_a_curator_also_sees_every_item_in_the_areas_they_curate(world):
    closed = world.approve(
        "Pipeline owners rotate monthly.",
        domains=["md_data"],
        audience=f"group:{world.groups['Data team']}",
        title="Rotation",
    )
    retired = world.approve("Use the old warehouse.", domains=["md_data"], title="Old warehouse")
    world.retire(retired)
    elsewhere = world.approve(
        "Finance only.", domains=["md_finance"], audience=f"group:{world.groups['Finance']}", title="Finance only"
    )
    visible = world.approve("Company wide.", domains=["md_company"], title="Company wide")
    body, listed = _list(world, "cur1")
    assert body["role"] == "curator" and body["curated_domain_ids"] == ["md_data"]
    assert set(listed) == {closed, retired, visible}
    assert elsewhere not in listed
    assert listed[closed]["reaches_me"] is False and listed[closed]["can_retire"] is True
    assert listed[retired]["state"] == "retired" and listed[retired]["can_retire"] is False
    assert listed[visible]["reaches_me"] is True and listed[visible]["can_retire"] is False
    assert listed[closed]["in_my_areas"] is True and listed[visible]["in_my_areas"] is False


def test_an_admin_sees_every_item_and_a_member_never_gets_reviewer_fields(world):
    a = world.approve("Shared.", domains=["md_company"], title="Shared")
    b = world.approve("Finance only.", domains=["md_finance"], audience=f"group:{world.groups['Finance']}", title="Fin")
    world.retire(b)
    body, listed = _list(world)
    assert body["role"] == "admin" and body["curated_domain_ids"] is None
    assert set(listed) == {a, b}
    _, member = _list(world, "sales1")
    assert member[a]["can_retire"] is False and member[a]["needs_action"] is False
    assert member[a]["review_proposal_id"] is None


def test_a_conflict_shows_the_other_side_only_to_those_who_may_see_it(world):
    keep = world.approve("Revenue means booked amount.", domains=["md_company"], title="Revenue booked")
    clash = world.approve("Revenue means invoiced amount.", domains=["md_company"], title="Revenue invoiced")
    private = world.approve(
        "Secret reading.", domains=["md_data"], audience=f"group:{world.groups['Data team']}", title="Secret"
    )
    proposal_id = _conflict(keep, clash)
    _conflict(clash, private)
    _, curator = _list(world, "cur1")
    assert curator[keep]["disputed"] is True
    assert [(s["kind"], s["id"]) for s in curator[keep]["conflicts_with"]] == [("item", clash)]
    assert curator[keep]["conflicts_with"][0]["statement"] == "Revenue means invoiced amount."
    assert curator[keep]["needs_action"] is False and curator[keep]["review_proposal_id"] is None
    _, member = _list(world, "sales1")
    assert member[keep]["disputed"] is True
    assert [s["id"] for s in member[keep]["conflicts_with"]] == [clash]
    assert private not in member
    assert private not in [s["id"] for s in member[clash]["conflicts_with"]]
    assert "The newer wording" not in str(member)
    _, data = _list(world, "data1")
    assert sorted(s["id"] for s in data[clash]["conflicts_with"]) == sorted([keep, private])
    assert proposal_id


def test_a_curator_of_the_area_gets_the_proposal_to_decide(world):
    one = world.approve("Daily means calendar day.", domains=["md_data"], title="Daily calendar")
    two = world.approve("Daily means 24 hours.", domains=["md_data"], title="Daily 24h")
    proposal_id = _conflict(one, two)
    _, curator = _list(world, "cur1")
    assert curator[one]["needs_action"] is True and curator[one]["review_proposal_id"] == proposal_id
    assert curator[two]["needs_action"] is True
    _, admin = _list(world)
    assert admin[one]["review_proposal_id"] == proposal_id
    _, member = _list(world, "data1")
    assert member[one]["needs_action"] is False and member[one]["review_proposal_id"] is None


def test_a_waiting_statement_is_shown_to_reviewers_never_to_members(world):
    item = world.approve("The fiscal quarter ends on the 30th.", domains=["md_data"], title="Quarter end")
    from src.repositories import improvement_proposals_repo

    improvement_proposals_repo().create(
        action="create",
        subject="Quarter end moved",
        payload={
            "title": "Quarter end moved",
            "statement": "The fiscal quarter ends on the 15th.",
            "entities": [],
            "scope": "all",
            "domain_ids": ["md_data"],
            "conflict_item_ids": [item],
        },
    )
    _, curator = _list(world, "cur1")
    assert [(s["kind"], s["statement"]) for s in curator[item]["conflicts_with"]] == [
        ("proposal", "The fiscal quarter ends on the 15th.")
    ]
    _, member = _list(world, "data1")
    assert member[item]["disputed"] is True and member[item]["conflicts_with"] == []
    assert "15th" not in str(member)


def _decision(world, *, item_id, domain_id, title="Fiscal year"):
    response = world.client.post(
        "/api/decisions",
        json={
            "title": title,
            "statement": "The fiscal year starts on 1 February.",
            "domain_id": domain_id,
            "contradicted_item_ids": [item_id],
        },
        headers=world.admin_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_an_item_a_decision_settles_names_it_only_to_people_who_can_see_the_decision(world):
    item = world.approve("The fiscal year starts in January.", domains=["md_company"], title="Fiscal year start")
    decision_id = _decision(world, item_id=item, domain_id="md_finance")
    _, finance = _list(world, "fin1")
    assert finance[item]["settled_by"] == {"decision_id": decision_id, "title": "Fiscal year", "status": "pending"}
    _, sales = _list(world, "sales1")
    assert sales[item]["settled_by"] is None
    _, admin = _list(world)
    assert admin[item]["settled_by"]["decision_id"] == decision_id


def test_an_applied_retirement_moves_the_item_to_history_with_its_decision(world):
    item = world.approve("Offices close at five.", domains=["md_data"], title="Office hours")
    decision_id = _decision(world, item_id=item, domain_id="md_data", title="Office hours ruling")
    from src.corporate_memory.review import decide
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    retire = next(
        p
        for p in improvement_proposals_repo().list(action="retire", reader=MemoryReader.organisation())
        if p["target_id"] == item
    )
    decide(retire["id"], decision="approve", actor_id="admin1")
    _, curator = _list(world, "cur1")
    assert curator[item]["state"] == "retired" and curator[item]["settled_by"] is None
    _, admin = _list(world)
    assert admin[item]["settled_by"] == {
        "decision_id": decision_id,
        "title": "Office hours ruling",
        "status": "applied",
    }


def test_the_list_reads_counts_and_decisions_in_one_batch(world, monkeypatch):
    from src.repositories.company_decisions_pg import CompanyDecisionsPgRepository
    from src.repositories.improvement_proposals_pg import ImprovementProposalsPgRepository
    from src.repositories.memory_items_pg import MemoryItemsPgRepository

    ids = [world.approve(f"Rule number {n}.", domains=["md_company"], title=f"Rule {n}") for n in range(5)]
    _decision(world, item_id=ids[0], domain_id="md_finance")
    calls = {"counts": 0, "settled": 0, "decisions": 0}

    def counting(cls, name, key):
        original = getattr(cls, name)

        def wrapper(*args, **kwargs):
            calls[key] += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(cls, name, wrapper)

    counting(MemoryItemsPgRepository, "conversation_counts", "counts")
    counting(ImprovementProposalsPgRepository, "retire_decisions_for_items", "settled")
    counting(CompanyDecisionsPgRepository, "get_many", "decisions")
    _, listed = _list(world)
    assert len(listed) == 5
    assert calls == {"counts": 1, "settled": 1, "decisions": 1}


def test_the_list_is_off_with_the_switch_and_closed_to_anonymous_callers(world, monkeypatch):
    assert world.client.get(URL).status_code in (401, 403)
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: False)
    response = world.client.get(URL, headers=world.admin_headers)
    assert response.status_code == 404


def test_a_curator_cannot_decide_a_conflict_that_reaches_into_an_area_they_do_not_curate(world):
    mine = world.approve("Daily means calendar day.", domains=["md_data"], title="Daily calendar")
    theirs = world.approve("Daily means 24 hours.", domains=["md_finance"], title="Daily 24h")
    proposal_id = _conflict(mine, theirs)
    _, curator = _list(world, "cur1")
    assert curator[mine]["needs_action"] is False and curator[mine]["review_proposal_id"] is None
    _, admin = _list(world)
    assert admin[mine]["review_proposal_id"] == proposal_id and admin[theirs]["needs_action"] is True


def test_an_admin_sees_an_admin_only_conflict_that_a_curator_does_not(world):
    one = world.approve("Bench means flag.", domains=["md_data"], title="Bench flag")
    two = world.approve("Bench means tag.", domains=["md_data"], title="Bench tag")
    from src.repositories import improvement_proposals_repo

    proposal_id = improvement_proposals_repo().create(
        action="resolve_conflict",
        subject="Clash",
        target_id=one,
        payload={
            "title": "Bench flag",
            "statement": "Bench means flag.",
            "entities": [],
            "scope": "all",
            "domain_ids": ["md_data"],
            "conflict_item_ids": [two],
            "admin_only": True,
        },
    )["id"]
    _, admin = _list(world)
    assert admin[one]["review_proposal_id"] == proposal_id and admin[one]["needs_action"] is True
    assert [s["id"] for s in admin[one]["conflicts_with"]] == [two]
    _, curator = _list(world, "cur1")
    assert admin[one]["disputed"] is True
    assert curator[one]["needs_action"] is False and curator[one]["conflicts_with"] == []
    assert curator[one]["disputed"] is False
    _, member = _list(world, "data1")
    assert member[one]["disputed"] is False


def test_items_that_need_the_viewer_stay_listed_past_the_cap(world, monkeypatch):
    monkeypatch.setattr("app.api.knowledge_memory.MAX_ITEMS", 2)
    old = world.approve("Old rule A.", domains=["md_data"], title="Old A")
    old_partner = world.approve("Old rule B.", domains=["md_data"], title="Old B")
    proposal_id = _conflict(old, old_partner)
    for n in range(4):
        world.approve(f"Newer rule {n}.", domains=["md_data"], title=f"Newer {n}")
    body, listed = _list(world, "cur1")
    assert body["truncated"] is True
    assert listed[old]["review_proposal_id"] == proposal_id and old_partner in listed
    assert len(listed) == 2 + 2


def test_settled_by_falls_back_to_the_newest_decision_the_viewer_can_see(world):
    item = world.approve("The fiscal year starts in January.", domains=["md_company"], title="Fiscal start")
    visible = world.client.post(
        "/api/decisions",
        json={"title": "Org rule", "statement": "Fiscal year starts in February.", "domain_id": None},
        headers=world.admin_headers,
    ).json()["id"]
    hidden = world.client.post(
        "/api/decisions",
        json={"title": "Finance rule", "statement": "Fiscal year starts on 1 February.", "domain_id": "md_finance"},
        headers=world.admin_headers,
    ).json()["id"]
    from src.repositories import improvement_proposals_repo

    for decision_id in (visible, hidden):
        improvement_proposals_repo().create(
            action="retire",
            subject="Fiscal start",
            target_id=item,
            payload={
                "title": "Fiscal start",
                "statement": "x",
                "domain_ids": ["md_company"],
                "decision_id": decision_id,
            },
        )
    _, sales = _list(world, "sales1")
    assert sales[item]["settled_by"]["decision_id"] == visible
    _, finance = _list(world, "fin1")
    assert finance[item]["settled_by"]["decision_id"] == hidden
