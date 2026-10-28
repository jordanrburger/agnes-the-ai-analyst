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


@pytest.fixture
def readiness_world(monkeypatch):
    pytest.importorskip("mcp", reason="mcp package not installed")
    seen: list[str] = []
    world: dict = {"readiness": httpx.Response(200, json={"ready": False, "version_number": 2, "checks": []})}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url.raw_path, "ascii"))
        if request.url.path.endswith("/readiness"):
            return world["readiness"]
        if request.url.path == "/api/workflows/wfa_123":
            return httpx.Response(200, json={"owner_name": "Dana Novak", "owner_email": "dana@example.com"})
        return httpx.Response(404, json={})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.MockTransport(handler), base_url="http://t")
    )
    world["seen"] = seen
    return world


def _readiness(version: int = 2):
    import app.api.mcp_http as mcp_mod

    token = mcp_mod._current_token.set("token")
    try:
        return asyncio.run(mcp_mod.workflow_readiness("wfa_123", version))
    finally:
        mcp_mod._current_token.reset(token)


def test_workflow_readiness_checks_the_saved_version_locally_and_says_so(readiness_world):
    report = _readiness(2)
    path = next(p for p in readiness_world["seen"] if "/readiness" in p)
    assert "probe=false" in path and "version=2" in path
    assert report["probe_scope"] == "local"


def test_workflow_readiness_gives_an_editor_who_is_not_the_owner_a_hand_off(readiness_world):
    readiness_world["readiness"] = httpx.Response(403, json={"detail": {"error": "not_eligible"}})
    report = _readiness(3)
    assert report == {
        "checked": False,
        "reason": "owner_only",
        "version_number": 3,
        "message": "Only the owner Dana Novak can check and activate this workflow; tell them version 3 is ready for review.",
    }


def test_workflow_readiness_does_not_hide_other_refusals(readiness_world):
    readiness_world["readiness"] = httpx.Response(404, json={"detail": {"error": "not_found"}})
    with pytest.raises(httpx.HTTPStatusError):
        _readiness(2)
