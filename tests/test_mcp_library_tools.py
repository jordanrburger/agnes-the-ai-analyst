"""``library_list``/``library_show``/``library_add``/``library_remove`` MCP
foundation tools (task-13, spec §5.1-§5.2).

Registers the tools onto a throwaway ``FastMCP`` instance (the same
mechanism ``app/api/mcp_http.py`` uses in production) and drives each tool's
raw callable directly, with ``httpx.AsyncClient`` mocked so no real HTTP call
happens. This is the harness `task-13-review.md` describes for the
verification it ran; task-13 fix round 1 adds the missing regression test
for I-5 (``library_list`` paging).
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from mcp.server.fastmcp import FastMCP

from app.api.mcp.foundation_tools import register_foundation_tools


def _run(coro):
    return asyncio.run(coro)


def _mock_resp(data, status: int = 200) -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.json.return_value = data
    r.raise_for_status = MagicMock()
    return r


@pytest.fixture
def tools():
    """The four library tools' raw callables, registered against a fake
    base_url/headers_fn pair — mirrors what `app/api/mcp_http.py` does with
    real ones."""
    mcp = FastMCP("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {"Authorization": "Bearer tok"})
    manager = mcp._tool_manager
    return {
        name: manager.get_tool(name).fn for name in ("library_list", "library_show", "library_add", "library_remove")
    }


class TestLibraryListPaging:
    """I-5: `library_list` must be able to walk `next_cursor` — advertising
    paging it cannot perform (no `cursor` parameter) was the finding."""

    def test_first_call_omits_limit_and_cursor_by_default(self, tools):
        mock_get = AsyncMock(return_value=_mock_resp({"tabs": [], "next_cursor": None}))
        with patch("httpx.AsyncClient") as MC:
            MC.return_value.__aenter__.return_value.get = mock_get
            _run(tools["library_list"]())
        assert mock_get.call_args.kwargs["params"] == {}

    def test_two_page_walk_forwards_cursor(self, tools):
        """A two-page walk: page 1 returns `next_cursor`, the tool is called
        again with that cursor, and page 2 has none — the exact loop an
        agent performs to see a whole Library."""
        page1 = {"tabs": [{"key": "capabilities", "rows": ["a"]}], "next_cursor": "p2"}
        page2 = {"tabs": [{"key": "capabilities", "rows": ["b"]}], "next_cursor": None}
        responses = [_mock_resp(page1), _mock_resp(page2)]
        calls = []

        async def _fake_get(url, headers=None, params=None, timeout=None):
            calls.append(dict(params or {}))
            return responses.pop(0)

        with patch("httpx.AsyncClient") as MC:
            MC.return_value.__aenter__.return_value.get = AsyncMock(side_effect=_fake_get)
            first = _run(tools["library_list"]())
            assert first["next_cursor"] == "p2"
            second = _run(tools["library_list"](cursor=first["next_cursor"]))
            assert second["next_cursor"] is None

        assert calls[0] == {}
        assert calls[1] == {"cursor": "p2"}

    def test_limit_only_forwarded_when_positive(self, tools):
        """M-1: `limit=0` (the default) must not re-hardcode the server's
        own default page size — only forward when the caller actually wants
        a specific size, mirroring `agnes library list`'s own CLI reasoning
        (`cli/commands/library.py`)."""
        mock_get = AsyncMock(return_value=_mock_resp({"tabs": [], "next_cursor": None}))
        with patch("httpx.AsyncClient") as MC:
            MC.return_value.__aenter__.return_value.get = mock_get
            _run(tools["library_list"]())
        assert "limit" not in mock_get.call_args.kwargs["params"]

        mock_get2 = AsyncMock(return_value=_mock_resp({"tabs": [], "next_cursor": None}))
        with patch("httpx.AsyncClient") as MC:
            MC.return_value.__aenter__.return_value.get = mock_get2
            _run(tools["library_list"](limit=25))
        assert mock_get2.call_args.kwargs["params"]["limit"] == 25

    def test_tab_and_query_still_forwarded(self, tools):
        mock_get = AsyncMock(return_value=_mock_resp({"tabs": [], "next_cursor": None}))
        with patch("httpx.AsyncClient") as MC:
            MC.return_value.__aenter__.return_value.get = mock_get
            _run(tools["library_list"](tab="capabilities", query="acme"))
        assert mock_get.call_args.kwargs["params"] == {"tab": "capabilities", "query": "acme"}


class TestLibraryShowAddRemove:
    def test_show_hits_the_kind_item_id_path(self, tools):
        mock_get = AsyncMock(return_value=_mock_resp({"row": {}, "detail": {}, "access": {}}))
        with patch("httpx.AsyncClient") as MC:
            MC.return_value.__aenter__.return_value.get = mock_get
            _run(tools["library_show"]("data_package", "pkg1"))
        assert mock_get.call_args.args[0] == "http://internal/api/library/data_package/pkg1"

    def test_add_posts_to_membership_path(self, tools):
        mock_post = AsyncMock(return_value=_mock_resp({"row": {"id": "pkg1"}}, status=201))
        with patch("httpx.AsyncClient") as MC:
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(tools["library_add"]("data_package", "pkg1"))
        assert mock_post.call_args.args[0] == "http://internal/api/library/data_package/pkg1/membership"
        assert result["row"]["id"] == "pkg1"

    def test_remove_deletes_the_membership_path(self, tools):
        mock_delete = AsyncMock(return_value=_mock_resp({"row": {"id": "pkg1"}}))
        with patch("httpx.AsyncClient") as MC:
            MC.return_value.__aenter__.return_value.delete = mock_delete
            _run(tools["library_remove"]("data_package", "pkg1"))
        assert mock_delete.call_args.args[0] == "http://internal/api/library/data_package/pkg1/membership"
