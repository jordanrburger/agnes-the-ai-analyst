from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Callable
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

CORE_TOOLS = frozenset(
    {
        "catalog",
        "schema",
        "describe",
        "query",
        "metrics_list",
        "metric_get",
        "knowledge_search",
        "validate_semantic_query",
        "get_semantic_context",
    }
)
MAX_TOOLS = 1024
MAX_REGISTERED = 256
MAX_SCHEMA_BYTES = 2_097_152
MAX_REPLY_BYTES = 8_388_608
SEARCH_TOOL = "agnes_tools_search"
PREFIX = "agnes-foundation-"
_NAME = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


def load_bootstrap() -> dict[str, dict[str, Any]]:
    raw = Path(__file__).with_name("copilot_core_tools.json").read_bytes()
    if len(raw) > MAX_SCHEMA_BYTES:
        raise ValueError("Core tool schema exceeds its bound")
    body = json.loads(raw)
    tools = body["tools"]
    if set(tools) != CORE_TOOLS or any(value.get("name") != name for name, value in tools.items()):
        raise ValueError("Core tool schema is incomplete")
    return tools


def _check_request(future: asyncio.Future, stop: asyncio.Event, authorize: Callable[[], Any] | None) -> None:
    if future.cancelled() or stop.is_set():
        raise asyncio.CancelledError
    if authorize is not None:
        authorize()


