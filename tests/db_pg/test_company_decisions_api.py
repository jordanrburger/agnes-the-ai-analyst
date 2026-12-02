from __future__ import annotations

import pytest
import yaml

from tests.helpers.auth import mint_mcp_oauth_token

pytestmark = pytest.mark.pg_only

BASE = "/api/decisions"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _enable(monkeypatch, enabled: bool = True) -> None:
    from app import instance_config
    from app.secrets import _state_dir

    monkeypatch.setattr(instance_config, "_instance_config", None)
    monkeypatch.setattr(instance_config, "_overlay_cache_fingerprint", None)
    path = _state_dir() / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    overlay = (yaml.safe_load(path.read_text()) if path.exists() else None) or {}
    overlay.setdefault("company_decisions", {})["enabled"] = enabled
    path.write_text(yaml.safe_dump(overlay))


@pytest.fixture
def env(monkeypatch, seeded_app_both):
    return decision_world(monkeypatch, seeded_app_both)


def decision_world(monkeypatch, seeded_app_both):
    client, admin_token = seeded_app_both["client"], seeded_app_both["admin_token"]
    _enable(monkeypatch)
    from app.auth.jwt import create_access_token
    from src.repositories import (
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users = users_repo()
    users.create(id="owner1", email="owner@example.com", name="Owner")
    users.create(id="head1", email="head@example.com", name="Head of Finance")
    users.create(id="reader1", email="reader@example.com", name="Reader")
    users.create(id="curator1", email="curator@example.com", name="Curator")
    finance = memory_domains_repo().create(
        name="Finance", slug="finance", description=None, icon=None, color=None, created_by="admin1"
    )
    deciders = user_groups_repo().create(name="Finance deciders", created_by="admin1")["id"]
    readers = user_groups_repo().create(name="Finance readers", created_by="admin1")["id"]
    curators = user_groups_repo().create(name="Finance curators", created_by="admin1")["id"]
    members = user_group_members_repo()
    for uid in ("owner1", "head1"):
        members.add_member(uid, deciders, source="admin", added_by="admin1")
    members.add_member("reader1", readers, source="admin", added_by="admin1")
    members.add_member("curator1", curators, source="admin", added_by="admin1")
    grants = resource_grants_repo()
    grants.create(deciders, "decision_domain", finance, assigned_by="admin1")
    grants.create(deciders, "memory_domain", finance, assigned_by="admin1")
    grants.create(readers, "memory_domain", finance, assigned_by="admin1")
    grants.create(curators, "memory_domain_curation", finance, assigned_by="admin1")
    tokens = {
        "admin": admin_token,
        "owner": create_access_token("owner1", "owner@example.com"),
        "head": create_access_token("head1", "head@example.com"),
        "reader": create_access_token("reader1", "reader@example.com"),
        "curator": create_access_token("curator1", "curator@example.com"),
        "outsider": create_access_token("analyst1", "analyst@test.com"),
        "owner_agent": create_access_token(
            "owner1", "owner@example.com", extra_claims={"scope": "chat", "chat_session_id": "c1"}
        ),
        "head_agent": create_access_token(
            "head1", "head@example.com", extra_claims={"scope": "chat", "chat_session_id": "c2"}
        ),
        "head_connector": mint_mcp_oauth_token("head1", "head@example.com"),
        "admin_agent": create_access_token(
            "admin1", "admin@test.com", extra_claims={"scope": "chat", "chat_session_id": "c3"}
        ),
    }
    return client, tokens, finance


def _record(client, token, domain, **extra):
    body = {"title": "Travel policy", "statement": "Economy class for flights under 6 hours.", "domain_id": domain}
    body.update(extra)
    return client.post(BASE, json=body, headers=_h(token))


def test_owner_records_a_binding_decision_that_only_its_audience_sees(env):
    client, tokens, finance = env
    created = _record(client, tokens["owner"], finance)
    assert created.status_code == 201
    decision = created.json()
    assert decision["status"] == "active"
    assert decision["binding"] is True
    assert decision["can_manage"] is True
    assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens["owner"])).json()["can_manage"] is True
    assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens["reader"])).json()["can_manage"] is False
    assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens["owner_agent"])).json()["can_manage"] is False
    rights = {
        who: client.get(BASE, headers=_h(tokens[who])).json() for who in ("owner", "reader", "admin", "owner_agent")
    }
    assert rights["owner"]["decision_domain_ids"] == [finance]
    assert rights["owner"]["decision_domains"] == [{"id": finance, "name": "Finance"}]
    assert rights["owner"]["items"][0]["can_manage"] is True
    assert rights["reader"]["decision_domain_ids"] == []
    assert rights["reader"]["items"][0]["can_manage"] is False
    assert rights["admin"]["decision_domain_ids"] is None
    assert rights["owner_agent"]["decision_domain_ids"] == []
    assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens["reader"])).status_code == 200
    assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens["outsider"])).status_code == 404
    listed = client.get(BASE, headers=_h(tokens["outsider"])).json()
    assert listed["items"] == []
    nulled = client.patch(f"{BASE}/{decision['id']}", json={"title": None}, headers=_h(tokens["owner"]))
    assert nulled.status_code == 422
    assert _record(client, tokens["owner"], finance, title="   ").status_code == 422
    for reader in ("reader", "head_agent"):
        seen = client.get(BASE, headers=_h(tokens[reader])).json()
        assert [i["id"] for i in seen["items"]] == [decision["id"]]
    searched = client.get(BASE, params={"q": "economy  FLIGHTS"}, headers=_h(tokens["reader"])).json()
    assert [i["id"] for i in searched["items"]] == [decision["id"]]
    from src.repositories import memory_domains_repo

    memory_domains_repo().delete(finance)
    for reader in ("reader", "head_agent", "admin_agent"):
        assert client.get(BASE, headers=_h(tokens[reader])).json()["items"] == []
        assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens[reader])).status_code == 404
    for keeper in ("owner", "admin"):
        assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens[keeper])).status_code == 200
        kept = client.get(BASE, headers=_h(tokens[keeper])).json()
        assert [i["id"] for i in kept["items"]] == [decision["id"]]
    gone = _record(client, tokens["owner"], finance)
    assert gone.status_code == 422
    assert gone.json()["detail"]["code"] == "unknown_domain"


