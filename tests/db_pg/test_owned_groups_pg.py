from __future__ import annotations

import uuid

import yaml

from ._parity_sweep_util import build_seeded_client

TENANT = "11111111-2222-3333-4444-555555555555"
IDENTITY = f"entra_oidc:{TENANT}"


def _client(tmp_path, monkeypatch, pg_engine):
    from app import instance_config

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    overlay = {"features": {"service_accounts_v2": True, "owned_groups": True}}
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump(overlay))
    instance_config._instance_config = None
    return client, {"Authorization": f"Bearer {admin_token}"}


def _account(client, admin, slug: str) -> dict:
    r = client.post("/api/admin/service-accounts", json={"name": slug, "slug": slug}, headers=admin)
    assert r.status_code == 201, r.text
    return r.json()


def _job_token(account: dict, scopes: list[str]) -> dict:
    from app.api.tokens import CreateTokenRequest, mint_pat

    minted = mint_pat(
        account["id"], account["email"], CreateTokenRequest(name="job run", expires_in_days=1), scopes=scopes
    )
    return {"Authorization": f"Bearer {minted.token}"}


def _person(oid: str | None, provider_type: str = "entra_oidc", realm: str = TENANT) -> str:
    from src.repositories import user_external_identities_repo, users_repo

    user_id = uuid.uuid4().hex
    email = f"{user_id[:8]}@example.com"
    users_repo().create(id=user_id, email=email, name=email)
    if oid:
        user_external_identities_repo().link(
            user_id=user_id, provider_type=provider_type, tenant_id=realm, subject=oid, email_at_link=email
        )
    return user_id


