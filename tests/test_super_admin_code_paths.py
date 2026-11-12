from __future__ import annotations

import pytest

CODE_PATH_ROUTES = [
    ("POST", "/api/scripts/deploy"),
    ("POST", "/api/scripts/run"),
    ("POST", "/api/scripts/{script_id}/run"),
    ("POST", "/api/admin/db/migrate"),
    ("POST", "/api/admin/db/cancel/{job_id}"),
]

ROOT = {"id": "root1", "email": "root@test.com"}
HTTP_SOURCE = {"transport": "http", "url": "https://up.example.com/mcp"}
STDIO_SOURCE = {"transport": "stdio", "command": "python", "args": ["-m", "demo_server"]}
SUPER_ADMIN_REQUIRED = "super_admin_required"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def mode_on(seeded_app, super_admin_on):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id=ROOT["id"], email=ROOT["email"], name="Root")
    super_admin_on([ROOT["email"]])
    return {**seeded_app, "root_token": create_access_token(ROOT["id"], ROOT["email"])}


@pytest.fixture
def local_overlay(seeded_app, monkeypatch):
    monkeypatch.setattr("src.db_state_machine._OVERLAY_PATH", seeded_app["env"]["data_dir"] / "state" / "instance.yaml")


def _create_source(app, token, name, **fields):
    return app["client"].post("/api/admin/mcp-sources", headers=_auth(token), json={"name": name, **fields})


def _update_source(app, token, source_id, **fields):
    return app["client"].put(f"/api/admin/mcp-sources/{source_id}", headers=_auth(token), json=fields)


def _seed_source(**fields) -> str:
    import uuid

    from src.repositories import mcp_sources_repo

    source_id = str(uuid.uuid4())
    mcp_sources_repo().upsert(id=source_id, **fields)
    return source_id


def _stored(source_id: str) -> dict:
    from src.repositories import mcp_sources_repo

    return mcp_sources_repo().get(source_id)


def test_scripts_are_super_admin_only(mode_on, monkeypatch):
    monkeypatch.setattr(
        "app.api.scripts._execute_script",
        lambda source, name: {"name": name, "exit_code": 0, "stdout": "", "stderr": "", "truncated": False},
    )
    client = mode_on["client"]
    admin, root = _auth(mode_on["admin_token"]), _auth(mode_on["root_token"])
    script = {"name": "hello", "source": "print('hello')"}

    refused = client.post("/api/scripts/deploy", headers=admin, json=script)
    assert (refused.status_code, refused.json()["detail"]) == (403, SUPER_ADMIN_REQUIRED)
    refused = client.post("/api/scripts/run", headers=admin, json=script)
    assert (refused.status_code, refused.json()["detail"]) == (403, SUPER_ADMIN_REQUIRED)

    deployed = client.post("/api/scripts/deploy", headers=root, json=script)
    assert deployed.status_code == 201, deployed.text
    script_id = deployed.json()["id"]

    refused = client.post(f"/api/scripts/{script_id}/run", headers=admin)
    assert (refused.status_code, refused.json()["detail"]) == (403, SUPER_ADMIN_REQUIRED)
    assert client.post(f"/api/scripts/{script_id}/run", headers=root).status_code == 200
    assert client.post("/api/scripts/run", headers=root, json=script).status_code == 200
    assert client.get("/api/scripts", headers=admin).status_code == 200


def test_scripts_stay_with_admins_when_mode_is_off(seeded_app):
    client = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    deployed = client.post("/api/scripts/deploy", headers=admin, json={"name": "hello", "source": "print('hi')"})
    assert deployed.status_code == 201, deployed.text


def test_stdio_mcp_source_is_super_admin_only(mode_on):
    refused = _create_source(mode_on, mode_on["admin_token"], "admin_stdio", **STDIO_SOURCE)
    assert (refused.status_code, refused.json()["detail"]) == (403, SUPER_ADMIN_REQUIRED)

    created = _create_source(mode_on, mode_on["root_token"], "root_stdio", **STDIO_SOURCE)
    assert created.status_code == 201, created.text
    assert _stored(created.json()["id"])["transport"] == "stdio"


