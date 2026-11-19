from __future__ import annotations

import json

from app.chat.admin_change_preview import build_preview
from app.chat.admin_changes import HeldRequest


def _preview(route, category, body, query=""):
    raw = json.dumps(body).encode()
    held = HeldRequest("PUT", "/x", query, "application/json", raw, {})
    return build_preview(
        held=held,
        route_template=route,
        category=category,
        ask_reason=None,
        initiator="tool",
        tool_name="t",
        digest="d",
        expires_at=None,
        identical_ran_at=None,
    )


def test_routes_that_carry_a_secret_are_masked_whatever_their_category():
    for route in ("PUT /api/admin/kai/e2b-key", "PUT /api/admin/ops-export/token"):
        shown = json.dumps(_preview(route, "instance_config", {"value": "hunter2-secret"}))
        assert "hunter2-secret" not in shown


def test_camel_case_credentials_and_url_credentials_are_masked_in_every_category():
    body = {
        "accessToken": "tok-1",
        "clientSecret": "sec-2",
        "pair": {"name": "api_key", "value": "pair-3"},
        "url": "https://user:pw-4@example.com/hook?apiKey=key-5",
    }
    shown = json.dumps(_preview("POST /api/admin/memory-domains", "other_admin", body, "token=q-6&a=1"))
    for leaked in ("tok-1", "sec-2", "pair-3", "pw-4", "key-5", "q-6"):
        assert leaked not in shown


def test_an_allow_preview_can_leave_the_body_out():
    held = HeldRequest("POST", "/x", "", "application/json", b'{"note": "private"}', {})
    shown = build_preview(
        held=held,
        route_template="POST /x",
        category="knowledge",
        ask_reason=None,
        initiator="tool",
        tool_name=None,
        digest="d",
        expires_at=None,
        identical_ran_at=None,
        keep_body=False,
    )
    assert shown["body"] is None and "private" not in json.dumps(shown)
