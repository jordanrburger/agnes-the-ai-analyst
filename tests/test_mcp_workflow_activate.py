from __future__ import annotations

import asyncio
import json

import httpx
import pytest


@pytest.fixture
def sent(monkeypatch):
    pytest.importorskip("mcp", reason="mcp package not installed")
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"id": "a"})
        return httpx.Response(404, json={})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.MockTransport(handler), base_url="http://t")
    )
    return bodies


def _activate(**kwargs):
    import app.api.mcp_http as mcp_mod

    token = mcp_mod._current_token.set("token")
    try:
        return asyncio.run(mcp_mod.workflow_activate("wfa_123", **kwargs))
    finally:
        mcp_mod._current_token.reset(token)


def test_workflow_activate_omitted_baseline_differs_from_none(sent):
    _activate(note="why")
    _activate(note="why", expected_active_activation_id=None)
    _activate(expected_active_activation_id="wfa_1")
    assert "expected_active_activation_id" not in sent[0] and sent[0]["note"] == "why"
    assert sent[1]["expected_active_activation_id"] is None
    assert sent[2]["expected_active_activation_id"] == "wfa_1" and "note" not in sent[2]