class LazyMcpClient:
    def __init__(self, config: dict[str, Any], timeout: float):
        url = config.get("url", "")
        parsed = urlsplit(url)
        if (
            config.get("type") != "http"
            or parsed.scheme != "http"
            or parsed.hostname != "127.0.0.1"
            or not parsed.port
            or parsed.path != "/agnes-foundation"
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
        ):
            raise ValueError("The scoped foundation loopback relay is required")
        headers = config.get("headers", {})
        if not isinstance(headers, dict) or any(
            not isinstance(k, str) or not isinstance(v, str) for k, v in headers.items()
        ):
            raise ValueError("Invalid relay headers")
        if (
            not isinstance(timeout, (int, float))
            or isinstance(timeout, bool)
            or not math.isfinite(timeout)
            or not 0 < timeout <= 600
        ):
            raise ValueError("Invalid tool deadline")
        self.url, self.headers, self.timeout = url, dict(headers), float(timeout)
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=8)
        self._lifecycle_lock = asyncio.Lock()
        self._owner: asyncio.Task | None = None
        self._catalog: dict[str, dict[str, Any]] | None = None
        self._closed = False
        self._bound_turn: str | None = None

    def _http_client(self, turn_id: str | None = None):
        import httpx2

        class LimitedStream(httpx2.AsyncByteStream):
            def __init__(self, source):
                self.source = source

            async def __aiter__(self):
                count = 0
                async for chunk in self.source:
                    count += len(chunk)
                    if count > MAX_REPLY_BYTES:
                        await self.source.aclose()
                        raise RuntimeError("MCP HTTP response exceeds its bound")
                    yield chunk

            async def aclose(self):
                await self.source.aclose()

        class LimitedTransport(httpx2.AsyncBaseTransport):
            def __init__(self, inner, allowed):
                self.inner, self.allowed = inner, allowed

            async def handle_async_request(self, request):
                if str(request.url) != self.allowed or request.method not in {"POST", "GET", "DELETE"}:
                    raise RuntimeError("MCP transport left its scoped relay")
                response = await self.inner.handle_async_request(request)
                return httpx2.Response(
                    response.status_code,
                    headers=response.headers,
                    stream=LimitedStream(response.stream),
                    extensions=response.extensions,
                    request=request,
                )

            async def aclose(self):
                await self.inner.aclose()

        return httpx2.AsyncClient(
            headers={**self.headers, **({"x-agnes-gateway-turn": turn_id} if turn_id is not None else {})},
            timeout=httpx2.Timeout(self.timeout),
            follow_redirects=False,
            trust_env=False,
            transport=LimitedTransport(self._transport(), self.url),
        )

    def _transport(self):
        import httpx2

        return httpx2.AsyncHTTPTransport(trust_env=False, retries=0)

    async def _serve(self, turn_id: str | None = None) -> None:
        from mcp import types
        from mcp.client.streamable_http import streamable_http_client

        from connectors.mcp.bounded_session import BoundedClientSession

        pending = None
        try:
            async with AsyncExitStack() as stack:
                http = await stack.enter_async_context(
                    self._http_client() if turn_id is None else self._http_client(turn_id)
                )
                read, write = await stack.enter_async_context(
                    streamable_http_client(self.url, http_client=http, max_sse_event_size=MAX_REPLY_BYTES)
                )
                session = await stack.enter_async_context(BoundedClientSession(read, write))
                await session.initialize()

                async def catalog():
                    tools = {}
                    cursor = None
                    for _ in range(8):
                        page = await session.list_tools(
                            params=types.PaginatedRequestParams(cursor=cursor) if cursor else None
                        )
                        for tool in page.tools:
                            if not _NAME.fullmatch(tool.name) or tool.name in tools:
                                raise RuntimeError("Invalid or duplicate MCP tool name")
                            tools[tool.name] = tool.model_dump(by_alias=True, exclude_none=True)
                        if len(tools) > MAX_TOOLS or len(json.dumps(tools).encode()) > MAX_SCHEMA_BYTES:
                            raise RuntimeError("MCP catalog exceeds its bound")
                        cursor = page.next_cursor
                        if not cursor:
                            self._catalog = tools
                            return tools
                    raise RuntimeError("MCP catalog exceeds its page bound")

                tools = None
                while True:
                    pending = await self._queue.get()
                    method, name, args, future, stop, authorize = pending
                    if future.cancelled():
                        pending = None
                        continue

                    _check_request(future, stop, authorize)
                    if tools is None or method == "list":
                        tools = await catalog()
                    result: Any
                    if method == "list":
                        _check_request(future, stop, authorize)
                        result = tools
                    else:
                        if name not in tools:
                            raise RuntimeError("The tool is unavailable in the current MCP catalog")
                        _check_request(future, stop, authorize)
                        result = await session.call_tool(name, args)
                        if not isinstance(result, types.CallToolResult):
                            raise RuntimeError("Interactive MCP input is unsupported")
                        result = result.model_dump(by_alias=True, exclude_none=True)
                        if len(json.dumps(result).encode()) > MAX_REPLY_BYTES:
                            raise RuntimeError("MCP result exceeds its bound")
                    if not future.done():
                        future.set_result(result)
                    pending = None
        except BaseException as exc:
            if pending is not None and not pending[3].done():
                pending[3].set_exception(exc)
            while not self._queue.empty():
                queued = self._queue.get_nowait()
                if not queued[3].done():
                    queued[3].set_exception(exc)
            if not isinstance(exc, asyncio.CancelledError):
                raise
        finally:
            self._catalog = None

    async def request(
        self,
        method: str,
        stop: asyncio.Event,
        name: str = "",
        args: dict | None = None,
        *,
        authorize: Callable[[], Any] | None = None,
        turn_id: str | None = None,
    ):
        if method not in {"list", "call"} or (method == "call" and authorize is None):
            raise ValueError("A current canonical tool authorization is required")
        async with self._lifecycle_lock:
            if self._closed or stop.is_set():
                raise asyncio.CancelledError
            if turn_id != self._bound_turn and self._owner is not None:
                self._owner.cancel()
                async with asyncio.timeout(3):
                    await asyncio.gather(self._owner, return_exceptions=True)
                self._owner = None
            self._bound_turn = turn_id
            if self._owner is None or self._owner.done():
                if self._owner is not None:
                    self._owner.result()
                self._owner = asyncio.create_task(self._serve() if turn_id is None else self._serve(turn_id))
            owner = self._owner
        future = asyncio.get_running_loop().create_future()
        stopped = asyncio.create_task(stop.wait())
        try:
            async with asyncio.timeout(self.timeout):
                await self._queue.put((method, name, args or {}, future, stop, authorize))
                done, _ = await asyncio.wait((future, stopped, owner), return_when=asyncio.FIRST_COMPLETED)
                if stopped in done:
                    raise asyncio.CancelledError
                if future in done:
                    return future.result()
                await owner
                raise RuntimeError("MCP transport closed before its reply")
        except BaseException:
            future.cancel()
            await self.close_transport()
            raise
        finally:
            stopped.cancel()
            await asyncio.gather(stopped, return_exceptions=True)

    async def close_transport(self) -> None:
        async with self._lifecycle_lock:
            owner = self._owner
            if owner is not None:
                owner.cancel()
                async with asyncio.timeout(3):
                    await asyncio.gather(owner, return_exceptions=True)
                self._owner = None

    async def aclose(self) -> None:
        self._closed = True
        await self.close_transport()


