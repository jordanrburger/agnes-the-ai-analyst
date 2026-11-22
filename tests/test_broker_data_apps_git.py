"""Git traffic from a chat sandbox to a hosted app's repo.

Before this route the authoring flow had no transport at all, and every layer
said so in a different voice:

- the sandbox reaches Agnes only through the in-sandbox relay (`runner.py`
  rewrites `AGNES_SERVER` to it so "the relay is the only thing that ever holds
  a real credential"), and the relay's `data_apps` ticket is confined by
  `_within_data_apps_prefix` to `/api/data-apps*`;
- a repo lives at `/data-apps.git/<slug>` — a different top-level prefix, so
  the broker refused it;
- going direct was refused by the sandbox's own egress hook, whose allowlist
  cannot name a per-deployment host because the hook ships verbatim.

Watched live on a running instance: the agent fetched a git credential, then
failed to clone by name, by hostname and by IP, including one attempt with the
sandbox bypass. `data_app_git_credential` was handing out a URL that could not
be used from where the agent runs.

This route is the transport, and it differs from its `{method, path, body}`
siblings in two ways that the tests below pin: it PROXIES (git speaks binary
bodies, its own content types, and opens with a GET), and it attaches a
CREDENTIAL rather than an identity JWT, because the git surface authenticates
only a `data-app-git:<slug>` PAT in basic auth.
"""

from __future__ import annotations

import asyncio
import base64
import json
import types
import uuid
from pathlib import Path

import httpx
import pytest

from app.auth.jwt import verify_token
from app.chat.types import Surface
from src.repositories import (
    access_token_repo,
    agents_repo,
    audit_repo,
    chat_session_repo,
    data_apps_repo,
    ticket_repo,
    users_repo,
)

BROKER = Path("app/api/broker.py")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _route_body() -> str:
    src = _read(BROKER)
    start = src.index("async def data_apps_git_broker(")
    return src[start : src.index("\n# Registered as two distinct routes", start)]


class _Upstream:
    def __init__(self):
        self.calls: list[dict] = []
        self.fail = False


@pytest.fixture
def upstream(e2e_env, monkeypatch):
    import app.api.broker as broker_mod

    recorder = _Upstream()

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, method, url, *, headers=None, content=None, timeout=None):
            recorder.calls.append({"method": method, "url": url, "headers": dict(headers or {}), "content": content})
            if recorder.fail:
                raise httpx.ConnectError("upstream down")
            return types.SimpleNamespace(
                status_code=200,
                content=b"refs",
                headers={"content-type": "application/x-git-upload-pack-advertisement"},
            )

    fake_httpx = types.SimpleNamespace(ASGITransport=lambda app: None, AsyncClient=_Client)
    monkeypatch.setattr(broker_mod, "httpx", fake_httpx)
    return recorder


def _owner(tag: str) -> dict:
    user_id = f"git_{tag}_{uuid.uuid4().hex[:8]}"
    email = f"{user_id}@test.com"
    users_repo().create(id=user_id, email=email, name=user_id)
    return {"id": user_id, "email": email}


def _ticket(email: str, *, scope: str = "data_apps", agent_id: str | None = None) -> str:
    kwargs = {"agent_id": agent_id} if agent_id else {}
    session = chat_session_repo().create_session(user_email=email, surface=Surface.WEB, **kwargs)
    return ticket_repo().mint(session.id, scope)


def _git(app, tok: str, path: str, *, method: str = "GET", headers: dict | None = None, content: bytes = b""):
    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.request(
                method,
                f"/api/broker/data-apps.git/{path}",
                headers={"Authorization": f"Bearer {tok}", **(headers or {})},
                content=content,
            )

    return asyncio.run(_run())


def _basic_token(headers: dict) -> str:
    scheme, _, encoded = headers["Authorization"].partition(" ")
    assert scheme == "Basic"
    user, _, token = base64.b64decode(encoded).decode().partition(":")
    assert user == "agnes"
    return token


def test_the_broker_route_accepts_the_methods_git_uses():
    """Registered per verb, not as one `methods=["GET","POST"]` route: FastAPI
    derives one operation_id per function+path and warns about the duplicate
    otherwise — the same reason `data_apps_git.py` splits its own pair."""
    src = _read(BROKER)
    for method, op in (("GET", "broker_data_apps_git_get"), ("POST", "broker_data_apps_git_post")):
        assert f'methods=["{method}"]' in src and f'operation_id="{op}"' in src


