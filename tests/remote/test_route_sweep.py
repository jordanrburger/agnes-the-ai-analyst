from __future__ import annotations

import httpx
import pytest

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._config import MISSING_ENV_REASON, get_config

pytestmark = pytest.mark.remote

OPENAPI_PATH = "/openapi.json"
ADMIN_API_PREFIX = "/api/admin/"
ROLES = ("anonymous", "analyst_a", "admin")
POSTGRES_ONLY_ERROR = "requires_postgres_backend"
EXCLUDED_ROUTES: dict[str, str] = {
    "/api/admin/cache-warmup/stream": "server-sent event stream, never completes",
    "/api/debug/throw": "deliberate 500 for observability wiring",
    "/auth/logout": "ends the caller's session",
    "/api/admin/telemetry/export": "full telemetry export, unbounded size",
    "/api/admin/conversations/corpus": "full conversation corpus export, unbounded size",
    "/api/initial-workspace.zip": "workspace archive download",
    "/api/store/bundle.zip": "store bundle archive download",
    "/marketplace.zip": "marketplace archive download",
    "/cli/download": "CLI binary download",
    "/api/admin/discover-tables": "live call into the configured upstream data source",
}
EXCLUDED_PREFIXES: dict[str, str] = {
    "/api/mcp": "MCP streamable HTTP; GET opens a long-lived event stream",
    "/api/broker": "LLM broker passthrough",
}


def is_typed_postgres_only(response: httpx.Response) -> bool:
    body = json_or_none(response)
    return response.status_code == 501 and isinstance(body, dict) and body.get("error") == POSTGRES_ONLY_ERROR


def excluded_reason(path: str) -> str | None:
    if path in EXCLUDED_ROUTES:
        return EXCLUDED_ROUTES[path]
    return next((reason for prefix, reason in EXCLUDED_PREFIXES.items() if path.startswith(prefix)), None)


def discover_get_routes() -> tuple[list[str], str | None, str | None]:
    cfg = get_config()
    if not cfg.configured:
        return [], MISSING_ENV_REASON, None
    failure = f"{OPENAPI_PATH} was not fetched"
    for attempt in range(1, cfg.openapi_attempts + 1):
        try:
            with RemoteClient(cfg.base_url, cfg.admin_token, cfg.openapi_timeout_s, label="admin") as admin:
                response = admin.get(OPENAPI_PATH)
        except httpx.HTTPError as exc:
            failure = f"{OPENAPI_PATH} unavailable after {attempt} attempt(s): {type(exc).__name__}"
            continue
        spec = json_or_none(response) if response.status_code == 200 else None
        if isinstance(spec, dict) and isinstance(spec.get("openapi"), str) and isinstance(spec.get("paths"), dict):
            routes = sorted(
                path
                for path, operations in spec["paths"].items()
                if isinstance(operations, dict)
                and isinstance(operations.get("get"), dict)
                and "{" not in path
                and path.startswith("/")
                and not path.startswith("//")
                and excluded_reason(path) is None
            )
            if routes:
                return routes, None, None
            failure = f"{OPENAPI_PATH} lists no GET route to sweep after {attempt} attempt(s)"
            continue
        failure = f"{OPENAPI_PATH} unavailable after {attempt} attempt(s): {brief(response)}"
    return [], None, failure


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "route" not in metafunc.fixturenames:
        return
    routes, skipped, failure = discover_get_routes()
    if skipped:
        metafunc.parametrize(
            ("role", "route"),
            [pytest.param("none", "none", marks=pytest.mark.skip(reason=skipped), id="openapi-unavailable")],
        )
        return
    if failure:
        pytest.fail(f"route sweep cannot run: {failure}", pytrace=False)
    cases = [
        pytest.param(role, route, id=f"{role}:{route}")
        for route in routes
        for role in ROLES
        if role != "analyst_a" or route.startswith(ADMIN_API_PREFIX)
    ]
    metafunc.parametrize(("role", "route"), cases)


@pytest.fixture
def role_client(request, role):
    return request.getfixturevalue(role)


def test_get_route(role, route, role_client, remote_config):
    try:
        response = role_client.get(route)
    except httpx.TimeoutException:
        pytest.fail(f"route sweep {role} GET {route}: no answer within {remote_config.http_timeout_s}s", pytrace=False)
    is_admin_api = route.startswith(ADMIN_API_PREFIX)
    if role in ("anonymous", "admin") and not is_typed_postgres_only(response):
        assert response.status_code < 500, f"route sweep: {role} GET must never 5xx; {brief(response)}"
    if role in ("anonymous", "analyst_a") and is_admin_api:
        assert response.status_code != 200, f"route sweep: {role} must never get 200 on /api/admin/*; {brief(response)}"
