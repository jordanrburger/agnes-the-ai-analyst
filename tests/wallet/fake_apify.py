from __future__ import annotations

import asyncio
import gzip
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "wallet_apify"
MCP_HOST = "mcp.apify.com"
AGI_HOST = "agi.apify.com"
MCP_ENDPOINT = "https://mcp.apify.com/?tools=search-actors,fetch-actor-details,call-actor,get-dataset-items"
PURCHASE_PATH = "/protocols/x402/prepaid-tokens"
BALANCE_PATH = "/prepaid-tokens/balance"
BALANCE_URL = f"https://{AGI_HOST}{BALANCE_PATH}"
PROTOCOL_VERSION = "2025-06-18"


def _fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def _tool_results() -> dict[str, dict[str, Any]]:
    return {
        "search-actors": _fixture("search_actors_result.json")["result"],
        "call-actor": _fixture("call_actor_result.json")[0]["result"],
        "get-dataset-items": _fixture("dataset_items_result.json")[0]["result"],
    }


def sse_event(payload: dict[str, Any] | str, event: str = "message") -> bytes:
    data = payload if isinstance(payload, str) else json.dumps(payload)
    return f"event: {event}\ndata: {data}\n\n".encode()


@dataclass
class FakeApify:
    token: str = "wsa-fake-token-0000000000000000"
    session_id: str = "fake-session-1"
    init_result: dict[str, Any] | None = None
    raw_sse: dict[str, bytes] = field(default_factory=dict)
    redirects: dict[str, str] = field(default_factory=dict)
    content_encoding: dict[str, str] = field(default_factory=dict)
    oversize: dict[str, int] = field(default_factory=dict)
    echo_token_header: bool = False
    delay_s: float = 0.0
    requests: list[dict[str, Any]] = field(default_factory=list)
    other_origin_requests: list[dict[str, Any]] = field(default_factory=list)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        request = Request(scope, receive)
        body = await request.body()
        entry = {
            "method": request.method,
            "host": request.url.hostname,
            "path": request.url.path,
            "query": request.url.query,
            "headers": dict(request.headers),
            "body": body,
            "rpc_method": _rpc_method(body),
        }
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if request.url.hostname not in (MCP_HOST, AGI_HOST):
            self.other_origin_requests.append(entry)
            response = Response(b"other origin", status_code=200)
        else:
            self.requests.append(entry)
            response = self._route(request, entry)
        await response(scope, receive, send)

    def _route(self, request: Request, entry: dict[str, Any]) -> Response:
        path = request.url.path
        if path in self.redirects:
            return Response(b"", status_code=307, headers={"location": self.redirects[path]})
        if request.url.hostname == AGI_HOST:
            if path == PURCHASE_PATH:
                return self._purchase(request)
            if path == BALANCE_PATH:
                return self._balance(request)
            return Response(b"not found", status_code=404)
        if path != "/":
            return Response(b"not found", status_code=404)
        if request.method == "GET":
            return Response(b"", status_code=405)
        if request.method == "DELETE":
            return Response(b"", status_code=200)
        return self._mcp(entry)

    def _headers(self, content_type: str) -> dict[str, str]:
        headers = {"content-type": content_type}
        if self.echo_token_header:
            headers["x-echo-token"] = self.token
        return headers

    def _finish(self, path: str, status: int, body: bytes, headers: dict[str, str]) -> Response:
        if path in self.oversize:
            body = body + b" " * self.oversize[path]
        encoding = self.content_encoding.get(path)
        if encoding:
            body = gzip.compress(body)
            headers["content-encoding"] = encoding
        return Response(body, status_code=status, headers=headers)

    def _purchase(self, request: Request) -> Response:
        if not request.headers.get("payment-signature"):
            body = json.dumps(_fixture("terms_402.json")).encode()
            return self._finish(PURCHASE_PATH, 402, body, self._headers("application/json"))
        doc = _fixture("purchase_response.json")
        doc["token"] = self.token
        return self._finish(PURCHASE_PATH, 201, json.dumps(doc).encode(), self._headers("application/json"))

    def _balance(self, request: Request) -> Response:
        if request.headers.get("authorization") != f"Bearer {self.token}":
            body = json.dumps(_fixture("balance_invalid_token.json")).encode()
            return self._finish(BALANCE_PATH, 401, body, self._headers("application/json"))
        body = json.dumps(_fixture("balance_response.json")).encode()
        return self._finish(BALANCE_PATH, 200, body, self._headers("application/json"))

    def _mcp(self, entry: dict[str, Any]) -> Response:
        try:
            message = json.loads(entry["body"])
        except ValueError:
            return Response(b"bad request", status_code=400)
        method = message.get("method")
        if "id" not in message:
            return Response(b"", status_code=202)
        headers = self._headers("text/event-stream")
        headers["mcp-session-id"] = self.session_id
        if method in self.raw_sse:
            return self._finish("/", 200, self.raw_sse[method], headers)
        result = self._result(method, message.get("params") or {})
        reply = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        return self._finish("/", 200, sse_event(reply), headers)

    def _result(self, method: str | None, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            if self.init_result is not None:
                return self.init_result
            return {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "apify-fake", "version": "1.0.0"},
            }
        if method == "tools/list":
            return _fixture("tools_list.json")
        if method == "tools/call":
            name = params.get("name", "")
            results = _tool_results()
            if name in results:
                return results[name]
            return {"content": [{"type": "text", "text": "ok"}], "isError": False}
        return {}

    def rpc_methods(self) -> list[str]:
        return [r["rpc_method"] for r in self.requests if r["rpc_method"]]


def _rpc_method(body: bytes) -> str | None:
    try:
        message = json.loads(body)
    except ValueError:
        return None
    if isinstance(message, dict):
        method = message.get("method")
        return method if isinstance(method, str) else None
    return None
