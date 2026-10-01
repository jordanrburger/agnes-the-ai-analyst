import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware.head_as_get import HeadAsGetMiddleware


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
