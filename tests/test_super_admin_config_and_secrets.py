from __future__ import annotations

import pytest
from fastapi.routing import APIRoute

from app.api.broker import _dependant_calls
from app.auth.jwt import create_access_token
from app.auth.super_admin import require_super_admin
from tests.helpers.process_env import restore_env_after_test

SUPER_ADMIN_CONFIG_ROUTES: list[tuple[str, str]] = [
    ("POST", "/api/admin/server-config"),
    ("POST", "/api/admin/configure"),
    ("POST", "/api/admin/server-config/connection-tests"),
    ("PUT", "/api/admin/kai/e2b-domain"),
    ("PUT", "/api/admin/artifacts/summaries"),
    ("PUT", "/api/admin/sso/config"),
    ("DELETE", "/api/admin/sso/config"),
    ("PUT", "/api/admin/group-sources/okta/config"),
    ("PUT", "/api/admin/group-sources/okta/state"),
    ("PUT", "/api/admin/group-sources/entra/config"),
    ("PUT", "/api/admin/group-sources/entra/state"),
]

SUPER_ADMIN_SECRET_ROUTES: list[tuple[str, str]] = [
    ("PUT", "/api/admin/ai/key"),
    ("DELETE", "/api/admin/ai/key"),
    ("PUT", "/api/admin/ai/providers/{name}/key"),
    ("DELETE", "/api/admin/ai/providers/{name}/key"),
    ("PUT", "/api/admin/ai/chat-gateway/key"),
    ("DELETE", "/api/admin/ai/chat-gateway/key"),
    ("POST", "/admin/chat/secrets"),
    ("DELETE", "/admin/chat/secrets/anthropic_api_key"),
    ("PUT", "/api/admin/kai/e2b-key"),
    ("DELETE", "/api/admin/kai/e2b-key"),
    ("PUT", "/api/admin/sso/client-secret"),
    ("DELETE", "/api/admin/sso/client-secret"),
    ("POST", "/api/admin/group-sources/okta/key"),
    ("PUT", "/api/admin/group-sources/entra/client-secret"),
    ("DELETE", "/api/admin/group-sources/entra/client-secret"),
    ("PUT", "/api/admin/observability/otlp-headers"),
    ("DELETE", "/api/admin/observability/otlp-headers"),
    ("PUT", "/api/admin/artifacts/usage-telemetry/headers"),
    ("DELETE", "/api/admin/artifacts/usage-telemetry/headers"),
    ("PUT", "/api/admin/product-events/auth-header"),
    ("DELETE", "/api/admin/product-events/auth-header"),
    ("PUT", "/api/admin/product-events/endpoint-secret"),
    ("DELETE", "/api/admin/product-events/endpoint-secret"),
    ("PUT", "/api/admin/slack-secrets/{name}"),
    ("DELETE", "/api/admin/slack-secrets/{name}"),
    ("PUT", "/api/admin/jira-secrets/{name}"),
    ("DELETE", "/api/admin/jira-secrets/{name}"),
    ("PUT", "/api/admin/support-secrets/{name}"),
    ("DELETE", "/api/admin/support-secrets/{name}"),
    ("PUT", "/api/admin/voice-secrets/{name}"),
    ("DELETE", "/api/admin/voice-secrets/{name}"),
    ("PUT", "/api/admin/search/api-key"),
    ("DELETE", "/api/admin/search/api-key"),
    ("PUT", "/api/admin/push-secrets/{environment}"),
    ("DELETE", "/api/admin/push-secrets/{environment}"),
    ("PUT", "/api/admin/wallet/key"),
    ("DELETE", "/api/admin/wallet/key"),
    ("PUT", "/api/admin/wallet/rpc-url"),
    ("PUT", "/api/admin/artifacts/store-credentials"),
    ("DELETE", "/api/admin/artifacts/store-credentials"),
    ("PUT", "/api/admin/data-app-files-secrets/{name}"),
    ("DELETE", "/api/admin/data-app-files-secrets/{name}"),
]

SUPER_ADMIN_TOKEN_FIELD_ROUTES: list[tuple[str, str]] = [
    ("POST", "/api/marketplaces"),
    ("PATCH", "/api/marketplaces/{marketplace_id}"),
    ("POST", "/api/admin/initial-workspace"),
]

ADMIN_CONNECTION_SECRET_ROUTES: list[tuple[str, str]] = [
    ("PUT", "/api/admin/datasource-secrets/{name}"),
    ("DELETE", "/api/admin/datasource-secrets/{name}"),
    ("PUT", "/api/admin/source-connections/{connection_id}/secret"),
    ("DELETE", "/api/admin/source-connections/{connection_id}/secret"),
    ("PUT", "/api/admin/mcp-sources/{source_id}/secret"),
    ("DELETE", "/api/admin/mcp-sources/{source_id}/secret"),
]

