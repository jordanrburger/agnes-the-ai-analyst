"""Git broker for agents — ``/api/broker/git/{host}/{owner}/{repo}/{path}``.

§D of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
A chat sandbox (native runner via its loopback relay's ``/git`` prefix, or the
embedded kai engine via ``HOST_BROKER_GIT_URL``) reaches a git host over
smart-HTTP through this route, carrying only a broker ticket. The agent's own
``git`` credential (``agent_credentials``, kind ``git``, ref = host alias) is
attached here, server-side, and never crosses into the sandbox.

Contract:

- **Hosts are a constant** (:data:`GIT_HOSTS`): a new upstream is a code
  change, never config — each entry is somewhere this route dials with a
  secret attached.
- **Three paths only**: ``info/refs`` (GET, ``service=git-upload-pack`` or
  ``git-receive-pack``), ``git-upload-pack`` (POST), ``git-receive-pack``
  (POST). The dumb protocol, LFS and the REST API are not reachable.
- **``.git`` is optional** on the repository segment: the kai engine's
  ``insteadOf`` rewrite turns ``https://github.com/o/r`` into
  ``…/github.com/o/r/info/refs``. Upstream always gets ``o/r.git``.
- **Identity**: the ticket's chat session must run a LIVE agent that holds a
  ``git/<host>`` credential whose ``allowed_repos`` covers ``owner/repo``.
- **Streamed both ways**, bounded by :data:`MAX_GIT_REQUEST_BYTES` on the way
  up (``413``). No redirects are followed; a 3xx or an upstream auth failure
  is a ``502`` rather than something the git client would try to act on.
- **Headers**: only ``Content-Type``, ``Accept``, ``Git-Protocol`` and
  ``Content-Encoding`` go upstream (plus a fixed ``User-Agent``); only
  ``Content-Type`` and ``Cache-Control`` come back.

The token is only ever in the ``Authorization`` header of the outbound
request — never logged, never in a URL, never in an audit row.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from src import github_app
from src.agent_credentials import BINDING_GIT, GITHUB_APP_CONFIG_KEY, repo_allowed
from src.audit_helpers import log_safe
from src.source_access.outside_text import session_id_is_outside_text
from src.repositories import chat_session_repo

logger = logging.getLogger(__name__)

#: Git host alias → upstream origin. Every key must also be in
#: ``src.agent_credentials.GIT_CREDENTIAL_HOSTS`` (a credential can only be
#: bound to a host this route can reach, and vice versa).
GIT_HOSTS: dict[str, str] = {"github.com": "https://github.com"}

#: Request-body cap. A push of a large history is legitimate; an unbounded one
#: is a way to hold a worker and a socket open forever.
MAX_GIT_REQUEST_BYTES = 512 * 1024 * 1024

#: Git operations run long (a large clone streams for minutes) — the read and
#: write timeouts are per-chunk inactivity bounds, not totals.
_GIT_TIMEOUT = httpx.Timeout(connect=15.0, read=300.0, write=300.0, pool=15.0)

#: Test seam: a transport for the outbound client (``httpx.MockTransport`` in
#: tests). ``None`` in production — httpx's default HTTPS transport.
_UPSTREAM_TRANSPORT: httpx.AsyncBaseTransport | None = None

_USER_AGENT = "agnes-git-broker"

_APP_TOKEN_REFRESH_MARGIN_SECONDS = 300
_APP_TOKEN_PERMISSIONS = {"contents": "write"}

_app_tokens: dict[tuple[str, int, str, str], tuple[str, float]] = {}

_FORWARDED_REQUEST_HEADERS = ("content-type", "accept", "git-protocol", "content-encoding")
_FORWARDED_RESPONSE_HEADERS = ("content-type", "cache-control")

#: GitHub's own owner grammar: alphanumeric or single hyphens, ≤ 39 chars,
#: not starting with a hyphen.
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
#: Repository names: letters, digits, ``.``, ``_``, ``-`` (``.``/``..`` refused
#: separately).
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")

_UPLOAD_PACK = "git-upload-pack"
_RECEIVE_PACK = "git-receive-pack"
_SERVICES = frozenset({_UPLOAD_PACK, _RECEIVE_PACK})

_ACTION_FOR_SERVICE = {_UPLOAD_PACK: "agent.git.fetch", _RECEIVE_PACK: "agent.git.push"}


class _BodyTooLarge(Exception):
    """Raised from inside the streamed request body once it passes the cap."""


class _GitDenied(HTTPException):
    """A 403 decided after the ticket's agent resolved — carries who it was."""

    def __init__(self, detail: str, *, agent_id: str, caller_user_id: str | None) -> None:
        super().__init__(status_code=403, detail=detail)
        self.agent_id = agent_id
        self.caller_user_id = caller_user_id


