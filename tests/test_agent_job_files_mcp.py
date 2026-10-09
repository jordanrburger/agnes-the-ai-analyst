"""`agent_job_files` / `agent_job_file_download` MCP tools (TEAG-234).

The job_id-scoped counterpart to `agent_job_get`: a Desktop/MCP caller had no
way to list or download the files a one-shot `agent_ask` run wrote under
`outputs/` in its sandbox, even though `app/chat/artifact_harvest.py` already
copies them into `agent_artifacts` rows at turn-end. These two tools are thin
self-call wrappers over `GET /api/v1/jobs/{job_id}/files` and `.../files/
download` — see `tests/test_agent_job_files_api.py` for the REST-level
ownership/404/content coverage; this file pins the MCP-specific behavior:
tool registration, the inline-vs-URL branch at the size cap, and that a
non-owner still gets 404 through the tool the same way the route does.
"""

from __future__ import annotations

import asyncio
import base64
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    pytest.importorskip("mcp", reason="mcp package not installed")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    conn.close()

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Support Bot", slug="support-bot")

    # app/chat/config.py's provider default is "kai-agent", not "docker" —
    # these tests exercise the host-walk + harvested-fallback download path.
    shared_app.state.chat_config = SimpleNamespace(provider="docker")

    app = shared_app
    _RealAsyncClient = httpx.AsyncClient

    def _asgi_async_client(*args, **kwargs):
        return _RealAsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    monkeypatch.setattr(httpx, "AsyncClient", _asgi_async_client)

    import app.api.mcp_http as mcp_mod

    owner_token = create_access_token("owner1", "owner@test.com")
    other_token = create_access_token("other1", "other@test.com")

    def call_tool(name: str, *, as_token: str, **kwargs):
        token = mcp_mod._current_token.set(as_token)
        try:
            fn = getattr(mcp_mod, name)
            return asyncio.run(fn(**kwargs))
        finally:
            mcp_mod._current_token.reset(token)

    yield {
        "client": TestClient(app),
        "owner_token": owner_token,
        "other_token": other_token,
        "agent_id": agent_id,
        "call_tool": call_tool,
        "app": app,
    }
    app.state._state.pop("chat_repo", None)


def _own_session(env, monkeypatch, session_id: str = "s1") -> None:
    session = SimpleNamespace(
        user_email="owner@test.com", agent_id=env["agent_id"], sandbox_id=None, private_since=None
    )
    repo = SimpleNamespace(get_session=lambda sid: session if sid == session_id else None)
    env["app"].state.chat_repo = repo


def _enqueue_and_complete_job(env, *, session_id: str = "s1") -> str:
    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "write a report", "background": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    job_id = r.json()["job_id"]

    from src.repositories import jobs_repo

    claimed = jobs_repo().claim_next(kinds=["agent_response"], worker_id="w1")
    assert claimed["id"] == job_id
    jobs_repo().complete(job_id, "w1", claimed["lease_token"], {"answer": "done", "session_id": session_id})
    return job_id


def _seed_harvested(session_id: str, agent_id: str, **overrides) -> str:
    from src.repositories import agent_artifacts_repo

    artifact_id = overrides.pop("id", str(uuid.uuid4()))
    kwargs = {
        "id": artifact_id,
        "session_id": session_id,
        "agent_id": agent_id,
        "owner_user_id": "owner1",
        "filename": "report.csv",
        "object_key": f"agent-artifacts/{session_id}/report.csv",
        "size_bytes": 12,
        "content_type": "text/csv",
        "md5": "deadbeef",
    }
    kwargs.update(overrides)
    agent_artifacts_repo().create(**kwargs)
    return artifact_id


class FakeObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        self.objects[key] = data

    def get_bytes(self, key: str):
        return self.objects.get(key)


def test_agent_job_files_tool_is_registered():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    assert "agent_job_files" in FOUNDATION_TOOL_NAMES


def test_agent_job_file_download_tool_is_registered():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    assert "agent_job_file_download" in FOUNDATION_TOOL_NAMES


def test_owner_can_list_job_files(env):
    job_id = _enqueue_and_complete_job(env)
    _seed_harvested("s1", env["agent_id"])

    body = env["call_tool"]("agent_job_files", as_token=env["owner_token"], job_id=job_id)
    assert [f["path"] for f in body["files"]] == ["outputs/report.csv"]


def test_list_files_non_owner_gets_404(env):
    job_id = _enqueue_and_complete_job(env)
    _seed_harvested("s1", env["agent_id"])

    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        env["call_tool"]("agent_job_files", as_token=env["other_token"], job_id=job_id)
    assert excinfo.value.response.status_code == 404


