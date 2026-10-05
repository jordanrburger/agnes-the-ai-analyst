from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx2


class _GeneratedStream(httpx2.AsyncByteStream):
    def __init__(self, owner: StreamingTransport) -> None:
        self._owner = owner

    async def __aiter__(self) -> AsyncIterator[bytes]:
        owner = self._owner
        if owner.prefix:
            owner.pulled += len(owner.prefix)
            yield owner.prefix
        sent = 0
        while sent < owner.total_bytes:
            if owner.delay_s:
                await asyncio.sleep(owner.delay_s)
            chunk = b"x" * min(owner.chunk_bytes, owner.total_bytes - sent)
            sent += len(chunk)
            owner.pulled += len(chunk)
            yield chunk

    async def aclose(self) -> None:
        self._owner.closed = True


class StreamingTransport(httpx2.AsyncBaseTransport):
    def __init__(
        self,
        *,
        total_bytes: int,
        chunk_bytes: int = 64 * 1024,
        content_type: str = "application/json",
        prefix: bytes = b"",
        delay_s: float = 0.0,
    ) -> None:
        self.delay_s = delay_s
        self.total_bytes = total_bytes
        self.chunk_bytes = chunk_bytes
        self.content_type = content_type
        self.prefix = prefix
        self.pulled = 0
        self.closed = False
        self.requests: list[httpx2.Request] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(
            200,
            headers={"content-type": self.content_type, "mcp-session-id": "stream-session"},
            stream=_GeneratedStream(self),
        )
