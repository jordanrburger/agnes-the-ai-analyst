import asyncio

import pytest
from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware

from app.middleware.head_as_get import HeadAsGetMiddleware


def _asgi_head(app, path, headers=(), extensions=None, methods_at_send=None):
    sent = []
    request_consumed = asyncio.Event()

    async def receive():
        if not request_consumed.is_set():
            request_consumed.set()
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        if methods_at_send is not None:
            methods_at_send.append(scope["method"])
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "HEAD",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "extensions": extensions or {},
    }
    asyncio.run(app(scope, receive, send))
    return sent


def _body_bytes(sent):
    return b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


def _streaming_app(progress):
    app = FastAPI()

    @app.get("/stream")
    def stream():
        async def events():
            try:
                yield b"first chunk\n"
                progress.append("first")
                await asyncio.sleep(30)
                yield b"second chunk\n"
                progress.append("second")
            finally:
                progress.append("closed")

        return StreamingResponse(events(), media_type="text/event-stream")

    return app


@pytest.fixture
def client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app)


@pytest.mark.parametrize("path", ["/", "/login", "/api/health"])
def test_head_answers_like_get_without_body(client, path):
    got = client.get(path, follow_redirects=False)
    head = client.head(path, follow_redirects=False)
    assert head.status_code == got.status_code
    assert head.status_code != 405
    assert head.content == b""
    assert head.headers.get("content-type") == got.headers.get("content-type")
    assert head.headers["x-content-type-options"] == "nosniff"


def test_head_health_is_200(client):
    head = client.head("/api/health")
    assert head.status_code == 200
    assert head.content == b""
    assert int(head.headers["content-length"]) > 0


def test_head_on_unknown_path_stays_404(client):
    assert client.head("/no/such/path/anywhere").status_code == 404


def test_head_on_post_only_route_matches_get(client):
    assert client.head("/auth/bootstrap").status_code == client.get("/auth/bootstrap").status_code


def test_head_is_not_audited(client, monkeypatch):
    from app.middleware import audit_fallback

    written = []
    monkeypatch.setattr(audit_fallback, "log_safe", lambda **kw: written.append(kw))
    client.head("/api/health")
    assert written == []


def test_head_on_declared_read_route_writes_no_audit_row(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    resp = client.head("/api/collections/search", params={"q": "head-probe"}, headers=headers)
    assert resp.status_code == 200
    assert resp.content == b""

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="collection.search", limit=10)
    assert [r for r in rows if r["resource"] == "/api/collections/search"] == []


def test_middleware_restores_head_method_for_outer_layers():
    seen = {}
    app = FastAPI()

    @app.get("/ping")
    def ping():
        return {"ok": True}

    class Outer:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            await self.inner(scope, receive, send)
            seen["after"] = scope["method"]

    wrapped = Outer(HeadAsGetMiddleware(app))
    resp = TestClient(wrapped).head("/ping")
    assert resp.status_code == 200
    assert resp.content == b""
    assert seen["after"] == "HEAD"


def test_post_is_untouched():
    app = FastAPI()
    calls = []

    @app.post("/p")
    def p():
        calls.append(1)
        return {"ok": True}

    resp = TestClient(HeadAsGetMiddleware(app)).post("/p")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert calls == [1]


def test_head_on_a_stream_answers_after_the_first_chunk_and_closes_the_generator():
    progress = []
    sent = _asgi_head(HeadAsGetMiddleware(_streaming_app(progress)), "/stream")
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert sent[0]["status"] == 200
    assert _body_bytes(sent) == b""
    assert sent[-1]["more_body"] is False
    assert progress == ["closed"]


def test_head_sends_no_bytes_through_an_outer_gzip_layer():
    progress = []
    app = GZipMiddleware(HeadAsGetMiddleware(_streaming_app(progress)), minimum_size=1)
    sent = _asgi_head(app, "/stream", headers=[("accept-encoding", "gzip")])
    assert sent[0]["type"] == "http.response.start"
    assert _body_bytes(sent) == b""
    assert sent[-1]["more_body"] is False


def test_head_on_a_file_download_never_forwards_pathsend(tmp_path):
    target = tmp_path / "orders.parquet"
    target.write_bytes(b"PAR1" + b"x" * 64)
    app = FastAPI()

    @app.get("/download")
    def download():
        return FileResponse(str(target), filename="orders.parquet")

    sent = _asgi_head(HeadAsGetMiddleware(app), "/download", extensions={"http.response.pathsend": {}})
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    headers = dict(sent[0]["headers"])
    assert headers[b"content-length"] == str(68).encode()
    assert _body_bytes(sent) == b""


def test_server_sees_head_while_the_response_is_written():
    app = FastAPI()

    @app.get("/ping")
    def ping():
        return {"ok": True}

    methods = []
    _asgi_head(HeadAsGetMiddleware(app), "/ping", methods_at_send=methods)
    assert methods == ["HEAD", "HEAD"]


def test_server_sees_head_when_the_route_does_not_serve_get():
    app = FastAPI()

    @app.post("/postonly")
    def postonly():
        return {"ok": True}

    methods = []
    sent = _asgi_head(HeadAsGetMiddleware(app), "/postonly", methods_at_send=methods)
    assert sent[0]["status"] == 405
    assert methods == ["HEAD", "HEAD"]


def test_outer_middleware_and_server_see_head_while_a_stream_pauses_after_its_headers():
    app = FastAPI()
    observed = asyncio.Event()

    @app.get("/slow")
    def slow():
        async def events():
            await observed.wait()
            yield b"late\n"

        return StreamingResponse(events(), media_type="text/plain")

    seen = {}

    class Observe(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            response = await call_next(request)
            route = request.scope.get("route")
            seen.update(method=request.method, route=route.path if route is not None else None)
            observed.set()
            return response

    methods = []
    sent = _asgi_head(Observe(HeadAsGetMiddleware(app)), "/slow", methods_at_send=methods)
    assert seen == {"method": "HEAD", "route": "/slow"}
    assert set(methods) == {"HEAD"}
    assert _body_bytes(sent) == b""


def test_head_on_the_broker_egress_path_is_answered_as_head(shared_app, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    methods = []
    sent = _asgi_head(shared_app, "/api/broker/anthropic/api/hello", methods_at_send=methods)
    assert sent[0]["status"] < 500
    assert _body_bytes(sent) == b""
    assert set(methods) == {"HEAD"}