def test_job_file_routes_refuse_an_owner_who_lost_chat_access(env):
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    job_id = _enqueue_and_complete_job(env)
    _seed_harvested("s1", env["agent_id"])
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().remove_member("owner1", everyone["id"])

    listing = env["client"].get(f"/api/v1/jobs/{job_id}/files", headers=_auth(env["owner_token"]))
    download = env["client"].get(
        f"/api/v1/jobs/{job_id}/files/download",
        params={"path": "outputs/report.csv"},
        headers=_auth(env["owner_token"]),
    )

    for response in (listing, download):
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "chat_access_denied"


def test_download_small_file_returns_inline_base64(env, monkeypatch):
    job_id = _enqueue_and_complete_job(env)
    store = FakeObjectStore()
    key = "agent-artifacts/s1/report.csv"
    content = b"a,b,c\n1,2,3\n"
    store.put_bytes(key, content, "abc")
    import app.api.chat_session_files as csf

    monkeypatch.setattr(csf, "object_store", lambda: store)
    _seed_harvested("s1", env["agent_id"], object_key=key, size_bytes=len(content))

    body = env["call_tool"](
        "agent_job_file_download", as_token=env["owner_token"], job_id=job_id, path="outputs/report.csv"
    )
    assert body["inline"] is True
    assert body["name"] == "report.csv"
    assert body["size_bytes"] == len(content)
    assert base64.b64decode(body["content_base64"]) == content
    assert "download_url" not in body


def test_download_large_file_returns_signed_url_not_inline(env, monkeypatch):
    from app.api.mcp.foundation_tools import _MCP_INLINE_MAX_BYTES

    monkeypatch.setenv("AGNES_BASE_URL", "https://agnes.example.com")
    job_id = _enqueue_and_complete_job(env)
    _own_session(env, monkeypatch)
    store = FakeObjectStore()
    key = "agent-artifacts/s1/big.bin"
    content = b"x" * (_MCP_INLINE_MAX_BYTES + 1024)
    store.put_bytes(key, content, "abc")
    import app.api.chat_session_files as csf

    monkeypatch.setattr(csf, "object_store", lambda: store)
    _seed_harvested(
        "s1",
        env["agent_id"],
        filename="big.bin",
        object_key=key,
        size_bytes=len(content),
        content_type="application/octet-stream",
    )

    body = env["call_tool"](
        "agent_job_file_download", as_token=env["owner_token"], job_id=job_id, path="outputs/big.bin"
    )
    assert body["inline"] is False
    assert body["name"] == "big.bin"
    assert body["size_bytes"] == len(content)
    assert "content_base64" not in body
    assert body["download_url"].startswith("https://agnes.example.com/api/v1/files/shared/")
    assert body["expires_at"]
    shared_path = body["download_url"].removeprefix("https://agnes.example.com")
    fetched = TestClient(env["app"]).get(shared_path)
    assert fetched.status_code == 200
    assert fetched.content == content


def test_download_large_file_with_no_pinned_url_returns_null_not_localhost(env, monkeypatch):
    """Without AGNES_BASE_URL/SERVER_URL pinned, a remote Desktop/MCP client
    could never reach a http://localhost:8000 download_url — an honest
    null + note beats a link that looks valid and always fails (Devin
    Review on #3082)."""
    from app.api.mcp.foundation_tools import _MCP_INLINE_MAX_BYTES

    monkeypatch.delenv("AGNES_BASE_URL", raising=False)
    monkeypatch.delenv("SERVER_URL", raising=False)
    job_id = _enqueue_and_complete_job(env)
    _own_session(env, monkeypatch)
    store = FakeObjectStore()
    key = "agent-artifacts/s1/big.bin"
    content = b"x" * (_MCP_INLINE_MAX_BYTES + 1024)
    store.put_bytes(key, content, "abc")
    import app.api.chat_session_files as csf

    monkeypatch.setattr(csf, "object_store", lambda: store)
    _seed_harvested(
        "s1",
        env["agent_id"],
        filename="big.bin",
        object_key=key,
        size_bytes=len(content),
        content_type="application/octet-stream",
    )

    body = env["call_tool"](
        "agent_job_file_download", as_token=env["owner_token"], job_id=job_id, path="outputs/big.bin"
    )
    assert body["inline"] is False
    assert body["download_url"] is None
    assert "public url" in body["note"].lower()


def test_download_unknown_job_returns_404(env):
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        env["call_tool"](
            "agent_job_file_download", as_token=env["owner_token"], job_id="does-not-exist", path="outputs/x.csv"
        )
    assert excinfo.value.response.status_code == 404
