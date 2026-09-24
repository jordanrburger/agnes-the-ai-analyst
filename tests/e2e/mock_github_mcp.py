"""Mock "GitHub-like" MCP server for the autonomous-agent E2E.

A FastMCP streamable-HTTP server (served at ``/mcp``) exposing two tools —
``create_pull_request(title, head, base)`` (the write an agent is approved
for) and ``get_issue(number)`` — that record every call together with the
``Authorization`` header the call arrived with. That header is the point:
the E2E asserts an unattended agent run reached this server with the
AGENT's own credential (``agent_credentials``), not its owner's.

Plain Starlette routes next to the MCP endpoint:

- ``GET /_calls``  → ``{"calls": [{"tool", "arguments", "authorization"}, ...]}``
- ``POST /_reset`` → clears the log
- ``GET /_health`` → ``{"ok": true}`` (compose healthcheck)

Nothing here is a real credential or a real repo: tokens are whatever the
test registered, and every "pull request" is a counter.

Run: ``python tests/e2e/mock_github_mcp.py`` (``MOCK_MCP_PORT``, default
8765). The e2e compose variant runs it as the ``mock-mcp`` service.
"""

from __future__ import annotations

import os
import threading
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse

_LOCK = threading.Lock()
_CALLS: list[dict[str, Any]] = []

mcp = FastMCP(
    "mock-github",
    host="0.0.0.0",
    port=int(os.environ.get("MOCK_MCP_PORT", "8765")),
    # The server is dialed by service name inside the compose network, so the
    # SDK's localhost-only Host check would refuse every call.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    stateless_http=True,
    json_response=True,
)


def _record(ctx: Context, tool: str, arguments: dict[str, Any]) -> int:
    auth = ""
    request = getattr(ctx.request_context, "request", None)
    if request is not None:
        auth = request.headers.get("authorization", "")
    with _LOCK:
        _CALLS.append({"tool": tool, "arguments": arguments, "authorization": auth})
        return len(_CALLS)


@mcp.tool()
def create_pull_request(title: str, head: str = "agent/branch", base: str = "main", ctx: Context = None) -> str:  # type: ignore[assignment]
    """Open a pull request (mock). Returns its number and URL."""
    number = _record(ctx, "create_pull_request", {"title": title, "head": head, "base": base})
    return f"created pull request #{number}: https://example.com/org/repo/pull/{number}"


@mcp.tool()
def get_issue(number: int, ctx: Context = None) -> str:  # type: ignore[assignment]
    """Read an issue (mock)."""
    _record(ctx, "get_issue", {"number": number})
    return f"issue #{number}: example issue"


@mcp.custom_route("/_calls", methods=["GET"])
async def _calls(_request: Request) -> JSONResponse:
    with _LOCK:
        return JSONResponse({"calls": list(_CALLS)})


@mcp.custom_route("/_reset", methods=["POST"])
async def _reset(_request: Request) -> JSONResponse:
    with _LOCK:
        _CALLS.clear()
    return JSONResponse({"ok": True})


@mcp.custom_route("/_health", methods=["GET"])
async def _health(_request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
