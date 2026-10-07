from __future__ import annotations

import asyncio
import re
from pathlib import Path

from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse
from starlette.routing import Route

from app.file_response import DisconnectAwareFileResponse

_CHUNKS = 64
_CONTENT = bytes(range(256)) * (FileResponse.chunk_size * _CHUNKS // 256)


class _Passthrough(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        return await call_next(request)


def _scope(method: str = "GET", headers: list[tuple[bytes, bytes]] | None = None) -> dict:
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": "/f",
        "raw_path": b"/f",
        "query_string": b"",
        "root_path": "",
        "headers": headers or [],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }


def _app(tmp_path, response_cls, background=None) -> Starlette:
    path = tmp_path / "big.bin"
    path.write_bytes(_CONTENT)
    route = Route("/f", lambda r: response_cls(path, media_type="application/octet-stream", background=background))
    app = Starlette(routes=[route])
    app.add_middleware(_Passthrough)
    return app


async def _drive(app, *, scope: dict | None = None, disconnect_after_body_chunks: int | None = None):
    sent: list[dict] = []
    requested = False
    disconnect = asyncio.Event()

    async def receive():
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message["type"] != "http.response.body":
            return
        bodies = [m for m in sent if m["type"] == "http.response.body" and m.get("body")]
        if disconnect_after_body_chunks is not None and len(bodies) == disconnect_after_body_chunks:
            disconnect.set()
        await asyncio.sleep(0)

    await app(scope or _scope(), receive, send)
    return sent


def _body_chunks(sent: list[dict]) -> int:
    return len([m for m in sent if m["type"] == "http.response.body" and m.get("body")])


def _body(sent: list[dict]) -> bytes:
    return b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


def _status(sent: list[dict]) -> int:
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


def test_a_plain_file_response_streams_to_eof_for_a_client_that_hung_up(tmp_path):
    sent = asyncio.run(_drive(_app(tmp_path, FileResponse), disconnect_after_body_chunks=2))
    assert _body_chunks(sent) == _CHUNKS


def test_a_disconnect_mid_stream_stops_the_file_read(tmp_path):
    sent = asyncio.run(_drive(_app(tmp_path, DisconnectAwareFileResponse), disconnect_after_body_chunks=2))
    assert 2 <= _body_chunks(sent) < _CHUNKS // 2


def test_the_background_task_runs_after_a_disconnect(tmp_path):
    ran: list[int] = []
    app = _app(tmp_path, DisconnectAwareFileResponse, background=BackgroundTask(lambda: ran.append(1)))
    asyncio.run(_drive(app, disconnect_after_body_chunks=2))
    assert ran == [1]


def test_a_connected_client_gets_the_whole_file_and_the_background_task_runs(tmp_path):
    ran: list[int] = []
    app = _app(tmp_path, DisconnectAwareFileResponse, background=BackgroundTask(lambda: ran.append(1)))
    sent = asyncio.run(_drive(app))
    assert _status(sent) == 200
    assert _body(sent) == _CONTENT
    assert ran == [1]


def test_a_ranged_request_is_still_served_byte_exact(tmp_path):
    scope = _scope(headers=[(b"range", b"bytes=300-1299")])
    sent = asyncio.run(_drive(_app(tmp_path, DisconnectAwareFileResponse), scope=scope))
    assert _status(sent) == 206
    assert _body(sent) == _CONTENT[300:1300]


def test_a_head_request_sends_no_body(tmp_path):
    sent = asyncio.run(_drive(_app(tmp_path, DisconnectAwareFileResponse), scope=_scope(method="HEAD")))
    assert _status(sent) == 200
    assert _body(sent) == b""


_FROZEN_BARE_FILE_RESPONSE_SITES = {
    "app/api/agent_runtime.py": 1,
    "app/api/artifacts_reader.py": 3,
    "app/api/cli_artifacts.py": 2,
    "app/api/issues.py": 2,
    "app/api/marketplace.py": 6,
    "app/api/store.py": 3,
    "app/web/cover_files.py": 1,
    "app/web/router.py": 1,
}


def test_no_new_bare_file_response_call_sites():
    root = Path(__file__).resolve().parents[1]
    pattern = re.compile(r"(?<![A-Za-z_])FileResponse\(")
    found: dict[str, int] = {}
    for path in sorted((root / "app").rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel == "app/file_response.py":
            continue
        count = sum(
            1
            for line in path.read_text().splitlines()
            if pattern.search(line) and not line.lstrip().startswith("#") and "class " not in line
        )
        if count:
            found[rel] = count
    offenders = {rel: count for rel, count in found.items() if count > _FROZEN_BARE_FILE_RESPONSE_SITES.get(rel, 0)}
    assert not offenders, (
        f"bare FileResponse( call sites above the frozen allowance: {offenders}. "
        "A FileResponse keeps reading the file after the client disconnects; "
        "return app.file_response.DisconnectAwareFileResponse instead."
    )
