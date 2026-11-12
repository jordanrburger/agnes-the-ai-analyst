"""One call, not N: the semantic read surfaces batch.

`GET /api/semantic-models/context` has always accepted a LIST of selections,
but both callers hardcoded a single-element list — so "what exists here?"
cost one round trip per type and reading twenty metrics cost twenty calls.
Each of those payloads then sits in the agent's conversation for the rest of
the session, which is the term that dominates a long session's cost.

These tests pin the batching at the two surfaces an agent actually uses
(the MCP foundation tool and the CLI), by asserting on the selections each
one puts on the wire.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch


class _RecordingMcp:
    """Captures the tool functions `register_foundation_tools` registers."""

    def __init__(self):
        self.tools: dict = {}

    def tool(self, *args, **kwargs):
        def _decorate(fn):
            self.tools[fn.__name__] = fn
            return fn

        return _decorate

    # `progressive_tool` may reach for either spelling depending on build.
    def add_tool(self, fn, *args, **kwargs):
        self.tools[getattr(fn, "__name__", "?")] = fn
        return fn


class TestMcpToolBatches:
    """Drives the REAL tool body against a stubbed HTTP layer, so what is
    asserted is the selections that actually go on the wire."""

    @staticmethod
    def _tool():
        from app.api.mcp.foundation_tools import register_foundation_tools

        mcp = _RecordingMcp()
        register_foundation_tools(mcp, base_url="http://x", headers_fn=dict)
        assert "get_semantic_context" in mcp.tools, sorted(mcp.tools)[:5]
        return mcp.tools["get_semantic_context"]

    @classmethod
    def _selections_for(cls, semantic_type, ids=None) -> list[dict]:
        fn = cls._tool()
        captured: dict = {}

        class _Resp:
            status_code = 200

            @staticmethod
            def json():
                return {"results": [], "unknown_types": []}

            @staticmethod
            def raise_for_status():
                return None

        class _Client:
            def __init__(self, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def get(self, url, headers=None, params=None, timeout=None):
                captured["params"] = params or {}
                return _Resp()

        with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", _Client):
            kwargs = {"semantic_type": semantic_type}
            if ids is not None:
                kwargs["ids"] = ids
            asyncio.run(fn(**kwargs))
        return json.loads(captured["params"]["selections"])

    def test_ids_apply_to_every_requested_type(self):
        assert self._selections_for(["metric", "dataset"], ids=["revenue"]) == [
            {"semantic_type": "metric", "ids": ["revenue"]},
            {"semantic_type": "dataset", "ids": ["revenue"]},
        ]
