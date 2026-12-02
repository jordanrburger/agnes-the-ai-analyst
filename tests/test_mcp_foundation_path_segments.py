"""Every caller-controlled URL path segment in the MCP foundation tools is
percent-encoded before it reaches the request line.

The tools build their requests as f-strings over ``base_url`` and their own
arguments. An argument interpolated raw is a path-traversal primitive: httpx
applies RFC 3986 dot-segment removal, so ``admin_job_get(job_id="../admin/
users")`` used to become ``GET /api/admin/users`` with the caller's own
bearer token — a ``read_only`` tool scoped to one resource turned into "GET
any server path as the caller". ``_path_segment`` is the one helper every
interpolated segment goes through; this file drives three tools through the
REAL FastAPI app (``httpx.ASGITransport``) with traversal arguments and
asserts the request line carries the encoded segment and the intended route
answers 404/400 — never another route.
"""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from mcp.server.mcpserver import MCPServer

from app.api.mcp.foundation_tools import _path_segment, register_foundation_tools
from src.mcp_tooling import surface_tool_failure_reasons

BASE_URL = "http://internal"


class TestPathSegment:
    @pytest.mark.parametrize(
        ("raw", "encoded"),
        [
            ("plain_id", "plain_id"),
            ("a/b", "a%2Fb"),
            ("../admin/users", "..%2Fadmin%2Fusers"),
            ("..", "%2E%2E"),
            (".", "%2E"),
            ("x?y#z", "x%3Fy%23z"),
            (7, "7"),
        ],
    )
    def test_encodes_reserved_and_dot_segments(self, raw, encoded):
        assert _path_segment(raw) == encoded

    def test_encoded_segment_never_normalizes_away(self):
        """The property the whole file relies on: whatever the segment, httpx
        keeps the request inside the intended route prefix."""
        for raw in ("..", "../../api/admin/users", "./x", "a/../../b"):
            raw_path = httpx.URL(f"{BASE_URL}/api/jobs/{_path_segment(raw)}").raw_path.decode()
            assert raw_path == f"/api/jobs/{_path_segment(raw)}"
            assert "/" not in raw_path[len("/api/jobs/") :]


_TOOLS = ("schema", "admin_job_get", "data_app_get", "collection_file_read", "agent_run_get", "store_delete")


@pytest.fixture
def harness(seeded_app):
    """Foundation tools registered against the real app: ``httpx.AsyncClient``
    is swapped for one whose transport is the seeded FastAPI app, and every
    request line it sends is recorded."""
    app = seeded_app["client"].app
    token = seeded_app["admin_token"]
    sent: list[httpx.Request] = []
    real_client = httpx.AsyncClient  # the patch below replaces the module attribute itself

    async def _record(request: httpx.Request) -> None:
        sent.append(request)

    def _client_factory(*args, **kwargs):
        kwargs.setdefault("transport", httpx.ASGITransport(app=app))
        hooks = kwargs.setdefault("event_hooks", {})
        hooks["request"] = [*hooks.get("request", []), _record]
        return real_client(*args, **kwargs)

    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url=BASE_URL, headers_fn=lambda: {"Authorization": f"Bearer {token}"})
    tools = {name: mcp._tool_manager.get_tool(name).fn for name in _TOOLS}
    with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=_client_factory):
        yield {"tools": tools, "sent": sent, "client": seeded_app["client"], "token": token}


def _run(coro):
    return asyncio.run(coro)