ADMIN_READ_ROUTES: list[str] = [
    "/api/admin/server-config",
    "/api/admin/server-config/settings",
    "/api/admin/server-config/overview",
    "/api/admin/server-config/history",
    "/api/admin/server-config/overlay",
    "/api/admin/server-config/connection-tests",
    "/api/admin/ai/key",
    "/api/admin/ai/providers/{name}/key",
    "/api/admin/ai/chat-gateway/key",
    "/api/admin/sso/config",
    "/api/admin/slack-secrets",
    "/api/admin/jira-secrets",
    "/api/admin/support-secrets",
    "/api/admin/voice-secrets",
    "/api/admin/search/api-key",
    "/api/admin/push-secrets",
    "/api/admin/wallet/secrets",
    "/api/admin/observability/otlp-headers",
    "/api/admin/artifacts/usage-telemetry/headers",
    "/api/admin/artifacts/store-credentials",
    "/api/admin/artifacts/summaries",
    "/api/admin/product-events/auth-header",
    "/api/admin/kai/e2b-key",
    "/api/admin/data-app-files-secrets",
    "/api/admin/initial-workspace",
    "/api/marketplaces",
    "/admin/chat/readiness",
]

PATH_VALUES = {
    "name": "unknown",
    "environment": "production",
    "connection_id": "unknown",
    "source_id": "unknown",
    "marketplace_id": "unknown",
}

CONFIG_ANSWERS = frozenset({422, 501})
SECRET_ANSWERS = frozenset({204, 400, 409, 422, 501})
CONNECTION_SECRET_ANSWERS = frozenset({400, 404, 422})
TOKEN_FIELD_ANSWERS = frozenset({404, 422})
READ_ANSWERS = frozenset({200, 501})

ROOT = {"id": "root1", "email": "root@test.com"}
EMPTY_BODY: dict = {}


def _auth(user_id: str, email: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user_id, email)}"}


ADMIN = _auth("admin1", "admin@test.com")


def _root() -> dict:
    from src.repositories import users_repo

    if users_repo().get_by_id(ROOT["id"]) is None:
        users_repo().create(id=ROOT["id"], email=ROOT["email"], name="Root")
    return _auth(ROOT["id"], ROOT["email"])


@pytest.fixture(autouse=True)
def _better_search_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "better_search" else real(name))


def test_search_key_routes_are_absent_while_better_search_is_off(seeded_app, monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "better_search" else real(name))
    client = seeded_app["client"]
    stored_before = _vault_names()
    for method in ("GET", "PUT", "DELETE"):
        answered = client.request(method, "/api/admin/search/api-key", json={"value": "s3cret-value"}, headers=ADMIN)
        assert answered.status_code == 404, answered.text
    assert _vault_names() == stored_before


def _url(path: str) -> str:
    return path.format(**PATH_VALUES)


SWITCH_GATED_PATHS = {
    "/api/admin/ai/providers/{name}/key": "llm_model_routing_enabled",
    "/api/admin/ai/chat-gateway/key": "chat_llm_gateway_enabled",
}


def _switch_on_for(client, path: str, headers: dict) -> None:
    flag = SWITCH_GATED_PATHS.get(path)
    if flag is None:
        return
    body = {"sections": {"features": {flag: True}}}
    assert client.post("/api/admin/server-config", json=body, headers=headers).status_code == 200


def _refused(response) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "super_admin_required"


def _state_files() -> dict[str, bytes]:
    from app.secrets import _state_dir

    root = _state_dir()
    return {path.name: path.read_bytes() for path in root.glob("instance.yaml*")} if root.exists() else {}


def _vault_names() -> list[str]:
    from src.repositories import system_secrets_repo

    return system_secrets_repo().list_names_with_prefix("")


@pytest.mark.parametrize(("method", "path"), SUPER_ADMIN_CONFIG_ROUTES)
def test_config_writes_are_super_admin_only(seeded_app, super_admin_on, method, path):
    client = seeded_app["client"]
    super_admin_on([ROOT["email"]])
    overlay_before = _state_files()
    _refused(client.request(method, _url(path), json={"sections": {"instance": {"name": "x"}}}, headers=ADMIN))
    assert _state_files() == overlay_before
    assert client.request(method, _url(path), json=EMPTY_BODY, headers=_root()).status_code in CONFIG_ANSWERS


