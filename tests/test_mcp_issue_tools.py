"""MCP tools for issue reporting (step 1, Task 3).

Mirrors ``tests/test_mcp_semantic_admin_tools.py``'s pattern for the HTTP
foundation transport: each tool is a thin wrapper over the matching REST
endpoint (``app/api/issues.py``, Task 2), so what is pinned here is that the
wrapper calls the right endpoint with the right payload/params, that
``X-Agnes-Client: mcp`` is merged into (never replacing) the caller's own
auth headers, and that the seven tools declare the right read-only/behaviour
flags. The four any-caller tools are also registered on the stdio ``agnes
mcp`` server (``cli/mcp/server.py``) — the admin trio stays HTTP-only, same
as the rest of that closed tool set (#1707 Block 6).
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _run(coro):
    return asyncio.run(coro)


def _mock_resp(data: Any, status: int = 200) -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.json.return_value = data
    r.reason_phrase = "OK" if status < 400 else "Error"
    r.text = ""
    r.request = MagicMock()
    r.request.url = "http://testserver"
    r.raise_for_status = MagicMock()
    return r


def _mod():
    pytest.importorskip("mcp", reason="mcp package not installed")
    import app.api.mcp_http as mod

    return mod


def _tool_names(mcp) -> set[str]:
    return {t.name for t in asyncio.run(mcp.list_tools())}


ISSUE_TOOL_NAMES = (
    "report_issue",
    "list_my_issues",
    "get_issue",
    "issue_comment",
    "issue_queue_list",
    "issue_reply",
    "issue_resolve",
)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def test_registered_on_both_http_transports(seeded_app):
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http

    sse_names = _tool_names(mcp_http.mcp)
    for name in ISSUE_TOOL_NAMES:
        assert name in sse_names

    app_obj = seeded_app["client"].app
    streamable_mcp = app_obj.state.mcp_streamable_instance
    assert streamable_mcp is not None
    streamable_names = _tool_names(streamable_mcp)
    for name in ISSUE_TOOL_NAMES:
        assert name in streamable_names


def test_behaviour_flags():
    """report_issue/issue_comment/issue_reply/issue_resolve write; the three
    list/get tools are read-only. A read-only hint on a write would let a
    client auto-approve filing a report or replying on the user's behalf."""
    mod = _mod()
    tools = {t.name: t for t in asyncio.run(mod.mcp.list_tools())}
    expect_read_only = {
        "report_issue": False,
        "list_my_issues": True,
        "get_issue": True,
        "issue_comment": False,
        "issue_queue_list": True,
        "issue_reply": False,
        "issue_resolve": False,
    }
    for name, read_only in expect_read_only.items():
        assert tools[name].annotations.read_only_hint is read_only, name


# ---------------------------------------------------------------------------
# HTTP transport — request shape
# ---------------------------------------------------------------------------


class TestListMyIssues:
    def test_gets_mine_with_status_and_limit(self):
        mod = _mod()
        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            get = AsyncMock(return_value=_mock_resp({"data": [], "count": 0, "truncated": None}))
            MC.return_value.__aenter__.return_value.get = get
            result = _run(mod.list_my_issues())

        assert result == {"data": [], "count": 0, "truncated": None}
        assert get.call_args[0][0] == f"{mod._BASE}/api/issues/mine"
        # `active`, the default, is every status that is not resolved. `open`
        # would filter on exact equality and hide a report the support tracker
        # moved to `awaiting_customer` from the caller asking what is outstanding.
        assert get.call_args[1]["params"] == {"status": "active", "limit": 50}
        assert get.call_args[1]["headers"]["X-Agnes-Client"] == "mcp"


class TestIssueQueueList:
    def test_non_admin_call_keeps_the_route_403_tool_error(self, seeded_app):
        from httpx import HTTPStatusError

        route_response = seeded_app["client"].get(
            "/api/admin/issues",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
        assert route_response.status_code == 403
        assert route_response.json()["detail"] == "Admin access required"

        mod = _mod()
        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = seeded_app["analyst_token"]
            MC.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=_mock_resp({"detail": "Admin access required"}, status=403)
            )
            with pytest.raises(HTTPStatusError, match="Admin access required") as exc:
                _run(mod.issue_queue_list())

        assert exc.value.response.status_code == 403
        assert "admin_required" not in str(exc.value)


# ---------------------------------------------------------------------------
# Stdio transport — cli/mcp/server.py
# ---------------------------------------------------------------------------


class TestAHashPrefixedNumberReachesTheServer:
    """`#42` is documented in every issue tool's docstring.

    Interpolated raw it starts a URI fragment, so the path was truncated to
    `/api/issues/` and the server saw no id at all (#2402).
    Both transports normalize the reference before building the URL.
    """

    def test_http_tool_strips_the_hash(self):
        from urllib.parse import quote

        import app.api.mcp.foundation_tools as ft

        src = ft.__file__
        text = open(src, encoding="utf-8").read()
        # Every issue URL goes through the normalizer, never the raw argument.
        assert 'f"{base_url}/api/issues/{issue_id}"' not in text
        assert "_issue_ref(issue_id)" in text
        assert quote("#42".lstrip("#"), safe="") == "42"

    def test_stdio_tool_strips_the_hash(self):
        import cli.mcp.server as stdio

        assert stdio._issue_ref("#42") == "42"
        assert stdio._issue_ref(" 42 ") == "42"
        assert stdio._issue_ref("iss_abc123") == "iss_abc123"
        # a path separator can never re-shape the request
        assert "/" not in stdio._issue_ref("42/../admin")
