from __future__ import annotations

import re
import types
from html import unescape

import pytest
from fastapi.testclient import TestClient

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
READER_BASE = f"https://{HOST}"
OWNER, READER = "analyst1", "reader1"
QUOTE = "Intro text about the launch plan"
_TOKEN = re.compile(r'data-similar-token="([^"]*)"')


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _reader(app, user_id: str | None = None, **cookie) -> TestClient:
    from app.artifacts.reader_auth import VIEWER_COOKIE
    from src.artifacts.secrets import mint_viewer_cookie

    client = TestClient(app, base_url=READER_BASE, follow_redirects=False)
    if user_id:
        client.cookies.set(f"__Host-{VIEWER_COOKIE}", mint_viewer_cookie(user_id, HOST, **cookie), domain=HOST)
    return client


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("artifacts are Postgres-only (A3 ratchet)")
    from src.repositories import users_repo

    users_repo().create(id=READER, email="reader@test.com", name="Reader")
    client = seeded_app_both["client"]
    owner = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    admin = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}

    def switch(on: bool) -> None:
        patch = {"sections": {"features": {"better_search": on}}}
        assert client.post("/api/admin/server-config", json=patch, headers=admin).status_code == 200

    def create(**extra) -> dict:
        body = {"markdown": f"# Plan\n\n{QUOTE}.\n", "title": "Plan", "reader_menu": True, **extra}
        created = client.post("/api/artifacts", json=body, headers=owner)
        assert created.status_code == 201, created.text
        return created.json()

    switch(True)
    return types.SimpleNamespace(
        client=client,
        owner=owner,
        switch=switch,
        create=create,
        shared=create(instance_audience="everyone"),
        reader=_reader(client.app, READER),
        admin=_reader(client.app, "admin1"),
        anonymous=_reader(client.app),
        admin_token=seeded_app_both["admin_token"],
    )


def _token(reader: TestClient, path: str) -> str | None:
    found = _TOKEN.search(reader.get(path).text)
    return unescape(found.group(1)) if found else None


def _similar(reader: TestClient, share: str, token: str | None, **body):
    headers = {"origin": "null"}
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    return reader.post(f"/p/{share}/similar", json={"quote": QUOTE, "revision": 1, **body}, headers=headers)


def test_the_token_reaches_only_a_signed_in_reader_with_a_grant_on_the_current_version(world):
    share = world.shared["share_id"]
    assert _token(world.reader, f"/p/{share}")
    view_as = _reader(world.client.app, READER, view_as=True, viewer_user_id="admin1")
    assert _token(view_as, f"/p/{share}") is None

    private = world.create(instance_audience="shared")
    assert _token(world.admin, f"/p/{private['share_id']}") is None
    public = world.create(visibility="public", instance_audience="shared")
    assert world.anonymous.get(f"/p/{public['share_id']}").status_code == 200
    assert _token(world.anonymous, f"/p/{public['share_id']}") is None
    assert _token(world.reader, f"/p/{public['share_id']}") is None

    published = world.client.post(
        f"/api/artifacts/{world.shared['id']}/versions",
        json={"markdown": f"# Plan\n\n{QUOTE}, revised.\n", "base_version": 1},
        headers=world.owner,
    )
    assert published.status_code == 201, published.text
    assert _token(world.reader, f"/p/{share}/v/1") is None
    assert _token(world.reader, f"/p/{share}")

    hidden = world.client.patch(
        f"/api/artifacts/{world.shared['id']}", json={"reader_menu_hidden": ["nearby"]}, headers=world.owner
    )
    assert hidden.status_code == 200, hidden.text
    assert _token(world.reader, f"/p/{share}") is None
    world.client.patch(f"/api/artifacts/{world.shared['id']}", json={"reader_menu_hidden": []}, headers=world.owner)
    world.switch(False)
    assert _token(world.reader, f"/p/{share}") is None