class TestTraversalArgumentsStayOnTheirRoute:
    TRAVERSAL = "../../api/admin/server-config"

    def test_control_the_target_route_would_have_answered(self, harness):
        """Without encoding the traversal lands on an admin route that DOES
        answer this caller — that is what makes the assertions below mean
        something."""
        # httpx normalizes the dot segments before the app ever sees them.
        assert httpx.URL(f"{BASE_URL}/api/jobs/{self.TRAVERSAL}").path == "/api/admin/server-config"
        r = harness["client"].get("/api/admin/server-config", headers={"Authorization": f"Bearer {harness['token']}"})
        assert r.status_code == 200

    @pytest.mark.parametrize(
        ("tool", "kwargs", "prefix"),
        [
            ("schema", {"table_id": TRAVERSAL}, "/api/v2/schema/"),
            ("admin_job_get", {"job_id": TRAVERSAL}, "/api/jobs/"),
        ],
    )
    def test_request_line_is_encoded_and_route_answers_not_found(self, harness, tool, kwargs, prefix):
        with pytest.raises(httpx.HTTPStatusError) as exc:
            _run(harness["tools"][tool](**kwargs))
        assert exc.value.response.status_code in (400, 404), exc.value.response.text
        assert len(harness["sent"]) == 1
        raw_path = harness["sent"][0].url.raw_path.decode()
        assert raw_path == f"{prefix}{_path_segment(self.TRAVERSAL)}"
        assert "/api/admin/server-config" not in raw_path

    def test_data_app_tools_refuse_the_traversal_before_any_request(self, harness):
        with pytest.raises(ValueError):
            _run(harness["tools"]["data_app_get"](slug=self.TRAVERSAL))
        assert harness["sent"] == []

    @pytest.mark.parametrize("tool,kwargs", [("schema", {"table_id": ".."}), ("admin_job_get", {"job_id": ".."})])
    def test_bare_dot_dot_is_spelled_out(self, harness, tool, kwargs):
        with pytest.raises(httpx.HTTPStatusError) as exc:
            _run(harness["tools"][tool](**kwargs))
        assert exc.value.response.status_code in (400, 404)
        raw_path = harness["sent"][0].url.raw_path.decode()
        assert raw_path.endswith("/%2E%2E")

    @pytest.mark.parametrize(
        ("tool", "kwargs", "expected_path"),
        [
            # Nested routes: every segment is encoded on its own, so a
            # traversal in EITHER position stays inside the route.
            (
                "collection_file_read",
                {"collection_id": "c1", "file_id": TRAVERSAL},
                f"/api/collections/c1/files/{_path_segment(TRAVERSAL)}/preview",
            ),
            (
                "collection_file_read",
                {"collection_id": TRAVERSAL, "file_id": "f1"},
                f"/api/collections/{_path_segment(TRAVERSAL)}/files/f1/preview",
            ),
            (
                "agent_run_get",
                {"slug": "..", "run_id": TRAVERSAL},
                f"/api/v1/agents/%2E%2E/runs/{_path_segment(TRAVERSAL)}",
            ),
            # A mutation: a DELETE must never be steered onto another resource.
            ("store_delete", {"entity_id": TRAVERSAL}, f"/api/store/entities/{_path_segment(TRAVERSAL)}"),
        ],
    )
    def test_nested_and_mutating_routes_stay_on_their_route(self, harness, tool, kwargs, expected_path):
        with pytest.raises(httpx.HTTPStatusError) as exc:
            _run(harness["tools"][tool](**kwargs))
        # Starlette routes on the DECODED path, so an encoded `/` inside one
        # segment can make a DELETE fall through to the web UI's GET-only
        # `/{full_path:path}` catch-all, which answers 405 — still no handler
        # ran and no other resource was touched.
        assert exc.value.response.status_code in (400, 404, 405), exc.value.response.text
        assert len(harness["sent"]) == 1
        assert harness["sent"][0].url.raw_path.decode().split("?")[0] == expected_path


class TestGlossaryGet:
    @pytest.mark.parametrize("term_id", ["../admin/users", "a/../b", "", "revenue/", "/x", "./x"])
    def test_dot_and_empty_segments_are_refused_before_any_request(self, term_id):
        sent: list[httpx.Request] = []

        async def _record(request: httpx.Request) -> None:
            sent.append(request)

        real_client = httpx.AsyncClient

        def _client_factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(lambda r: httpx.Response(200, json={}))
            kwargs["event_hooks"] = {"request": [_record]}
            return real_client(*args, **kwargs)

        mcp = MCPServer("t")
        surface_tool_failure_reasons(mcp)
        register_foundation_tools(mcp, base_url=BASE_URL, headers_fn=lambda: {})
        with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", _client_factory):
            with pytest.raises(Exception, match="dot path segments|glossary term id"):
                _run(mcp.call_tool("glossary_get", {"term_id": term_id}))
        assert sent == []

    def test_a_slash_id_is_forwarded_as_a_path(self):
        seen: list[str] = []

        real_client = httpx.AsyncClient

        def _client_factory(*args, **kwargs):
            def _handler(r: httpx.Request) -> httpx.Response:
                seen.append(r.url.path)
                return httpx.Response(200, json={"id": "revenue/mrr"})

            kwargs["transport"] = httpx.MockTransport(_handler)
            return real_client(*args, **kwargs)

        mcp = MCPServer("t")
        register_foundation_tools(mcp, base_url=BASE_URL, headers_fn=lambda: {})
        with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", _client_factory):
            _run(mcp.call_tool("glossary_get", {"term_id": "revenue/mrr"}))
        assert seen == ["/api/glossary/revenue/mrr"]