@pytest.mark.parametrize(("method", "path"), SUPER_ADMIN_SECRET_ROUTES)
def test_system_secret_writes_are_super_admin_only(seeded_app, super_admin_on, method, path):
    client = seeded_app["client"]
    super_admin_on([ROOT["email"]])
    _switch_on_for(client, path, _root())
    stored_before = _vault_names()
    attempt = {"value": "s3cret-value", "anthropic_api_key": "sk-test", "url": "https://example.com"}
    _refused(client.request(method, _url(path), json=attempt, headers=ADMIN))
    assert _vault_names() == stored_before
    assert client.request(method, _url(path), json=EMPTY_BODY, headers=_root()).status_code in SECRET_ANSWERS


@pytest.mark.parametrize(("method", "path"), ADMIN_CONNECTION_SECRET_ROUTES)
def test_connection_secrets_stay_with_admins(seeded_app, super_admin_on, method, path):
    client = seeded_app["client"]
    super_admin_on([ROOT["email"]])
    answered = client.request(method, _url(path), json=EMPTY_BODY, headers=ADMIN)
    assert answered.status_code in CONNECTION_SECRET_ANSWERS, answered.text


@pytest.mark.parametrize("path", ADMIN_READ_ROUTES)
def test_config_reads_stay_with_admins(seeded_app, super_admin_on, path):
    client = seeded_app["client"]
    super_admin_on([ROOT["email"]])
    _switch_on_for(client, path, _root())
    response = client.get(_url(path), headers=ADMIN)
    assert response.status_code in READ_ANSWERS, response.text


@pytest.mark.parametrize(
    ("method", "path", "answers"),
    [
        *[(*route, CONFIG_ANSWERS) for route in SUPER_ADMIN_CONFIG_ROUTES],
        *[(*route, SECRET_ANSWERS) for route in SUPER_ADMIN_SECRET_ROUTES],
        *[(*route, TOKEN_FIELD_ANSWERS) for route in SUPER_ADMIN_TOKEN_FIELD_ROUTES],
    ],
)
def test_admin_keeps_every_write_while_the_mode_is_off(seeded_app, method, path, answers):
    _switch_on_for(seeded_app["client"], path, ADMIN)
    response = seeded_app["client"].request(method, _url(path), json=EMPTY_BODY, headers=ADMIN)
    assert response.status_code in answers, response.text


@pytest.mark.parametrize(("method", "path"), [*SUPER_ADMIN_CONFIG_ROUTES, *SUPER_ADMIN_SECRET_ROUTES])
def test_listed_routes_are_live_and_carry_the_gate(shared_app, method, path):
    gated = [
        route
        for route in shared_app.routes
        if isinstance(route, APIRoute) and route.path == path and method in route.methods
    ]
    assert gated, f"{method} {path} is not a live route"
    assert all(require_super_admin in _dependant_calls(route.dependant) for route in gated)


@pytest.fixture
def token_bound_marketplace(seeded_app, monkeypatch):
    from src.repositories import marketplace_registry_repo

    restore_env_after_test(
        monkeypatch, "AGNES_MARKETPLACE_BOUND_TOKEN", "AGNES_MARKETPLACE_OPEN_TOKEN", "AGNES_MARKETPLACE_FRESH_TOKEN"
    )
    monkeypatch.setattr("app.api.admin._validate_url_not_private", lambda *args, **kwargs: None)
    marketplace_registry_repo().register(
        id="bound",
        name="Bound",
        url="https://example.com/bound.git",
        branch=None,
        ref=None,
        token_env="AGNES_MARKETPLACE_BOUND_TOKEN",
        description=None,
        registered_by="admin@test.com",
        curator_name="Curator",
        curator_email="curator@example.com",
    )
    marketplace_registry_repo().register(
        id="open",
        name="Open",
        url="https://example.com/open.git",
        branch=None,
        ref=None,
        token_env=None,
        description=None,
        registered_by="admin@test.com",
        curator_name="Curator",
        curator_email="curator@example.com",
    )
    return seeded_app["client"]


def test_marketplace_token_needs_a_super_admin(token_bound_marketplace, super_admin_on):
    client = token_bound_marketplace
    super_admin_on([ROOT["email"]])
    create = {
        "name": "Fresh",
        "slug": "fresh",
        "url": "https://example.com/fresh.git",
        "curator_name": "Curator",
        "curator_email": "curator@example.com",
    }
    _refused(client.post("/api/marketplaces", json={**create, "token": "ghp_x"}, headers=ADMIN))
    for change in ({"token": "ghp_x"}, {"token": ""}):
        _refused(client.patch("/api/marketplaces/bound", json=change, headers=ADMIN))
    assert client.post("/api/marketplaces", json=create, headers=ADMIN).status_code == 201
    rotated = client.patch("/api/marketplaces/open", json={"token": "ghp_root"}, headers=_root())
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["has_token"] is True