class LazyCanonicalTools:
    def __init__(
        self, bridge: Any, configs: dict[str, dict], base_tools: list, *, timeout: float, bootstrap: dict | None = None
    ):
        self.bridge = bridge
        self.config = dict(configs.get("agnes-foundation", {}))
        self.client = LazyMcpClient(self.config, timeout)
        self.base_tools = list(base_tools)
        self.registered = dict(bootstrap if bootstrap is not None else load_bootstrap())
        self.session = None
        self._registration_lock = asyncio.Lock()

    def _current(self, invocation: Any, *, turn_id: str | None = None) -> str:
        bridge = self.bridge
        canonical = (
            "ToolSearch"
            if invocation.tool_name == SEARCH_TOOL
            else "mcp__agnes-foundation__" + invocation.tool_name.removeprefix(PREFIX)
        )
        ident = invocation.tool_call_id
        if (
            not bridge.active
            or not bridge.turn_id
            or (turn_id is not None and bridge.turn_id != turn_id)
            or bridge.native_session_id is None
            or bridge.cancelled
            or bridge.closing
            or bridge.terminal
            or bridge.stop_signal.stop_requested.is_set()
            or invocation.agent_id is not None
            or invocation.session_id != bridge.native_session_id
            or bridge.tools.get(ident) != canonical
            or bridge.call_inputs.get(ident) != bridge.permission_key(canonical, invocation.arguments or {})
        ):
            raise RuntimeError("The tool invocation is no longer current")
        if ident not in bridge.approved_calls:
            raise RuntimeError("The canonical tool call has not passed approval")
        return bridge.turn_id

    async def _invoke(self, name: str, invocation: Any):
        from copilot import ToolResult
        from mcp.shared.exceptions import MCPError

        if getattr(self.bridge, "gateway_services", None) is not None:
            self.bridge.gateway_services.track_current()
        turn_id = self._current(invocation)
        if invocation.tool_name != PREFIX + name:
            raise RuntimeError("The canonical tool handler does not match its invocation")
        args = invocation.arguments
        if not isinstance(args, dict) or len(json.dumps(args).encode()) > 65_536:
            return ToolResult(result_type="failure", text_result_for_llm="Invalid tool arguments")
        try:
            result = await self.client.request(
                "call",
                self.bridge.stop_signal.stop_requested,
                name,
                args,
                authorize=lambda: self._current(invocation, turn_id=turn_id),
                turn_id=turn_id if getattr(self.bridge, "gateway_services", None) is not None else None,
            )
        except (ExceptionGroup, OSError, RuntimeError, TimeoutError, ValueError, MCPError):
            self._current(invocation, turn_id=turn_id)
            return ToolResult(
                result_type="failure",
                text_result_for_llm="The MCP call did not yield a verified result. Its outcome may be uncertain; check before repeating a write.",
            )
        self._current(invocation, turn_id=turn_id)
        text = "\n".join(part["text"] for part in result.get("content", []) if part.get("type") == "text")
        if not text and "structuredContent" in result:
            text = json.dumps(result["structuredContent"])
        return ToolResult(result_type="failure" if result.get("isError") else "success", text_result_for_llm=text)

    async def discover(self, invocation: Any):
        from copilot import ToolResult

        if getattr(self.bridge, "gateway_services", None) is not None:
            self.bridge.gateway_services.track_current()
        turn_id = self._current(invocation)
        if invocation.tool_name != SEARCH_TOOL:
            raise RuntimeError("The metadata handler does not match its invocation")
        args = invocation.arguments
        if not isinstance(args, dict) or set(args) - {"query", "names"}:
            raise RuntimeError("Invalid tool discovery arguments")
        query, names = args.get("query", ""), args.get("names", [])
        if (
            not isinstance(query, str)
            or len(query) > 200
            or not isinstance(names, list)
            or len(names) > 8
            or any(not isinstance(name, str) or not _NAME.fullmatch(name) for name in names)
        ):
            raise RuntimeError("Invalid tool discovery request")
        catalog = await self.client.request(
            "list",
            self.bridge.stop_signal.stop_requested,
            authorize=lambda: self._current(invocation, turn_id=turn_id),
            turn_id=turn_id if getattr(self.bridge, "gateway_services", None) is not None else None,
        )
        self._current(invocation, turn_id=turn_id)
        words = query.casefold().split()
        ranked = sorted(
            catalog,
            key=lambda name: (
                -sum(word in (name + " " + catalog[name].get("description", "")).casefold() for word in words),
                name,
            ),
        )
        chosen = (
            names
            or [
                name
                for name in ranked
                if not words
                or any(word in (name + " " + catalog[name].get("description", "")).casefold() for word in words)
            ][:8]
        )
        if any(name not in catalog for name in chosen):
            raise RuntimeError("A requested tool is unavailable")
        async with self._registration_lock:
            self._current(invocation, turn_id=turn_id)
            if len(set(self.registered) | set(chosen)) > MAX_REGISTERED or self.session is None:
                raise RuntimeError("Tool registration is unavailable")
            self.registered = {**self.registered, **{name: catalog[name] for name in chosen}}
            await self.session.set_tools(self.definitions())
        self._current(invocation, turn_id=turn_id)
        return ToolResult(
            text_result_for_llm=json.dumps(
                {
                    "tools": [
                        {"name": PREFIX + name, "description": catalog[name].get("description", "")[:500]}
                        for name in chosen
                    ],
                    "catalog_count": len(catalog),
                    "more_available": len(catalog) > len(chosen),
                }
            )
        )

    def definitions(self) -> list:
        from copilot import Tool

        tools = list(self.base_tools)
        tools.append(
            Tool(
                name=SEARCH_TOOL,
                description="Discover currently accessible Agnes tools by capability or exact names and register concrete canonical tools. Use for agent creation, skills, schedules, jobs and every capability not already listed. This reads metadata and performs no discovered action.",
                handler=self.discover,
                skip_permission=True,
                defer="never",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "maxLength": 200},
                        "names": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
                    },
                    "additionalProperties": False,
                },
            )
        )
        for name, meta in sorted(self.registered.items()):

            async def invoke(invocation, actual=name):
                return await self._invoke(actual, invocation)

            tools.append(
                Tool(
                    name=PREFIX + name,
                    description=meta.get("description") or name,
                    parameters=meta.get("inputSchema") or {"type": "object", "properties": {}},
                    handler=invoke,
                    skip_permission=True,
                    defer="never",
                )
            )
        return tools

    async def bind(self, session: Any, *, resumed: bool, stop: asyncio.Event | None = None) -> None:
        self.session = session
        if resumed:
            await self.client.close_transport()
            catalog = await self.client.request(
                "list", stop if stop is not None else self.bridge.stop_signal.stop_requested
            )
            self.registered = {name: catalog[name] for name in self.registered if name in catalog}
            await session.set_tools(self.definitions())

    async def aclose(self) -> None:
        self.session = None
        await self.client.aclose()
