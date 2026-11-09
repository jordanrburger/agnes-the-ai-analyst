from __future__ import annotations

import uuid

from app.web.spa import ENTITIES
from tests._page_refusal import refused_with


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def mk_mcp_tool() -> str:
    from src.repositories import tool_registry_repo

    tool_id = f"src_{uuid.uuid4().hex[:8]}__do_thing"
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id="src_grants_page",
        original_name="do_thing",
        exposed_name="do_thing",
        mode="passthrough",
        input_schema={},
    )
    return tool_id


def test_mcp_tool_entity_lookup_reads_the_tool_registry(seeded_app):
    tool_id = mk_mcp_tool()
    lookup = ENTITIES["mcp_tool"]
    assert lookup.exists(tool_id, {}) is True
    assert lookup.exists("missing__tool", {}) is False
    assert lookup.not_found == "mcp_tool_not_found"


def test_the_canonical_path_serves_the_spa_shell(seeded_app):
    tool_id = mk_mcp_tool()
    h = {**_auth(seeded_app["admin_token"]), "Accept": "text/html"}
    resp = seeded_app["client"].get(f"/admin/mcp-tools/{tool_id}/grants", headers=h)
    assert resp.status_code == 200
    assert 'id="agnes-spa"' in resp.text and 'id="agnes-bootstrap"' in resp.text


def test_a_missing_tool_is_a_404(seeded_app):
    client, admin = seeded_app["client"], _auth(seeded_app["admin_token"])
    assert refused_with(client, "/admin/mcp-tools/missing__tool/grants", headers=admin) == 404


def test_the_spa_shell_is_refused_to_a_non_admin(seeded_app):
    tool_id = mk_mcp_tool()
    resp = seeded_app["client"].get(
        f"/admin/mcp-tools/{tool_id}/grants",
        headers={**_auth(seeded_app["analyst_token"]), "Accept": "text/html"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 303, 403)


def test_the_page_shows_existing_grants_from_an_endpoint_that_serves_them(seeded_app):
    from src.repositories import tool_registry_repo, user_groups_repo

    tool_id = mk_mcp_tool()
    group = user_groups_repo().create(name=f"grantees-{uuid.uuid4().hex[:6]}", description="g")
    tool_registry_repo().add_grant(tool_id, group["id"])
    client, hdr = seeded_app["client"], _auth(seeded_app["admin_token"])

    listed = client.get(f"/api/admin/mcp-tools/{tool_id}/grants", headers=hdr)
    assert listed.status_code == 200, listed.text
    assert group["id"] in {row["group_id"] for row in listed.json()["grants"]}
    detail = client.get(f"/api/admin/mcp-tools/{tool_id}", headers=hdr)
    assert detail.status_code == 200, detail.text
    assert group["id"] in {row["group_id"] for row in detail.json()["grant_rows"]}