@dataclass(frozen=True)
class _GitAccess:
    agent_id: str
    caller_user_id: str | None
    secret: str
    github_app: dict[str, Any] | None = None
    version: str = ""


def _parse_target(host: str, owner: str, repo: str, path: str, method: str, service: str | None) -> tuple[str, str]:
    """Validate the request shape; return ``(repo_name_without_.git, service)``.

    Every refusal here happens before any credential is read.
    """
    if host not in GIT_HOSTS:
        raise HTTPException(status_code=404, detail="git_host_not_supported")
    name = repo.removesuffix(".git")
    if not _OWNER_RE.match(owner) or not _REPO_RE.match(name) or name in (".", ".."):
        raise HTTPException(status_code=400, detail="git_repo_invalid")
    if path == "info/refs":
        if method != "GET":
            raise HTTPException(status_code=405, detail="git_method_not_allowed")
        if service not in _SERVICES:
            raise HTTPException(status_code=400, detail="git_service_invalid")
        return name, str(service)
    if path in _SERVICES:
        if method != "POST":
            raise HTTPException(status_code=405, detail="git_method_not_allowed")
        return name, path
    raise HTTPException(status_code=404, detail="git_path_not_supported")


def _resolve_git_access(row: dict[str, Any], host: str, owner: str, repo: str) -> _GitAccess:
    """Ticket → session → live agent → its ``git/<host>`` credential.

    Synchronous (repository reads) — the route runs it via
    ``asyncio.to_thread``. Raises ``HTTPException`` for every refusal; one
    made after the agent resolved is a :class:`_GitDenied` carrying who, for
    the audit row.
    """
    from app.api.broker import _agent_and_caller_for_ticket
    from src.repositories import RequiresPostgresBackend, agent_credentials_repo

    session_id = row.get("session_id")
    session = chat_session_repo().get_session(session_id) if session_id else None
    if session is None:
        raise HTTPException(status_code=401, detail="ticket_session_not_found")
    agent_row, caller_user_id = _agent_and_caller_for_ticket(row, session)
    if agent_row is None or agent_row.get("deleted_at") is not None:
        raise HTTPException(status_code=403, detail="git_credential_missing")
    agent_id = str(agent_row["id"])
    try:
        meta = agent_credentials_repo().get(agent_id, BINDING_GIT, host)
        secret = agent_credentials_repo().get_secret(agent_id, BINDING_GIT, host) if meta else None
    except RequiresPostgresBackend:
        meta, secret = None, None
    if meta is None or not secret:
        raise _GitDenied("git_credential_missing", agent_id=agent_id, caller_user_id=caller_user_id)
    config = meta.get("config") or {}
    if not repo_allowed(config.get("allowed_repos"), owner, repo):
        raise _GitDenied("git_repo_not_allowed", agent_id=agent_id, caller_user_id=caller_user_id)
    github_app = config.get(GITHUB_APP_CONFIG_KEY)
    if github_app is not None:
        from app.switches import switch_value

        if not switch_value("agent_git_github_app"):
            raise _GitDenied("git_github_app_disabled", agent_id=agent_id, caller_user_id=caller_user_id)
    return _GitAccess(
        agent_id=agent_id,
        caller_user_id=caller_user_id,
        secret=secret,
        github_app=github_app,
        version=str(meta.get("updated_at") or ""),
    )


async def _installation_token(access: _GitAccess, name: str) -> str:
    app = access.github_app or {}
    installation_id = int(app["installation_id"])
    key = (access.agent_id, installation_id, name.lower(), access.version)
    now = time.time()
    cached = _app_tokens.get(key)
    if cached is not None and cached[1] - now > _APP_TOKEN_REFRESH_MARGIN_SECONDS:
        return cached[0]
    token, expires = await github_app.installation_token(
        str(app["app_id"]), access.secret, installation_id, name, _APP_TOKEN_PERMISSIONS
    )
    for stale in [k for k, (_, exp) in _app_tokens.items() if exp <= now]:
        _app_tokens.pop(stale, None)
    _app_tokens[key] = (token, expires)
    return token


