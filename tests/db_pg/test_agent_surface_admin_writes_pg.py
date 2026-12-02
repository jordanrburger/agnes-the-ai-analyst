from __future__ import annotations

import re
from urllib.parse import urlsplit

import pytest
import sqlalchemy as sa
import yaml
from fastapi.routing import APIRoute

from tests.db_pg.test_artifact_admin_surface_pg import (
    ROUTE_PARAM,
    _admin_pat,
    _connector_token,
    _kai_engine_token,
)
from tests.db_pg.test_artifacts_api_pg import _auth

pytestmark = pytest.mark.pg_only

WRITES_A_GRANT = re.compile(
    r"/(grants|members|memberships|super-admins|transfer-ownership|reassign)\b|/share-requests/"
)
SERVICE_ID = "svc1"
ADMIN_GATES = {"require_admin", "require_super_admin", "require_admin_all_surface"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Postgres-only surfaces (A3 ratchet)")
    return {
        "client": seeded_app_both["client"],
        "owner": _auth(seeded_app_both["analyst_token"]),
        "session": _auth(seeded_app_both["admin_token"]),
    }


def _collection(slug: str, owner: str = "analyst1") -> str:
    from src.repositories import file_corpora_repo

    return file_corpora_repo().create(name=slug, slug=slug, description=None, created_by=owner)


def _corpus_file(slug: str, owner: str = "analyst1") -> str:
    from src.repositories import corpus_files_repo

    return corpus_files_repo().add(
        corpus_id=_collection(slug, owner),
        filename="a.txt",
        sha256="ab",
        file_type="txt",
        size_bytes=1,
        storage_path="x/a.txt",
    )


def _agent(slug: str, owner: str = "analyst1") -> str:
    from src.repositories import agents_repo

    agents_repo().create(id=slug, owner_user_id=owner, name=slug, slug=slug, status="ready")
    return slug


def _data_app(slug: str, owner: str = "analyst1") -> str:
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug=slug, name=slug, owner_user_id=owner)
    return slug


def _store_entity(slug: str, owner: str = "analyst1") -> str:
    from src.repositories import store_entities_repo

    store_entities_repo().create(
        id=slug,
        owner_user_id=owner,
        owner_username="owner",
        type="skill",
        name=slug,
        description="d",
        category=None,
        version="v1",
        visibility_status="pending",
    )
    return slug


def _design_system(slug: str, owner: str = "analyst1") -> str:
    from src.repositories import design_systems_repo

    return design_systems_repo().create(slug=slug, name=slug, description=None, owner_user_id=owner)["id"]


MAKERS = {
    "collection": _collection,
    "corpus_file": _corpus_file,
    "agent": _agent,
    "data_app": _data_app,
    "store_entity": _store_entity,
    "design_system": _design_system,
}


def _share_to_everyone(client, resource_type: str, resource_id: str, headers: dict):
    body = {"group_ids": ["everyone"]}
    if resource_type == "data_app":
        body["confirm_broad_share"] = True
    return client.put(f"/api/sharing/{resource_type}/{resource_id}", json=body, headers=headers)


@pytest.mark.parametrize("resource_type", sorted(MAKERS))
def test_stack_admin_cannot_share_someone_elses_item_and_a_full_session_can(env, resource_type):
    client = env["client"]
    item = MAKERS[resource_type](f"item-{resource_type.replace('_', '-')}")
    path = f"/api/sharing/{resource_type}/{item}"

    assert client.get(path, headers=_admin_pat("stack")).status_code == 404
    assert _share_to_everyone(client, resource_type, item, _admin_pat("stack")).status_code == 404
    assert _share_to_everyone(client, resource_type, item, _kai_engine_token()).status_code == 404
    assert client.get(path, headers=env["owner"]).json()["group_ids"] == []

    shared = _share_to_everyone(client, resource_type, item, env["session"])
    expected = 404 if resource_type in ("collection", "corpus_file") else 200
    assert shared.status_code == expected, shared.text


def _service_account() -> str:
    from src.repositories import users_repo

    users_repo().create_service_account(id=SERVICE_ID, email="svc@test.com", name="Service")
    return SERVICE_ID


def _service_artifact(client, session: dict) -> str:
    created = client.post("/api/artifacts", json={"markdown": "# Service\n\nbody"}, headers=session)
    assert created.status_code == 201, created.text
    artifact_id = created.json()["id"]
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET owner_user_id = :owner WHERE id = :id"),
            {"owner": _service_account(), "id": artifact_id},
        )
    return artifact_id


def test_stack_admin_keeps_sharing_a_linked_app_it_can_read(env):
    linked_app = _data_app("linked-app", owner="system")

    assert env["client"].get(f"/api/sharing/data_app/{linked_app}", headers=_admin_pat("stack")).status_code == 200


@pytest.mark.parametrize(
    "credential", [lambda: _admin_pat("stack"), _kai_engine_token], ids=["stack_pat", "kai_engine"]
)
def test_stack_credential_cannot_share_what_no_person_owns_when_it_cannot_read_it(env, credential):
    client = env["client"]
    artifact_id = _service_artifact(client, env["session"])
    collection = _collection("service-owned", owner=SERVICE_ID)
    token = credential()

    assert client.get(f"/api/artifacts/{artifact_id}", headers=token).status_code == 404
    assert _share_to_everyone(client, "artifact", artifact_id, token).status_code == 404
    assert client.get(f"/api/artifacts/{artifact_id}", headers=token).status_code == 404
    assert _share_to_everyone(client, "collection", collection, token).status_code == 404
    assert client.get(f"/api/collections/{collection}", headers=token).status_code == 403


