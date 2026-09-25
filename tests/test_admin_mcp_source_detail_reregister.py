"""Registering a tool the source already has updates that row, whatever id it carries.

The register form on an MCP source's page listed "Already registered — choose a
mode to re-overwrite" and then POSTed every selection under
`<source>__<original name>`. The API answers 409 `tool_id_exists` for an id it
already has, so re-registering a row this page had made failed with the raw
code; and a row registered any other way (`agnes admin mcp` writes
`<source>.<exposed name>`, the API mints an id) has a different id, so the same
POST inserted a SECOND row for the same upstream tool.

`toolRequestFor` decides the request for one selection. It is lifted out of the
rendered page and run under node, so what is asserted is the request that would
be sent, not a string in the template.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest


def _page(seeded_app) -> str:
    resp = seeded_app["client"].get(
        "/admin/mcp-sources/does-not-exist",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert resp.status_code == 200
    return resp.text


def _extract_function(tpl: str, signature: str) -> str:
    """Brace-matched extraction — a slice to the next known name would break the
    day an unrelated function is added between them."""
    start = tpl.index(signature)
    depth = 0
    started = False
    for i in range(start, len(tpl)):
        ch = tpl[i]
        if ch == "{":
            depth += 1
            started = True
        elif ch == "}":
            depth -= 1
            if started and depth == 0:
                return tpl[start : i + 1]
    raise AssertionError(f"unbalanced braces extracting {signature!r}")


def _request_for(seeded_app, selection: dict, registered: list[dict]) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    fn = _extract_function(_page(seeded_app), "function toolRequestFor(")
    script = f"""
const TOOLS_API = '/api/admin/mcp-tools';
const SOURCE_ID = 's7';
{fn}
const out = toolRequestFor({json.dumps(selection)}, {json.dumps(registered)});
console.log(JSON.stringify(out));
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _selection(name: str = "get_data_apps", **over) -> dict:
    sel = {
        "source_id": "s7",
        "original_name": name,
        "exposed_name": f"keboola_{name}",
        "mode": "materialize",
        "description": "lists apps",
        "input_schema": {"type": "object"},
        "schedule": "daily 03:00",
        "enabled": True,
    }
    sel.update(over)
    return sel


@pytest.mark.parametrize(
    "tool_id",
    [
        "s7.keboola_get_data_apps",  # `agnes admin mcp`: <source>.<exposed name>
        "0f6c2c9e-5f3a-4b1c-8d7e-6f5a4b3c2d1e",  # the API minting one
        "s7__get_data_apps",  # what this page (and the builder) registers itself
    ],
    ids=["cli", "api-minted", "page-made"],
)
def test_an_already_registered_tool_is_updated_in_place(seeded_app, tool_id):
    req = _request_for(
        seeded_app,
        _selection(),
        [{"tool_id": tool_id, "original_name": "get_data_apps", "exposed_name": "old", "mode": "passthrough"}],
    )
    assert req["method"] == "PUT", f"a re-register was sent as {req['method']}: it inserts a second row or 409s"
    assert req["url"] == f"/api/admin/mcp-tools/{tool_id}"
    body = req["body"]
    assert body["mode"] == "materialize"
    assert body["exposed_name"] == "keboola_get_data_apps"
    assert body["schedule"] == "daily 03:00"
    assert body["enabled"] is True
    for key in ("tool_id", "source_id", "original_name"):
        assert key not in body, f"{key} is the row's identity and is not what a re-register changes"


def test_a_re_register_does_not_wipe_a_description_the_upstream_did_not_send(seeded_app):
    """Every field of a PUT that is present is SET, so a null description would
    erase the one on the row."""
    req = _request_for(
        seeded_app,
        _selection(description=None, input_schema=None, mode="passthrough", schedule=None),
        [{"tool_id": "s7.x", "original_name": "get_data_apps", "exposed_name": "x", "mode": "materialize"}],
    )
    body = req["body"]
    assert "description" not in body and "input_schema" not in body, body
    # ...but leaving materialize mode has to be able to clear the schedule.
    assert "schedule" in body and body["schedule"] is None


def test_a_tool_the_source_does_not_have_is_created_under_the_deterministic_id(seeded_app):
    req = _request_for(seeded_app, _selection("create_widget"), [])
    assert req["method"] == "POST"
    assert req["url"] == "/api/admin/mcp-tools"
    assert req["body"]["tool_id"] == "s7__create_widget"
    assert req["body"]["source_id"] == "s7"
    assert req["body"]["original_name"] == "create_widget"


def test_a_row_whose_name_merely_contains_the_name_is_not_the_same_tool(seeded_app):
    req = _request_for(
        seeded_app,
        _selection("get_data_apps"),
        [{"tool_id": "s7.x", "original_name": "get_data_apps_v2", "exposed_name": "x", "mode": "passthrough"}],
    )
    assert req["method"] == "POST", "a different tool was overwritten because its name contains this one"


def test_the_save_loop_sends_what_toolRequestFor_decides(seeded_app):
    """The function is only worth anything if the loop asks it. The loop used to
    build the id inline, which is what made the two answers drift."""
    page = _page(seeded_app)
    assert "toolRequestFor(sel, registered)" in page, "the save loop does not use toolRequestFor"
    assert "sel.tool_id = `" not in page, "the save loop still builds the tool id itself"