def test_curators_and_agents_cannot_record(env):
    client, tokens, finance = env
    curator = _record(client, tokens["curator"], finance)
    assert curator.status_code == 403
    domain_detail = curator.json()["detail"]
    domainless = _record(client, tokens["owner"], None)
    assert domainless.status_code == 403
    organization_detail = domainless.json()["detail"]
    for detail in (domain_detail, organization_detail):
        assert detail["code"] == "decision_rights_required"
        assert detail["message"].strip()
        assert detail["hint"].strip()
    assert domain_detail["hint"] != organization_detail["hint"]
    assert _record(client, tokens["owner_agent"], finance).status_code == 403
    probe = _record(client, tokens["curator"], "no-such-domain")
    assert probe.status_code == 403
    assert probe.json()["detail"] == domain_detail
    unknown = _record(client, tokens["admin"], "no-such-domain")
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["code"] == "unknown_domain"


def test_a_decision_recorded_for_someone_else_binds_only_after_they_confirm(env):
    client, tokens, finance = env
    pending = _record(client, tokens["owner"], finance, decided_by_user_id="head1").json()
    assert pending["status"] == "pending"
    assert pending["binding"] is False
    assert client.get(f"{BASE}/{pending['id']}", headers=_h(tokens["reader"])).status_code == 404
    active = _record(client, tokens["owner"], finance, title="Expense policy").json()
    for agent in ("head_agent", "head_connector", "admin_agent"):
        seen = client.get(BASE, params={"status": "all"}, headers=_h(tokens[agent]))
        assert seen.status_code == 200
        assert [i["id"] for i in seen.json()["items"]] == [active["id"]]
        assert client.get(f"{BASE}/{pending['id']}", headers=_h(tokens[agent])).status_code == 404
    from src.repositories import audit_repo

    browsed, _ = audit_repo().query(action="decision.browse", user_id="head1")
    assert browsed
    reworded = client.patch(f"{BASE}/{pending['id']}", json={"title": "Business class"}, headers=_h(tokens["owner"]))
    assert reworded.status_code == 409
    assert reworded.json()["detail"]["code"] == "not_active"
    recorder_try = client.post(f"{BASE}/{pending['id']}/confirmation", headers=_h(tokens["owner"]))
    assert recorder_try.status_code == 403
    assert recorder_try.json()["detail"]["code"] == "not_the_decider"
    admin_try = client.post(f"{BASE}/{pending['id']}/confirmation", headers=_h(tokens["admin"]))
    assert admin_try.status_code == 403
    assert admin_try.json()["detail"]["code"] == "not_the_decider"
    confirmed = client.post(f"{BASE}/{pending['id']}/confirmation", headers=_h(tokens["head"]))
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "active"
    assert confirmed.json()["title"] == "Travel policy"
    assert client.get(f"{BASE}/{pending['id']}", headers=_h(tokens["reader"])).status_code == 200


