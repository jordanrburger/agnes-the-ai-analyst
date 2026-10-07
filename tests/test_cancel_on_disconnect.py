"""A response whose client has gone stops streaming.

uvicorn drops ``send()`` after the peer closes and never raises, so a
``FileResponse`` behind ``BaseHTTPMiddleware`` read a 58.8 GB file to the end
for a client that had hung up after half a second; sixteen of them pinned the
event loop in gzip for hours. The outermost middleware watches ``receive`` for
``http.disconnect`` once the response has started and cancels the request.
"""

from __future__ import annotations

import asyncio

from app.middleware.cancel_on_disconnect import CancelOnDisconnectMiddleware
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, PlainTextResponse
from starlette.routing import Route

_CHUNKS = 64


class _Passthrough(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        return await call_next(request)


def _scope(method: str, path: str) -> dict:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }


def _wrap(app: Starlette, *, cancel_on_disconnect: bool) -> Starlette:
    app.add_middleware(_Passthrough)
    if cancel_on_disconnect:
        app.add_middleware(CancelOnDisconnectMiddleware)
    return app


def _file_app(tmp_path, *, cancel_on_disconnect: bool, background=None) -> Starlette:
    path = tmp_path / "big.bin"
    path.write_bytes(b"\0" * (FileResponse.chunk_size * _CHUNKS))
    route = Route("/f", lambda r: FileResponse(path, media_type="application/octet-stream", background=background))
    return _wrap(Starlette(routes=[route]), cancel_on_disconnect=cancel_on_disconnect)


async def _drive(
    app,
    *,
    method: str = "GET",
    path: str = "/f",
    body_parts: tuple[bytes, ...] = (b"",),
    disconnect_after_body_chunks: int | None = None,
    disconnect_after_complete: bool = False,
    disconnect_immediately: bool = False,
) -> list[bytes]:
    sent: list[bytes] = []
    parts = list(body_parts)
    disconnect = asyncio.Event()
    if disconnect_immediately:
        disconnect.set()

    async def receive():
        if parts:
            part = parts.pop(0)
            return {"type": "http.request", "body": part, "more_body": bool(parts)}
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] != "http.response.body":
            return
        sent.append(message.get("body", b""))
        if disconnect_after_body_chunks is not None and len(sent) == disconnect_after_body_chunks:
            disconnect.set()
        if disconnect_after_complete and not message.get("more_body", False):
            disconnect.set()
        await asyncio.sleep(0)

    await app(_scope(method, path), receive, send)
    return sent


def _chunks(sent: list[bytes]) -> int:
    return len([b for b in sent if b])


def test_the_plain_stack_streams_to_eof_for_a_client_that_hung_up(tmp_path):
    sent = asyncio.run(_drive(_file_app(tmp_path, cancel_on_disconnect=False), disconnect_after_body_chunks=2))
    assert _chunks(sent) == _CHUNKS


def test_a_disconnect_mid_stream_stops_the_file_read(tmp_path):
    sent = asyncio.run(_drive(_file_app(tmp_path, cancel_on_disconnect=True), disconnect_after_body_chunks=2))
    assert 2 <= _chunks(sent) < _CHUNKS // 2


def test_a_connected_client_gets_the_whole_file_and_the_background_task_runs(tmp_path):
    ran: list[int] = []
    app = _file_app(tmp_path, cancel_on_disconnect=True, background=BackgroundTask(lambda: ran.append(1)))
    sent = asyncio.run(_drive(app))
    assert _chunks(sent) == _CHUNKS
    assert ran == [1]


def test_a_disconnect_reported_after_completion_does_not_cancel_the_background_task(tmp_path):
    ran: list[int] = []
    app = _file_app(tmp_path, cancel_on_disconnect=True, background=BackgroundTask(lambda: ran.append(1)))
    sent = asyncio.run(_drive(app, disconnect_after_complete=True))
    assert _chunks(sent) == _CHUNKS
    assert ran == [1]


def test_the_request_body_still_reaches_the_handler():
    async def echo(request):
        body = await request.body()
        return PlainTextResponse(str(len(body)))

    app = _wrap(Starlette(routes=[Route("/e", echo, methods=["POST"])]), cancel_on_disconnect=True)
    sent = asyncio.run(_drive(app, method="POST", path="/e", body_parts=(b"ab", b"cde")))
    assert b"".join(sent) == b"5"


def test_a_disconnect_before_the_response_starts_lets_the_handler_finish():
    done: list[int] = []

    async def slow(request):
        await asyncio.sleep(0.05)
        done.append(1)
        return PlainTextResponse("ok")

    app = _wrap(Starlette(routes=[Route("/s", slow)]), cancel_on_disconnect=True)
    sent = asyncio.run(_drive(app, path="/s", disconnect_immediately=True))
    assert done == [1]
    assert b"".join(sent) == b"ok"


def test_websocket_and_lifespan_scopes_pass_through():
    seen: list[str] = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    mw = CancelOnDisconnectMiddleware(inner)

    async def receive():
        return {"type": "lifespan.startup"}

    async def send(message):
        pass

    asyncio.run(mw({"type": "lifespan"}, receive, send))
    asyncio.run(mw({"type": "websocket"}, receive, send))
    assert seen == ["lifespan", "websocket"]


def test_the_app_installs_it_outermost(shared_app):
    assert shared_app.user_middleware[0].cls is CancelOnDisconnectMiddleware