def _audit(action: str, *, user_id: str | None, agent_id: str | None, host: str, repo: str, **extra: Any) -> None:
    params: dict[str, Any] = {"agent_id": agent_id, "host": host, "repo": repo}
    result = extra.pop("result", "success")
    params.update(extra)
    log_safe(
        user_id=user_id,
        action=action,
        resource=f"{host}/{repo}",
        params=params,
        result=result,
        client_kind="broker",
    )


async def _limited_body(request: Request) -> AsyncIterator[bytes]:
    """The inbound body as a stream, refusing past :data:`MAX_GIT_REQUEST_BYTES`."""
    seen = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        seen += len(chunk)
        if seen > MAX_GIT_REQUEST_BYTES:
            raise _BodyTooLarge()
        yield chunk


def _is_too_large(exc: BaseException) -> bool:
    cur: BaseException | None = exc
    for _ in range(5):
        if cur is None:
            return False
        if isinstance(cur, _BodyTooLarge):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _too_large() -> JSONResponse:
    return JSONResponse(status_code=413, content={"detail": "git_request_too_large"})


async def relay_git(host: str, owner: str, repo: str, path: str, request: Request, row: dict[str, Any]) -> Response:
    """Relay one git smart-HTTP call to ``host`` with the agent's credential."""
    from app.api.broker import _require_scope

    _require_scope(row, "git", "kai_git")
    name, service = _parse_target(host, owner, repo, path, request.method, request.query_params.get("service"))
    action = _ACTION_FOR_SERVICE[service]
    repo_full = f"{owner}/{name}"
    if service == _RECEIVE_PACK and await asyncio.to_thread(session_id_is_outside_text, row.get("session_id")):
        await asyncio.to_thread(
            _audit,
            action,
            user_id=None,
            agent_id=None,
            host=host,
            repo=repo_full,
            result="denied",
            reason="outside_text_run",
        )
        raise HTTPException(status_code=403, detail="outside_text_run")

    try:
        access = await asyncio.to_thread(_resolve_git_access, row, host, owner, name)
    except HTTPException as exc:
        if exc.status_code == 403:
            await asyncio.to_thread(
                _audit,
                action,
                user_id=exc.caller_user_id if isinstance(exc, _GitDenied) else None,
                agent_id=exc.agent_id if isinstance(exc, _GitDenied) else None,
                host=host,
                repo=repo_full,
                result="denied",
                reason=exc.detail,
            )
        raise

    declared = request.headers.get("content-length")
    if declared:
        try:
            if int(declared) > MAX_GIT_REQUEST_BYTES:
                return _too_large()
        except ValueError as err:
            raise HTTPException(status_code=400, detail="invalid_content_length") from err

    auth_extra: dict[str, Any] = {}
    token = access.secret
    if access.github_app is not None:
        auth_extra = {"auth": "github_app"}
        try:
            token = await _installation_token(access, name)
        except github_app.GitHubAppError as exc:
            logger.warning("git broker: GitHub App token for agent %s failed (%s)", access.agent_id, exc.code)
            await asyncio.to_thread(
                _audit,
                action,
                user_id=access.caller_user_id,
                agent_id=access.agent_id,
                host=host,
                repo=repo_full,
                result="error",
                status=502,
                reason=f"git_app_{exc.code}",
                **auth_extra,
            )
            return JSONResponse(status_code=502, content={"detail": f"git_app_{exc.code}"})

    headers = {"User-Agent": _USER_AGENT}
    for name_ in _FORWARDED_REQUEST_HEADERS:
        value = request.headers.get(name_)
        if value:
            headers[name_.title()] = value
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    headers["Authorization"] = f"Basic {basic}"

    url = f"{GIT_HOSTS[host]}/{owner}/{name}.git/{path}"
    params = {"service": service} if path == "info/refs" else None

    client = httpx.AsyncClient(
        transport=_UPSTREAM_TRANSPORT,
        timeout=_GIT_TIMEOUT,
        follow_redirects=False,
        trust_env=False,
    )
    try:
        req = client.build_request(
            request.method,
            url,
            params=params,
            headers=headers,
            content=_limited_body(request) if request.method == "POST" else None,
        )
        upstream = await client.send(req, stream=True)
    except (httpx.HTTPError, _BodyTooLarge, OSError) as exc:
        await client.aclose()
        if _is_too_large(exc):
            return _too_large()
        logger.warning("git broker: upstream %s unreachable (%s)", host, type(exc).__name__)
        await asyncio.to_thread(
            _audit,
            action,
            user_id=access.caller_user_id,
            agent_id=access.agent_id,
            host=host,
            repo=repo_full,
            result="error",
            status=502,
            **auth_extra,
        )
        raise HTTPException(status_code=502, detail="git_upstream_unreachable") from exc
    except BaseException:
        # Ownership of `client` only transfers to the response/`_close` below
        # once `send()` returns — an `asyncio.CancelledError` from a client
        # disconnect or a shutdown DURING `send()` is neither an `httpx.
        # HTTPError` nor an `OSError`, so it would otherwise skip the close
        # above and leak the connection pool. Close on ANY exception here,
        # then re-raise unchanged — cancellation in particular must keep
        # propagating, never be swallowed.
        await client.aclose()
        raise

    await asyncio.to_thread(
        _audit,
        action,
        user_id=access.caller_user_id,
        agent_id=access.agent_id,
        host=host,
        repo=repo_full,
        status=upstream.status_code,
        **auth_extra,
        **({} if upstream.status_code < 400 else {"result": "error"}),
    )

    async def _close() -> None:
        await upstream.aclose()
        await client.aclose()

    if upstream.status_code in (401, 407) or 300 <= upstream.status_code < 400:
        # Never hand git a WWW-Authenticate or a Location: the sandbox has no
        # credential to offer, and a redirect is not ours to follow.
        await _close()
        detail = "git_upstream_auth_failed" if upstream.status_code in (401, 407) else "git_upstream_redirect"
        return JSONResponse(status_code=502, content={"detail": detail})

    out_headers = {k: upstream.headers[k] for k in _FORWARDED_RESPONSE_HEADERS if k in upstream.headers}

    async def _body() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await _close()

    return StreamingResponse(
        _body(),
        status_code=upstream.status_code,
        headers=out_headers,
        background=BackgroundTask(_close),
    )