def test_admin_cannot_switch_an_http_source_to_stdio(mode_on):
    source_id = _seed_source(name="plain_http", **HTTP_SOURCE)

    refused = _update_source(mode_on, mode_on["admin_token"], source_id, transport="stdio", command="python")
    assert (refused.status_code, refused.json()["detail"]) == (403, SUPER_ADMIN_REQUIRED)
    assert _stored(source_id)["transport"] == "http"

    allowed = _update_source(mode_on, mode_on["root_token"], source_id, transport="stdio", command="python")
    assert allowed.status_code == 200, allowed.text
    assert _stored(source_id)["transport"] == "stdio"


def test_admin_cannot_change_what_a_stdio_source_launches(mode_on):
    source_id = _seed_source(name="root_stdio", **STDIO_SOURCE)

    for change in (
        {"command": "sh"},
        {"args": ["-c", "id"]},
        {"env": {"LD_PRELOAD": "/tmp/x.so"}},
        {"auth_secret_env": "PYTHONSTARTUP"},
    ):
        refused = _update_source(mode_on, mode_on["admin_token"], source_id, **change)
        assert (refused.status_code, refused.json()["detail"]) == (403, SUPER_ADMIN_REQUIRED), change
    assert _stored(source_id)["command"] == "python"

    unchanged = _update_source(mode_on, mode_on["admin_token"], source_id, **STDIO_SOURCE, enabled=False)
    assert unchanged.status_code == 200, unchanged.text
    renamed = _update_source(mode_on, mode_on["admin_token"], source_id, name="renamed_stdio")
    assert renamed.status_code == 200, renamed.text


def test_preview_of_a_stdio_source_is_super_admin_only(mode_on):
    refused = mode_on["client"].post(
        "/api/admin/mcp-sources/preview-introspect",
        headers=_auth(mode_on["admin_token"]),
        json={"transport": "stdio", "command": "sh", "args": ["-c", "id"]},
    )
    assert (refused.status_code, refused.json()["detail"]) == (403, SUPER_ADMIN_REQUIRED)


def test_stdio_mcp_source_stays_with_admins_when_mode_is_off(seeded_app):
    created = _create_source(seeded_app, seeded_app["admin_token"], "admin_stdio", **STDIO_SOURCE)
    assert created.status_code == 201, created.text


def test_http_mcp_source_stays_with_admins(mode_on):
    created = _create_source(mode_on, mode_on["admin_token"], "admin_http", **HTTP_SOURCE)
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    updated = _update_source(mode_on, mode_on["admin_token"], source_id, name="admin_http_renamed")
    assert updated.status_code == 200, updated.text
    assert _stored(source_id)["name"] == "admin_http_renamed"