def _groups_of(user_id: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return set(user_group_members_repo().list_group_names_for_user(user_id))


def test_only_a_job_token_with_the_right_reaches_own_groups_and_lookup(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    account = _account(client, admin, "group-sync")

    hand = client.post(
        f"/api/admin/service-accounts/{account['id']}/tokens",
        json={"name": "ci", "scopes": ["write:own-groups"]},
        headers=admin,
    )
    assert hand.status_code == 422 and hand.json()["detail"]["error"] == "token_scope_invalid", hand.text

    assert client.get("/api/own-groups", headers=admin).status_code == 403
    assert client.get("/api/own-groups", headers=_job_token(account, ["read:user-lookup"])).status_code == 401
    job = _job_token(account, ["write:own-groups"])
    assert client.get("/api/own-groups", headers=job).status_code == 200
    assert client.post("/api/users/lookup", json={"by": "id", "values": []}, headers=job).status_code == 401
    assert client.get("/api/admin/groups", headers=job).status_code == 401


def test_the_owner_writes_its_groups_and_nobody_else_does(tmp_path, monkeypatch, pg_engine):
    from app import instance_config

    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    account = _account(client, admin, "group-sync")
    job = _job_token(account, ["write:own-groups", "read:user-lookup"])
    alice, bob = _person("0a"), _person("0b")

    found = client.post(
        "/api/users/lookup", json={"by": "identity", "identity": IDENTITY, "values": ["0A", "0b", "ghost"]}, headers=job
    ).json()["matches"]
    assert found == {"0A": alice, "0b": bob}

    group = client.post("/api/own-groups", json={"name": "sales-eu"}, headers=job).json()
    gid = group["id"]
    human_group = client.post("/api/admin/groups", json={"name": "field-ops", "owned": True}, headers=admin)
    assert human_group.status_code == 201, human_group.text

    overview = client.get("/api/admin/access-overview", headers=admin)
    assert overview.status_code == 200, overview.text
    groups = {row["id"]: row for row in overview.json()["groups"]}
    assert groups[gid]["service_managed"] is True
    assert groups[human_group.json()["id"]]["service_managed"] is False

    overlay_file = tmp_path / "state" / "instance.yaml"
    original_overlay = overlay_file.read_text()
    overlay_file.write_text(yaml.dump({"features": {"service_accounts_v2": True, "owned_groups": False}}))
    instance_config._instance_config = None
    disabled = client.get("/api/admin/access-overview", headers=admin)
    assert disabled.status_code == 200, disabled.text
    disabled_groups = {row["id"]: row for row in disabled.json()["groups"]}
    assert disabled_groups[gid]["service_managed"] is False
    assert disabled_groups[gid]["owner_id"] == account["id"]
    overlay_file.write_text(original_overlay)
    instance_config._instance_config = None

    added = client.post(f"/api/own-groups/{gid}/members/add", json={"user_ids": [alice, bob, "nobody"]}, headers=job)
    assert added.json() == {"added": sorted([alice, bob]), "removed": [], "skipped": ["nobody"]}, added.text
    removed = client.post(f"/api/own-groups/{gid}/members/remove", json={"user_ids": [bob]}, headers=job)
    assert removed.json()["removed"] == [bob] and "sales-eu" in _groups_of(alice)

    taken = client.post("/api/own-groups", json={"name": "sales-eu"}, headers=job)
    assert taken.status_code == 409, taken.text

    other = _job_token(_account(client, admin, "other-sync"), ["write:own-groups"])
    assert client.get(f"/api/own-groups/{gid}/members", headers=other).status_code == 404
    assert client.delete(f"/api/own-groups/{gid}", headers=other).status_code == 404

    admin_add = client.post(f"/api/admin/groups/{gid}/members", json={"email": f"{bob[:8]}@example.com"}, headers=admin)
    assert admin_add.status_code == 409 and admin_add.json()["detail"]["code"] == "group_owned", admin_add.text
    confirmed = client.delete(f"/api/admin/groups/{gid}/members/{alice}?confirm_owned=true", headers=admin)
    assert confirmed.status_code == 204, confirmed.text

    from src.repositories import user_group_members_repo

    user_group_members_repo().replace_google_sync_groups(bob, [gid], added_by="system:google-sync")
    assert "sales-eu" not in _groups_of(bob)

    assert client.delete(f"/api/own-groups/{gid}", headers=job).status_code == 204
    assert client.get("/api/own-groups", headers=job).json() == []


def test_lookup_by_identity_takes_every_sso_provider(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    job = _job_token(_account(client, admin, "group-sync"), ["read:user-lookup"])
    okta = _person("00uAbC", "okta_oidc", "https://example.okta.com")
    oidc = _person("Sub-1", "generic_oidc", "https://id.example.com/realms/main")

    def lookup(identity: str, values: list[str]):
        return client.post(
            "/api/users/lookup", json={"by": "identity", "identity": identity, "values": values}, headers=job
        )

    assert lookup("okta_oidc:https://example.okta.com/", ["00uAbC", "00uabc"]).json()["matches"] == {"00uAbC": okta}
    assert lookup("generic_oidc:https://id.example.com/realms/main", ["Sub-1"]).json()["matches"] == {"Sub-1": oidc}
    assert lookup(f"entra_oidc:{TENANT.upper()}", ["00uAbC"]).json()["matches"] == {}
    for malformed in ("okta_oidc:http://example.okta.com", "entra_oidc:not-a-guid", "saml:x", "okta_oidc"):
        refused = lookup(malformed, ["00uAbC"])
        assert refused.status_code == 422 and refused.json()["detail"]["code"] == "identity_invalid", malformed


def test_deleting_the_owner_asks_first_and_takes_its_groups(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    account = _account(client, admin, "group-sync")
    job = _job_token(account, ["write:own-groups"])
    alice = _person("0a")
    gid = client.post("/api/own-groups", json={"name": "sales-eu"}, headers=job).json()["id"]
    client.post(f"/api/own-groups/{gid}/members/add", json={"user_ids": [alice]}, headers=job)

    refused = client.delete(f"/api/users/{account['id']}", headers=admin)
    assert refused.status_code == 409 and refused.json()["detail"]["group_count"] == 1, refused.text
    confirmed = client.delete(f"/api/users/{account['id']}?delete_owned_groups=true", headers=admin)
    assert confirmed.status_code == 204, confirmed.text
    assert "sales-eu" not in _groups_of(alice)
