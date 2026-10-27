from __future__ import annotations

import re

import pytest

pytestmark = pytest.mark.pg_only

AGENT_PARAMS = {"slug": "borrowed-guard", "agent_slug": "borrowed-guard", "agent_id": "bw-guard"}


def _routes(app):
    for route in app.routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if not path or not methods or "agent" not in path or not path.startswith("/api/"):
            continue
        names = re.findall(r"{(\w+)(?::\w+)?}", path)
        if not any(name in AGENT_PARAMS for name in names):
            continue
        url = re.sub(r"{(\w+)(?::\w+)?}", lambda m: AGENT_PARAMS.get(m.group(1), "x"), path)
        for method in sorted(methods - {"HEAD", "OPTIONS"}):
            yield method, path, url


def test_no_agent_route_resolves_a_managed_copy(state_backend, seeded_app_both):
    from src.repositories import agents_repo

    client = seeded_app_both["client"]
    agents_repo().create(id="bw-guard", owner_user_id="analyst1", name="copy", slug="borrowed-guard", status="ready")
    leaks: list[tuple[str, str, int, str]] = []
    for method, path, url in _routes(client.app):
        for token in (seeded_app_both["analyst_token"], seeded_app_both["admin_token"]):
            response = client.request(
                method,
                url,
                headers={"Authorization": f"Bearer {token}"},
                json=None if method == "GET" else {},
            )
            if response.status_code < 300 or response.status_code == 409:
                leaks.append((method, path, response.status_code, response.text[:120]))
    if leaks:
        pytest.fail("managed copy reachable:\n" + "\n".join(f"{m} {p} {c} {b}" for m, p, c, b in sorted(set(leaks))))
