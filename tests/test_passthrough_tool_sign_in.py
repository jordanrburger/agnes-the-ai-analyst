from __future__ import annotations

import uuid

import pytest

from src.repositories import mcp_sources_repo, tool_registry_repo
from src.repositories.tool_registry import PASSTHROUGH


def _source(scope: str, auth_method: str) -> str:
    tag = uuid.uuid4().hex[:8]
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(
        id=source_id,
        name=f"System {tag}",
        transport="http",
        url=f"https://{tag}.example.com/mcp",
        scope=scope,
        auth_method=auth_method,
    )
    tool_registry_repo().upsert(
        tool_id=f"{source_id}.run",
        source_id=source_id,
        original_name="run",
        exposed_name=f"run_{tag}",
        mode=PASSTHROUGH,
        description="a tool",
    )
    return source_id


@pytest.mark.parametrize(
    ("scope", "auth_method", "sign_in"),
    [
        ("shared", "bearer", "shared"),
        ("per_user", "bearer", "personal"),
        ("per_user", "oauth", "personal_oauth"),
    ],
)
def test_each_listed_tool_says_how_its_system_signs_in(seeded_app, scope, auth_method, sign_in):
    source_id = _source(scope, auth_method)

    r = seeded_app["client"].get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )

    assert r.status_code == 200, r.text
    listed = {t["source_id"]: t["sign_in"] for t in r.json()}
    assert listed[source_id] == sign_in
