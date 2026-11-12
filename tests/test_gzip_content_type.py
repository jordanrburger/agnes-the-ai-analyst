from __future__ import annotations

import asyncio

import pytest
from app.middleware.gzip import ContentTypeGZipMiddleware, is_compressible_content_type
from starlette.applications import Starlette
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.testclient import TestClient

_BIG = b"x" * 8192
_DUCK = bytes(range(256)) * 64
_TEXT = b"".join(b"line %05d\n" % i for i in range(1000))
_GZIP = {"Accept-Encoding": "gzip"}


def _app(tmp_path):
    duck = tmp_path / "col.duckdb"
    duck.write_bytes(_DUCK)
    text = tmp_path / "notes.txt"
    text.write_bytes(_TEXT)

    async def sse():
        yield b"data: " + _BIG + b"\n\n"

    routes = [
        Route("/html", lambda r: HTMLResponse("<p>" + "a" * 8192)),
        Route("/json", lambda r: JSONResponse({"k": "v" * 8192})),
        Route("/svg", lambda r: Response(_BIG, media_type="image/svg+xml")),
        Route("/small", lambda r: HTMLResponse("<p>tiny</p>")),
        Route("/octet", lambda r: Response(_BIG, media_type="application/octet-stream")),
        Route("/duckdb", lambda r: FileResponse(duck, media_type="application/octet-stream")),
        Route("/textfile", lambda r: FileResponse(text, media_type="text/plain")),
        Route("/parquet", lambda r: Response(_BIG, media_type="application/vnd.apache.parquet")),
        Route("/png", lambda r: Response(_BIG, media_type="image/png")),
        Route("/tar", lambda r: Response(_BIG, media_type="application/gzip")),
        Route("/sse", lambda r: StreamingResponse(sse(), media_type="text/event-stream")),
        Route("/untyped", lambda r: Response(_BIG)),
    ]
    app = Starlette(routes=routes)
    app.add_middleware(ContentTypeGZipMiddleware, minimum_size=1024)
    return app


@pytest.mark.parametrize("path", ["/html", "/json", "/svg"])
def test_text_like_responses_are_gzipped(tmp_path, path):
    resp = TestClient(_app(tmp_path)).get(path, headers=_GZIP)
    assert resp.status_code == 200
    assert resp.headers.get("content-encoding") == "gzip"


@pytest.mark.parametrize("path", ["/octet", "/duckdb", "/parquet", "/png", "/tar", "/sse", "/untyped"])
def test_binary_and_event_stream_responses_are_never_gzipped(tmp_path, path):
    resp = TestClient(_app(tmp_path)).get(path, headers=_GZIP)
    assert resp.status_code == 200
    assert "content-encoding" not in resp.headers


def test_a_ranged_binary_download_arrives_byte_exact(tmp_path):
    resp = TestClient(_app(tmp_path)).get("/duckdb", headers={**_GZIP, "Range": "bytes=10-19"})
    assert resp.status_code == 206
    assert resp.content == _DUCK[10:20]
    assert "content-encoding" not in resp.headers


def test_a_whole_text_file_is_gzipped(tmp_path):
    resp = TestClient(_app(tmp_path)).get("/textfile", headers=_GZIP)
    assert resp.status_code == 200
    assert resp.headers.get("content-encoding") == "gzip"
    assert resp.content == _TEXT


def test_a_ranged_text_file_is_never_gzipped(tmp_path):
    resp = TestClient(_app(tmp_path)).get("/textfile", headers={**_GZIP, "Range": "bytes=100-199"})
    assert resp.status_code == 206
    assert "content-encoding" not in resp.headers
    assert resp.headers["content-range"] == f"bytes 100-199/{len(_TEXT)}"
    assert resp.content == _TEXT[100:200]


def test_small_text_stays_uncompressed(tmp_path):
    resp = TestClient(_app(tmp_path)).get("/small", headers=_GZIP)
    assert resp.status_code == 200
    assert "content-encoding" not in resp.headers


def test_a_client_without_gzip_support_gets_identity(tmp_path):
    resp = TestClient(_app(tmp_path)).get("/html", headers={"Accept-Encoding": "identity"})
    assert resp.status_code == 200
    assert "content-encoding" not in resp.headers


@pytest.mark.parametrize(
    ("content_type", "expected"),
    [
        ("text/html; charset=utf-8", True),
        ("TEXT/PLAIN", True),
        ("application/json", True),
        ("application/problem+json", True),
        ("application/xml", True),
        ("application/javascript", True),
        ("application/x-ndjson", True),
        ("image/svg+xml", True),
        ("text/event-stream", False),
        ("application/octet-stream", False),
        ("application/vnd.apache.parquet", False),
        ("image/png", False),
        ("application/gzip", False),
        ("application/x-git-upload-pack-result", False),
        ("", False),
    ],
)
def test_compressible_content_type_policy(content_type, expected):
    assert is_compressible_content_type(content_type) is expected


@pytest.mark.parametrize("accept_encoding", [b"gzip", b"identity"])
@pytest.mark.parametrize(
    "last_message",
    [
        {"type": "http.response.body", "body": b"data: done\n\n", "more_body": False},
        {"type": "http.response.pathsend", "path": "/var/empty/events"},
    ],
    ids=["body", "pathsend"],
)
def test_an_event_stream_sends_its_headers_before_the_first_event(accept_encoding, last_message):
    sent: list[dict] = []
    headers_out_before_first_event: list[bool] = []

    async def slow_stream(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
        headers_out_before_first_event.append(any(m["type"] == "http.response.start" for m in sent))
        await send(dict(last_message))

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/mcp", "headers": [(b"accept-encoding", accept_encoding)]}
    asyncio.run(ContentTypeGZipMiddleware(slow_stream, minimum_size=1024)(scope, receive, send))

    assert headers_out_before_first_event == [True]
    assert [m["type"] for m in sent] == ["http.response.start", last_message["type"]]
    assert b"content-encoding" not in dict(sent[0]["headers"])

