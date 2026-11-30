import pathlib
import re

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.tokens import CreateTokenRequest, mint_pat
from app.auth.pat_resolver import TELEMETRY_SCOPE, resolve_token_to_user


def _telemetry_token():
    return mint_pat(
        "analyst1",
        "analyst@test.com",
        CreateTokenRequest(name="otel", scope=TELEMETRY_SCOPE, expires_in_days=None),
        allowed_scopes={TELEMETRY_SCOPE},
    ).token


def test_a_telemetry_token_may_omit_its_expiry(seeded_app):
    assert _telemetry_token()


def test_any_other_scope_still_must_expire(seeded_app):
    with pytest.raises(HTTPException) as exc:
        mint_pat("analyst1", "analyst@test.com", CreateTokenRequest(name="x", scope="general", expires_in_days=None))
    assert exc.value.status_code == 400


@pytest.mark.parametrize("scope", [TELEMETRY_SCOPE, "data-app-preview:some-app", "unknown"])
def test_mint_pat_requires_an_explicit_allowlist_for_non_self_service_scopes(seeded_app, scope):
    from src.repositories import access_token_repo

    repo = access_token_repo()
    before = {row["id"] for row in repo.list_for_user("analyst1")}
    with pytest.raises(HTTPException) as exc:
        mint_pat("analyst1", "analyst@test.com", CreateTokenRequest(name="restricted", scope=scope))

    assert exc.value.status_code == 400
    assert {row["id"] for row in repo.list_for_user("analyst1")} == before


@pytest.mark.parametrize(
    "body",
    [
        {"name": "t", "scope": TELEMETRY_SCOPE, "expires_in_days": None},
        {"name": "t", "scope": TELEMETRY_SCOPE, "expires_in_days": 30},
        {"name": "t", "scope": TELEMETRY_SCOPE, "ttl_seconds": 3600},
        {"name": "p", "scope": "data-app-preview:some-app", "expires_in_days": 365},
        {"name": "g", "scope": "data-app-git:some-app", "expires_in_days": 365},
        {"name": "c", "scope": "cli-login", "expires_in_days": 365},
    ],
)
def test_the_general_token_route_refuses_any_scope_but_general_and_bootstrap(seeded_app, body):
    resp = seeded_app["client"].post(
        "/auth/tokens", json=body, headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    )
    assert resp.status_code == 400


def test_the_resolver_refuses_a_telemetry_token_unless_asked(seeded_app):
    token = _telemetry_token()
    user, reason = resolve_token_to_user(None, token)
    assert user is None and reason == "pat_scope_forbidden"
    user, reason = resolve_token_to_user(None, token, allow_telemetry_scope=True)
    assert user is not None and reason is None


def test_a_telemetry_token_gets_401_on_ordinary_routes(seeded_app):
    client = TestClient(seeded_app["client"].app)
    token = _telemetry_token()
    for path in ("/api/me", "/api/catalog/tables", "/api/admin/sessions/list"):
        assert client.get(path, headers={"Authorization": f"Bearer {token}"}).status_code == 401, path


def test_only_the_otlp_module_asks_for_the_telemetry_scope():
    root = pathlib.Path(__file__).resolve().parents[1]
    callers = sorted(
        str(p.relative_to(root))
        for p in [*root.glob("app/**/*.py"), *root.glob("src/**/*.py")]
        if re.search(r"allow_telemetry_scope\s*=\s*True", p.read_text())
    )
    assert callers == ["app/api/otlp.py"]
