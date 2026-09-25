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

from mcp.server.fastmcp import FastMCP

from app.api.mcp.foundation_tools import _path_segment, register_foundation_tools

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
        kwargs.setdefault("event_hooks", {"request": [_record]})
        return real_client(*args, **kwargs)

    mcp = FastMCP("test")
    register_foundation_tools(mcp, base_url=BASE_URL, headers_fn=lambda: {"Authorization": f"Bearer {token}"})
    tools = {name: mcp._tool_manager.get_tool(name).fn for name in ("schema", "admin_job_get", "data_app_get")}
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
            ("data_app_get", {"slug": TRAVERSAL}, "/api/data-apps/"),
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

    @pytest.mark.parametrize("tool,kwargs", [("schema", {"table_id": ".."}), ("admin_job_get", {"job_id": ".."})])
    def test_bare_dot_dot_is_spelled_out(self, harness, tool, kwargs):
        with pytest.raises(httpx.HTTPStatusError) as exc:
            _run(harness["tools"][tool](**kwargs))
        assert exc.value.response.status_code in (400, 404)
        raw_path = harness["sent"][0].url.raw_path.decode()
        assert raw_path.endswith("/%2E%2E")
