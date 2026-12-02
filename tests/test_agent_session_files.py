"""Session-keyed file access for agent runs (TEAG-234 reopened).

A SYNCHRONOUS `agent_ask` / `POST /api/v1/agents/{slug}/responses` `200`
returns `session_id` and no `job_id`, so the job-keyed file routes could not
reach the files of the most common run shape. These tests drive the real sync
path (`run_one_shot` stubbed so the fake turn writes real files) and then use
ONLY what the `200` body contains to list and download over REST, MCP and the
CLI; they also pin the signed share link and the contract that both the sync
`session_id` and the degraded `job_id` reach files on every surface.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import uuid
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from tests._cli import CliRunner

runner = CliRunner()

OWNER_EMAIL = "owner@test.com"
SYNC_SESSION = "sync-session-1"
LARGE_BYTES = os.urandom(300 * 1024)
SMALL_BYTES = b"col_a,col_b\n1,2\n"
PUBLIC_ORIGIN = "https://agnes.example.com"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class FakeObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        self.objects[key] = data

    def get_bytes(self, key: str):
        return self.objects.get(key)


def _persist_session(session_id: str, user_email: str) -> None:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    if chat_session_repo().get_session(session_id) is None:
        chat_session_repo().create_session(user_email=user_email, surface=Surface.WEB, session_id=session_id)


class FakeChatRepo:
    def __init__(self) -> None:
        self.sessions: dict[str, SimpleNamespace] = {}

    def add(self, session_id: str, *, user_email: str, agent_id: str | None) -> None:
        _persist_session(session_id, user_email)
        self.sessions[session_id] = SimpleNamespace(
            id=session_id, user_email=user_email, agent_id=agent_id, sandbox_id=None, private_since=None
        )

    def get_session(self, session_id: str):
        return self.sessions.get(session_id)


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    pytest.importorskip("mcp", reason="mcp package not installed")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    monkeypatch.setenv("AGNES_BASE_URL", PUBLIC_ORIGIN)

    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email=OWNER_EMAIL, name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    conn.close()

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in ("owner1", "other1"):
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Support Bot", slug="support-bot")
    other_agent_id = str(uuid.uuid4())
    agents_repo().create(id=other_agent_id, owner_user_id="owner1", name="Other Agent", slug="other-agent")

    shared_app.state.chat_config = SimpleNamespace(provider="docker")
    repo = FakeChatRepo()
    shared_app.state.chat_repo = repo

    store = FakeObjectStore()
    import app.api.chat_session_files as csf

    monkeypatch.setattr(csf, "object_store", lambda: store)

    real_async_client = httpx.AsyncClient

    def asgi_async_client(*args, **kwargs):
        return real_async_client(transport=httpx.ASGITransport(app=shared_app), base_url="http://t")

    monkeypatch.setattr(httpx, "AsyncClient", asgi_async_client)

    import app.api.mcp_http as mcp_mod

    def call_tool(name: str, *, as_token: str, **kwargs):
        token = mcp_mod._current_token.set(as_token)
        try:
            return asyncio.run(getattr(mcp_mod, name)(**kwargs))
        finally:
            mcp_mod._current_token.reset(token)

    yield {
        "app": shared_app,
        "client": TestClient(shared_app),
        "owner_token": create_access_token("owner1", OWNER_EMAIL),
        "other_token": create_access_token("other1", "other@test.com"),
        "agent_id": agent_id,
        "other_agent_id": other_agent_id,
        "repo": repo,
        "store": store,
        "call_tool": call_tool,
        "monkeypatch": monkeypatch,
    }
    shared_app.state._state.pop("chat_repo", None)


def _seed_harvested(env, session_id: str, filename: str, data: bytes) -> None:
    from src.repositories import agent_artifacts_repo

    key = f"agent-artifacts/{session_id}/{filename}"
    env["store"].put_bytes(key, data, hashlib.md5(data).hexdigest())
    agent_artifacts_repo().create(
        id=str(uuid.uuid4()),
        session_id=session_id,
        agent_id=env["agent_id"],
        owner_user_id="owner1",
        filename=filename,
        object_key=key,
        size_bytes=len(data),
        content_type="application/octet-stream",
        md5=hashlib.md5(data).hexdigest(),
    )


def _install_producing_turn(env, *, session_id: str = SYNC_SESSION, answer: str = "Done, files attached.") -> None:
    from app.api import agent_runtime
    from app.chat.workdir import session_dir_for

    async def fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        env["repo"].add(session_id, user_email=user_email, agent_id=agent_id)
        outputs = session_dir_for(user_email, session_id) / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        (outputs / "deck.pptx").write_bytes(LARGE_BYTES)
        _seed_harvested(env, session_id, "notes.csv", SMALL_BYTES)
        return {"chat_id": session_id, "answer": answer, "timed_out": False, "error": None}

    env["monkeypatch"].setattr(agent_runtime, "run_one_shot", fake_run_one_shot)
    env["monkeypatch"].setattr(agent_runtime, "get_current_chat_manager", lambda: object())


def _ask_sync(env, slug: str = "support-bot") -> dict:
    r = env["client"].post(
        f"/api/v1/agents/{slug}/responses",
        json={"input": "make me a deck"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _shared_path(url: str) -> str:
    assert url.startswith(PUBLIC_ORIGIN)
    return url.removeprefix(PUBLIC_ORIGIN)


def _cli_bridge(env, token: str):
    client = env["client"]

    def get(path, *, timeout=30.0, **kwargs):
        return client.get(path, headers=_auth(token), **kwargs)

    def post(path, *, timeout=30.0, **kwargs):
        return client.post(path, headers=_auth(token), **kwargs)

    return get, post


def _stream_bridge(env, token: str):
    from cli.v2_client import V2ClientError

    client = env["client"]

    def stream(path, dest, /, *, overwrite=True, **params):
        r = client.get(path, headers=_auth(token), params=params or None)
        if r.status_code >= 400:
            raise V2ClientError(status_code=r.status_code, body=r.json())
        if not isinstance(dest, str):
            dest.write(r.content)
            return len(r.content)
        if not overwrite and os.path.lexists(dest):
            raise FileExistsError(dest)
        with open(dest, "wb") as handle:
            handle.write(r.content)
        return len(r.content)

    return stream


def _run_cli(env, args: list[str], token: str | None = None):
    from unittest.mock import patch

    from cli.main import app as cli_app

    get, post = _cli_bridge(env, token or env["owner_token"])
    stream = _stream_bridge(env, token or env["owner_token"])
    with (
        patch("cli.commands.agent.api_get", get),
        patch("cli.commands.agent.api_post", post),
        patch("cli.commands.agent.api_get_stream", stream),
    ):
        return runner.invoke(cli_app, args)


def _complete_background_job(env, session_id: str) -> str:
    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "make me a deck", "background": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    from src.repositories import jobs_repo

    claimed = jobs_repo().claim_next(kinds=["agent_response"], worker_id="w1")
    assert claimed["id"] == job_id
    jobs_repo().complete(job_id, "w1", claimed["lease_token"], {"answer": "done", "session_id": session_id})
    return job_id


def test_sync_answer_files_reachable_over_rest_using_only_the_200_body(env):
    _install_producing_turn(env)
    body = _ask_sync(env)
    assert "job_id" not in body
    session_id = body["session_id"]

    listing = env["client"].get(f"/api/v1/sessions/{session_id}/files", headers=_auth(env["owner_token"]))
    assert listing.status_code == 200
    assert {f["path"] for f in listing.json()["files"]} == {"outputs/deck.pptx", "outputs/notes.csv"}

    for path, expected in (("outputs/deck.pptx", LARGE_BYTES), ("outputs/notes.csv", SMALL_BYTES)):
        r = env["client"].get(
            f"/api/v1/sessions/{session_id}/files/download",
            params={"path": path},
            headers=_auth(env["owner_token"]),
        )
        assert r.status_code == 200
        assert r.content == expected
        assert "attachment" in r.headers["content-disposition"]


def test_sync_answer_files_reachable_over_mcp_using_only_the_200_body(env):
    from app.api.mcp.foundation_tools import _MCP_INLINE_MAX_BYTES

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    token = env["owner_token"]

    listing = env["call_tool"]("agent_session_files", as_token=token, session_id=session_id)
    assert {f["path"] for f in listing["files"]} == {"outputs/deck.pptx", "outputs/notes.csv"}

    small = env["call_tool"](
        "agent_session_file_download", as_token=token, session_id=session_id, path="outputs/notes.csv"
    )
    assert small["inline"] is True
    assert base64.b64decode(small["content_base64"]) == SMALL_BYTES

    assert len(LARGE_BYTES) > _MCP_INLINE_MAX_BYTES
    large = env["call_tool"](
        "agent_session_file_download", as_token=token, session_id=session_id, path="outputs/deck.pptx"
    )
    assert large["inline"] is False
    assert large["size_bytes"] == len(LARGE_BYTES)
    assert large["expires_at"]
    assert "content_base64" not in large
    fetched = TestClient(env["app"]).get(_shared_path(large["download_url"]))
    assert fetched.status_code == 200
    assert fetched.content == LARGE_BYTES
    assert "attachment" in fetched.headers["content-disposition"]
    assert "deck.pptx" in fetched.headers["content-disposition"]


def test_agent_ask_wrapper_surfaces_files_after_a_sync_answer(env):
    _install_producing_turn(env)
    body = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="make me a deck")
    assert body["session_id"] == SYNC_SESSION
    assert {f["path"] for f in body["files"]} == {"outputs/deck.pptx", "outputs/notes.csv"}
    assert all(set(f) == {"path", "name", "size_bytes"} for f in body["files"])
    assert "agent_session_file_download" in body["files_hint"]


def test_agent_ask_wrapper_never_fails_when_file_listing_fails(env):
    _install_producing_turn(env)

    class BrokenRepo(FakeChatRepo):
        def get_session(self, session_id):
            raise RuntimeError("repo down")

    env["app"].state.chat_repo = BrokenRepo()
    from app.api import agent_runtime

    async def fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        return {"chat_id": SYNC_SESSION, "answer": "ok", "timed_out": False, "error": None}

    env["monkeypatch"].setattr(agent_runtime, "run_one_shot", fake_run_one_shot)
    body = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="hi")
    assert body["answer"] == "ok"
    assert "files" not in body


def test_agent_ask_wrapper_adds_no_files_key_for_a_turn_without_files(env):
    from app.api import agent_runtime

    async def fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        env["repo"].add("quiet-session", user_email=user_email, agent_id=agent_id)
        return {"chat_id": "quiet-session", "answer": "just text", "timed_out": False, "error": None}

    env["monkeypatch"].setattr(agent_runtime, "run_one_shot", fake_run_one_shot)
    env["monkeypatch"].setattr(agent_runtime, "get_current_chat_manager", lambda: object())
    body = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="hi")
    assert body["answer"] == "just text"
    assert "files" not in body


def test_sync_answer_files_reachable_over_cli_using_only_the_200_body(env, tmp_path):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]

    listed = _run_cli(env, ["agent", "files", session_id, "--json"])
    assert listed.exit_code == 0, listed.output
    assert {f["path"] for f in json.loads(listed.output)} == {"outputs/deck.pptx", "outputs/notes.csv"}

    for path, expected in (("outputs/deck.pptx", LARGE_BYTES), ("outputs/notes.csv", SMALL_BYTES)):
        out = tmp_path / "dl" / os.path.basename(path)
        out.parent.mkdir(exist_ok=True)
        result = _run_cli(env, ["agent", "file", session_id, path, "--out", str(out)])
        assert result.exit_code == 0, result.output
        assert out.read_bytes() == expected

    link = _run_cli(env, ["agent", "file", session_id, "outputs/deck.pptx", "--link", "--json"])
    assert link.exit_code == 0, link.output
    payload = json.loads(link.output)
    assert payload["expires_at"]
    fetched = TestClient(env["app"]).get(_shared_path(payload["url"]))
    assert fetched.content == LARGE_BYTES


def test_cli_missing_file_and_foreign_session_fail_cleanly(env, tmp_path):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    missing = _run_cli(env, ["agent", "file", session_id, "outputs/nope.bin", "--out", str(tmp_path / "x")])
    assert missing.exit_code == 1
    assert not (tmp_path / "x").exists()
    foreign = _run_cli(env, ["agent", "files", session_id], token=env["other_token"])
    assert foreign.exit_code == 1


@pytest.mark.parametrize("surface", ["rest", "mcp", "cli"])
@pytest.mark.parametrize("id_kind", ["sync_session_id", "degraded_job_id"])
def test_every_id_agent_ask_hands_back_reaches_files_on_every_surface(env, id_kind, surface):
    if id_kind == "sync_session_id":
        _install_producing_turn(env)
        body = _ask_sync(env)
        assert "job_id" not in body
        ref = body["session_id"]
    else:
        env["repo"].add("bg-session", user_email=OWNER_EMAIL, agent_id=env["agent_id"])
        _seed_harvested(env, "bg-session", "notes.csv", SMALL_BYTES)
        ref = _complete_background_job(env, "bg-session")
    token = env["owner_token"]
    keyed_by_job = id_kind == "degraded_job_id"

    if surface == "rest":
        prefix = "jobs" if keyed_by_job else "sessions"
        listing = env["client"].get(f"/api/v1/{prefix}/{ref}/files", headers=_auth(token))
        assert listing.status_code == 200
        paths = {f["path"] for f in listing.json()["files"]}
        download = env["client"].get(
            f"/api/v1/{prefix}/{ref}/files/download", params={"path": "outputs/notes.csv"}, headers=_auth(token)
        )
        assert download.status_code == 200
        assert download.content == SMALL_BYTES
    elif surface == "mcp":
        list_tool = "agent_job_files" if keyed_by_job else "agent_session_files"
        download_tool = "agent_job_file_download" if keyed_by_job else "agent_session_file_download"
        id_arg = "job_id" if keyed_by_job else "session_id"
        listing = env["call_tool"](list_tool, as_token=token, **{id_arg: ref})
        paths = {f["path"] for f in listing["files"]}
        downloaded = env["call_tool"](download_tool, as_token=token, path="outputs/notes.csv", **{id_arg: ref})
        assert base64.b64decode(downloaded["content_base64"]) == SMALL_BYTES
    else:
        flags = ["--job"] if keyed_by_job else []
        listed = _run_cli(env, ["agent", "files", ref, "--json", *flags])
        assert listed.exit_code == 0, listed.output
        paths = {f["path"] for f in json.loads(listed.output)}
        target = os.path.join(os.environ["DATA_DIR"], "cli-out.csv")
        result = _run_cli(env, ["agent", "file", ref, "outputs/notes.csv", "--out", target, *flags])
        assert result.exit_code == 0, result.output
        assert open(target, "rb").read() == SMALL_BYTES

    assert "outputs/notes.csv" in paths


def test_degraded_job_over_cap_download_returns_a_signed_url(env):
    from app.api.mcp.foundation_tools import _MCP_INLINE_MAX_BYTES

    env["repo"].add("bg-session", user_email=OWNER_EMAIL, agent_id=env["agent_id"])
    _seed_harvested(env, "bg-session", "big.bin", b"y" * (_MCP_INLINE_MAX_BYTES + 10))
    job_id = _complete_background_job(env, "bg-session")
    body = env["call_tool"](
        "agent_job_file_download", as_token=env["owner_token"], job_id=job_id, path="outputs/big.bin"
    )
    assert body["download_url"].startswith(f"{PUBLIC_ORIGIN}/api/v1/files/shared/")
    fetched = TestClient(env["app"]).get(_shared_path(body["download_url"]))
    assert fetched.content == b"y" * (_MCP_INLINE_MAX_BYTES + 10)


def _mint(env, session_id: str, path: str, token: str | None = None):
    return env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": path},
        headers=_auth(token or env["owner_token"]),
    )


def test_signed_link_serves_bytes_with_no_authorization_header(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    minted = _mint(env, session_id, "outputs/deck.pptx")
    assert minted.status_code == 200, minted.text
    body = minted.json()
    assert body["url"].startswith(f"{PUBLIC_ORIGIN}/api/v1/files/shared/")
    anon = TestClient(env["app"])
    r = anon.get(_shared_path(body["url"]))
    assert r.status_code == 200
    assert r.content == LARGE_BYTES
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers.get("x-content-type-options") == "nosniff"


def test_a_link_minted_with_a_pat_dies_with_that_pat(e2e_env):
    from app.auth.agent_file_link import file_link_parent_alive, mint_file_link_token, verify_file_link_token
    from src.repositories import access_token_repo, users_repo

    users_repo().create(id="owner1", email=OWNER_EMAIL, name="Owner")
    pat_id = str(uuid.uuid4())
    pat = create_access_token("owner1", OWNER_EMAIL, token_id=pat_id, typ="pat")
    access_token_repo().create(
        id=pat_id,
        user_id="owner1",
        name="owner-pat",
        token_hash=hashlib.sha256(pat.encode()).hexdigest(),
        prefix=pat_id.replace("-", "")[:8],
        expires_at=None,
    )
    token, _ = mint_file_link_token(
        user_id="owner1", email=OWNER_EMAIL, session_id=SYNC_SESSION, path="outputs/deck.pptx", parent_token_id=pat_id
    )
    claims = verify_file_link_token(token)
    owner = users_repo().get_by_id("owner1")
    assert file_link_parent_alive(claims, owner)

    access_token_repo().revoke(pat_id)

    assert not file_link_parent_alive(claims, owner)


def _stored_pat(extra_claims: dict | None = None) -> tuple[str, str]:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token("owner1", OWNER_EMAIL, token_id=token_id, typ="pat", extra_claims=extra_claims)
    access_token_repo().create(
        id=token_id,
        user_id="owner1",
        name=f"pat-{token_id[:8]}",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=None,
    )
    return token_id, token


def test_a_link_minted_with_a_rescoped_token_dies_with_the_first_pat(env):
    from src.repositories import access_token_repo

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    first_id, _ = _stored_pat()
    _, rescoped = _stored_pat({"scope": "cli-login", "parent_token_id": first_id})
    minted = _mint(env, session_id, "outputs/deck.pptx", token=rescoped)
    assert minted.status_code == 200, minted.text
    anon = TestClient(env["app"])
    link = _shared_path(minted.json()["url"])
    assert anon.get(link).status_code == 200

    access_token_repo().revoke(first_id)

    assert anon.get(link).status_code == 404


def test_a_link_minted_with_an_mcp_connector_token_dies_with_that_token(env):
    from src.repositories import oauth_clients_repo
    from tests.helpers.auth import mint_mcp_oauth_token

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    connector = mint_mcp_oauth_token("owner1", OWNER_EMAIL)
    minted = _mint(env, session_id, "outputs/deck.pptx", token=connector)
    assert minted.status_code == 200, minted.text
    anon = TestClient(env["app"])
    link = _shared_path(minted.json()["url"])
    assert anon.get(link).status_code == 200

    oauth_clients_repo().revoke_access_token(connector)

    assert anon.get(link).status_code == 404


def test_signed_link_ttl_is_configurable_and_clamped(env):
    import app.auth.agent_file_link as link

    for configured, expected in ((5, 60), (600, 600), (10**9, 86400), ("junk", 600), (None, 600)):
        env["monkeypatch"].setattr(
            link, "get_value", lambda *a, _c=configured, **k: _c if _c is not None else k["default"]
        )
        assert link.file_link_ttl_s() == expected


def _forge(env, **overrides):
    claims = {"sid": SYNC_SESSION, "path": "outputs/deck.pptx"}
    typ = overrides.pop("typ", "agent_file_link")
    expires = overrides.pop("expires_delta", timedelta(seconds=300))
    claims.update(overrides)
    return create_access_token("owner1", OWNER_EMAIL, expires_delta=expires, typ=typ, extra_claims=claims)


def test_signed_link_rejections_are_uniform_404s(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    good = _mint(env, session_id, "outputs/deck.pptx").json()["url"].rsplit("/", 1)[-1]
    anon = TestClient(env["app"], raise_server_exceptions=False)

    assert anon.get(f"/api/v1/files/shared/{good}").status_code == 200

    tampered = good[:-3] + ("AAA" if not good.endswith("AAA") else "BBB")
    assert anon.get(f"/api/v1/files/shared/{tampered}").status_code == 404
    assert anon.get("/api/v1/files/shared/not-a-jwt").status_code == 404
    assert anon.get(f"/api/v1/files/shared/{_forge(env, expires_delta=timedelta(seconds=-10))}").status_code == 410
    assert anon.get(f"/api/v1/files/shared/{_forge(env, typ='session')}").status_code == 404
    assert anon.get(f"/api/v1/files/shared/{_forge(env, typ='pat')}").status_code == 404
    assert anon.get(f"/api/v1/files/shared/{_forge(env, path='../../etc/passwd')}").status_code == 404
    assert anon.get(f"/api/v1/files/shared/{_forge(env, path='outputs/gone.bin')}").status_code == 404
    assert anon.get(f"/api/v1/files/shared/{_forge(env, sid='unknown-session')}").status_code == 404

    bodies = {
        anon.get(f"/api/v1/files/shared/{t}").text
        for t in ("not-a-jwt", tampered, _forge(env, typ="session"), _forge(env, path="outputs/gone.bin"))
    }
    assert len(bodies) == 1


def test_signed_link_dies_when_the_session_changes_hands(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    token = _mint(env, session_id, "outputs/deck.pptx").json()["url"].rsplit("/", 1)[-1]
    env["repo"].sessions[session_id].user_email = "other@test.com"
    assert TestClient(env["app"]).get(f"/api/v1/files/shared/{token}").status_code == 404


def test_normal_access_token_is_not_a_signed_link_and_link_is_not_a_bearer(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    link_token = _mint(env, session_id, "outputs/deck.pptx").json()["url"].rsplit("/", 1)[-1]
    r = env["client"].get(f"/api/v1/sessions/{session_id}/files", headers=_auth(link_token))
    assert r.status_code in (401, 403)
    assert TestClient(env["app"]).get(f"/api/v1/files/shared/{env['owner_token']}").status_code == 404


def test_mint_rejects_traversal_missing_file_and_unpinned_origin(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    assert _mint(env, session_id, "../secrets.txt").status_code in (400, 404)
    assert _mint(env, session_id, "/etc/passwd").status_code in (400, 404)
    assert _mint(env, session_id, "outputs/nope.bin").status_code == 404

    env["monkeypatch"].delenv("AGNES_BASE_URL", raising=False)
    env["monkeypatch"].delenv("SERVER_URL", raising=False)
    unpinned = _mint(env, session_id, "outputs/deck.pptx")
    assert unpinned.status_code == 409
    detail = unpinned.json()["detail"]
    assert detail["code"] == "public_url_not_pinned"
    assert detail["hint"]
    assert "localhost" not in unpinned.text

    mcp = env["call_tool"](
        "agent_session_file_download",
        as_token=env["owner_token"],
        session_id=session_id,
        path="outputs/deck.pptx",
    )
    assert mcp["download_url"] is None
    assert "public url" in mcp["note"].lower()


def test_mint_and_shared_download_are_audited_without_the_token(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    url = _mint(env, session_id, "outputs/deck.pptx").json()["url"]
    token = url.rsplit("/", 1)[-1]
    TestClient(env["app"]).get(_shared_path(url))

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(limit=200)
    actions = {r["action"] for r in rows}
    assert "agent.session_file_link" in actions
    assert "agent.session_file_shared_download" in actions
    for row in rows:
        if str(row["action"]).startswith("agent.session_file"):
            assert token not in json.dumps(row, default=str)


def test_other_user_cannot_list_download_or_mint_for_a_foreign_session(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    other = env["other_token"]
    assert env["client"].get(f"/api/v1/sessions/{session_id}/files", headers=_auth(other)).status_code == 404
    assert (
        env["client"]
        .get(
            f"/api/v1/sessions/{session_id}/files/download",
            params={"path": "outputs/notes.csv"},
            headers=_auth(other),
        )
        .status_code
        == 404
    )
    assert _mint(env, session_id, "outputs/notes.csv", token=other).status_code == 404
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        env["call_tool"]("agent_session_files", as_token=other, session_id=session_id)
    assert excinfo.value.response.status_code == 404
    unknown = env["client"].get("/api/v1/sessions/no-such-session/files", headers=_auth(env["owner_token"]))
    assert unknown.status_code == 404


def _agent_pat(env, agent_id: str, token_id: str) -> str:
    from src.repositories import access_token_repo

    token = create_access_token(
        user_id="owner1",
        email=OWNER_EMAIL,
        token_id=token_id,
        typ="agent_pat",
        extra_claims={"agent_id": agent_id},
    )
    access_token_repo().create(
        id=token_id,
        user_id="owner1",
        name="agent-pat",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )
    return token


def test_agent_pat_scoped_to_another_agent_gets_404_and_own_agent_gets_200(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    wrong = _agent_pat(env, env["other_agent_id"], str(uuid.uuid4()))
    right = _agent_pat(env, env["agent_id"], str(uuid.uuid4()))

    assert env["client"].get(f"/api/v1/sessions/{session_id}/files", headers=_auth(wrong)).status_code == 404
    assert (
        env["client"]
        .get(
            f"/api/v1/sessions/{session_id}/files/download",
            params={"path": "outputs/notes.csv"},
            headers=_auth(wrong),
        )
        .status_code
        == 404
    )
    assert _mint(env, session_id, "outputs/notes.csv", token=wrong).status_code == 404

    ok = env["client"].get(f"/api/v1/sessions/{session_id}/files", headers=_auth(right))
    assert ok.status_code == 200
    assert _mint(env, session_id, "outputs/notes.csv", token=right).status_code == 200


def test_signed_link_dies_when_the_owner_loses_chat_access(env):
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    token = _mint(env, session_id, "outputs/deck.pptx").json()["url"].rsplit("/", 1)[-1]
    assert TestClient(env["app"]).get(f"/api/v1/files/shared/{token}").status_code == 200

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().remove_member("owner1", everyone["id"])

    assert TestClient(env["app"]).get(f"/api/v1/files/shared/{token}").status_code == 404


def test_session_bound_credential_cannot_mint_a_link_for_another_session(env):
    from app.auth.access import mint_session_jwt

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _persist_session("some-other-session", OWNER_EMAIL)
    bound_elsewhere = mint_session_jwt(OWNER_EMAIL, "some-other-session")

    minted = _mint(env, session_id, "outputs/deck.pptx", token=bound_elsewhere)

    assert minted.status_code == 403
    assert minted.json()["detail"]["code"] == "session_credential_mismatch"


def test_session_bound_credential_can_still_list_and_download_another_session(env):
    from app.auth.access import mint_session_jwt

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _persist_session("some-other-session", OWNER_EMAIL)
    bound_elsewhere = mint_session_jwt(OWNER_EMAIL, "some-other-session")

    listing = env["client"].get(f"/api/v1/sessions/{session_id}/files", headers=_auth(bound_elsewhere))
    download = env["client"].get(
        f"/api/v1/sessions/{session_id}/files/download",
        params={"path": "outputs/notes.csv"},
        headers=_auth(bound_elsewhere),
    )

    assert listing.status_code == 200
    assert download.status_code == 200


def test_session_bound_credential_can_mint_for_its_own_session_and_its_delegated_child(env):
    from app.auth.access import mint_session_jwt

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]

    own = _mint(env, session_id, "outputs/deck.pptx", token=mint_session_jwt(OWNER_EMAIL, session_id))
    assert own.status_code == 200, own.text

    _persist_session("parent-session", OWNER_EMAIL)
    env["repo"].sessions[session_id].delegated_from = "parent-session"
    child = _mint(env, session_id, "outputs/deck.pptx", token=mint_session_jwt(OWNER_EMAIL, "parent-session"))
    assert child.status_code == 200, child.text


def test_large_file_download_tool_falls_back_to_the_authenticated_path_for_a_foreign_bound_credential(env):
    from app.auth.access import mint_session_jwt

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _persist_session("some-other-session", OWNER_EMAIL)
    bound_elsewhere = mint_session_jwt(OWNER_EMAIL, "some-other-session")

    result = env["call_tool"](
        "agent_session_file_download", as_token=bound_elsewhere, session_id=session_id, path="outputs/deck.pptx"
    )

    assert result["download_url"] is None
    assert result["authenticated_path"].startswith(f"/api/v1/sessions/{session_id}/files/download?path=")
    assert "bound to another session" in result["note"]


def test_agent_ask_files_list_only_deliverables(env):
    from app.chat.workdir import session_dir_for

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    root = session_dir_for(OWNER_EMAIL, session_id)
    (root / "outputs" / "make_deck.py").write_text("print('x')")
    (root / "scratch_notes.txt").write_text("scratch")
    (root / "uploads").mkdir(exist_ok=True)
    (root / "uploads" / "input.csv").write_text("a,b")

    result = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="make me a deck")

    names = sorted(f["name"] for f in result["files"])
    assert names == ["deck.pptx", "notes.csv"]


def test_deliverables_keeps_scripts_only_when_nothing_else_was_made():
    from app.chat.session_files import deliverables

    def pick(paths):
        return deliverables(paths, path_of=lambda p: p, name_of=lambda p: p.rsplit("/", 1)[-1])

    assert pick(["outputs/a.docx", "outputs/build.py", "uploads/in.csv", "notes.txt"]) == ["outputs/a.docx"]
    assert pick(["outputs/build.py", "outputs/run.sh", "notes.txt"]) == ["outputs/build.py", "outputs/run.sh"]
    assert pick(["notes.txt"]) == []


def test_cli_announce_lists_only_outputs_files():
    from cli.session_handoff import session_files

    listing = {
        "files": [
            {"path": "outputs/a.docx", "name": "a.docx", "size_bytes": 1},
            {"path": "uploads/in.csv", "name": "in.csv", "size_bytes": 2},
            {"path": "scratch.txt", "name": "scratch.txt", "size_bytes": 3},
        ]
    }

    class _Resp:
        status_code = 200

        def json(self):
            return listing

    assert [f["path"] for f in session_files("sess-1", lambda *a, **k: _Resp())] == ["outputs/a.docx"]
