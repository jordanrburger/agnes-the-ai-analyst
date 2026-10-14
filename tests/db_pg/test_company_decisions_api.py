from __future__ import annotations

import pytest
import yaml

from tests.db_pg._parity_sweep_util import build_seeded_client

BASE = "/api/decisions"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _enable(monkeypatch) -> None:
    from app import instance_config
    from app.secrets import _state_dir

    monkeypatch.setattr(instance_config, "_instance_config", None)
    monkeypatch.setattr(instance_config, "_overlay_cache_fingerprint", None)
    path = _state_dir() / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    overlay = (yaml.safe_load(path.read_text()) if path.exists() else None) or {}
    overlay.setdefault("company_decisions", {})["enabled"] = True
    path.write_text(yaml.safe_dump(overlay))


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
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
    assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens["reader"])).status_code == 200
    assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens["outsider"])).status_code == 404
    listed = client.get(BASE, headers=_h(tokens["outsider"])).json()
    assert listed["items"] == []
    nulled = client.patch(f"{BASE}/{decision['id']}", json={"title": None}, headers=_h(tokens["owner"]))
    assert nulled.status_code == 422
    assert _record(client, tokens["owner"], finance, title="   ").status_code == 422


def test_curators_and_agents_cannot_record(env):
    client, tokens, finance = env
    curator = _record(client, tokens["curator"], finance)
    assert curator.status_code == 403
    assert curator.json()["detail"]["code"] == "decision_rights_required"
    domainless = _record(client, tokens["owner"], None)
    assert domainless.status_code == 403
    assert domainless.json()["detail"]["code"] == "decision_rights_required"
    assert _record(client, tokens["owner_agent"], finance).status_code in (401, 403)


def test_a_decision_recorded_for_someone_else_binds_only_after_they_confirm(env):
    client, tokens, finance = env
    pending = _record(client, tokens["owner"], finance, decided_by_user_id="head1").json()
    assert pending["status"] == "pending"
    assert pending["binding"] is False
    assert client.get(f"{BASE}/{pending['id']}", headers=_h(tokens["reader"])).status_code == 404
    recorder_try = client.post(f"{BASE}/{pending['id']}/confirmation", headers=_h(tokens["owner"]))
    assert recorder_try.status_code == 403
    assert recorder_try.json()["detail"]["code"] == "not_the_decider"
    admin_try = client.post(f"{BASE}/{pending['id']}/confirmation", headers=_h(tokens["admin"]))
    assert admin_try.status_code == 403
    assert admin_try.json()["detail"]["code"] == "not_the_decider"
    confirmed = client.post(f"{BASE}/{pending['id']}/confirmation", headers=_h(tokens["head"]))
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "active"
    assert client.get(f"{BASE}/{pending['id']}", headers=_h(tokens["reader"])).status_code == 200


def test_a_named_decider_without_rights_is_refused(env):
    client, tokens, finance = env
    refused = _record(client, tokens["owner"], finance, decided_by_user_id="reader1")
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "decider_lacks_decision_rights"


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
