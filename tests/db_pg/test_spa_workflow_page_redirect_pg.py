from __future__ import annotations

import pytest

from tests.db_pg import test_workflows_api_pg as workflows_api
from tests.db_pg.test_artifacts_api_pg import _auth

pytestmark = pytest.mark.pg_only

_artifacts_env = workflows_api._artifacts_env
switch = workflows_api.switch


def _location(client, path, headers):
    response = client.get(path, headers=headers, follow_redirects=False)
    return response.status_code, response.headers.get("location")


def test_workflow_pages_and_the_old_service_tab_redirect_through_the_spa_route(state_backend, seeded_app_both, switch):
    client = seeded_app_both["client"]
    admin, user = _auth(seeded_app_both["admin_token"]), _auth(seeded_app_both["analyst_token"])
    personal = client.post("/api/workflows", json={"yaml": workflows_api._yaml()}, headers=user).json()["artifact_id"]
    switch["on"], switch["engine"] = False, True
    body = {"yaml": workflows_api._INSTANCE_YAML, "instance": True}
    service = client.post("/api/workflows", json=body, headers=admin).json()["artifact_id"]
    switch["on"], switch["engine"] = True, False

    assert _location(client, f"/workflows/{service}?tab=runs", admin) == (
        302,
        f"/admin/service-workflows/{service}?tab=runs",
    )
    assert _location(client, f"/workflows/{personal}", admin) == (200, None)
    assert _location(client, "/workflows?view=service", admin) == (302, "/admin/service-workflows")
    assert _location(client, "/workflows?view=service", user) == (200, None)
