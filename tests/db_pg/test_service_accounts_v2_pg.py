from __future__ import annotations

import yaml

from ._parity_sweep_util import build_seeded_client


def _switch(tmp_path, on: bool) -> None:
    from app import instance_config

    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump({"features": {"service_accounts_v2": on}}))
    instance_config._instance_config = None


def _client(tmp_path, monkeypatch, pg_engine, *, on: bool = True):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _switch(tmp_path, on)
    return client, {"Authorization": f"Bearer {admin_token}"}


def _create(client, headers, slug: str, **fields):
    return client.post("/api/admin/service-accounts", json={"name": slug, "slug": slug, **fields}, headers=headers)


def _group_holding_transcript_access(name: str) -> dict:
    from src.repositories import resource_grants_repo, user_groups_repo

    group = user_groups_repo().create(name=name, created_by="test")
    resource_grants_repo().create(
        group_id=group["id"],
        resource_type="transcript_access",
        resource_id="transcript_access",
        assigned_by="test",
    )
    return group


def test_create_gives_the_account_its_own_group_and_an_owner(tmp_path, monkeypatch, pg_engine):
    from src.repositories import user_group_members_repo, user_groups_repo

    client, admin = _client(tmp_path, monkeypatch, pg_engine)

    r = _create(client, admin, "sync-hr", purpose="nightly org chart")
    assert r.status_code == 201, r.text
    account = r.json()
    group = user_groups_repo().get_by_name("svc:sync-hr")
    assert account["group_id"] == group["id"]
    members = user_group_members_repo().list_members_for_group(group["id"])
    assert [(m["id"], m["source"]) for m in members] == [(account["id"], "admin")]
    assert (account["owner_group_name"], account["purpose"]) == ("Admin", "nightly org chart")

    user_groups_repo().create(name="svc:taken", created_by="test")
    r = _create(client, admin, "taken")
    assert (r.status_code, r.json()["detail"]["error"]) == (409, "group_name_taken"), r.text
    r = _create(client, admin, "taken", create_group=False)
    assert (r.status_code, r.json()["group_id"]) == (201, None), r.text

    r = _create(client, admin, "no-owner", owner_group_id="no-such-group")
    assert (r.status_code, r.json()["detail"]["error"]) == (404, "group_not_found"), r.text
    everyone = user_groups_repo().get_by_name("Everyone")
    r = _create(client, admin, "everyone-owned", owner_group_id=everyone["id"])
    assert (r.status_code, r.json()["detail"]["error"]) == (422, "owner_group_invalid"), r.text


def test_the_account_cannot_join_a_group_holding_transcript_access(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    account = _create(client, admin, "sync-crm").json()
    group = _group_holding_transcript_access("Compliance")

    r = client.post(f"/api/admin/groups/{group['id']}/members", json={"email": account["email"]}, headers=admin)

    assert r.status_code == 409, r.text
    body = r.json()
    assert (body["error"], body["resource_type"], body["user_id"]) == (
        "service_account_right_forbidden",
        "transcript_access",
        account["id"],
    )


def test_transcript_access_cannot_be_granted_to_its_group(tmp_path, monkeypatch, pg_engine, super_admin_on):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    super_admin_on(["admin@test.com"])
    account = _create(client, admin, "sync-erp").json()

    r = client.post(
        "/api/admin/grants",
        json={
            "group_id": account["group_id"],
            "resource_type": "transcript_access",
            "resource_id": "transcript_access",
        },
        headers=admin,
    )

    assert r.status_code == 409, r.text
    assert (r.json()["error"], r.json()["group_id"]) == ("service_account_right_forbidden", account["group_id"])


def test_detail_answers_owner_groups_rights_and_tokens(tmp_path, monkeypatch, pg_engine):
    from src.repositories import data_packages_repo

    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    team = client.post("/api/admin/groups", json={"name": "Data team"}, headers=admin).json()
    account = _create(client, admin, "sync-dw", purpose="warehouse load", owner_group_id=team["id"]).json()
    package_id = data_packages_repo().create(
        name="Finance", slug="finance", description=None, icon=None, color=None, created_by="admin1"
    )
    granted = client.post(
        "/api/admin/grants",
        json={"group_id": account["group_id"], "resource_type": "data_package", "resource_id": package_id},
        headers=admin,
    )
    assert granted.status_code == 201, granted.text
    minted = client.post(
        f"/api/admin/service-accounts/{account['id']}/tokens", json={"name": "ci", "expires_in_days": 30}, headers=admin
    ).json()

    r = client.get(f"/api/admin/service-accounts/{account['id']}", headers=admin)

    assert r.status_code == 200, r.text
    detail = r.json()
    assert (detail["owner_group_id"], detail["owner_group_name"], detail["purpose"]) == (
        team["id"],
        "Data team",
        "warehouse load",
    )
    assert [(g["name"], g["is_own_group"]) for g in detail["groups"]] == [("svc:sync-dw", True)]
    assert [(x["resource_type"], x["resource_id"], x["display_name"]) for x in detail["rights"]] == [
        ("data_package", package_id, "Finance")
    ]
    assert [(t["id"], t["name"], t["scope"], t["scopes"], t["revoked_at"]) for t in detail["tokens"]] == [
        (minted["id"], "ci", "general", [], None)
    ]
    assert detail["tokens"][0]["expires_at"]

    r = client.patch(
        f"/api/admin/service-accounts/{account['id']}", json={"purpose": "  nightly load  "}, headers=admin
    )
    assert (r.status_code, r.json()["purpose"], r.json()["owner_group_name"]) == (200, "nightly load", "Data team")
    assert client.delete(f"/api/admin/groups/{team['id']}", headers=admin).status_code == 204
    assert client.get(f"/api/admin/service-accounts/{account['id']}", headers=admin).json()["owner_group_id"] is None


def test_switched_off_keeps_todays_behaviour(tmp_path, monkeypatch, pg_engine):
    from src.repositories import user_groups_repo

    client, admin = _client(tmp_path, monkeypatch, pg_engine, on=False)

    r = _create(client, admin, "legacy-bot", purpose="x")
    assert (r.status_code, r.json()["detail"]["error"]) == (409, "service_accounts_v2_disabled"), r.text
    r = _create(client, admin, "legacy-bot")
    assert (r.status_code, r.json()["group_id"]) == (201, None), r.text
    account = r.json()
    assert user_groups_repo().get_by_name("svc:legacy-bot") is None

    group = _group_holding_transcript_access("Compliance")
    joined = client.post(f"/api/admin/groups/{group['id']}/members", json={"email": account["email"]}, headers=admin)
    assert joined.status_code == 201, joined.text

    r = client.get(f"/api/admin/service-accounts/{account['id']}", headers=admin)
    assert (r.status_code, r.json()["detail"]["error"]) == (409, "service_accounts_v2_disabled"), r.text
    r = client.patch(f"/api/admin/service-accounts/{account['id']}", json={"purpose": "x"}, headers=admin)
    assert (r.status_code, r.json()["detail"]["error"]) == (409, "service_accounts_v2_disabled"), r.text