# ── authorization ───────────────────────────────────────────────────────────


def test_the_route_requires_the_data_apps_scope(shared_app, upstream):
    owner = _owner("scope")
    data_apps_repo().create(slug="scope-app", name="Scope", owner_user_id=owner["id"])

    r = _git(shared_app, _ticket(owner["email"], scope="main"), "scope-app/info/refs")

    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "ticket_scope_mismatch"
    assert upstream.calls == []


def test_the_slug_is_pinned_to_an_app_the_ticket_owner_may_reach(shared_app, upstream):
    """Without this a `data_apps` ticket reaches ANY app's repo — and this
    route can push, so it would be a write to someone else's code."""
    owner = _owner("owner")
    other = _owner("other")
    data_apps_repo().create(slug="pinned-app", name="Pinned", owner_user_id=owner["id"])

    r = _git(shared_app, _ticket(other["email"]), "pinned-app/git-receive-pack", method="POST", content=b"PACK")

    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "forbidden"
    assert upstream.calls == []


def test_a_rejected_slug_is_audited(shared_app, upstream):
    owner = _owner("audowner")
    other = _owner("audother")
    data_apps_repo().create(slug="audited-app", name="Audited", owner_user_id=owner["id"])

    r = _git(shared_app, _ticket(other["email"]), "audited-app/info/refs")

    assert r.status_code == 403, r.text
    rows, _ = audit_repo().query(action="broker_data_apps_git_rejected")
    assert any("audited-app" in str(row.get("params")) for row in rows), rows


def test_co_sessions_and_scoped_agents_are_refused(shared_app, upstream):
    """A co-session has no single owner to attribute a commit to, and an agent
    session's authority is owner-grants ∩ agent-scope, which says nothing about
    repository access. Both fail closed rather than falling through to the
    owner — the exact mistake `_mint_identity_jwt` documents for its own
    co-session branch."""
    from src.db import get_system_db

    owner = _owner("co")
    data_apps_repo().create(slug="co-app", name="Co", owner_user_id=owner["id"])

    co = chat_session_repo().create_session(user_email=owner["email"], surface=Surface.WEB)
    conn = get_system_db()
    conn.execute("UPDATE chat_sessions SET is_co_session = TRUE WHERE id = ?", [co.id])
    conn.close()
    r = _git(shared_app, ticket_repo().mint(co.id, "data_apps"), "co-app/info/refs")
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "git_not_available_to_co_session"

    scoped_id = str(uuid.uuid4())
    agents_repo().create(
        id=scoped_id, owner_user_id=owner["id"], name="Scoped", slug=f"scoped-{scoped_id[:8]}", tables_mode="selected"
    )
    r = _git(shared_app, _ticket(owner["email"], agent_id=scoped_id), "co-app/info/refs")
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "git_not_available_to_scoped_agent"
    assert upstream.calls == []

    passthrough_id = str(uuid.uuid4())
    agents_repo().create(id=passthrough_id, owner_user_id=owner["id"], name="Open", slug=f"open-{passthrough_id[:8]}")
    r = _git(shared_app, _ticket(owner["email"], agent_id=passthrough_id), "co-app/info/refs")
    assert r.status_code == 200, r.text
    assert len(upstream.calls) == 1


# ── the credential ──────────────────────────────────────────────────────────


def test_the_credential_is_attached_by_the_broker_not_held_by_the_sandbox(shared_app, upstream):
    """The whole point of the relay is that the sandbox never holds a real
    credential. This route mints one on the server side and puts it in basic
    auth, which is the only thing the git surface authenticates."""
    owner = _owner("cred")
    data_apps_repo().create(slug="cred-app", name="Cred", owner_user_id=owner["id"])
    tok = _ticket(owner["email"])

    r = _git(shared_app, tok, "cred-app/info/refs")

    assert r.status_code == 200, r.text
    assert r.content == b"refs"
    headers = upstream.calls[0]["headers"]
    assert tok not in headers["Authorization"]
    claims = verify_token(_basic_token(headers))
    assert claims["scope"] == "data-app-git:cred-app"
    assert claims["sub"] == owner["id"]


