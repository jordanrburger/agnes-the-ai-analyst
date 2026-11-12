from __future__ import annotations

import pytest
import yaml

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("data_app_collaborators is PG-only")

    from app import instance_config

    state_dir = seeded_app_both["data_dir"] / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
    instance_config._instance_config = None

    from src.repositories import data_apps_repo, user_group_members_repo, user_groups_repo, users_repo

    for uid in ("owner1", "collab1", "groupie1", "viewer1", "stranger1"):
        users_repo().create(id=uid, email=f"{uid}@test.local", name=uid)
    collab_group = user_groups_repo().create(name="editors", created_by="admin1")
    viewer_group = user_groups_repo().create(name="readers", created_by="admin1")
    user_group_members_repo().add_member("groupie1", collab_group["id"], source="admin", added_by="admin1")
    user_group_members_repo().add_member("viewer1", viewer_group["id"], source="admin", added_by="admin1")
    user_group_members_repo().add_member("owner1", viewer_group["id"], source="admin", added_by="admin1")
    data_apps_repo().create(slug="cms", name="CMS", owner_user_id="owner1")
    tokens = {
        uid: create_access_token(uid, f"{uid}@test.local")
        for uid in ("owner1", "collab1", "groupie1", "viewer1", "stranger1")
    }
    tokens["admin"] = seeded_app_both["admin_token"]
    client = seeded_app_both["client"]
    client.put(
        "/api/sharing/data_app/cms",
        json={"group_ids": [viewer_group["id"]], "confirm_broad_share": True},
        headers=_auth(tokens["owner1"]),
    )
    resp = client.put(
        "/api/data-apps/cms/collaborators",
        json={
            "principals": [{"type": "user", "id": "collab1@test.local"}, {"type": "group", "id": "editors"}],
            "confirm_owner_data_access": True,
        },
        headers=_auth(tokens["owner1"]),
    )
    assert resp.status_code == 200, resp.text
    return {"client": client, "tokens": tokens, "viewer_group": viewer_group, "collab_group": collab_group}


_EDITORS = ("owner1", "admin", "collab1", "groupie1")


def test_edit_matrix(env):
    client, tokens = env["client"], env["tokens"]
    for who in ("owner1", "admin", "collab1", "groupie1", "viewer1", "stranger1"):
        resp = client.patch("/api/data-apps/cms", json={"description": f"by {who}"}, headers=_auth(tokens[who]))
        if who in _EDITORS:
            assert resp.status_code == 200, (who, resp.text)
        else:
            assert resp.status_code == 403, (who, resp.text)
        stop = client.post("/api/data-apps/cms/stop", headers=_auth(tokens[who]))
        assert (stop.status_code == 200) == (who in _EDITORS), (who, stop.text)
        secrets = client.get("/api/data-apps/cms/secrets", headers=_auth(tokens[who]))
        assert (secrets.status_code == 200) == (who in _EDITORS), (who, secrets.text)


def test_collaborator_can_share_and_manage_collaborators_but_not_delete(env):
    client, tokens = env["client"], env["tokens"]
    for who in ("collab1", "groupie1"):
        assert client.delete("/api/data-apps/cms", headers=_auth(tokens[who])).status_code == 403
        share = client.put("/api/sharing/data_app/cms", json={"group_ids": []}, headers=_auth(tokens[who]))
        assert share.status_code == 200
        current = client.get("/api/data-apps/cms/collaborators", headers=_auth(tokens[who]))
        assert current.status_code == 200
        principals = [{"type": row["type"], "id": row["id"]} for row in current.json()["collaborators"]]
        assert (
            client.put(
                "/api/data-apps/cms/collaborators",
                json={"principals": principals, "confirm_owner_data_access": True},
                headers=_auth(tokens[who]),
            ).status_code
            == 200
        )
    for who in ("viewer1", "stranger1"):
        assert client.get("/api/data-apps/cms/collaborators", headers=_auth(tokens[who])).status_code == 403
        assert (
            client.put(
                "/api/data-apps/cms/collaborators", json={"principals": []}, headers=_auth(tokens[who])
            ).status_code
            == 403
        )
        assert (
            client.put("/api/sharing/data_app/cms", json={"group_ids": []}, headers=_auth(tokens[who])).status_code
            == 404
        )