def test_a_named_decider_without_rights_is_refused(env):
    client, tokens, finance = env
    refused = _record(client, tokens["owner"], finance, decided_by_user_id="reader1")
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "decider_lacks_decision_rights"
    from app.auth.jwt import create_access_token
    from src.repositories import (
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    hr = memory_domains_repo().create(
        name="HR", slug="hr", description=None, icon=None, color=None, created_by="admin1"
    )
    hr_deciders = user_groups_repo().create(name="HR deciders", created_by="admin1")["id"]
    users_repo().create(id="hrhead1", email="hrhead@example.com", name="Head of HR")
    for uid in ("owner1", "hrhead1"):
        user_group_members_repo().add_member(uid, hr_deciders, source="admin", added_by="admin1")
    resource_grants_repo().create(hr_deciders, "decision_domain", hr, assigned_by="admin1")
    resource_grants_repo().create(hr_deciders, "memory_domain", hr, assigned_by="admin1")
    original = _record(client, tokens["owner"], finance).json()
    move = {
        "title": "Travel policy",
        "statement": "HR owns travel.",
        "domain_id": hr,
        "decided_by_user_id": "hrhead1",
    }
    unconfirmable = client.post(f"{BASE}/{original['id']}/supersession", json=move, headers=_h(tokens["owner"]))
    assert unconfirmable.status_code == 422
    assert unconfirmable.json()["detail"]["code"] == "decider_lacks_decision_rights"
    finance_deciders = user_groups_repo().create(name="Finance deciders too", created_by="admin1")["id"]
    resource_grants_repo().create(finance_deciders, "decision_domain", finance, assigned_by="admin1")
    user_group_members_repo().add_member("hrhead1", finance_deciders, source="admin", added_by="admin1")
    moved = client.post(f"{BASE}/{original['id']}/supersession", json=move, headers=_h(tokens["owner"])).json()
    assert moved["status"] == "pending"
    user_group_members_repo().remove_member("hrhead1", finance_deciders)
    hr_head = create_access_token("hrhead1", "hrhead@example.com")
    assert client.get(f"{BASE}/{moved['id']}", headers=_h(hr_head)).json()["can_confirm"] is False
    across = client.post(f"{BASE}/{moved['id']}/confirmation", headers=_h(hr_head))
    assert across.status_code == 403
    assert across.json()["detail"]["code"] == "decision_rights_required"
    assert client.get(f"{BASE}/{original['id']}", headers=_h(tokens["owner"])).json()["status"] == "active"


def test_retiring_a_decision_rejects_its_pending_successor(env):
    client, tokens, finance = env
    original = _record(client, tokens["owner"], finance).json()
    successor = client.post(
        f"{BASE}/{original['id']}/supersession",
        json={
            "title": "Travel policy",
            "statement": "Economy for all flights.",
            "domain_id": finance,
            "decided_by_user_id": "head1",
        },
        headers=_h(tokens["owner"]),
    ).json()
    assert successor["status"] == "pending"
    retired = client.post(
        f"{BASE}/{original['id']}/retirement",
        json={"reason": "No travel policy any more."},
        headers=_h(tokens["owner"]),
    )
    assert retired.status_code == 200
    late = client.post(f"{BASE}/{successor['id']}/confirmation", headers=_h(tokens["head"]))
    assert late.status_code == 409
    after = client.get(f"{BASE}/{successor['id']}", headers=_h(tokens["head"])).json()
    assert after["status"] == "rejected"
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import audit_repo

    raced = _record(client, tokens["owner"], finance, title="Per diem").json()
    racing = client.post(
        f"{BASE}/{raced['id']}/supersession",
        json={"title": "Per diem", "statement": "No per diem.", "decided_by_user_id": "head1"},
        headers=_h(tokens["owner"]),
    ).json()
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE company_decisions SET status = 'retired' WHERE id = :id"), {"id": raced["id"]})
    refused = client.post(f"{BASE}/{racing['id']}/confirmation", headers=_h(tokens["head"]))
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "predecessor_not_active"
    trail, _ = audit_repo().query(action="decision.reject", resource=f"decision:{racing['id']}")
    assert [(r["user_id"], r["params"]["auto"], r["params"]["reason"]) for r in trail] == [
        ("head1", True, "predecessor_not_active")
    ]


def test_superseding_by_the_decider_replaces_the_old_decision_at_once(env):
    client, tokens, finance = env
    original = _record(client, tokens["owner"], finance).json()
    replacement = client.post(
        f"{BASE}/{original['id']}/supersession",
        json={"title": "Travel policy", "statement": "Economy for all flights.", "domain_id": finance},
        headers=_h(tokens["owner"]),
    )
    assert replacement.status_code == 201
    assert replacement.json()["status"] == "active"
    old = client.get(f"{BASE}/{original['id']}", headers=_h(tokens["owner"])).json()
    assert old["status"] == "superseded"
    assert client.get(f"{BASE}/{original['id']}", headers=_h(tokens["reader"])).status_code == 404
    assert client.get(f"{BASE}/{replacement.json()['id']}", headers=_h(tokens["reader"])).json()["supersedes"] is None
    assert client.get(f"{BASE}/{replacement.json()['id']}", headers=_h(tokens["owner"])).json()["supersedes"] == {
        "id": original["id"],
        "title": "Travel policy",
    }
    listed = client.get(BASE, headers=_h(tokens["owner"])).json()["items"]
    assert [i["supersedes"] for i in listed] == [{"id": original["id"], "title": "Travel policy"}]


def test_bundle_carries_only_active_decisions_in_the_callers_audience(env):
    client, tokens, finance = env
    active = _record(client, tokens["owner"], finance).json()
    _record(client, tokens["owner"], finance, title="Pending policy", decided_by_user_id="head1")
    retired = _record(client, tokens["owner"], finance, title="Old policy").json()
    client.post(f"{BASE}/{retired['id']}/retirement", json={"reason": "Gone."}, headers=_h(tokens["owner"]))
    bundle = client.get(f"{BASE}/bundle", headers=_h(tokens["reader"]))
    assert bundle.status_code == 200
    body = bundle.json()
    assert [d["id"] for d in body["decisions"]] == [active["id"]]
    entry = body["decisions"][0]
    assert entry["statement"] == "Economy class for flights under 6 hours."
    assert entry["domain"] == "Finance"
    assert entry["decided_by_name"]
    assert body["index"] == [] and body["unlisted"] == 0
    assert body["budget_tokens"] > 0
    outsider = client.get(f"{BASE}/bundle", headers=_h(tokens["outsider"])).json()
    assert outsider["decisions"] == [] and outsider["index"] == [] and outsider["unlisted"] == 0


def test_bundle_is_404_while_the_switch_is_off(env, monkeypatch):
    client, tokens, _ = env
    _enable(monkeypatch, enabled=False)
    refused = client.get(f"{BASE}/bundle", headers=_h(tokens["reader"]))
    assert refused.status_code == 404
    assert refused.json()["detail"]["code"] == "feature_disabled"


def _decision_hits(client, token, query="economy flights"):
    body = client.get("/api/knowledge/search", params={"q": query}, headers=_h(token)).json()
    return [hit for hit in body["results"] if hit["type"] == "decision"]


def test_knowledge_search_returns_active_decisions_only_as_decision_hits(env):
    from datetime import UTC, datetime, timedelta

    from src.repositories import company_decision_usage_repo

    client, tokens, finance = env
    active = _record(client, tokens["owner"], finance).json()
    _record(
        client,
        tokens["owner"],
        finance,
        title="Pending economy flights",
        statement="Economy flights need a manager.",
        decided_by_user_id="head1",
    )
    since = datetime.now(UTC) - timedelta(days=1)

    assert _decision_hits(client, tokens["outsider"]) == []
    assert company_decision_usage_repo().retrieved_counts([active["id"]], since=since) == {}

    hits = _decision_hits(client, tokens["reader"])
    assert [hit["id"] for hit in hits] == [active["id"]]
    assert hits[0]["status"] == "active"
    assert hits[0]["domain"] == "Finance"
    assert hits[0]["open"] == {"path": f"/decisions/{active['id']}"}
    assert company_decision_usage_repo().retrieved_counts([active["id"]], since=since) == {active["id"]: 1}


def test_a_decision_past_the_first_page_still_reaches_search(env, monkeypatch):
    from src.company_decisions import delivery

    client, tokens, finance = env
    oldest = _record(client, tokens["owner"], finance, title="Rail travel", statement="Take the train under 4 hours.")
    for n in range(2):
        _record(client, tokens["owner"], finance, title=f"Policy {n}", statement=f"Rule number {n}.")
    monkeypatch.setattr(delivery, "PAGE_SIZE", 2)
    hits = _decision_hits(client, tokens["reader"], query="train")
    assert [hit["id"] for hit in hits] == [oldest.json()["id"]]


def test_deleting_a_user_erases_their_decision_usage_outside_any_thread(env):
    from datetime import UTC, datetime, timedelta

    from src.repositories import company_decision_usage_repo
    from src.session_purge import purge_user

    client, tokens, finance = env
    decision = _record(client, tokens["owner"], finance).json()
    client.get(f"{BASE}/{decision['id']}", headers=_h(tokens["reader"]))
    since = datetime.now(UTC) - timedelta(days=1)
    assert company_decision_usage_repo().retrieved_counts([decision["id"]], since=since) == {decision["id"]: 1}
    purge_user("reader1", "reader@example.com", [])
    assert company_decision_usage_repo().retrieved_counts([decision["id"]], since=since) == {}
