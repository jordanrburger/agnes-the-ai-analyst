from __future__ import annotations

import asyncio
import contextlib

import httpx
from fastapi import Request, WebSocket
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

ALLOWED_PORTS = frozenset({*range(6080, 6089), 8931})
NEVER_FORWARD = frozenset({"x-runner-token"})
NEVER_RELAY_BACK = frozenset({"set-cookie", "set-cookie2"})
CALLER_CREDENTIALS = frozenset({"x-runner-token", "authorization", "cookie"})
HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "host",
    }
)
CONNECT_TIMEOUT_SECONDS = 10.0


def _forwardable(headers, drop: frozenset[str] = frozenset()) -> list[tuple[str, str]]:
    return [(key, value) for key, value in headers if key.lower() not in HOP_BY_HOP and key.lower() not in drop]


async def proxy_http(
    request: Request, target: str, upstream_headers: dict[str, str] | None = None
) -> StreamingResponse:
    client = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=CONNECT_TIMEOUT_SECONDS), follow_redirects=False)
    if upstream_headers is None:
        outgoing = _forwardable(request.headers.items(), NEVER_FORWARD)
    else:
        outgoing = _forwardable(request.headers.items(), CALLER_CREDENTIALS) + list(upstream_headers.items())
    upstream_request = client.build_request(
        request.method,
        target,
        headers=outgoing,
        content=request.stream(),
    )
    try:
        upstream = await client.send(upstream_request, stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise

    async def close() -> None:
        await upstream.aclose()
        await client.aclose()

    response = StreamingResponse(
        upstream.aiter_raw(), status_code=upstream.status_code, background=BackgroundTask(close)
    )
    response.raw_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in _forwardable(upstream.headers.multi_items(), NEVER_RELAY_BACK)
    ]
    return response


async def _client_to_upstream(websocket: WebSocket, upstream) -> None:
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return
        if message.get("bytes") is not None:
            await upstream.send(message["bytes"])
        elif message.get("text") is not None:
            await upstream.send(message["text"])


async def _upstream_to_client(websocket: WebSocket, upstream) -> None:
    async for message in upstream:
        if isinstance(message, bytes):
            await websocket.send_bytes(message)
        else:
            await websocket.send_text(message)


async def proxy_ws(websocket: WebSocket, target: str, upstream_headers: dict[str, str] | None = None) -> None:
    headers = {}
    if upstream_headers is not None:
        headers.update(upstream_headers)
    else:
        authorization = websocket.headers.get("authorization")
        if authorization:
            headers["Authorization"] = authorization
    try:
        upstream = await connect(
            target,
            additional_headers=headers,
            subprotocols=list(websocket.scope.get("subprotocols") or []) or None,
            max_size=None,
            open_timeout=CONNECT_TIMEOUT_SECONDS,
        )
    except (OSError, InvalidHandshake, TimeoutError):
        await websocket.close(code=1014)
        return
    try:
        await websocket.accept(subprotocol=upstream.subprotocol)
        pumps = [
            asyncio.create_task(_client_to_upstream(websocket, upstream)),
            asyncio.create_task(_upstream_to_client(websocket, upstream)),
        ]
        await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        for pump in pumps:
            pump.cancel()
        await asyncio.gather(*pumps, return_exceptions=True)
    except (ConnectionClosed, WebSocketDisconnect):
        pass
    finally:
        await upstream.close()
        with contextlib.suppress(RuntimeError):
            await websocket.close()
