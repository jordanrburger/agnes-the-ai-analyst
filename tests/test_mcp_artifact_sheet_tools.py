from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from mcp.server.mcpserver import MCPServer

from app.api.mcp.foundation_tools import ARTIFACT_SHEET_TOOL_NAMES, register_foundation_tools

_STATE = {"revision": 4, "generation": 2, "tabs": [{"name": "Budget", "rows": 7, "cols": 4}]}


def _harness(apply_status: int = 200, tool: str = "artifact_sheet_write"):
    sent: list[httpx.Request] = []
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        path = request.url.path
        if "/by-share/" in path:
            return httpx.Response(404, json={"detail": "not found"})
        if path.endswith("/sheet/apply"):
            if apply_status == 409:
                return httpx.Response(409, json={"detail": {"error": "stale_revision", "revision": 9, "generation": 2}})
            return httpx.Response(200, json={"revision": 5, "generation": 2, "changed": [], "changed_truncated": False})
        if path.endswith("/sheet/publish"):
            return httpx.Response(200, json={"version": 3, "reader_visible": True, "url": None})
        return httpx.Response(200, json=_STATE)

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {"Authorization": "Bearer t"})
    return mcp._tool_manager.get_tool(tool).fn, sent, factory


def _applied(sent):
    return [json.loads(r.content) for r in sent if r.url.path.endswith("/sheet/apply")]


def test_the_idempotency_key_is_the_mutation_id_and_no_actor_is_sent():
    write, sent, factory = _harness()
    with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=factory):
        result = asyncio.run(
            write(
                artifact_id="art1",
                cells=[{"cell": "B7", "input": "=SUM(B2:B6)"}],
                base_revision=4,
                generation=2,
                idempotency_key="k1",
            )
        )
    body = _applied(sent)
    assert len(body) == 1
    assert body[0] == {
        "base_revision": 4,
        "generation": 2,
        "mutation_id": "k1",
        "cells": [{"sheet": "Budget", "cell": "B7", "input": "=SUM(B2:B6)"}],
    }
    assert result["mutation_id"] == "k1" and result["revision"] == 5


def test_a_keyed_retry_needs_the_base_it_retries():
    write, sent, factory = _harness()
    with (
        patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=factory),
        pytest.raises(ValueError, match="base_revision and generation"),
    ):
        asyncio.run(write(artifact_id="art1", cells=[{"cell": "B7", "input": "1"}], idempotency_key="k1"))
    assert _applied(sent) == []


def test_publish_sends_the_given_revision_and_generation_and_returns_them():
    publish, sent, factory = _harness(tool="artifact_sheet_publish")
    with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=factory):
        result = asyncio.run(publish(artifact_id="art1", revision=3, generation=1))
    published = [json.loads(r.content) for r in sent if r.url.path.endswith("/sheet/publish")]
    assert published == [{"expected_revision": 3, "generation": 1}]
    assert (result["version"], result["revision"], result["generation"]) == (3, 3, 1)


def test_the_sheet_write_and_publish_tools_do_not_claim_idempotency():
    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {"Authorization": "Bearer t"})
    for name in ("artifact_sheet_write", "artifact_sheet_publish"):
        annotations = mcp._tool_manager.get_tool(name).annotations
        hint = annotations.get("idempotentHint") if isinstance(annotations, dict) else annotations.idempotent_hint
        assert hint is False, name


def test_a_stale_write_raises_and_is_not_retried():
    write, sent, factory = _harness(apply_status=409)
    with (
        patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=factory),
        pytest.raises(httpx.HTTPStatusError) as exc,
    ):
        asyncio.run(
            write(
                artifact_id="art1",
                cells=[{"cell": "B7", "input": "1", "sheet": "Budget"}],
                base_revision=4,
                generation=2,
            )
        )
    assert "stale_revision" in str(exc.value)
    assert len(_applied(sent)) == 1
    assert _applied(sent)[0]["mutation_id"]


def test_the_sheet_tools_follow_the_switch(monkeypatch):
    from app import instance_config, switches
    from app.api.mcp.foundation_tools import feature_hidden_tool_names

    monkeypatch.setattr("app.artifacts.access.artifacts_enabled", lambda: True)
    real_feature = instance_config.feature_enabled_with_legacy
    monkeypatch.setattr(
        instance_config,
        "feature_enabled_with_legacy",
        lambda section, key, **kw: True if section == "artifacts" else real_feature(section, key, **kw),
    )
    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == "artifact_sheets" else real(name))
    assert ARTIFACT_SHEET_TOOL_NAMES.isdisjoint(feature_hidden_tool_names())
    state["on"] = False
    assert ARTIFACT_SHEET_TOOL_NAMES <= feature_hidden_tool_names()
