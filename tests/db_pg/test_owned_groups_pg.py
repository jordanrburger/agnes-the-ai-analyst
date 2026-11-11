from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import yaml

from ._parity_sweep_util import build_seeded_client

TENANT = "11111111-2222-3333-4444-555555555555"
IDENTITY = f"entra_oidc:{TENANT}"


def _client(tmp_path, monkeypatch, pg_engine):
    from app import instance_config

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    overlay = {"features": {"service_accounts_v2": True, "synced_row_rules": True}}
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


def _names(account: dict) -> tuple[str, str]:
    ns = f"svc:{account['id']}:"
    return f"{ns}sales:Customer Globex", f"{ns}sales"


def _person(oid: str | None) -> str:
    from src.repositories import user_external_identities_repo, users_repo

    user_id = uuid.uuid4().hex
    email = f"{user_id[:8]}@example.com"
    users_repo().create(id=user_id, email=email, name=email)
    if oid:
        user_external_identities_repo().link(
            user_id=user_id, provider_type="entra_oidc", tenant_id=TENANT, subject=oid, email_at_link=email
        )
    return user_id


def _groups_of(user_id: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return set(user_group_members_repo().list_group_names_for_user(user_id))


def _write(client, token, phase: str, read_at: datetime, groups: list[tuple[str, list[str]]]):
    body = {
        "read_at": read_at.isoformat(),
        "identity": IDENTITY,
        "groups": [{"name": name, "members": members} for name, members in groups],
    }
    return client.post(f"/api/sync/groups/{phase}", json=body, headers=token)


def test_only_a_server_minted_sync_token_reaches_the_sync_groups(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    account = _account(client, admin, "group-sync")

    hand = client.post(
        f"/api/admin/service-accounts/{account['id']}/tokens",
        json={"name": "ci", "scopes": ["write:sync-groups"]},
        headers=admin,
    )
    assert hand.status_code == 422 and hand.json()["detail"]["error"] == "token_scope_invalid", hand.text

    assert client.get("/api/sync/groups", headers=admin).status_code == 403
    assert client.get("/api/sync/groups", headers=_job_token(account, ["read:data"])).status_code == 401
    assert client.get("/api/sync/groups", headers=_job_token(account, [])).status_code == 403

    job = _job_token(account, ["write:sync-groups"])
    assert client.get("/api/sync/groups", headers=job).status_code == 200
    assert client.get("/api/admin/groups", headers=job).status_code == 401


def test_phases_stale_writes_and_ownership(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    account = _account(client, admin, "group-sync")
    ROLE, MODEL_GROUP = _names(account)
    job = _job_token(account, ["write:sync-groups"])
    alice, bob = _person("0a"), _person("0b")
    _person(None)
    t0 = datetime.now(UTC) - timedelta(minutes=10)

    added = _write(client, job, "add-members", t0, [(ROLE, ["0A", "0b", "ghost"]), (MODEL_GROUP, ["0a", "0b"])])
    assert added.status_code == 200, added.text
    assert [(g["created"], g["added"], g["unmatched"]) for g in added.json()["groups"]] == [(True, 2, 1), (True, 2, 0)]
    assert {ROLE, MODEL_GROUP} <= _groups_of(alice)

    t1 = t0 + timedelta(minutes=5)
    removed = _write(client, job, "remove-members", t1, [(ROLE, ["0a"])])
    assert removed.json()["groups"][0]["removed"] == 1
    assert ROLE not in _groups_of(bob) and ROLE in _groups_of(alice)

    stale = _write(client, job, "add-members", t0, [(ROLE, ["0b"])])
    assert stale.status_code == 409 and stale.json()["detail"]["error"] == "stale_read_time", stale.text
    assert ROLE not in _groups_of(bob)

    deleted = client.post("/api/sync/groups/delete", json={"read_at": t1.isoformat(), "names": [ROLE]}, headers=job)
    assert deleted.json()["groups"][0]["deleted"] is True
    revived = _write(client, job, "add-members", t0, [(ROLE, ["0a"])])
    assert revived.status_code == 409 and ROLE not in _groups_of(alice)

    future = _write(client, job, "add-members", datetime.now(UTC) + timedelta(hours=1), [(ROLE, [])])
    assert future.status_code == 422 and future.json()["detail"]["error"] == "read_time_in_future"

    other = _job_token(_account(client, admin, "other-sync"), ["write:sync-groups"])
    taken = _write(client, other, "add-members", t1, [(MODEL_GROUP, ["0a"])])
    assert taken.status_code == 422, taken.text
    assert taken.json()["detail"]["error"] == "sync_group_outside_namespace", taken.text

    repeated = _write(client, job, "add-members", t1, [(MODEL_GROUP, []), (MODEL_GROUP, ["0a"])])
    assert repeated.status_code == 422 and repeated.json()["detail"]["error"] == "sync_group_name_repeated"

    ns = f"svc:{account['id']}:"
    for name, error in (
        ("entra:abc", "sync_group_outside_namespace"),
        ("Admin", "sync_group_outside_namespace"),
        (ns.upper() + "x", "sync_group_outside_namespace"),
        (ns, "sync_group_name_invalid"),
        (ns + "a\nb", "sync_group_name_invalid"),
    ):
        bad = _write(client, job, "add-members", t1, [(name, [])])
        assert bad.status_code == 422 and bad.json()["detail"]["error"] == error, name

    listed = client.get("/api/sync/groups", headers=job).json()
    assert listed["namespace"] == ns and [g["name"] for g in listed["groups"]] == [MODEL_GROUP]


def test_the_reserved_namespace_is_closed_to_admins_and_the_owner_delete_asks_first(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    account = _account(client, admin, "group-sync")
    _, MODEL_GROUP = _names(account)
    job = _job_token(account, ["write:sync-groups"])
    alice = _person("0a")
    assert _write(client, job, "add-members", datetime.now(UTC), [(MODEL_GROUP, ["0a"])]).status_code == 200
    group_id = next(g["id"] for g in client.get("/api/admin/groups", headers=admin).json() if g["name"] == MODEL_GROUP)

    created = client.post("/api/admin/groups", json={"name": "SVC:someone:x"}, headers=admin)
    assert created.status_code == 409 and created.json()["detail"]["code"] == "group_name_reserved", created.text
    plain = client.post("/api/admin/groups", json={"name": "analysts"}, headers=admin).json()
    renamed = client.patch(f"/api/admin/groups/{plain['id']}", json={"name": f"svc:{account['id']}:x"}, headers=admin)
    assert renamed.status_code == 409, renamed.text
    member = client.post(f"/api/admin/groups/{group_id}/members", json={"email": f"{alice[:8]}@example.com"}, headers=admin)
    assert member.status_code == 409 and member.json()["detail"]["code"] == "sync_managed_readonly", member.text

    refused = client.delete(f"/api/users/{account['id']}", headers=admin)
    assert refused.status_code == 409 and refused.json()["detail"]["group_count"] == 1, refused.text
    assert MODEL_GROUP in _groups_of(alice)
    confirmed = client.delete(f"/api/users/{account['id']}?delete_sync_groups=true", headers=admin)
    assert confirmed.status_code == 204, confirmed.text
    assert MODEL_GROUP not in _groups_of(alice)