def build_router(require_ticket: Callable[..., dict[str, Any]]) -> APIRouter:
    """The ``/git`` sub-router, gated by ``require_ticket``.

    ``app.api.broker`` calls this at the end of its own import with its
    ``require_broker_ticket`` and includes the result, so the routes land
    under ``/api/broker`` and carry the SAME dependency object every other
    broker route does (``tests/test_route_auth_guard.py`` recognizes it by
    identity). Passing it in rather than importing it keeps this module free
    of a module-level import back into ``app.api.broker``, which would be
    circular whichever of the two is imported first.
    """
    router = APIRouter(prefix="/git")

    async def git_broker(
        host: str,
        owner: str,
        repo: str,
        path: str,
        request: Request,
        row: dict[str, Any] = Depends(require_ticket),
    ) -> Response:
        """Relay one git smart-HTTP call with the session agent's credential."""
        return await relay_git(host, owner, repo, path, request, row)

    # One route per verb so each gets its own operation_id (same reason as
    # `broker_data_apps_git_get`/`_post`).
    for method in ("GET", "POST"):
        router.add_api_route(
            "/{host}/{owner}/{repo}/{path:path}",
            git_broker,
            methods=[method],
            operation_id=f"broker_git_{method.lower()}",
            # Git smart-HTTP, not JSON: without this FastAPI's default
            # response class advertises `application/json` on the success
            # response, which the body never is (a pack stream or a refs
            # advertisement) — same fix as `kai_workspace`'s tarball route.
            response_class=StreamingResponse,
            responses={
                200: {
                    "description": "git smart-HTTP response, streamed from the upstream host",
                    "content": {
                        "application/x-git-upload-pack-advertisement": {},
                        "application/x-git-receive-pack-advertisement": {},
                        "application/x-git-upload-pack-result": {},
                        "application/x-git-receive-pack-result": {},
                    },
                },
            },
        )
    return router
