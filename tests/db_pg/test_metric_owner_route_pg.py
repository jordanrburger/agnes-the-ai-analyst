from __future__ import annotations

import copy
import hashlib
from datetime import UTC, datetime

import pytest
import yaml

from tests._page_refusal import refused_with
from tests.test_semantic_addresses import DOC

pytestmark = [pytest.mark.pg, pytest.mark.usefixtures("corporate_memory_on")]

METRIC_A = "git/repo-a/retail/revenue"
METRIC_B = "git/repo-a/wholesale/revenue"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _model(name):
    from src.repositories import metric_repo, semantic_model_repo
    from src.semantic.document_validation import SPEC_VERSION

    document = copy.deepcopy(DOC)
    document["semantic_model"][0]["name"] = name
    text = yaml.safe_dump(document, sort_keys=False)
    semantic_model_repo().upsert(
        id=f"git/repo-a/{name}",
        slug=name,
        name=name,
        description=None,
        document=text,
        document_json=document,
        spec_version=SPEC_VERSION,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        source="git",
        source_ref="repo-a",
        status="valid",
        validation_errors=None,
        validated_at=datetime.now(UTC),
    )
    metric_repo().create(
        id=f"git/repo-a/{name}/revenue", name="revenue", display_name="Revenue", category="sales", sql="SELECT 1"
    )


@pytest.fixture
def owners(pg_engine_with_schema, monkeypatch, tmp_path):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine_with_schema)
    from app.auth.jwt import create_access_token
    from app.web import spa
    from src.repositories import metric_owners_repo, users_repo

    governance = {"on": True}
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: governance["on"])
    monkeypatch.setattr("src.semantic.annotation_review.annotations_enabled", lambda: True)
    monkeypatch.setattr("app.notifications.publish_notification", lambda *a, **kw: None)
    monkeypatch.setitem(spa.GUARDS, "corporate_memory_v2", lambda: True)
    _model("retail")
    _model("wholesale")
    users_repo().create(id="owner_a", email="owner.a@test.com", name="Owner A")
    users_repo().create(id="owner_b", email="owner.b@test.com", name="Owner B")
    metric_owners_repo().set(METRIC_A, "owner_a", assigned_by="admin1")
    metric_owners_repo().set(METRIC_B, "owner_b", assigned_by="admin1")
    return {
        "client": client,
        "governance": governance,
        "admin": _auth(admin_token),
        "owner_a": _auth(create_access_token("owner_a", "owner.a@test.com")),
        "owner_b": _auth(create_access_token("owner_b", "owner.b@test.com")),
        "analyst": _auth(create_access_token("analyst1", "analyst@test.com")),
    }


def _finding(model="retail", **payload):
    from src.repositories import improvement_proposals_repo

    model_id = f"git/repo-a/{model}"
    return improvement_proposals_repo().create(
        action="update",
        subject="Refunds are excluded",
        payload={"model_id": model_id, "address": f"{model_id}#metric:revenue/description", **payload},
        target_kind="semantic_model",
        created_by="analyst1",
        evidence=[
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": "t1",
                "user_id": "analyst1",
                "statement": "Refunds are excluded.",
                "evidence_quote": "the March export left the refund rows out",
            }
        ],
    )["id"]


def _report(metric_id=METRIC_A):
    from src.repositories import semantic_feedback_repo

    return semantic_feedback_repo().create(
        question="Why is revenue zero in March?", metric_id=metric_id, created_by="analyst@test.com"
    )["id"]


def _owner_items(user_id):
    from src.repositories import notifications_inbox_repo

    return [r for r in notifications_inbox_repo().list_for_user(user_id, limit=50) if r["kind"] == "metric_owner"]