def test_the_per_request_credential_is_cleaned_up_even_on_failure():
    """A token minted per request that outlives the request is a row for
    nothing — and a live git credential is not the kind of residue to leave
    lying around. Deleted rather than revoked (Devin Review): revoking left a
    permanent dead row per call in the owner's token list."""
    body = _route_body()
    assert "finally:" in body
    cleanup_at = body.index("access_token_repo().delete(token_id)")
    finally_at = body.index("finally:")
    assert finally_at < cleanup_at, "cleanup must run on the failure path too"


def test_the_query_string_survives(shared_app, upstream):
    """`?service=git-upload-pack` is how smart-HTTP negotiates; dropping it
    turns discovery into a dumb-protocol request against a repo that does not
    serve one."""
    owner = _owner("query")
    data_apps_repo().create(slug="query-app", name="Query", owner_user_id=owner["id"])

    r = _git(shared_app, _ticket(owner["email"]), "query-app/info/refs?service=git-upload-pack")

    assert r.status_code == 200, r.text
    assert upstream.calls[0]["url"] == "/data-apps.git/query-app/info/refs?service=git-upload-pack"


def test_the_minter_is_reusable_and_returns_the_token_id(e2e_env):
    """`_mint_git_credential` returns a URL, which this route cannot use — it
    needs the raw token plus the id to revoke. Both callers now share one
    minter so the scope and TTL cannot drift apart."""
    from app.api.data_apps import mint_git_token

    owner = _owner("mint")
    app_id = data_apps_repo().create(slug="mint-app", name="Mint", owner_user_id=owner["id"])

    token_id, token = mint_git_token(data_apps_repo().get(app_id))

    assert access_token_repo().get_by_id(token_id) is not None
    claims = verify_token(token)
    assert claims["scope"] == "data-app-git:mint-app"
    assert claims["jti"] == token_id


def test_the_skill_sends_the_agent_through_the_relay():
    skill = Path("src/_builtin_marketplace/plugins/data-app-builder/skills/agnes-data-apps-extras/SKILL.md")
    body = skill.read_text(encoding="utf-8")
    assert "/data-apps.git/<slug>" in body
    assert 'echo "$AGNES_SERVER_BASE"' in body, "the relay is used only where the runner exports it"
    assert "mint no token: they return `$AGNES_SERVER_BASE/data-apps.git/<slug>` as text" in body
    assert "engine sandbox, no relay" in body
    assert "never\nprint it" in body, "the engine path must not echo the credential URL"
    assert "## 0c." in body and "`modify_python_js_data_app`" in body


def test_a_draft_is_proxied_to_its_parents_repo(shared_app, upstream):
    """Devin Review on #1252: a draft has no repo of its own.

    `create_draft` never gives one — a draft shares its PARENT's repository.
    Minting the token for the draft slug and aiming the proxy at
    `/data-apps.git/<draft_slug>` therefore fails twice over: the git
    surface refuses a token whose scope names a different repo than the one
    requested, and `repo_path(<draft_slug>)` has no HEAD. That is the path
    the data-apps skill actually walks — it tells the agent to work on a
    draft.
    """
    owner = _owner("draft")
    parent_id = data_apps_repo().create(slug="parent-app", name="Parent", owner_user_id=owner["id"])
    data_apps_repo().create_draft(
        parent_app_id=parent_id, slug="parent-app-draft", branch="draft/x", owner_user_id=owner["id"]
    )

    r = _git(shared_app, _ticket(owner["email"]), "parent-app-draft/info/refs?service=git-upload-pack")

    assert r.status_code == 200, r.text
    call = upstream.calls[0]
    assert call["url"] == "/data-apps.git/parent-app/info/refs?service=git-upload-pack"
    assert verify_token(_basic_token(call["headers"]))["scope"] == "data-app-git:parent-app"