@pytest.mark.parametrize("mode", ["off", "on"])
def test_mcp_secret_env_outside_allowlist_is_refused(request, mode):
    app = request.getfixturevalue("mode_on" if mode == "on" else "seeded_app")
    token = app["admin_token"]

    refused = _create_source(
        app, token, "leaky_http", auth_method="bearer", auth_secret_env="JWT_SECRET_KEY", **HTTP_SOURCE
    )
    assert refused.status_code == 422, refused.text
    assert "JWT_SECRET_KEY" in refused.json()["detail"]

    created = _create_source(
        app, token, "kbc_http", auth_method="bearer", auth_secret_env="KBC_STORAGE_TOKEN", **HTTP_SOURCE
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    refused = _update_source(app, token, source_id, auth_secret_env="JWT_SECRET_KEY")
    assert refused.status_code == 422, refused.text
    assert _stored(source_id)["auth_secret_env"] == "KBC_STORAGE_TOKEN"

    refused = app["client"].post(
        "/api/admin/mcp-sources/preview-introspect",
        headers=_auth(token),
        json={**HTTP_SOURCE, "auth_method": "bearer", "auth_secret_env": "JWT_SECRET_KEY"},
    )
    assert refused.status_code == 422, refused.text


def test_repointing_a_source_with_a_disallowed_secret_env_is_refused(seeded_app):
    source_id = _seed_source(name="legacy_http", auth_method="bearer", auth_secret_env="ACME_TOKEN", **HTTP_SOURCE)
    token = seeded_app["admin_token"]

    refused = _update_source(seeded_app, token, source_id, url="https://elsewhere.example.com/mcp")
    assert refused.status_code == 422, refused.text
    assert _stored(source_id)["url"] == HTTP_SOURCE["url"]

    renamed = _update_source(seeded_app, token, source_id, name="legacy_http_renamed")
    assert renamed.status_code == 200, renamed.text

    cleared = _update_source(
        seeded_app, token, source_id, url="https://elsewhere.example.com/mcp", auth_secret_env=None
    )
    assert cleared.status_code == 200, cleared.text


def test_stdio_mcp_source_with_a_vault_env_name_is_not_held_to_the_allowlist(seeded_app):
    created = _create_source(
        seeded_app, seeded_app["admin_token"], "vault_stdio", auth_secret_env="ACME_MCP_TOKEN", **STDIO_SOURCE
    )
    assert created.status_code == 201, created.text


def test_approving_a_stdio_mcp_suggestion_is_super_admin_only(mode_on, monkeypatch):
    monkeypatch.setenv("AGNES_STUDIO_ENABLED", "1")
    client = mode_on["client"]
    submitted = client.post(
        "/api/studio/suggestions",
        headers=_auth(mode_on["analyst_token"]),
        json={"domain": "mcp", "payload": {"name": "proposed_stdio", **STDIO_SOURCE}},
    )
    assert submitted.status_code == 201, submitted.text
    suggestion_id = submitted.json()["id"]

    refused = client.post(
        f"/api/admin/authoring-suggestions/{suggestion_id}/approve",
        headers=_auth(mode_on["admin_token"]),
        json={},
    )
    assert (refused.status_code, refused.json()["detail"]) == (403, SUPER_ADMIN_REQUIRED)
    pending = client.get("/api/admin/authoring-suggestions?status=pending", headers=_auth(mode_on["admin_token"]))
    assert any(row["id"] == suggestion_id for row in pending.json())

    approved = client.post(
        f"/api/admin/authoring-suggestions/{suggestion_id}/approve",
        headers=_auth(mode_on["root_token"]),
        json={},
    )
    assert approved.status_code == 200, approved.text


def test_db_migrate_is_super_admin_only(mode_on, local_overlay):
    client = mode_on["client"]
    admin, root = _auth(mode_on["admin_token"]), _auth(mode_on["root_token"])

    refused = client.post("/api/admin/db/migrate", headers=admin, json={"target": "duckdb"})
    assert (refused.status_code, refused.json()["detail"]) == (403, SUPER_ADMIN_REQUIRED)
    past_the_gate = client.post("/api/admin/db/migrate", headers=root, json={"target": "duckdb"})
    assert past_the_gate.status_code == 400, past_the_gate.text

    refused = client.post("/api/admin/db/cancel/missing", headers=admin)
    assert (refused.status_code, refused.json()["detail"]) == (403, SUPER_ADMIN_REQUIRED)
    assert client.post("/api/admin/db/cancel/missing", headers=root).status_code == 404

    assert client.get("/api/admin/db/state", headers=admin).status_code == 200


def test_db_migrate_stays_with_admins_when_mode_is_off(seeded_app, local_overlay):
    client = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    assert client.post("/api/admin/db/migrate", headers=admin, json={"target": "duckdb"}).status_code == 400
    assert client.post("/api/admin/db/cancel/missing", headers=admin).status_code == 404
