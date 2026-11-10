"""``/api/broker/git/{host}/{owner}/{repo}/{path}`` — the git broker for agents.

§D of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
A sandbox reaches GitHub over smart-HTTP through the broker; the agent's own
``git`` credential is injected server-side and never crosses into the sandbox.

The upstream is a local fake smart-HTTP server behind ``httpx.MockTransport``
(the module's ``_UPSTREAM_TRANSPORT`` seam), so every assertion about what
GitHub would see is an assertion about real bytes on a real httpx request.
The PG-only vault is replaced by an in-memory fake; users, agents, chat
sessions and tickets are real rows on the test app-state backend.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
import uuid
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

import src.repositories as repos
from app.api import broker_git
from app.chat.types import Surface
from src import github_app
from src.db import get_system_db
from src.repositories import agents_repo, chat_session_repo, ticket_repo
from src.repositories.users import UserRepository

SECRET = "ghs_supersecret_token_value"
APP_TOKEN = "ghs_minted_installation_token"
APP = {"app_id": "123456", "installation_id": 789}


class _Vault:
    def __init__(self):
        self.rows: dict = {}

    def put(self, agent_id, host, allowed, secret=SECRET, github_app=None, updated_at="2026-11-03T10:00:00+00:00"):
        config = {"allowed_repos": allowed}
        if github_app is not None:
            config["github_app"] = github_app
        self.rows[(agent_id, "git", host)] = {"config": config, "secret": secret, "updated_at": updated_at}

    def get(self, agent_id, kind, ref):
        row = self.rows.get((agent_id, kind, ref))
        if row is None:
            return None
        return {
            "agent_id": agent_id,
            "kind": kind,
            "ref": ref,
            "config": row["config"],
            "updated_at": row["updated_at"],
        }

    def get_secret(self, agent_id, kind, ref):
        row = self.rows.get((agent_id, kind, ref))
        return None if row is None else row["secret"]

    def list_for_agent(self, agent_id):
        return [
            {"agent_id": a, "kind": k, "ref": r, "config": v["config"]}
            for (a, k, r), v in self.rows.items()
            if a == agent_id
        ]


class _FakeGitHub:
    """Minimal smart-HTTP upstream: records every request, answers like git."""

    def __init__(self):
        self.requests: list[dict] = []
        self.token_requests: list[dict] = []
        self.status = 200
        self.token_status = 201

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        if request.url.host == "api.github.com":
            self.token_requests.append(
                {
                    "url": str(request.url),
                    "headers": {k.lower(): v for k, v in request.headers.items()},
                    "json": json.loads(body),
                }
            )
            if self.token_status != 201:
                return httpx.Response(self.token_status, json={"message": "Bad credentials"})
            return httpx.Response(201, json={"token": APP_TOKEN, "expires_at": "2099-01-01T00:00:00Z"})
        self.requests.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": {k.lower(): v for k, v in request.headers.items()},
                "body": body,
            }
        )
        path = request.url.path
        if self.status != 200:
            return httpx.Response(
                self.status,
                headers={"www-authenticate": 'Basic realm="GitHub"', "content-type": "text/plain"},
                content=b"denied",
            )
        if path.endswith("/info/refs"):
            svc = request.url.params.get("service")
            return httpx.Response(
                200,
                headers={"content-type": f"application/x-{svc}-advertisement", "set-cookie": "x=1"},
                content=b"001e# service=" + svc.encode() + b"\n0000",
            )
        svc = path.rsplit("/", 1)[1]
        return httpx.Response(200, headers={"content-type": f"application/x-{svc}-result"}, content=b"PACK" + body)


@pytest.fixture
def git_env(e2e_env, shared_app, monkeypatch):
    vault = _Vault()
    upstream = _FakeGitHub()
    monkeypatch.setattr(repos, "agent_credentials_repo", lambda: vault)
    monkeypatch.setattr(broker_git, "_UPSTREAM_TRANSPORT", httpx.MockTransport(upstream.handler))
    monkeypatch.setattr(github_app, "_TRANSPORT", httpx.MockTransport(upstream.handler))
    audits: list[dict] = []
    monkeypatch.setattr(broker_git, "log_safe", lambda **kw: audits.append(kw))
    monkeypatch.setattr(broker_git, "_app_tokens", {})
    return SimpleNamespace(app=shared_app, vault=vault, upstream=upstream, audits=audits)


def _seed(*, scope="git", agent=True, deleted=False) -> tuple[str, str | None]:
    tag = uuid.uuid4().hex[:8]
    email = f"git_{tag}@test.com"
    user_id = f"git_user_{tag}"
    conn = get_system_db()
    UserRepository(conn).create(id=user_id, email=email, name="Git User")
    conn.close()
    agent_id = None
    if agent:
        agent_id = str(uuid.uuid4())
        agents_repo().create(id=agent_id, owner_user_id=user_id, name="Coder", slug=f"coder-{tag}")
        if deleted:
            agents_repo().soft_delete(agent_id)
    session = chat_session_repo().create_session(user_email=email, surface=Surface.WEB, agent_id=agent_id)
    return ticket_repo().mint(session.id, scope, ttl_seconds=60), agent_id


def _call(app, method, url, tok, *, content=None, headers=None):
    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.request(
                method,
                url,
                headers={"Authorization": f"Bearer {tok}", **(headers or {})},
                content=content,
            )

    return asyncio.run(_run())


def _expected_basic() -> str:
    return "Basic " + base64.b64encode(f"x-access-token:{SECRET}".encode()).decode()


# ── happy paths ─────────────────────────────────────────────────────────────


def test_info_refs_injects_the_agent_credential(git_env):
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    r = _call(
        git_env.app,
        "GET",
        "/api/broker/git/github.com/acme/app.git/info/refs?service=git-upload-pack&evil=1",
        tok,
        headers={"Git-Protocol": "version=2", "X-Api-Key": "dummy", "Cookie": "c=1"},
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/x-git-upload-pack-advertisement"
    assert "set-cookie" not in r.headers
    assert SECRET not in r.text
    sent = git_env.upstream.requests[-1]
    assert sent["method"] == "GET"
    assert sent["url"] == "https://github.com/acme/app.git/info/refs?service=git-upload-pack"
    assert sent["headers"]["authorization"] == _expected_basic()
    assert sent["headers"]["git-protocol"] == "version=2"
    assert sent["headers"]["user-agent"] == "agnes-git-broker"
    assert "x-api-key" not in sent["headers"]
    assert "cookie" not in sent["headers"]
    assert git_env.audits[-1]["action"] == "agent.git.fetch"
    assert git_env.audits[-1]["params"] == {
        "agent_id": agent_id,
        "host": "github.com",
        "repo": "acme/app",
        "status": 200,
    }
    assert SECRET not in repr(git_env.audits)


def test_repo_without_git_suffix_is_accepted(git_env):
    """The kai engine's insteadOf rewrite sends `https://github.com/o/r` as
    `/github.com/o/r/info/refs` — no `.git`."""
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/*"])
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 200, r.text
    assert git_env.upstream.requests[-1]["url"].startswith("https://github.com/acme/app.git/info/refs")


def test_upload_pack_post_is_streamed_through(git_env):
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    body = b"0032want " + b"a" * 40 + b"\n00000009done\n"
    r = _call(
        git_env.app,
        "POST",
        "/api/broker/git/github.com/acme/app.git/git-upload-pack",
        tok,
        content=body,
        headers={"Content-Type": "application/x-git-upload-pack-request", "Content-Encoding": "gzip"},
    )
    assert r.status_code == 200, r.text
    assert r.content == b"PACK" + body
    sent = git_env.upstream.requests[-1]
    assert sent["body"] == body
    assert sent["headers"]["content-type"] == "application/x-git-upload-pack-request"
    assert sent["headers"]["content-encoding"] == "gzip"
    assert sent["headers"]["authorization"] == _expected_basic()
    assert git_env.audits[-1]["action"] == "agent.git.fetch"


def test_receive_pack_is_audited_as_push(git_env):
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    r = _call(
        git_env.app,
        "GET",
        "/api/broker/git/github.com/acme/app.git/info/refs?service=git-receive-pack",
        tok,
    )
    assert r.status_code == 200
    assert git_env.audits[-1]["action"] == "agent.git.push"
    r = _call(
        git_env.app,
        "POST",
        "/api/broker/git/github.com/acme/app/git-receive-pack",
        tok,
        content=b"PACKDATA",
        headers={"Content-Type": "application/x-git-receive-pack-request"},
    )
    assert r.status_code == 200
    assert git_env.upstream.requests[-1]["url"] == "https://github.com/acme/app.git/git-receive-pack"
    assert git_env.audits[-1]["action"] == "agent.git.push"


def test_kai_git_scope_is_accepted(git_env):
    tok, agent_id = _seed(scope="kai_git")
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 200


def test_upstream_auth_failure_is_not_forwarded_verbatim(git_env):
    """A 401 from GitHub must not reach git with its WWW-Authenticate — the
    sandbox has no credential to offer and must not be prompted for one."""
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    git_env.upstream.status = 401
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 502
    assert r.json()["detail"] == "git_upstream_auth_failed"
    assert "www-authenticate" not in r.headers


def test_a_cancelled_send_still_closes_the_relay_client(git_env, monkeypatch):
    """``client.send()`` cancelled (a client disconnect, a shutdown) must not
    leak the httpx client: ownership of it only transfers to the response
    once ``send()`` returns, so the ``except (httpx.HTTPError, ...)`` branch
    alone is not enough — ``asyncio.CancelledError`` is neither.

    Calls ``relay_git`` directly (not through the ASGI stack): Starlette's
    ``BaseHTTPMiddleware`` does not propagate a bare ``CancelledError``
    predictably (it turns into ``RuntimeError("No response returned.")`` a
    few frames up), which would make this test about middleware behaviour
    instead of the client-ownership bug it exists to catch.
    """
    closed: list[httpx.AsyncClient] = []
    orig_aclose = httpx.AsyncClient.aclose

    async def _spy_aclose(self):
        closed.append(self)
        return await orig_aclose(self)

    monkeypatch.setattr(httpx.AsyncClient, "aclose", _spy_aclose)

    class _CancellingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            raise asyncio.CancelledError()

    monkeypatch.setattr(broker_git, "_UPSTREAM_TRANSPORT", _CancellingTransport())

    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    row = ticket_repo().resolve(tok)

    class _FakeRequest:
        method = "GET"
        headers: dict = {}
        query_params = {"service": "git-upload-pack"}

    async def _run():
        await broker_git.relay_git("github.com", "acme", "app", "info/refs", _FakeRequest(), row)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(_run())

    assert len(closed) == 1
    assert closed[0]._transport is broker_git._UPSTREAM_TRANSPORT


# ── refusals ────────────────────────────────────────────────────────────────


def test_scope_mismatch_is_401(git_env):
    tok, agent_id = _seed(scope="main")
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 401
    assert r.json()["detail"] == "ticket_scope_mismatch"
    assert git_env.upstream.requests == []


def test_missing_ticket_is_401(git_env):
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", "nope")
    assert r.status_code == 401


def test_agentless_session_is_credential_missing(git_env):
    tok, _ = _seed(agent=False)
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 403
    assert r.json()["detail"] == "git_credential_missing"


def test_agent_without_a_git_credential_is_refused(git_env):
    tok, _ = _seed()
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 403
    assert r.json()["detail"] == "git_credential_missing"
    assert git_env.upstream.requests == []


def test_deleted_agent_is_refused(git_env):
    tok, agent_id = _seed(deleted=True)
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 403
    assert git_env.upstream.requests == []


@pytest.mark.parametrize("repo", ["acme/other", "evil/app"])
def test_repo_outside_allowed_repos_is_refused(git_env, repo):
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    r = _call(git_env.app, "GET", f"/api/broker/git/github.com/{repo}/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 403
    assert r.json()["detail"] == "git_repo_not_allowed"
    assert git_env.upstream.requests == []
    assert git_env.audits[-1]["result"] == "denied"


def test_co_session_is_refused(git_env, monkeypatch):
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    real = broker_git.chat_session_repo

    class _Repo:
        def get_session(self, sid):
            s = real().get_session(sid)
            return SimpleNamespace(**{**vars(s), "is_co_session": True}) if s else None

    monkeypatch.setattr(broker_git, "chat_session_repo", lambda: _Repo())
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 403
    assert r.json()["detail"] == "git_not_available_to_co_session"


@pytest.mark.parametrize(
    "url",
    [
        "/api/broker/git/gitlab.com/acme/app/info/refs?service=git-upload-pack",
        "/api/broker/git/github.com/acme/app/objects/info/packs",
        "/api/broker/git/github.com/acme/app/info/refs?service=git-evil",
        "/api/broker/git/github.com/acme/app/info/refs",
        "/api/broker/git/github.com/-acme/app/info/refs?service=git-upload-pack",
        "/api/broker/git/github.com/acme/../info/refs?service=git-upload-pack",
        "/api/broker/git/github.com/acme/..git/info/refs?service=git-upload-pack",
        "/api/broker/git/github.com/ac%2Fme/app/info/refs?service=git-upload-pack",
    ],
)
def test_malformed_targets_never_reach_upstream(git_env, url):
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/*"])
    r = _call(git_env.app, "GET", url, tok)
    assert r.status_code in (400, 404), (url, r.status_code, r.text)
    assert git_env.upstream.requests == []


def test_wrong_method_for_path_is_405(git_env):
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    r = _call(git_env.app, "POST", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 405
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/git-upload-pack", tok)
    assert r.status_code == 405
    assert git_env.upstream.requests == []


def test_oversized_body_is_413(git_env, monkeypatch):
    monkeypatch.setattr(broker_git, "MAX_GIT_REQUEST_BYTES", 16)
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    r = _call(
        git_env.app,
        "POST",
        "/api/broker/git/github.com/acme/app/git-receive-pack",
        tok,
        content=b"x" * 64,
        headers={"Content-Type": "application/x-git-receive-pack-request"},
    )
    assert r.status_code == 413
    assert r.json()["detail"] == "git_request_too_large"
    assert git_env.upstream.requests == []


def test_oversized_chunked_body_is_413(git_env, monkeypatch):
    """No Content-Length (git's chunked push): the cap is enforced while the
    body streams, not only from the header."""
    monkeypatch.setattr(broker_git, "MAX_GIT_REQUEST_BYTES", 16)
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])

    async def _gen():
        for _ in range(8):
            yield b"x" * 8

    r = _call(
        git_env.app,
        "POST",
        "/api/broker/git/github.com/acme/app/git-receive-pack",
        tok,
        content=_gen(),
        headers={"Content-Type": "application/x-git-receive-pack-request"},
    )
    assert r.status_code == 413


# ── static contract ─────────────────────────────────────────────────────────


def test_git_hosts_are_a_subset_of_credential_hosts():
    from src.agent_credentials import GIT_CREDENTIAL_HOSTS

    assert set(broker_git.GIT_HOSTS) <= GIT_CREDENTIAL_HOSTS
    assert broker_git.GIT_HOSTS["github.com"] == "https://github.com"


def test_repo_allowed_matching():
    from src.agent_credentials import repo_allowed

    assert repo_allowed(["acme/app"], "acme", "app")
    assert repo_allowed(["Acme/App"], "acme", "APP")
    assert repo_allowed(["acme/*"], "acme", "anything")
    assert not repo_allowed(["acme/*"], "other", "app")
    assert not repo_allowed(["acme/app"], "acme", "app2")
    assert not repo_allowed([], "acme", "app")
    assert not repo_allowed(None, "acme", "app")


# ── repository aliases ──────────────────────────────────────────────────────
#
# GitHub resolves a repository case-insensitively and renamed repositories by
# redirect. The allowlist is compared case-insensitively, a `.git` suffix is
# stripped exactly once, and no redirect is ever followed — so no alternate
# spelling can reach a repository the allowlist does not name.


@pytest.mark.parametrize("spelling", ["ACME/App", "acme/APP.git", "Acme/app"])
def test_a_case_variant_of_an_allowed_repo_is_the_same_repo(git_env, spelling):
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    r = _call(git_env.app, "GET", f"/api/broker/git/github.com/{spelling}/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("spelling", ["acme/app.git.git", "acme/app-", "acme/app.", "acme/app_"])
def test_a_suffixed_alias_is_not_the_allowed_repo(git_env, spelling):
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    r = _call(git_env.app, "GET", f"/api/broker/git/github.com/{spelling}/info/refs?service=git-upload-pack", tok)
    assert r.status_code in (400, 403), r.text
    assert git_env.upstream.requests == []


def test_a_rename_redirect_is_refused_not_followed(git_env):
    """An allowed old name GitHub redirects to a renamed repository must not
    carry the credential to the redirect target."""
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"])
    git_env.upstream.status = 301
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 502
    assert r.json()["detail"] == "git_upstream_redirect"
    assert len(git_env.upstream.requests) == 1


@pytest.fixture(scope="module")
def app_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return SimpleNamespace(pem=pem, public=key.public_key())


def _app_switch(monkeypatch, on):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name == "agent_git_github_app" else real(name))


def test_github_app_credential_mints_a_scoped_token_once(git_env, app_key, monkeypatch):
    _app_switch(monkeypatch, True)
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/*"], secret=app_key.pem, github_app=APP)
    url = "/api/broker/git/github.com/acme/app.git/info/refs?service=git-receive-pack"
    assert _call(git_env.app, "GET", url, tok).status_code == 200
    assert _call(git_env.app, "GET", url, tok).status_code == 200

    assert len(git_env.upstream.token_requests) == 1
    minted = git_env.upstream.token_requests[0]
    assert minted["url"] == "https://api.github.com/app/installations/789/access_tokens"
    assert minted["json"] == {"repositories": ["app"], "permissions": {"contents": "write"}}
    claims = jwt.decode(
        minted["headers"]["authorization"].removeprefix("Bearer "), app_key.public, algorithms=["RS256"]
    )
    assert claims["iss"] == "123456"
    assert claims["exp"] - time.time() <= 600
    expected = "Basic " + base64.b64encode(f"x-access-token:{APP_TOKEN}".encode()).decode()
    assert [r["headers"]["authorization"] for r in git_env.upstream.requests] == [expected, expected]
    assert git_env.audits[-1]["params"]["auth"] == "github_app"
    assert "PRIVATE KEY" not in repr(git_env.audits)


def test_github_app_credential_is_refused_while_the_switch_is_off(git_env, app_key, monkeypatch):
    _app_switch(monkeypatch, False)
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"], secret=app_key.pem, github_app=APP)
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 403
    assert r.json()["detail"] == "git_github_app_disabled"
    assert git_env.upstream.token_requests == []
    assert git_env.upstream.requests == []


@pytest.mark.parametrize(
    ("status", "detail"),
    [(401, "git_app_auth_failed"), (404, "git_app_not_installed"), (422, "git_app_repo_not_installed")],
)
def test_a_refused_installation_token_is_a_502_without_reaching_git(git_env, app_key, monkeypatch, status, detail):
    _app_switch(monkeypatch, True)
    tok, agent_id = _seed()
    git_env.vault.put(agent_id, "github.com", ["acme/app"], secret=app_key.pem, github_app=APP)
    git_env.upstream.token_status = status
    r = _call(git_env.app, "GET", "/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack", tok)
    assert r.status_code == 502
    assert r.json()["detail"] == detail
    assert git_env.upstream.requests == []
    assert git_env.audits[-1]["result"] == "error"
