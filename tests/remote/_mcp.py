from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from src.artifacts.agent_access import FENCE_BEGIN, FENCE_END
from tests.remote._client import RemoteClient, brief, json_or_none

MCP_PATH = "/api/mcp/http"
MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
CLIENT_INFO = {"name": "agnes-rc-regression", "version": "1"}
FENCED_TEXT_RE = re.compile(
    rf"{re.escape(FENCE_BEGIN)} (?P<nonce>[0-9a-f]{{16}})>>>\n(?P<text>.*)\n{re.escape(FENCE_END)} (?P=nonce)>>>",
    re.DOTALL,
)


class McpError(AssertionError):
    pass


@dataclass
class ToolResult:
    is_error: bool
    payload: Any
    text: str


@dataclass
class McpSession:
    client: RemoteClient
    headers: dict[str, str] = field(default_factory=lambda: dict(MCP_HEADERS))
    next_id: int = 1

    def _post(self, payload: dict) -> httpx.Response:
        return self.client.post(MCP_PATH, json=payload, headers=self.headers, follow_redirects=True)

    def initialize(self) -> McpSession:
        response = self._post(
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {"protocolVersion": MCP_PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO},
            }
        )
        if response.status_code != 200:
            raise McpError(f"MCP initialize must answer 200 for {self.client.label}; {brief(response)}")
        session_id = response.headers.get("mcp-session-id")
        if session_id:
            self.headers["Mcp-Session-Id"] = session_id
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return self

    def rpc(self, method: str, params: dict) -> dict:
        request_id = self.next_id
        self.next_id += 1
        response = self._post({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        if response.status_code != 200:
            raise McpError(f"MCP {method} must answer 200 for {self.client.label}; {brief(response)}")
        reply = next((m for m in rpc_messages(response) if m.get("id") == request_id), None)
        if reply is None:
            raise McpError(f"MCP {method} returned no reply for id={request_id}")
        if "error" in reply:
            error = reply.get("error") or {}
            return {"_rpc_error": {"code": error.get("code"), "message": str(error.get("message", ""))[:200]}}
        return reply.get("result") or {}

    def tool_names(self) -> list[str]:
        names: list[str] = []
        cursor = None
        while True:
            result = self.rpc("tools/list", {"cursor": cursor} if cursor else {})
            if "_rpc_error" in result:
                raise McpError(f"MCP tools/list failed for {self.client.label}: {result['_rpc_error']}")
            names += [str(t.get("name")) for t in result.get("tools") or [] if isinstance(t, dict)]
            cursor = result.get("nextCursor")
            if not cursor:
                return names

    def call(self, name: str, arguments: dict | None = None) -> ToolResult:
        result = self.rpc("tools/call", {"name": name, "arguments": arguments or {}})
        if "_rpc_error" in result:
            return ToolResult(is_error=True, payload=None, text=result["_rpc_error"]["message"])
        text = "".join(
            str(c.get("text", ""))
            for c in result.get("content") or []
            if isinstance(c, dict) and c.get("type") == "text"
        )
        payload = result.get("structuredContent")
        if isinstance(payload, dict) and set(payload) == {"result"}:
            payload = payload["result"]
        if payload is None:
            try:
                payload = json.loads(text)
            except (json.JSONDecodeError, ValueError):
                payload = None
        return ToolResult(is_error=bool(result.get("isError")), payload=payload, text=text)


def rpc_messages(response: httpx.Response) -> list[dict]:
    if "text/event-stream" in response.headers.get("content-type", ""):
        messages = []
        for line in response.text.splitlines():
            if line.startswith("data:"):
                try:
                    messages.append(json.loads(line[len("data:") :].strip()))
                except json.JSONDecodeError:
                    continue
        return [m for m in messages if isinstance(m, dict)]
    body = json_or_none(response)
    if isinstance(body, list):
        return [m for m in body if isinstance(m, dict)]
    return [body] if isinstance(body, dict) else []


def open_session(client: RemoteClient) -> McpSession:
    return McpSession(client).initialize()


def unfence(value: object) -> str | None:
    match = FENCED_TEXT_RE.fullmatch(value) if isinstance(value, str) else None
    return match["text"] if match else None