def test_a_finding_on_an_owned_metric_reaches_its_owner_who_decides_it(owners):
    from app.services.metric_owner_notify import NOTHING_LEFT, run_metric_owner_notifications
    from src.repositories import improvement_proposals_repo

    c = owners["client"]
    finding = _finding()
    report = _report()
    run_metric_owner_notifications()
    [item] = _owner_items("owner_a")
    assert (item["target_id"], item["resolved_at"]) == (METRIC_A, None)
    assert _owner_items("owner_b") == []

    waiting = c.get(f"/api/metric-catalog/{METRIC_A}/waiting", headers=owners["owner_a"])
    assert waiting.status_code == 200, waiting.text
    assert [f["id"] for f in waiting.json()["findings"]] == [finding]
    assert [r["id"] for r in waiting.json()["reports"]] == [report]

    listed = c.get("/api/memory/proposals", params={"target_kind": "semantic_model"}, headers=owners["owner_a"])
    assert [p["id"] for p in listed.json()["proposals"]] == [finding]
    detail = c.get(f"/api/memory/proposals/{finding}", headers=owners["owner_a"]).json()
    assert (detail["evidence"], detail["evidence_withheld"]) == ([], True)
    assert (detail["evidence_summary"]["conversations"], detail["evidence_summary"]["people"]) == (1, 1)
    improvement_proposals_repo().add_evidence(
        finding,
        [
            {"evidence_kind": "reviewer", "user_id": "owner_b", "statement": "Refunds are excluded."},
            {
                "evidence_kind": "signal",
                "source": "memory_item",
                "thread_id": "mitem_1",
                "user_id": "owner_b",
                "statement": "Refunds are missing.",
            },
        ],
    )
    detail = c.get(f"/api/memory/proposals/{finding}", headers=owners["owner_a"]).json()
    summary = detail["evidence_summary"]
    assert (detail["evidence_conversations"], detail["evidence_people"]) == (
        summary["conversations"],
        summary["people"],
    )
    assert (summary["conversations"], summary["people"], detail["evidence_added_by"]) == (1, 2, [])
    admin_detail = c.get(f"/api/memory/proposals/{finding}", headers=owners["admin"]).json()
    assert admin_detail["evidence_added_by"] == ["Owner B"]
    assert admin_detail["evidence"][0]["evidence_quote"] == "the March export left the refund rows out"

    decided = c.patch(f"/api/memory/proposals/{finding}", json={"decision": "reject"}, headers=owners["owner_a"])
    assert decided.status_code == 200, decided.text
    assert decided.json()["proposal"]["decided_by"] == "owner_a"
    resolved = c.post(
        f"/api/semantic-feedback/{report}/resolution", json={"resolution_note": "fixed"}, headers=owners["owner_a"]
    )
    assert resolved.status_code == 200, resolved.text
    run_metric_owner_notifications()
    [item] = _owner_items("owner_a")
    assert item["resolution"] == NOTHING_LEFT


def test_an_owner_pages_and_counts_only_the_findings_they_can_see(owners):
    from app.services.metric_owner_notify import run_metric_owner_notifications

    c = owners["client"]
    visible = {_finding() for _ in range(3)}
    for _ in range(4):
        _finding(model="wholesale")
    run_metric_owner_notifications()

    def listed(**params):
        response = c.get(
            "/api/memory/proposals", params={"target_kind": "semantic_model", **params}, headers=owners["owner_a"]
        )
        assert response.status_code == 200, response.text
        return response.json()

    first = listed(status="open", limit=2)
    rest = listed(status="open", limit=2, cursor=first["next_cursor"])
    assert (len(first["proposals"]), len(rest["proposals"])) == (2, 1)
    assert {p["id"] for p in first["proposals"] + rest["proposals"]} == visible
    assert sum(first["status_counts"].values()) == 3
    assert all(p["can_decide"] for p in first["proposals"] + rest["proposals"])


def test_owner_counts_and_search_never_reach_a_finding_the_owner_may_not_open(owners):
    import sqlalchemy as sa

    from app.services.metric_owner_notify import run_metric_owner_notifications
    from src.repositories import improvement_proposals_repo

    c = owners["client"]
    visible = _finding()
    narrowed = _finding(scope="group:g1", new_text="zebra narrowed")
    other_metric = _finding(model="wholesale", new_text="zebra elsewhere")
    run_metric_owner_notifications()
    repo = improvement_proposals_repo()
    with repo._engine.begin() as conn:
        for row_id in (narrowed, other_metric):
            conn.execute(
                sa.text("UPDATE improvement_proposals SET payload = payload || CAST(:patch AS jsonb) WHERE id = :id"),
                {"patch": '{"metric_id": "%s"}' % METRIC_A, "id": row_id},
            )

    def listed(**params):
        response = c.get(
            "/api/memory/proposals", params={"target_kind": "semantic_model", **params}, headers=owners["owner_a"]
        )
        assert response.status_code == 200, response.text
        return response.json()

    everything = listed()
    assert [p["id"] for p in everything["proposals"]] == [visible]
    assert sum(everything["status_counts"].values()) == 1
    guessed = listed(q="zebra")
    assert guessed["proposals"] == [] and guessed["status_counts"] == {}


def test_with_governance_off_the_finding_stays_with_admins(owners):
    from app.services.metric_owner_notify import GOVERNANCE_OFF, run_metric_owner_notifications

    finding = _finding()
    run_metric_owner_notifications()
    owners["governance"]["on"] = False
    run_metric_owner_notifications()
    assert _owner_items("owner_a")[0]["resolution"] == GOVERNANCE_OFF
    c = owners["client"]
    assert c.get(f"/api/memory/proposals/{finding}", headers=owners["owner_a"]).status_code == 403
    assert c.get(f"/api/metric-catalog/{METRIC_A}/waiting", headers=owners["owner_a"]).status_code == 404
    assert c.get(f"/api/metric-catalog/{METRIC_A}/waiting", headers=owners["admin"]).status_code == 404


