from __future__ import annotations

import json

import pytest

from src.auth_error_literals import AUTH_DETAIL_BY_REASON

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)

SCOPE_REFUSED = AUTH_DETAIL_BY_REASON["pat_scope_forbidden"]
DEACTIVATED = AUTH_DETAIL_BY_REASON["deactivated"]
REVOKED = AUTH_DETAIL_BY_REASON["pat_revoked"]
MAPPING = {
    "columns": [{"name": "email", "type": "VARCHAR"}, {"name": "region", "type": "VARCHAR"}],
    "primary_key": ["email"],
}


class _Runner:
    def __init__(self):
        self.up_calls: list = []

    def up(self, slug, spec, config_json):
        self.up_calls.append((slug, spec, config_json))
        return {"status": "ok"}

    def stop(self, *a, **kw):
        return {"status": "ok"}

    def status(self, *a, **kw):
        return {"container": "running", "ready": True}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    import app.api.data_apps as data_apps_api
    from app import instance_config, switches
    from app.auth.jwt import create_access_token
    from app.coordination.factory import reset_coordination_for_tests
    from src.repositories import (
        data_app_collaborators_repo,
        data_apps_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    real = switches.switch_value
    flags = {"service_accounts_v2": True, "data_app_service_identity": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    monkeypatch.setenv("AGNES_VAULT_KEY", "Z3Vlc3Mtd2hhdC10aGlzLWlzLWEtZmVybmV0LWtleS0wMDE=")
    instance_config._instance_config = None
    reset_coordination_for_tests()
    runner = _Runner()
    monkeypatch.setattr(data_apps_api, "_runner", lambda: runner)

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    authors = user_groups_repo().create(name="App authors", description="test")
    user_group_members_repo().add_member("owner1", authors["id"], source="system_seed")
    resource_grants_repo().create(
        group_id=authors["id"], resource_type="data_app_authoring", resource_id="data_app_authoring"
    )
    app_id = data_apps_repo().create(slug="sync", name="Org sync", owner_user_id="owner1")
    data_apps_repo().set_state(app_id, "running")
    data_apps_repo().create(slug="erp", name="ERP", owner_user_id="owner1")
    data_app_collaborators_repo().replace_for_app(app_id, [("user", "analyst1")], "admin1")

    client = seeded_app_both["client"]
    admin = _auth(seeded_app_both["admin_token"])
    account = client.post("/api/admin/service-accounts", json={"name": "Sync HR", "slug": "sync-hr"}, headers=admin)
    assert account.status_code == 201, account.text
    yield {
        "client": client,
        "admin": admin,
        "analyst": _auth(seeded_app_both["analyst_token"]),
        "owner": _auth(create_access_token("owner1", "owner@test.com")),
        "account": account.json(),
        "runner": runner,
        "flags": flags,
    }
    instance_config._instance_config = None


def _identity(env, headers: dict, value: str, slug: str = "sync"):
    return env["client"].patch(f"/api/data-apps/{slug}", json={"data_identity": value}, headers=headers)


def _bound_identity(env) -> str:
    return f"service_account:{env['account']['id']}"


def _app_token(env) -> dict:
    _slug, _spec, config = env["runner"].up_calls[-1]
    return _auth(config["dataApp"]["secrets"]["AGNES_TOKEN"])


def _bind(env) -> dict:
    bound = _identity(env, env["admin"], "service_account:sync-hr")
    assert bound.status_code == 200, bound.text
    return _app_token(env)


def _detail(env) -> dict:
    answered = env["client"].get(f"/api/admin/service-accounts/{env['account']['id']}", headers=env["admin"])
    assert answered.status_code == 200, answered.text
    return answered.json()


def _audit(action: str) -> list[tuple[str, dict]]:
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action=action, limit=20)
    return [(r["user_id"], json.loads(r["params"]) if isinstance(r["params"], str) else r["params"]) for r in rows]


def _service_token(slug: str = "sync") -> dict:
    from src.repositories import access_token_repo, data_apps_repo

    return access_token_repo().get_by_id(data_apps_repo().get_by_slug(slug)["service_token_id"])


def test_only_an_admin_binds_and_the_app_token_is_minted_for_the_account(env):
    client, owner, admin, account_id = env["client"], env["owner"], env["admin"], env["account"]["id"]

    env["flags"]["data_app_service_identity"] = False
    off = _identity(env, admin, "service_account:sync-hr")
    assert (off.status_code, off.json()["detail"]["error"]) == (409, "data_app_service_identity_disabled")
    assert off.json()["detail"]["setting_href"].endswith("#setting-features-data-app-service-identity")
    env["flags"]["data_app_service_identity"] = True

    refused = _identity(env, owner, "service_account:sync-hr")
    assert (refused.status_code, refused.json()["detail"]["error"]) == (403, "data_identity_admin_only")
    assert _identity(env, env["analyst"], "service_account:sync-hr").status_code == 403
    unknown = _identity(env, admin, "service_account:nobody")
    assert (unknown.status_code, unknown.json()["detail"]["error"]) == (422, "service_account_unknown")
    assert env["runner"].up_calls == []

    bound = _identity(env, admin, "service_account:sync-hr")
    assert bound.status_code == 200, bound.text
    body = bound.json()
    assert (body["data_identity"], body["service_account"]["id"], body["service_account"]["active"]) == (
        "service_account",
        account_id,
        True,
    )
    assert (body["redeploy"]["triggered"], body["redeploy"]["ok"]) == (True, True)
    _slug, spec, _config = env["runner"].up_calls[-1]
    assert spec["env"]["AGNES_DATA_IDENTITY"] == "service_account"
    token = _service_token()
    assert (token["user_id"], token["surface"]) == (account_id, "stack")
    [(actor, params)] = _audit("data_app.identity_bound")
    assert (actor, params["account_id"], params["from"], params["to"]) == (
        "admin1",
        account_id,
        "owner",
        _bound_identity(env),
    )
    assert [(a["slug"], a["state"]) for a in _detail(env)["bound_apps"]] == [("sync", "running")]
    assert client.get("/api/data-apps/sync", headers=owner).json()["service_account"]["id"] == account_id


def test_the_bound_app_token_reaches_only_its_own_app_and_the_owner_token_dies(env):
    from app.api.data_apps import redeploy_current
    from src.repositories import data_apps_repo

    client = env["client"]
    redeploy_current(data_apps_repo().get_by_slug("sync"))
    owner_era = _app_token(env)
    assert client.get("/api/data-apps/sync/tables", headers=owner_era).status_code == 200

    app = _bind(env)
    assert client.get("/api/data-apps/sync/tables", headers=owner_era).json()["detail"] == REVOKED
    assert client.put("/api/data-apps/sync/tables/mapping", json=MAPPING, headers=app).status_code == 201
    assert client.get("/api/data-apps/sync/tables", headers=app).status_code == 200
    assert client.get("/api/data-apps/erp/tables", headers=app).status_code == 403
    for refused in (
        client.get("/api/admin/service-accounts", headers=app),
        client.get("/api/data-apps/sync", headers=app),
    ):
        assert (refused.status_code, refused.json()["detail"]) == (401, SCOPE_REFUSED)

    moved = client.post(
        "/api/admin/data-apps/sync/transfer-ownership", json={"to": "analyst@test.com"}, headers=env["admin"]
    )
    assert (moved.status_code, moved.json()["redeploy_required"]) == (200, False), moved.text
    assert data_apps_repo().get_by_slug("sync")["state"] == "running"
    assert client.get("/api/data-apps/sync/tables", headers=app).status_code == 200


def test_deactivating_the_account_revokes_the_app_token_and_a_departing_owner_does_not(env):
    from app.api.data_apps import ServiceAccountUnavailableError, redeploy_current
    from src.repositories import data_apps_repo

    client, admin, account_id = env["client"], env["admin"], env["account"]["id"]
    app = _bind(env)

    assert client.post("/api/users/owner1/deactivate", headers=admin).status_code == 200
    assert client.get("/api/data-apps/sync/tables", headers=app).status_code == 200

    off = client.post(f"/api/users/{account_id}/deactivate", headers=admin)
    assert off.status_code == 200, off.text
    assert client.get("/api/data-apps/sync/tables", headers=app).json()["detail"] == DEACTIVATED
    assert _service_token()["revoked_at"] is not None
    with pytest.raises(ServiceAccountUnavailableError):
        redeploy_current(data_apps_repo().get_by_slug("sync"))

    on = client.patch(f"/api/admin/service-accounts/{account_id}", json={"active": True}, headers=admin)
    assert on.status_code == 200, on.text
    assert client.get("/api/data-apps/sync/tables", headers=app).json()["detail"] == REVOKED


def test_only_an_admin_unbinds_also_with_the_switch_off_and_the_account_token_is_revoked(env):
    client, owner, admin, account_id = env["client"], env["owner"], env["admin"], env["account"]["id"]
    app = _bind(env)
    account_token = _service_token()

    env["flags"]["data_app_service_identity"] = False
    assert client.get("/api/data-apps/sync/tables", headers=app).status_code == 200
    refused = _identity(env, owner, "viewer")
    assert (refused.status_code, refused.json()["detail"]["error"]) == (403, "data_identity_admin_only")

    unbound = _identity(env, admin, "viewer")
    assert unbound.status_code == 200, unbound.text
    assert (unbound.json()["data_identity"], unbound.json()["service_account"]) == ("viewer", None)
    assert _service_token()["user_id"] == "owner1"
    assert client.get("/api/data-apps/sync/tables", headers=app).json()["detail"] == REVOKED
    from src.repositories import access_token_repo

    assert access_token_repo().get_by_id(account_token["id"])["revoked_at"] is not None
    [(actor, params)] = _audit("data_app.identity_unbound")
    assert (actor, params["account_id"], params["to"]) == ("admin1", account_id, "viewer")
    assert _detail(env)["bound_apps"] == []
    again = _identity(env, admin, "service_account:sync-hr")
    assert (again.status_code, again.json()["detail"]["error"]) == (409, "data_app_service_identity_disabled")


def test_a_service_app_is_shared_only_by_an_admin_who_confirms(env):
    from src.repositories import user_groups_repo

    client, owner, admin = env["client"], env["owner"], env["admin"]
    authors = user_groups_repo().get_by_name("App authors")["id"]

    def share(headers: dict, group_ids: list[str], confirm: bool = False):
        body = {"group_ids": group_ids, "confirm_broad_share": confirm}
        return client.put("/api/sharing/data_app/sync", json=body, headers=headers)

    assert share(owner, [authors]).status_code == 200
    bind = {"data_identity": "service_account:sync-hr"}
    asked = client.patch("/api/data-apps/sync", json=bind, headers=admin)
    assert (asked.status_code, asked.json()["detail"]["error"]) == (409, "service_app_share_needs_confirmation")
    assert asked.json()["detail"]["group_ids"] == [authors]
    bound = client.patch("/api/data-apps/sync", json={**bind, "confirm_broad_share": True}, headers=admin)
    assert bound.status_code == 200, bound.text

    assert share(owner, []).status_code == 200
    refused = share(owner, [authors], confirm=True)
    assert (refused.status_code, refused.json()["detail"]["error"]) == (403, "service_app_share_admin_only")
    assert "Sync HR" in refused.json()["detail"]["message"]
    unconfirmed = share(admin, [authors])
    assert (unconfirmed.status_code, unconfirmed.json()["detail"]["error"]) == (
        409,
        "service_app_share_needs_confirmation",
    )
    raw_grant = {"group_id": authors, "resource_type": "data_app", "resource_id": "sync"}
    bypass = client.post("/api/admin/grants", json=raw_grant, headers=admin)
    assert (bypass.status_code, bypass.json()["detail"]["error"]) == (422, "use_service_app_sharing")
    assert share(admin, [authors], confirm=True).status_code == 200
    assert share(admin, [authors]).status_code == 200
    audited = [params for _actor, params in _audit("data_app.broad_share_confirmed")]
    assert [p.get("service_account_id") for p in audited] == [env["account"]["id"]] * 2

    listed = client.get("/api/data-apps", headers=owner).json()
    assert {app["slug"]: (app["service_account"] or {}).get("name") for app in listed} == {
        "erp": None,
        "sync": "Sync HR",
    }


def _listed(env, headers: dict, **params) -> set[str]:
    answered = env["client"].get("/api/data-apps", params=params, headers=headers)
    assert answered.status_code == 200, answered.text
    return {app["slug"] for app in answered.json()}


def test_a_service_app_is_listed_only_to_people_it_is_shared_with(env):
    from src.repositories import user_groups_repo

    client, owner, admin, analyst = env["client"], env["owner"], env["admin"], env["analyst"]
    _bind(env)

    for view in ("all", "mine", "shared"):
        assert "sync" not in _listed(env, owner, view=view)
        assert "sync" not in _listed(env, analyst, view=view)
        assert "sync" not in _listed(env, admin, view=view)
    assert _listed(env, owner) == {"erp"}
    assert "sync" in _listed(env, admin, view="instance")
    assert client.get("/api/data-apps/sync", headers=owner).status_code == 200
    assert client.get("/api/data-apps/sync", headers=analyst).status_code == 200

    authors = user_groups_repo().get_by_name("App authors")["id"]
    shared = client.put(
        "/api/sharing/data_app/sync", json={"group_ids": [authors], "confirm_broad_share": True}, headers=admin
    )
    assert shared.status_code == 200, shared.text
    assert _listed(env, owner) == {"erp", "sync"}
    assert "sync" in _listed(env, owner, view="mine")
    assert "sync" not in _listed(env, analyst)
    assert "sync" not in _listed(env, admin)

    everyone = client.put(
        "/api/sharing/data_app/sync", json={"group_ids": ["everyone"], "confirm_broad_share": True}, headers=admin
    )
    assert everyone.status_code == 200, everyone.text
    assert "sync" in _listed(env, analyst)
    assert "sync" in _listed(env, admin)


def test_an_admin_lists_every_service_app_with_its_account(env):
    client, admin = env["client"], env["admin"]
    _bind(env)

    every = client.get("/api/admin/data-apps/usage", headers=admin).json()["apps"]
    assert {a["slug"]: (a["service_account"] or {}).get("name") for a in every} == {"sync": "Sync HR", "erp": None}
    only = client.get("/api/admin/data-apps/usage", params={"service": "true"}, headers=admin).json()
    assert ([a["slug"] for a in only["apps"]], only["total"]) == (["sync"], 1)
    assert only["apps"][0]["service_account"]["id"] == env["account"]["id"]
    assert client.get("/api/admin/data-apps/usage", params={"service": "true"}, headers=env["owner"]).status_code == 403


def test_an_admin_opens_an_unshared_service_app_under_admin(env):
    client, admin, owner = env["client"], env["admin"], env["owner"]
    _bind(env)

    assert client.get("/api/data-apps/sync", headers=admin).json()["opens_in_admin"] is True
    assert "opens_in_admin" not in client.get("/api/data-apps/sync", headers=owner).json()
    assert "opens_in_admin" not in client.get("/api/data-apps/erp", headers=admin).json()
    moved = client.get("/apps/detail/sync?file=app.py", headers=admin, follow_redirects=False)
    assert (moved.status_code, moved.headers["location"]) == (302, "/admin/apps/sync?file=app.py")
    assert client.get("/apps/detail/sync", headers=owner, follow_redirects=False).status_code == 200
    assert client.get("/apps/detail/erp", headers=admin, follow_redirects=False).status_code == 200
    assert client.get("/admin/apps/sync", headers=admin, follow_redirects=False).status_code == 200
    assert client.get("/admin/apps/sync", headers=owner, follow_redirects=False).status_code == 403

    shared = client.put(
        "/api/sharing/data_app/sync", json={"group_ids": ["everyone"], "confirm_broad_share": True}, headers=admin
    )
    assert shared.status_code == 200, shared.text
    assert "opens_in_admin" not in client.get("/api/data-apps/sync", headers=admin).json()
    assert client.get("/apps/detail/sync", headers=admin, follow_redirects=False).status_code == 200


def test_a_share_and_a_bind_of_one_app_take_turns(env):
    from app.api.data_apps import audience_lease

    client, owner, admin = env["client"], env["owner"], env["admin"]
    with audience_lease("sync"):
        shared = client.put("/api/sharing/data_app/sync", json={"group_ids": []}, headers=owner)
        bound = client.patch("/api/data-apps/sync", json={"data_identity": "service_account:sync-hr"}, headers=admin)
    assert (shared.status_code, shared.json()["detail"]) == (409, "operation_in_progress")
    assert (bound.status_code, bound.json()["detail"]) == (409, "operation_in_progress")
    assert client.put("/api/sharing/data_app/sync", json={"group_ids": []}, headers=owner).status_code == 200