def test_marketplace_repository_edits_stay_with_admins(token_bound_marketplace, super_admin_on):
    client = token_bound_marketplace
    super_admin_on([ROOT["email"]])
    for marketplace, change in (
        ("bound", {"name": "Renamed"}),
        ("bound", {"url": "https://example.com/bound.git"}),
        ("open", {"url": "https://example.com/moved.git"}),
    ):
        response = client.patch(f"/api/marketplaces/{marketplace}", json=change, headers=ADMIN)
        assert response.status_code == 200, response.text


def test_repointing_a_token_bound_marketplace_needs_a_super_admin(token_bound_marketplace, super_admin_on):
    client = token_bound_marketplace
    super_admin_on([ROOT["email"]])
    moved = {"url": "https://attacker.example.net/bound.git"}
    _refused(client.patch("/api/marketplaces/bound", json=moved, headers=ADMIN))
    assert client.patch("/api/marketplaces/bound", json=moved, headers=_root()).status_code == 200


@pytest.fixture
def initial_workspace_client(seeded_app, monkeypatch):
    restore_env_after_test(monkeypatch, "AGNES_INITIAL_WORKSPACE_TOKEN")
    monkeypatch.setattr("app.api.admin._validate_url_not_private", lambda *args, **kwargs: None)
    return seeded_app["client"]


def test_initial_workspace_token_needs_a_super_admin(initial_workspace_client, super_admin_on):
    client = initial_workspace_client
    super_admin_on([ROOT["email"]])
    template = {"url": "https://example.com/template.git", "branch": "main"}
    for token in ("ghp_x", ""):
        _refused(client.post("/api/admin/initial-workspace", json={**template, "token": token}, headers=ADMIN))
    assert client.post("/api/admin/initial-workspace", json=template, headers=ADMIN).status_code == 200
    assert client.get("/api/admin/initial-workspace", headers=ADMIN).json()["has_token"] is False
    stored = client.post("/api/admin/initial-workspace", json={**template, "token": "ghp_root"}, headers=_root())
    assert stored.status_code == 200, stored.text
    assert stored.json()["has_token"] is True


def test_repointing_a_token_bound_initial_workspace_needs_a_super_admin(initial_workspace_client, super_admin_on):
    client = initial_workspace_client
    super_admin_on([ROOT["email"]])
    template = {"url": "https://example.com/template.git", "branch": "main"}
    client.post("/api/admin/initial-workspace", json={**template, "token": "ghp_root"}, headers=_root())
    assert (
        client.post("/api/admin/initial-workspace", json={**template, "branch": "dev"}, headers=ADMIN).status_code
        == 200
    )
    moved = {**template, "url": "https://attacker.example.net/template.git"}
    _refused(client.post("/api/admin/initial-workspace", json=moved, headers=ADMIN))
    assert client.post("/api/admin/initial-workspace", json=moved, headers=_root()).status_code == 200


def test_admin_stores_and_rotates_tokens_while_the_mode_is_off(token_bound_marketplace, initial_workspace_client):
    client = token_bound_marketplace
    create = {
        "name": "Fresh",
        "slug": "fresh",
        "url": "https://example.com/fresh.git",
        "token": "ghp_admin",
        "curator_name": "Curator",
        "curator_email": "curator@example.com",
    }
    created = client.post("/api/marketplaces", json=create, headers=ADMIN)
    assert created.status_code == 201, created.text
    assert created.json()["has_token"] is True
    rotated = client.patch("/api/marketplaces/open", json={"token": "ghp_admin"}, headers=ADMIN)
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["has_token"] is True
    moved = client.patch("/api/marketplaces/bound", json={"url": "https://example.com/moved.git"}, headers=ADMIN)
    assert moved.status_code == 200, moved.text
    template = {"url": "https://example.com/template.git", "branch": "main"}
    stored = client.post("/api/admin/initial-workspace", json={**template, "token": "ghp_admin"}, headers=ADMIN)
    assert stored.status_code == 200, stored.text
    assert stored.json()["has_token"] is True
    repointed = {**template, "url": "https://example.com/other.git"}
    assert client.post("/api/admin/initial-workspace", json=repointed, headers=ADMIN).status_code == 200
