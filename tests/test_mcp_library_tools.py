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

from mcp.server.mcpserver import MCPServer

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
    mcp = MCPServer("test")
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

    def test_slash_stays_intact_for_a_curated_plugin_id(self, tools):
        """`item_id` legitimately contains one `/` for exactly one kind — a
        curated plugin's `<marketplace_id>/<plugin_name>`. It must survive
        encoding unescaped, or `agnes marketplace`'s own id scheme breaks
        through this tool."""
        mock_get = AsyncMock(return_value=_mock_resp({"row": {}, "detail": {}, "access": {}}))
        with patch("httpx.AsyncClient") as MC:
            MC.return_value.__aenter__.return_value.get = mock_get
            _run(tools["library_show"]("plugin", "mp/my-plugin"))
        assert mock_get.call_args.args[0] == "http://internal/api/library/plugin/mp/my-plugin"


class TestLibraryPathTraversalGuard:
    """final-review I-2: an f-string interpolation of `kind`/`item_id` let
    `library_show(kind="..", item_id="../api/admin/users")` build a URL
    httpx's parser collapsed to `/api/admin/users` — an arbitrary-path GET
    with the caller's own bearer token, through a tool declared `read_only`
    and scoped to "the Library". This drives the traversal attempt through
    the SAME `library_show` function `TestLibraryShowAddRemove` exercises,
    proving both that the outgoing request URL is the ENCODED, harmless one
    and that a real ASGI app answers a typed 404 rather than 500/200."""

    def test_traversal_attempt_hits_the_encoded_path_not_another_route(self, tools):
        # No real network call: assert on the URL httpx.AsyncClient.get was
        # actually invoked with, which is what would go over the wire.
        mock_get = AsyncMock(return_value=_mock_resp({"detail": {"error": "not_found"}}, status=404))
        with patch("httpx.AsyncClient") as MC:
            MC.return_value.__aenter__.return_value.get = mock_get
            with pytest.raises(Exception):  # noqa: B017 - _raise_for_status_with_detail raises on the 404 mock
                _run(tools["library_show"]("..", "../api/admin/users"))
        called_url = mock_get.call_args.args[0]
        assert called_url == "http://internal/api/library/%2E%2E/%2E%2E/api/admin/users"
        assert "/api/admin" not in called_url.split("/api/library/", 1)[1].split("%2E")[0]


def test_traversal_attempt_answers_a_typed_404_through_a_real_asgi_app(e2e_env, shared_app, monkeypatch):
    """End-to-end proof (final-review I-2): route the tool's internal
    `httpx.AsyncClient()` self-call into the REAL app via `ASGITransport`
    (same idiom as `tests/test_agent_profiles_mcp_parity.py`'s `mcp_env`
    fixture) and confirm the traversal attempt reaches `/api/library` and
    gets a typed 404 — never a 500, and never `/api/admin/users`'s own
    response.

    `e2e_env` redirects `DATA_DIR` to a fresh `tmp_path` (`tests/
    conftest.py`) — required here: `shared_app` alone does not isolate
    per-test state, and a fixed user id written straight to `get_system_db()`
    without it collided with a leftover row from an earlier run against the
    same on-disk DuckDB."""
    pytest.importorskip("mcp", reason="mcp package not installed")
    import hashlib
    import uuid

    import httpx as httpx_mod

    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories.access_tokens import AccessTokenRepository
    from src.repositories.users import UserRepository

    conn = get_system_db()
    try:
        UserRepository(conn).create(id="traversal_user", email="traversal@test.local", name="Traversal")
        tid = str(uuid.uuid4())
        pat = create_access_token("traversal_user", "traversal@test.local", token_id=tid, typ="pat")
        AccessTokenRepository(conn).create(
            id=tid,
            user_id="traversal_user",
            name="traversal-pat",
            token_hash=hashlib.sha256(pat.encode()).hexdigest(),
            prefix=tid.replace("-", "")[:8],
            expires_at=None,
        )
    finally:
        conn.close()

    app = shared_app
    real_async_client = httpx_mod.AsyncClient

    def _asgi_async_client(*args, **kwargs):
        return real_async_client(transport=httpx_mod.ASGITransport(app=app), base_url="http://t")

    monkeypatch.setattr(httpx_mod, "AsyncClient", _asgi_async_client)

    import app.api.mcp_http as mcp_mod

    token = mcp_mod._current_token.set(pat)
    try:
        with pytest.raises(httpx_mod.HTTPStatusError) as excinfo:
            _run(mcp_mod.library_show(kind="..", item_id="../api/admin/users"))
    finally:
        mcp_mod._current_token.reset(token)

    resp = excinfo.value.response
    assert resp.status_code == 404, (
        f"traversal must answer the Library's own typed 404, not another route's response "
        f"(got {resp.status_code}: {resp.text[:200]})"
    )
    assert resp.json()["detail"]["error"] == "not_found"