def test_only_the_owner_of_the_metric_or_an_admin_reaches_its_finding_and_reports(owners):
    c = owners["client"]
    finding = _finding()
    narrowed = _finding(scope="group:finance")
    report = _report()
    for who in ("analyst", "owner_b"):
        assert c.get(f"/api/memory/proposals/{finding}", headers=owners[who]).status_code == 403
        decided = c.patch(f"/api/memory/proposals/{finding}", json={"decision": "reject"}, headers=owners[who])
        assert decided.status_code == 403
        assert c.get(f"/api/metric-catalog/{METRIC_A}/waiting", headers=owners[who]).status_code == 404
        resolved = c.post(f"/api/semantic-feedback/{report}/resolution", json={}, headers=owners[who])
        assert resolved.status_code == 404
    assert c.get(f"/api/memory/proposals/{narrowed}", headers=owners["owner_a"]).status_code == 403
    stale = _finding(model="wholesale", metric_id=METRIC_A)
    assert c.get(f"/api/memory/proposals/{stale}", headers=owners["owner_a"]).status_code == 403
    waiting = c.get(f"/api/metric-catalog/{METRIC_A}/waiting", headers=owners["owner_a"]).json()
    assert stale not in [f["id"] for f in waiting["findings"]]
    assert c.get(f"/api/memory/proposals/{stale}", headers=owners["owner_b"]).status_code == 200
    page = f"/admin/improvement/proposals/{finding}"
    assert c.get(page, headers=owners["owner_a"]).status_code == 200
    for who in ("analyst", "owner_b"):
        assert refused_with(c, page, headers=owners[who]) == 403
    assert refused_with(c, f"/admin/improvement/proposals/{narrowed}", headers=owners["owner_a"]) == 403
    assert c.get("/admin/improvement", headers=owners["owner_a"]).status_code == 200
    roles = c.get("/api/page-data/memory-review", headers=owners["owner_a"]).json()
    assert (roles["curator"], roles["metric_owner"]) == (False, True)
    assert c.get("/api/page-data/memory-review", headers=owners["admin"]).json()["curator"] is True
    assert refused_with(c, "/admin/improvement", headers=owners["analyst"]) == 403
    assert c.get("/api/metric-catalog/no/such/metric/waiting", headers=owners["admin"]).status_code == 404
    listed = c.get("/api/memory/proposals", params={"target_kind": "semantic_model"}, headers=owners["owner_b"])
    assert listed.json()["proposals"] == []
    assert (
        c.get("/api/memory/proposals", params={"target_kind": "source_gap"}, headers=owners["owner_a"]).status_code
        == 403
    )
    assert c.get(f"/api/memory/proposals/{finding}", headers=owners["admin"]).json()["evidence_withheld"] is False


def test_the_owner_item_comes_back_as_new_only_when_the_count_grows(owners):
    from app.services.rolling_notify import announce_count
    from src.repositories import notifications_inbox_repo

    inbox = notifications_inbox_repo()
    payload = {"kind": "metric_owner", "event_key": f"metric_owner:{METRIC_A}", "title": "t", "target_id": METRIC_A}

    def read_state():
        [row] = _owner_items("owner_a")
        return row["read_at"] is not None, row["resolved_at"] is not None

    assert announce_count("owner_a", payload, 2, resolution="Nothing left")
    inbox.mark_read("owner_a", _owner_items("owner_a")[0]["id"])
    announce_count("owner_a", payload, 2, resolution="Nothing left")
    announce_count("owner_a", payload, 1, resolution="Nothing left")
    assert read_state() == (True, False)
    announce_count("owner_a", payload, 2, resolution="Nothing left")
    assert read_state() == (False, False)
    announce_count("owner_a", payload, 0, resolution="Nothing left")
    assert read_state()[1] is True


def _gap(kind="fix", metric_id=METRIC_A, **payload):
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo().create(
        action="create",
        subject="Client deck uses a placeholder logo",
        payload={
            "statement": "The client deck still uses a placeholder logo.",
            "gap_kind": kind,
            "metric_id": metric_id,
            **payload,
        },
        target_kind="source_gap",
        created_by="improvement-agent",
        evidence=[
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": "t2",
                "user_id": "analyst1",
                "signal_kind": "source_gap",
                "statement": "The client deck still uses a placeholder logo.",
                "evidence_quote": "the logo is still the placeholder",
            }
        ],
    )["id"]