def test_the_git_protocol_header_is_forwarded(shared_app, upstream):
    """Devin Review on #1252: v2 negotiation never reached the backend.

    Modern git sends `Git-Protocol: version=2` on the initial `info/refs`
    GET, and the git surface turns it into `GIT_PROTOCOL` for `git
    http-backend`. The proxy forwarded exactly two headers, so every brokered
    clone silently fell back to v0 — correct output, but the entire ref
    advertisement on every call instead of the filtered v2 one.
    """
    owner = _owner("proto")
    data_apps_repo().create(slug="proto-app", name="Proto", owner_user_id=owner["id"])

    r = _git(shared_app, _ticket(owner["email"]), "proto-app/info/refs", headers={"Git-Protocol": "version=2"})

    assert r.status_code == 200, r.text
    assert upstream.calls[0]["headers"]["Git-Protocol"] == "version=2"


def test_the_proxy_still_forwards_no_other_client_headers(shared_app, upstream):
    """The allowlist is the point — it must stay an allowlist."""
    owner = _owner("allow")
    data_apps_repo().create(slug="allow-app", name="Allow", owner_user_id=owner["id"])

    r = _git(
        shared_app,
        _ticket(owner["email"]),
        "allow-app/git-upload-pack",
        method="POST",
        headers={
            "Content-Type": "application/x-git-upload-pack-request",
            "Git-Protocol": "version=2",
            "Cookie": "session=leak",
            "X-Forwarded-For": "10.0.0.1",
        },
        content=b"0000",
    )

    assert r.status_code == 200, r.text
    call = upstream.calls[0]
    assert set(call["headers"]) == {"Authorization", "Content-Type", "Git-Protocol"}
    assert call["headers"]["Content-Type"] == "application/x-git-upload-pack-request"
    assert call["method"] == "POST"
    assert call["content"] == b"0000"


def test_the_per_request_token_is_deleted_not_just_revoked(shared_app, upstream):
    """Devin Review on #1252: one dead row per git call, forever.

    This token lives for a single brokered call and is minted on every one of
    them — a clone is several — so revoking left a permanent entry in the
    owner's token list, drowning the PATs they actually manage. Revocation is
    for a credential someone might still hold; nobody holds this one but the
    broker, and it is dead before the response returns.
    """
    owner = _owner("del")
    data_apps_repo().create(slug="del-app", name="Del", owner_user_id=owner["id"])
    tok = _ticket(owner["email"])

    assert _git(shared_app, tok, "del-app/info/refs").status_code == 200
    upstream.fail = True
    with pytest.raises(httpx.ConnectError):
        _git(shared_app, tok, "del-app/info/refs")

    assert len(upstream.calls) == 2
    for call in upstream.calls:
        token_id = verify_token(_basic_token(call["headers"]))["jti"]
        assert access_token_repo().get_by_id(token_id) is None
    assert access_token_repo().list_for_user(owner["id"], include_revoked=True) == []


def _pkt(line: bytes) -> bytes:
    return f"{len(line) + 4:04x}".encode() + line


def test_a_push_that_landed_records_the_agents_head_for_the_chat(shared_app, upstream):
    from app.chat.data_app_edit_notes import heads_key
    from app.coordination.factory import coordination
    from src.data_apps.git_repos import ensure_branch, init_app_repo, resolve_ref
    from tests.test_data_app_code_store import _commit

    owner = _owner("push")
    parent_id = data_apps_repo().create(slug="push-app", name="Push", owner_user_id=owner["id"])
    data_apps_repo().create_draft(parent_app_id=parent_id, slug="push-app--x", branch="x", owner_user_id=owner["id"])
    init_app_repo("push-app")
    _commit("push-app", {"a.js": b"1\n"}, None, "s@x")
    ensure_branch("push-app", "x")
    head = resolve_ref("push-app", "refs/heads/x")
    session = chat_session_repo().create_session(user_email=owner["email"], surface=Surface.WEB)
    tok = ticket_repo().mint(session.id, "data_apps")

    def push(new: str) -> httpx.Response:
        body = _pkt(f"{'0' * 40} {new} refs/heads/x\x00report-status\n".encode()) + b"0000"
        return _git(shared_app, tok, "push-app--x/git-receive-pack", method="POST", content=body)

    assert push("1" * 40).status_code == 200
    assert coordination().kv_get(heads_key(session.id)) is None

    assert push(head).status_code == 200
    assert json.loads(coordination().kv_get(heads_key(session.id))) == {"push-app:x": head}