def test_roles_are_reported(env):
    client, tokens = env["client"], env["tokens"]
    expected = {"owner1": "owner", "admin": "admin", "collab1": "collaborator", "groupie1": "collaborator"}
    for who, role in expected.items():
        body = client.get("/api/data-apps/cms", headers=_auth(tokens[who])).json()
        assert body["my_role"] == role and body["can_edit"] is True
    body = client.get("/api/data-apps/cms", headers=_auth(tokens["viewer1"])).json()
    assert body["my_role"] == "viewer" and body["can_edit"] is False
    assert client.get("/api/data-apps/cms", headers=_auth(tokens["stranger1"])).status_code == 403
    listed = client.get("/api/data-apps", headers=_auth(tokens["groupie1"])).json()
    assert [(a["slug"], a["my_role"]) for a in listed] == [("cms", "collaborator")]


def test_owner_mode_needs_confirmation_and_records_it(env):
    client, tokens = env["client"], env["tokens"]
    body = {"principals": [{"type": "user", "id": "stranger1@test.local"}]}
    refused = client.put("/api/data-apps/cms/collaborators", json=body, headers=_auth(tokens["owner1"]))
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"] == "collaborator_needs_confirmation"

    from src.repositories import audit_repo

    ok = client.put(
        "/api/data-apps/cms/collaborators",
        json={**body, "confirm_owner_data_access": True},
        headers=_auth(tokens["owner1"]),
    )
    assert ok.status_code == 200
    rows, _ = audit_repo().query(action="data_app.collaborator_add", limit=10)
    assert any(r["params"].get("confirm_owner_data_access") is True for r in rows)


def test_a_collaborator_cannot_change_the_data_identity(env):
    client, tokens = env["client"], env["tokens"]

    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    authors = user_groups_repo().create(name="App authors", description="test")
    for uid in ("owner1", "collab1", "groupie1"):
        user_group_members_repo().add_member(uid, authors["id"], source="system_seed")
    resource_grants_repo().create(authors["id"], "data_app_authoring", "data_app_authoring")

    def patch(who: str, identity: str):
        return client.patch("/api/data-apps/cms", json={"data_identity": identity}, headers=_auth(tokens[who]))

    assert patch("owner1", "viewer").status_code == 200
    for who in ("collab1", "groupie1"):
        refused = patch(who, "owner")
        assert refused.status_code == 403, (who, refused.text)
        assert refused.json()["detail"]["error"] == "collaborator_cannot_change_data_identity"
    assert patch("owner1", "owner").status_code == 200
    for who in ("collab1", "groupie1"):
        refused = patch(who, "viewer")
        assert refused.status_code == 403, (who, refused.text)
        assert refused.json()["detail"]["error"] == "collaborator_cannot_change_data_identity"