def test_a_fix_gap_on_an_owned_metric_goes_to_its_owner_and_never_into_memory(owners):
    from app.services.metric_owner_notify import run_metric_owner_notifications
    from src.repositories import admin_queue_items_repo

    c = owners["client"]
    fix = _gap()
    knowledge = _gap(kind="knowledge")
    run_metric_owner_notifications()
    [item] = _owner_items("owner_a")
    assert item["resolved_at"] is None
    assert admin_queue_items_repo().routed_fix_gap_count({METRIC_A: frozenset()}) == 1

    waiting = c.get(f"/api/metric-catalog/{METRIC_A}/waiting", headers=owners["owner_a"]).json()
    assert [(f["id"], f["target_kind"]) for f in waiting["findings"]] == [(fix, "source_gap")]
    listed = c.get("/api/memory/proposals", params={"target_kind": "source_gap"}, headers=owners["admin"]).json()
    routes = {p["id"]: (p["gap_kind"], p["routed_to"]["to"]) for p in listed["proposals"]}
    assert routes == {fix: ("fix", "metric_owner"), knowledge: ("knowledge", "admins")}

    assert c.get(f"/api/memory/proposals/{knowledge}", headers=owners["owner_a"]).status_code == 403
    assert c.get(f"/api/memory/proposals/{fix}", headers=owners["owner_b"]).status_code == 403
    promoted = c.post(f"/api/memory/proposals/{fix}/promotion", json={"to": "memory"}, headers=owners["admin"])
    assert (promoted.status_code, promoted.json()["detail"]["error"]) == (422, "fix_gap_not_knowledge")
    dismissed = c.patch(
        f"/api/memory/proposals/{fix}", json={"decision": "reject", "note": "logo replaced"}, headers=owners["owner_a"]
    )
    assert dismissed.status_code == 200, dismissed.text
    assert dismissed.json()["proposal"]["status"] == "rejected"


def test_a_fix_gap_from_a_domain_the_owner_cannot_read_stays_out_of_their_reach(owners):
    from app.resource_types import ResourceType
    from src.repositories import memory_domains_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    c = owners["client"]
    finance = memory_domains_repo().create(
        name="Finance", slug="finance", description="restricted", icon=None, color=None, created_by="admin1"
    )
    open_gap = _gap()
    restricted = _gap(domain_ids=[finance])

    def waiting(headers):
        return {f["id"] for f in c.get(f"/api/metric-catalog/{METRIC_A}/waiting", headers=headers).json()["findings"]}

    owner = owners["owner_a"]
    assert waiting(owner) == {open_gap}
    assert c.get(f"/api/memory/proposals/{open_gap}", headers=owner).status_code == 200
    from src.repositories import admin_queue_items_repo
    from src.semantic.metric_owner_routes import owner_readable_domains

    assert admin_queue_items_repo().routed_fix_gap_count(owner_readable_domains()) == 1
    assert c.get(f"/api/memory/proposals/{restricted}", headers=owner).status_code == 403
    refused = c.patch(f"/api/memory/proposals/{restricted}", json={"decision": "reject", "note": "no"}, headers=owner)
    assert refused.status_code == 403
    assert waiting(owners["admin"]) == {open_gap, restricted}

    def routes():
        listed = c.get("/api/memory/proposals", params={"target_kind": "source_gap"}, headers=owners["admin"]).json()
        return {p["id"]: p["routed_to"]["to"] for p in listed["proposals"]}

    assert routes() == {open_gap: "metric_owner", restricted: "admins"}

    group = user_groups_repo().create(name="finance readers", description=None, created_by="admin1")
    user_group_members_repo().add_member("owner_a", group["id"], source="admin")
    resource_grants_repo().create(
        group_id=group["id"], resource_type=ResourceType.MEMORY_DOMAIN.value, resource_id=finance, assigned_by="admin1"
    )
    assert waiting(owner) == {open_gap, restricted}
    assert routes() == {open_gap: "metric_owner", restricted: "metric_owner"}
    assert admin_queue_items_repo().routed_fix_gap_count(owner_readable_domains()) == 2

    memory_domains_repo().delete(finance)
    assert waiting(owner) == {open_gap}
    assert admin_queue_items_repo().routed_fix_gap_count(owner_readable_domains()) == 1

    memory_domains_repo().restore(finance)
    assert c.get(f"/api/memory/proposals/{restricted}", headers=owner).status_code == 200
    decided = c.patch(f"/api/memory/proposals/{restricted}", json={"decision": "reject", "note": "fixed"}, headers=owner)
    assert decided.status_code == 200, decided.text