def test_every_shareable_type_has_a_read_check():
    from app.api.sharing import _SHARE_READERS
    from app.services.library_sharing import SHAREABLE_TYPES

    assert set(_SHARE_READERS) == set(SHAREABLE_TYPES)


def test_owner_on_a_connector_keeps_sharing_their_own_item(env):
    from app.auth.jwt import create_access_token

    client = env["client"]
    item = _collection("own-item", owner="admin1")
    token = create_access_token("admin1", "admin@test.com")

    assert client.get(f"/api/sharing/collection/{item}", headers=_auth(token)).status_code == 200
    assert _share_to_everyone(client, "collection", item, _connector_token()).status_code == 200


@pytest.mark.parametrize("credential", [_connector_token, _kai_engine_token], ids=["connector", "kai_engine"])
def test_agent_token_cannot_take_ownership_of_a_private_artifact(env, credential):
    client = env["client"]
    artifact_id = client.post("/api/artifacts", json={"markdown": "# Private\n\nbody"}, headers=env["owner"]).json()[
        "id"
    ]
    token = credential()

    refused = client.post(
        f"/api/admin/artifacts/{artifact_id}/transfer-ownership",
        json={"new_owner_user_id": "admin1"},
        headers=token,
    )

    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "sandbox_credential_not_allowed"
    assert client.get(f"/api/artifacts/{artifact_id}/content", headers=token).status_code == 404


def test_stack_pat_keeps_writing_grants(env):
    from src.repositories import user_groups_repo

    group = user_groups_repo().create(name="Readers", description="t", created_by="t")
    granted = env["client"].post(
        "/api/admin/grants",
        json={"group_id": group["id"], "resource_type": "collection", "resource_id": _collection("granted")},
        headers=_admin_pat("stack"),
    )

    assert granted.status_code == 201, granted.text


def _gates(dependant, found: set[str]) -> set[str]:
    for sub in dependant.dependencies:
        found.add(getattr(sub.call, "__name__", ""))
        _gates(sub, found)
    return found


def test_every_admin_route_that_writes_a_grant_refuses_agent_tokens(env, shared_app):
    client = env["client"]
    routes = sorted(
        (method, route.path)
        for route in shared_app.routes
        if isinstance(route, APIRoute)
        and route.path.startswith("/api/")
        and WRITES_A_GRANT.search(route.path)
        and _gates(route.dependant, set()) & ADMIN_GATES
        for method in route.methods - {"GET", "HEAD", "OPTIONS"}
    )
    assert ("POST", "/api/admin/grants") in routes

    admitted = []
    for credential in (_connector_token(), _kai_engine_token()):
        for method, path in routes:
            response = client.request(method, ROUTE_PARAM.sub("1", path), json={}, headers=credential)
            if response.status_code != 403 or "sandbox_credential_not_allowed" not in response.text:
                admitted.append((method, path, response.status_code))
    assert admitted == []


def _embedded_credential(response) -> str | None:
    assert response.status_code in (200, 201), response.text
    return urlsplit(response.json()["git_clone_url"]).password


def test_admin_agent_token_gets_no_credential_for_someone_elses_app(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Postgres-only surfaces (A3 ratchet)")
    from app import instance_config
    from app.auth.jwt import verify_token
    from src.repositories import data_apps_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    state_dir = seeded_app_both["data_dir"] / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
    instance_config._instance_config = None

    authors = user_groups_repo().create(name="authors", created_by="admin1")
    resource_grants_repo().create(authors["id"], "data_app_authoring", "data_app_authoring")
    user_group_members_repo().add_member("analyst1", authors["id"], source="admin", added_by="admin1")
    data_apps_repo().create(slug="theirs", name="theirs", owner_user_id="analyst1")
    data_apps_repo().create(slug="mine", name="mine", owner_user_id="admin1")

    client = seeded_app_both["client"]
    theirs = "/api/data-apps/theirs/git-credential"
    mine = "/api/data-apps/mine/git-credential"

    for agent_token in (_connector_token(), _kai_engine_token()):
        refused = client.post(theirs, headers=agent_token)
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"]["code"] == "sandbox_credential_not_allowed"

    assert _embedded_credential(client.post(mine, headers=_connector_token())) is None
    assert _embedded_credential(client.post(mine, headers=_kai_engine_token())) is not None
    assert _embedded_credential(client.post(theirs, headers=_auth(seeded_app_both["analyst_token"]))) is not None

    for person in (_auth(seeded_app_both["admin_token"]), _admin_pat("stack")):
        issued = _embedded_credential(client.post(theirs, headers=person))
        assert verify_token(issued)["sub"] == "analyst1"

    monkeypatch.setattr("src.data_apps.git_repos.ensure_branch", lambda slug, branch, base: None)
    draft = client.post("/api/data-apps/theirs/drafts", json={"branch": "kai"}, headers=_kai_engine_token())
    assert _embedded_credential(draft) is None
