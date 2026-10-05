"""Mock GitHub-like and Linear-like MCP servers for the coding-agent demo.

One module, two servers, picked by ``MOCK_KIND`` (``github`` | ``linear``).
Both are FastMCP streamable-HTTP servers (at ``/mcp``) that record every
call with the ``Authorization`` header it arrived with — the demo asserts
that an unattended agent run reached them with the AGENT's own credential
(``agent_credentials``), never the owner's shared one.

``github`` (mirrors the shape of GitHub's MCP server tools):
  - ``get_issue(owner, repo, issue_number)``            read
  - ``list_pull_requests(owner, repo)``                 read
  - ``create_pull_request(owner, repo, title, head, base, body, draft)``
    WRITE — refuses unless ``head`` exists as a branch on the local git
    server (``GIT_SERVER_URL``/_refs/…), exactly like the real API refuses a
    PR for a branch that was never pushed.

``linear`` (mirrors the shape of Linear's MCP server tools):
  - ``get_issue(id)``                                   read
  - ``list_comments(issueId)``                          read
  - ``save_comment(issueId, body)``                     WRITE

Plain routes next to ``/mcp``: ``GET /_calls``, ``POST /_reset``,
``GET /_state`` (PRs / comments), ``GET /_health``.

Nothing here is a real credential or a real repository.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse

KIND = os.environ.get("MOCK_KIND", "github")
PORT = int(os.environ.get("MOCK_MCP_PORT", "8770"))
GIT_SERVER_URL = os.environ.get("GIT_SERVER_URL", "http://git-server:9000")

_LOCK = threading.Lock()
_CALLS: list[dict[str, Any]] = []
_PRS: list[dict[str, Any]] = []
_COMMENTS: list[dict[str, Any]] = [
    {
        "id": "c-0",
        "issueId": "DEMO-1",
        "body": "add(2, 3) returns -1 in production. Can the bot take this?",
        "user": "Pat Product",
        "createdAt": "2026-09-24T09:00:00Z",
    }
]
_ISSUES = {
    "DEMO-1": {
        "identifier": "DEMO-1",
        "title": "add() returns the difference instead of the sum",
        "description": "`demo_component.add(2, 3)` returns -1. Expected 5. Repo: acme/demo-component.",
        "state": "Todo",
        "url": "https://linear.app/acme/issue/DEMO-1",
    }
}

#: Upstream annotations, as GitHub's and Linear's own MCP servers send them.
_READ = ToolAnnotations(readOnlyHint=True)
_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)

mcp = MCPServer(f"mock-{KIND}")


def _record(ctx: Context, tool: str, arguments: dict[str, Any]) -> None:
    auth = ""
    request = getattr(ctx.request_context, "request", None)
    if request is not None:
        auth = request.headers.get("authorization", "")
    with _LOCK:
        _CALLS.append({"at": time.time(), "tool": tool, "arguments": arguments, "authorization": auth})


def _branch_exists(owner: str, repo: str, branch: str) -> bool:
    with urllib.request.urlopen(f"{GIT_SERVER_URL}/_refs/{owner}/{repo}", timeout=10) as resp:
        refs = json.loads(resp.read())["refs"]
    return f"refs/heads/{branch}" in refs


if KIND == "github":

    @mcp.tool(annotations=_READ)
    def get_issue(owner: str, repo: str, issue_number: int, ctx: Context = None) -> str:  # type: ignore[assignment]
        """Get details of a specific issue in a GitHub repository."""
        _record(ctx, "get_issue", {"owner": owner, "repo": repo, "issue_number": issue_number})
        return json.dumps({"number": issue_number, "title": "example issue", "state": "open"})

    @mcp.tool(annotations=_READ)
    def list_pull_requests(owner: str, repo: str, ctx: Context = None) -> str:  # type: ignore[assignment]
        """List pull requests in a GitHub repository."""
        _record(ctx, "list_pull_requests", {"owner": owner, "repo": repo})
        with _LOCK:
            return json.dumps([p for p in _PRS if p["repo"] == f"{owner}/{repo}"])

    @mcp.tool(annotations=_WRITE)
    def create_pull_request(
        owner: str,
        repo: str,
        title: str,
        head: str,
        base: str = "main",
        body: str = "",
        draft: bool = False,
        ctx: Context = None,  # type: ignore[assignment]
    ) -> str:
        """Create a new pull request in a GitHub repository."""
        args = {"owner": owner, "repo": repo, "title": title, "head": head, "base": base, "body": body, "draft": draft}
        _record(ctx, "create_pull_request", args)
        if not _branch_exists(owner, repo, head):
            raise ValueError(f"Validation Failed: head branch {head!r} does not exist on {owner}/{repo}")
        with _LOCK:
            number = len(_PRS) + 1
            pr = {
                **args,
                "repo": f"{owner}/{repo}",
                "number": number,
                "html_url": f"https://github.com/{owner}/{repo}/pull/{number}",
                "state": "open",
                "authorization": _CALLS[-1]["authorization"],
            }
            _PRS.append(pr)
        return pr["html_url"]

else:

    @mcp.tool(annotations=_READ)
    def get_issue(id: str, ctx: Context = None) -> str:  # type: ignore[assignment]
        """Retrieve an issue by its identifier (for example DEMO-1)."""
        _record(ctx, "get_issue", {"id": id})
        issue = _ISSUES.get(id)
        if issue is None:
            raise ValueError(f"issue {id!r} not found")
        return json.dumps(issue)

    @mcp.tool(annotations=_READ)
    def list_comments(issueId: str, ctx: Context = None) -> str:  # type: ignore[assignment]
        """List the comments of an issue."""
        _record(ctx, "list_comments", {"issueId": issueId})
        with _LOCK:
            return json.dumps([c for c in _COMMENTS if c["issueId"] == issueId])

    @mcp.tool(annotations=_WRITE)
    def save_comment(issueId: str, body: str, ctx: Context = None) -> str:  # type: ignore[assignment]
        """Create a comment on an issue."""
        _record(ctx, "save_comment", {"issueId": issueId, "body": body})
        with _LOCK:
            comment = {
                "id": f"c-{len(_COMMENTS)}",
                "issueId": issueId,
                "body": body,
                "user": "coder-bot",
                "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "authorization": _CALLS[-1]["authorization"],
            }
            _COMMENTS.append(comment)
        return json.dumps({"id": comment["id"], "url": f"https://linear.app/acme/issue/{issueId}#{comment['id']}"})


@mcp.custom_route("/_calls", methods=["GET"])
async def _calls(_request: Request) -> JSONResponse:
    with _LOCK:
        return JSONResponse({"calls": list(_CALLS)})


@mcp.custom_route("/_state", methods=["GET"])
async def _state(_request: Request) -> JSONResponse:
    with _LOCK:
        return JSONResponse({"pull_requests": list(_PRS), "comments": list(_COMMENTS)})


@mcp.custom_route("/_reset", methods=["POST"])
async def _reset(_request: Request) -> JSONResponse:
    with _LOCK:
        _CALLS.clear()
    return JSONResponse({"ok": True})


@mcp.custom_route("/_health", methods=["GET"])
async def _health(_request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host="0.0.0.0",
        port=PORT,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        stateless_http=True,
        json_response=True,
    )