@pytest.mark.parametrize(
    ("principal", "code"),
    [
        ({"type": "user", "id": "nobody@test.local"}, "unknown_user"),
        ({"type": "user", "id": "owner1@test.local"}, "owner_cannot_collaborate"),
        ({"type": "group", "id": "Everyone"}, "group_not_allowed"),
        ({"type": "group", "id": "ghosts"}, "unknown_group"),
    ],
)
def test_refused_principals(env, principal, code):
    resp = env["client"].put(
        "/api/data-apps/cms/collaborators",
        json={"principals": [principal], "confirm_owner_data_access": True},
        headers=_auth(env["tokens"]["owner1"]),
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == code


def test_service_account_is_never_a_collaborator(env):
    from src.repositories import users_repo

    users_repo().create_service_account(id="svc1", email="svc1@test.local", name="svc")
    resp = env["client"].put(
        "/api/data-apps/cms/collaborators",
        json={"principals": [{"type": "user", "id": "svc1@test.local"}], "confirm_owner_data_access": True},
        headers=_auth(env["tokens"]["owner1"]),
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "unknown_user"


def test_tables_follow_collaboration_not_viewing(env):
    from app.auth.access import owned_data_app_ids
    from src.repositories import data_apps_repo

    app_id = data_apps_repo().get_by_slug("cms")["id"]
    assert app_id in owned_data_app_ids({"id": "collab1"})
    assert app_id in owned_data_app_ids({"id": "groupie1"})
    assert app_id not in owned_data_app_ids({"id": "viewer1"})
    assert app_id not in owned_data_app_ids({"id": "stranger1"})


def test_deleting_the_app_removes_its_collaborators(env):
    from src.repositories import data_app_collaborators_repo, data_apps_repo

    app_id = data_apps_repo().get_by_slug("cms")["id"]
    assert data_app_collaborators_repo().list_for_app(app_id)
    resp = env["client"].delete("/api/data-apps/cms", headers=_auth(env["tokens"]["owner1"]))
    assert resp.status_code == 204, resp.text
    assert data_app_collaborators_repo().list_for_app(app_id) == []


def test_a_collaborator_cannot_change_data_packages_in_owner_mode(env):
    client, tokens = env["client"], env["tokens"]

    from src.repositories import (
        data_apps_repo,
        data_packages_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    authors = user_groups_repo().create(name="App authors", description="test")
    user_group_members_repo().add_member("owner1", authors["id"], source="system_seed")
    resource_grants_repo().create(authors["id"], "data_app_authoring", "data_app_authoring")
    package = data_packages_repo().create(
        name="Sales", slug="sales", description=None, icon=None, color=None, created_by="admin1"
    )
    data_apps_repo().create(slug="ext", name="Ext", owner_user_id="owner1", repo_mode="external")
    client.put(
        "/api/data-apps/ext/collaborators",
        json={"principals": [{"type": "user", "id": "collab1@test.local"}], "confirm_owner_data_access": True},
        headers=_auth(tokens["owner1"]),
    )

    def patch(who: str):
        return client.patch(
            "/api/data-apps/ext",
            json={"data_package_ids": [package], "confirm_broad_share": True},
            headers=_auth(tokens[who]),
        )

    refused = patch("collab1")
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["error"] == "collaborator_cannot_change_data_packages"
    assert patch("owner1").status_code == 200
    assert (
        client.patch(
            "/api/data-apps/ext", json={"data_identity": "viewer"}, headers=_auth(tokens["owner1"])
        ).status_code
        == 200
    )
    assert (
        client.patch("/api/data-apps/ext", json={"data_package_ids": []}, headers=_auth(tokens["collab1"])).status_code
        == 200
    )


def test_a_collaborator_cannot_change_data_packages_through_a_draft_deploy(env, monkeypatch):
    import json

    from app.api.data_apps import _collaborator_blocked_from_data_packages
    from src.data_apps import tables_service
    from src.data_apps.packages import declared_package_ids_of
    from src.repositories import data_apps_repo

    repo = data_apps_repo()
    parent = repo.get_by_slug("cms")
    repo.create_draft(parent_app_id=parent["id"], slug="cms-d1", branch="draft-1", owner_user_id="owner1")
    repo.set_data_identity("cms-d1", "owner")
    draft = repo.get_by_slug("cms-d1")
    blocked = _collaborator_blocked_from_data_packages({"id": "collab1"}, draft)
    assert blocked
    assert not _collaborator_blocked_from_data_packages({"id": "owner1"}, draft)

    declared = json.dumps({"tables": {}, "data_packages": ["pkg_forbidden"]})
    monkeypatch.setattr(tables_service, "blob_size", lambda slug, ref, path: len(declared.encode()))
    monkeypatch.setattr(tables_service, "read_blob", lambda slug, ref, path, *, max_bytes: declared)
    result = tables_service.apply_tables_file(
        draft,
        "cms",
        "draft-1",
        "collab1",
        limits=tables_service.TableLimits.from_config({}),
        may_change_data_packages=not blocked,
    )
    assert result.get("data_packages_refused") == "collaborator_cannot_change_data_packages", result
    assert declared_package_ids_of(repo.get_by_slug("cms-d1")) == []
    assert declared_package_ids_of(repo.get_by_slug("cms")) == []