def test_the_route_takes_only_a_live_token_for_this_artifact_and_never_a_cookie(world):
    share = world.shared["share_id"]
    token = _token(world.reader, f"/p/{share}")
    answered = _similar(world.reader, share, token)
    assert answered.status_code == 200, answered.text
    assert answered.json()["status"] in {"not_configured", "pending"} and answered.json()["data"] == []
    assert answered.headers["access-control-allow-origin"] == "null"
    assert "access-control-allow-credentials" not in answered.headers
    assert answered.headers["cache-control"] == "private, no-store"

    assert _similar(world.reader, share, None).status_code == 403
    assert _similar(world.reader, share, "garbage").json() == {"error": "invalid_similar_token"}
    other = world.create(instance_audience="everyone")
    assert _similar(world.reader, other["share_id"], token).json() == {"error": "invalid_similar_token"}
    assert _similar(world.reader, share, token, extra="x").status_code == 422
    assert world.reader.get(f"/p/{share}/similar", headers={"authorization": f"Bearer {token}"}).status_code in {
        404,
        405,
    }

    preflight = world.anonymous.options(
        f"/p/{share}/similar",
        headers={
            "origin": "null",
            "access-control-request-method": "POST",
            "access-control-request-headers": "authorization, content-type",
        },
    )
    assert preflight.status_code == 204 and preflight.headers["access-control-allow-origin"] == "null"
    assert "POST" in preflight.headers["access-control-allow-methods"]
    assert "content-type" in preflight.headers["access-control-allow-headers"]

    narrowed = world.client.patch(
        f"/api/artifacts/{world.shared['id']}", json={"instance_audience": "shared"}, headers=world.owner
    )
    assert narrowed.status_code == 200, narrowed.text
    assert _similar(world.anonymous, share, token).json() == {"error": "access_ended"}
    world.switch(False)
    assert _similar(world.anonymous, share, token).status_code == 404


def _view_frame_token(world, number: int, *, admin: str = READER) -> str | None:
    import json
    import time
    import uuid

    from app.coordination.factory import coordination
    from src.artifacts.secrets import embed_code_key

    now = time.time()
    code = uuid.uuid4().hex
    ticket = {
        "artifact_id": world.shared["id"],
        "share_id": world.shared["share_id"],
        "number": number,
        "user_id": READER,
        "host": HOST,
        "read_only": True,
        "purpose": "view",
        "binding": {
            "origin": {"k": "session", "iat": int(now) - 5, "exp": int(now) + 3600},
            "issued_ms": int(now * 1000) - 1,
            "admin": admin,
        },
    }
    coordination().kv_set(embed_code_key(code), json.dumps(ticket), ttl_s=60)
    frame = world.anonymous.get(
        f"/p/{world.shared['share_id']}/v/{number}/embed?c={code}&view=1", headers={"Accept": "text/html"}
    )
    assert frame.status_code == 200, frame.text
    found = _TOKEN.search(frame.text)
    return unescape(found.group(1)) if found else None


def test_the_viewer_frame_offers_similar_sections_only_to_the_reader_on_the_current_version(world):
    admin = {"Authorization": f"Bearer {world.admin_token}"}
    patch = {"sections": {"features": {"better_search": True, "artifact_viewer": True}}}
    assert world.client.post("/api/admin/server-config", json=patch, headers=admin).status_code == 200
    share = world.shared["share_id"]

    token = _view_frame_token(world, 1)
    assert token
    answered = _similar(world.anonymous, share, token)
    assert answered.status_code == 200, answered.text
    assert _view_frame_token(world, 1, admin="admin1") is None

    published = world.client.post(
        f"/api/artifacts/{world.shared['id']}/versions",
        json={"markdown": f"# Plan\n\n{QUOTE}, revised.\n", "base_version": 1},
        headers=world.owner,
    )
    assert published.status_code == 201, published.text
    assert _view_frame_token(world, 1) is None
    assert _view_frame_token(world, 2)
