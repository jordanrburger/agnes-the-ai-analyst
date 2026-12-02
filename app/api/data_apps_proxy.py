"""Auth-gated ingress proxy for hosted data apps (Task 8 of the v96 plan).

Composes the ``data_apps`` registry (``src/repositories/data_apps.py``),
the runner sidecar client (``src/data_apps/runner_client.py``), the
control-plane's RBAC predicate and shared deploy pipeline
(``app/api/data_apps.py``), and cross-process coordination
(``app/coordination``) into the public-facing surface end users actually
hit: ``https://<host>/apps/<slug>/...`` (or, in subdomain mode,
``https://<slug>.<subdomain_base>/...`` rewritten by
``app/data_apps_subdomain.py`` before it ever reaches routing).

Routes:

  - ``GET /apps/{slug}``                — redirect to the trailing-slash form
  - ``* /apps/{slug}/{path:path}``      — the proxy/wake/holding-page handler
  - ``WEBSOCKET /apps/{slug}/{path:path}`` — WS bridge to the app container

Per-request flow for the HTTP handler, after resolving the ``data_apps``
row and checking RBAC (``_can_view`` — owner, Admin, or a group grant):

  1. ``_touch`` — debounced ``last_request_at`` bump (coordination KV,
     30s TTL) so a bursty session doesn't hammer the registry with writes.
  2. Branch on ``row["state"]``:

     - ``running``    — stream-proxy to ``http://agnes-dataapp-<slug>:8888/<path>``.
       A connect failure here means the container is gone despite the
       registry believing it's up — flip to ``error`` and 502, rather than
       silently retrying or hanging.
     - ``sleeping``    — fire :func:`_trigger_wake` (idempotent via a
       coordination lease) and answer with the holding page / 503 JSON.
     - ``deploying``   — already waking (this request or a concurrent one
       already holds the wake lease) — same holding page, no second trigger.
     - ``stopped``/``created`` — a stopped app is an operator decision, not
       something a random inbound request should resurrect: 409, no wake.
     - ``error``       — 409 surfacing ``state_detail``.

Wake completion is NOT polled by this module — ``GET
/api/data-apps/{slug}/readiness`` (``app/api/data_apps.py``) flips
``deploying`` -> ``running`` itself once the runner reports ``ready``; the
holding page's own JS polls that endpoint. Two places document this same
fact on purpose (this module's docstring and the readiness endpoint's) so
neither can be edited without a reader noticing the other half of the
contract.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import (
    _PREVIEW_COOKIE_NAME,
    REACHABLE_STATES,
    OwnerNotFoundError,
    ServiceAccountUnavailableError,
    _can_view,
    _feature_gate,
    credential_due,
    get_data_app_readiness,
    preview_cookie_name,
    recorded_deployment,
    redeploy_current,
    release_op_lease,
    rotation_eligible,
    same_origin_serving_allowed,
    settle_readiness,
    try_acquire_op_lease,
)
from app.auth.data_app_viewer import (
    VIEWER_HEADER_PREFIX,
    build_screenshot_viewer_headers,
    build_viewer_headers,
    viewer_credential_claims,
    viewer_via,
)
from app.auth.dependencies import _get_db, get_current_user, request_credential_token
from app.auth.jwt import verify_token
from app.auth.pat_resolver import DATA_APP_PREVIEW_SCOPE_PREFIX, resolve_token_to_user
from app.auth.public_url import cookie_secure
from app.auth.rate_limit import limiter as _rate_limiter
from app.auth.session_binding import request_chat_session_id
from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from app.middleware.request_id import preserve_error_body
from app.render import app_screenshot_grants
from app.render.app_screenshot_grants import AppShotPass
from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL
from src.data_apps import alerts as app_alerts
from src.data_apps import files, files_service, files_store, usage
from src.data_apps.runner_client import RunnerClient, RunnerError, RunnerUnavailable, comes_back_on_wake
from src.repositories import data_apps_repo
from src.source_access.refusals import SourceAccessRefusal

logger = logging.getLogger(__name__)

router = APIRouter(tags=["data-apps-proxy"])


@router.get("/api/data-apps-tls-check", include_in_schema=False)
@_rate_limiter.limit("120/minute")
async def tls_check(request: Request, domain: str = Query(...)):
    """Caddy's on-demand-TLS gate: may this hostname have a certificate?

    Note the path: ``/api/data-apps-tls-check``, NOT ``/api/data-apps/…``.
    The CRUD router owns the ``/api/data-apps`` prefix and is registered first,
    so ``/api/data-apps/tls-check`` is swallowed by its ``GET /{slug}`` detail
    route and answers 401 to Caddy — which reads as "cancel issuance". Reserving
    the slug instead (the ``detail`` / ``git`` pattern) would work, but growing
    ``RESERVED_SLUGS`` is its own footgun: an app already named ``tls-check``
    would break, exactly as an app named ``git`` once did. A sibling path
    cannot collide by construction. Do not "tidy" this into the prefix.

    Contract is Caddy's (`on_demand_tls { ask <url> }`): it sends
    ``GET <url>?domain=<name>``, treats **any 2xx as permission to issue** and
    anything else as "cancel issuance". Serving one certificate per app instead
    of a single wildcard is what keeps the deployment off DNS-01 — and off the
    DNS-zone credential that would otherwise have to sit on the very host that
    runs user-authored app code.

    This endpoint is therefore the ONLY thing standing between a stranger and
    an ACME flood: Caddy's own docs steer operators here rather than to the
    `interval`/`burst` knobs. So it answers 2xx for exactly one shape — a
    registered, non-hidden app slug directly under the configured
    ``subdomain_base`` — and 404 for everything else, the bare base and
    multi-label names included (the latter mirrors
    ``DataAppSubdomainMiddleware``'s ``"." not in slug`` rule: a name this
    deployment cannot route must not get a certificate either).

    **Unauthenticated by necessity** — Caddy sends a plain GET and cannot carry
    a credential. That leaks nothing new: ``proxy_app`` resolves
    ``_get_row_or_404`` BEFORE authenticating, so a stranger can already tell a
    real slug (401) from a made-up one (404) on the proxy itself.

    The rate limit is deliberately generous. Certificate issuance is rare, so a
    legitimate deployment never approaches it, while it still caps the DB churn
    an unauthenticated caller can drive. Exhausting the bucket degrades softly:
    Caddy is refused and retries later, rather than anything being served wrong.
    """
    from app.instance_config import get_data_apps_config

    cfg = get_data_apps_config()
    if not cfg.get("enabled"):
        raise HTTPException(status_code=404, detail="not_issuable")
    base = (cfg.get("subdomain_base") or "").strip().strip(".").lower()
    if not base:
        raise HTTPException(status_code=404, detail="not_issuable")

    # Normalize the way DNS does: case-insensitive, trailing root dot optional.
    host = (domain or "").strip().rstrip(".").lower()
    suffix = "." + base
    if not host.endswith(suffix):
        raise HTTPException(status_code=404, detail="not_issuable")
    slug = host[: -len(suffix)]
    if not slug or "." in slug:
        raise HTTPException(status_code=404, detail="not_issuable")

    row = data_apps_repo().get_by_slug(slug)
    if not row or row.get("state") == "linked_hidden":
        raise HTTPException(status_code=404, detail="not_issuable")
    return {"ok": True, "domain": host}


# Hop-by-hop headers (RFC 7230 §6.1) plus `host` — stripped in BOTH
# directions. `host` specifically must not ride through to the upstream
# (it would carry the caller's original Host, not `agnes-dataapp-<slug>`)
# nor back to the caller (httpx's own request to the upstream sets its own).
_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
}

# Caller credentials — REQUEST-direction only, never forwarded to the data
# app's own container. `Authorization` carries the caller's Agnes session/PAT
# (meant to authenticate to Agnes, not to the data app) and `Cookie` carries
# the `access_token` session cookie (same reasoning, plus it may now carry
# `Domain=.<parent>` in subdomain mode — see `session_cookie_domain()` — so
# it would otherwise ride straight into a container we don't control).
_CREDENTIAL_HEADERS = {"authorization", "cookie", "x-storageapi-token"}

_AGNES_COOKIE_NAMES = frozenset({"access_token", "web_csrf"})
_AGNES_MAIN_HOST_COOKIE_NAMES = _AGNES_COOKIE_NAMES | {"session"}
_AGNES_COOKIE_PREFIXES = ("agnes_", "adp_preview", "__host-adp_preview", "__host-agnes_")
_MAX_COOKIE_ATTRIBUTE_BYTES = 1024
_MAIN_HOST_DROPPED_RESPONSE_HEADERS = frozenset(
    {
        "service-worker-allowed",
        "strict-transport-security",
        "nel",
        "report-to",
        "reporting-endpoints",
        "set-login",
        "alt-svc",
        "accept-ch",
        "critical-ch",
        "origin-agent-cluster",
        "sec-session-registration",
        "secure-session-registration",
    }
)


def _is_agnes_cookie(name: str, *, main_host: bool) -> bool:
    name = name.strip().lower()
    names = _AGNES_MAIN_HOST_COOKIE_NAMES if main_host else _AGNES_COOKIE_NAMES
    return name in names or name.startswith(_AGNES_COOKIE_PREFIXES)


def _cookie_leaves_app_host(
    set_cookie: str, host: str, app_path: str | None = None, default_path_in_app: bool = True
) -> bool:
    pair, *attributes = set_cookie.split(";")
    name = pair.strip().lstrip("=").strip().split("=", 1)[0]
    if _is_agnes_cookie(name, main_host=app_path is not None):
        return True
    explicit_path = False
    for attribute in attributes:
        key, _, value = attribute.partition("=")
        key = key.strip(" \t").lower()
        domain = value.strip().lstrip(".").lower()
        if key == "domain" and domain and (app_path is not None or domain != host):
            return True
        path = value.strip(" \t")
        if app_path is not None and key == "path":
            if path.startswith("/") and path != app_path and not path.startswith(f"{app_path}/"):
                return True
            explicit_path = path.startswith("/") and len(path.encode()) <= _MAX_COOKIE_ATTRIBUTE_BYTES
    return app_path is not None and not explicit_path and not default_path_in_app


# Every inbound header in the `x-agnes-viewer*` family is stripped too, by
# lowercase PREFIX (`VIEWER_HEADER_PREFIX`), before the proxy adds its own
# `X-Agnes-Viewer` / `X-Agnes-Viewer-Token` (`app/auth/data_app_viewer.py`).
# A plain dict → httpx would otherwise emit BOTH the caller's forged copy and
# ours; stripping first is what makes the header the app receives ours alone.

_TOUCH_DEBOUNCE_TTL_S = 30

# Strong references to in-flight background wake tasks. asyncio only holds a
# WEAK reference to a task created via `asyncio.create_task` and not stored
# anywhere else — without this, the task object can be garbage-collected
# mid-flight (a well-known asyncio footgun: https://docs.python.org/3/library/asyncio-task.html#asyncio.create_task
# "Important: Save a reference to the result..."), silently killing the
# redeploy before it ever calls `set_state`. Cleared via the task's own
# done-callback once it finishes, so this never grows unbounded.
_WAKE_TASKS: set[asyncio.Task] = set()


def _runner() -> RunnerClient:
    """Module-level indirection — the seam ``fake_runner``/``dead_runner``
    test fixtures monkeypatch. A SEPARATE seam from
    ``app.api.data_apps._runner`` (that one backs ``redeploy_current``'s
    ``up()`` call) — this one backs the direct ``resume()``/``status()``
    calls this module makes itself. Tests that need both call sites
    observed patch both module-level symbols to the same stub instance.
    """
    return RunnerClient()


def _upstream_client() -> httpx.AsyncClient:
    """Test seam: monkeypatch this to point at an
    ``httpx.MockTransport``-backed client instead of a real socket."""
    return httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=300, write=60, pool=5))


def _wants_json(request: Request) -> bool:
    accept = (request.headers.get("accept") or "").lower()
    return "application/json" in accept and "text/html" not in accept


def _get_row_or_404(slug: str) -> dict:
    row = data_apps_repo().get_by_slug(slug)
    if not row:
        raise HTTPException(status_code=404, detail="data_app_not_found")
    return row


def _resolve_proxy_caller(request: Request, slug: str, conn: object | None) -> tuple[dict | None, bool, dict[str, Any]]:
    """Resolve who's allowed to view ``/apps/<slug>/...``.

    A ``data-app-preview:<slug>`` scoped
    token (cookie named ``preview_cookie_name(slug)``, or ``Authorization:
    Bearer``) is tried FIRST, before the normal session-cookie/PAT chain —
    deliberately, not as a fallback: the in-chat preview iframe of a
    logged-in user carries the viewer's ``access_token`` session cookie
    ALONGSIDE the preview cookie (browsers attach both), and a
    session-first ordering resolved such a request as a plain session
    caller (``via_preview=False``), which the same-origin gate then
    refused in the default posture — breaking the exact flow the preview
    token exists for (Devin Review on this PR). Scope-pinning mirrors the
    ``data-app-git`` precedent in ``app/api/data_apps_git.py``: the
    resolved identity is trusted to VIEW THIS SLUG ONLY when the token's
    verified scope claim is exactly ``data-app-preview:<slug>``.

    A credential that is not a validly-scoped preview token for THIS slug
    grants nothing here: an expired/revoked/forged token fails
    ``verify_token``/``resolve_token_to_user``, a token minted for a
    different app fails the scope pin — either way resolution falls
    through to the normal ``get_current_user`` chain (called directly
    rather than via ``Depends`` so its 401 can be caught), never to
    treating the caller as authenticated-via-preview.

    ``via_preview=True`` tells the caller to skip the normal ``_can_view``
    RBAC check entirely: the mint-time call to
    ``POST /{slug}/preview-grant`` already required ``_can_view`` to pass,
    so a validly-scoped preview token is sufficient on its own for this
    view-only serving path (never accepted on the JSON control-plane API —
    ``resolve_token_to_user`` there defaults to rejecting the scope).
    """
    auth_header = request.headers.get("authorization")

    candidates = []
    if auth_header and auth_header.startswith("Bearer "):
        candidates.append(auth_header.removeprefix("Bearer "))
    if cookie_secure(request) or request.url.scheme == "wss":
        cookie_token = request.cookies.get(preview_cookie_name(slug, secure=True))
    else:
        cookie_token = request.cookies.get(preview_cookie_name(slug)) or request.cookies.get(_PREVIEW_COOKIE_NAME)
    if cookie_token:
        candidates.append(cookie_token)

    for token in candidates:
        # Cheap signature+scope check first: a normal PAT in the bearer slot
        # (no preview scope) skips straight past without the DB-backed
        # resolution below double-running its audit/last-used bookkeeping.
        payload = verify_token(token) or {}
        if (payload.get("scope") or "") != f"{DATA_APP_PREVIEW_SCOPE_PREFIX}{slug}":
            continue
        user, _reason = resolve_token_to_user(conn, token, request, allow_data_app_preview_scope=True)
        if user:
            return user, True, viewer_credential_claims(payload, token)

    try:
        user = get_current_user(request=request, authorization=auth_header, conn=conn)
    except HTTPException:
        return None, False, {}
    authenticated_payload = getattr(request.state, "token_payload", None) or {}
    return user, False, viewer_credential_claims(authenticated_payload, request_credential_token(request))


def _touch(app_row: dict) -> None:
    """Debounced ``last_request_at`` bump — see module docstring step 1.

    Falls back to an un-debounced direct write when the coordination
    backend is unavailable (single-process dev semantics: a missing
    coordination backend must not silently stop idle-tracking from
    working at all, just lose the debounce).
    """
    key = f"dataapp:touch:{app_row['slug']}"
    try:
        if coordination().kv_get(key) is None:
            coordination().kv_set(key, "1", ttl_s=_TOUCH_DEBOUNCE_TTL_S)
            data_apps_repo().touch_last_request(app_row["id"])
    except CoordinationUnavailable:
        data_apps_repo().touch_last_request(app_row["id"])


async def _run_wake_fn(fn, row: dict, slug: str, holder: str) -> None:
    """Run ``fn(row)`` (a blocking sync callable — ``redeploy_current`` in
    production, a test double in ``tests/test_data_apps_proxy.py``) off
    the event loop via ``run_in_threadpool``, mapping ANY failure —
    including one raised from inside the backgrounded task itself, since
    nothing else observes it — onto ``set_state(row_id, "error", detail)``
    so a wake attempt never leaves the row wedged in ``deploying`` forever.

    Releases the ``dataapp:op:{slug}`` lease (``holder``) from inside the
    threadpool worker — in a ``finally`` wrapped directly around ``fn(row)``
    — right after ``fn`` returns or raises. This mirrors the ordering the
    ``pause`` path in ``_trigger_wake`` needs for its own success-state
    write (see that function's docstring), even though ``fn``
    (``redeploy_current``) makes no such write of its own for this lease to
    precede — the wake leaves the row in ``"deploying"``; a later,
    lease-independent ``GET .../readiness`` call is what flips it to
    ``"running"``. Keeping both paths' release colocated with the call that
    does the actual work, rather than one of them living in a
    ``Task.add_done_callback`` on the *awaiting* coroutine, keeps the two
    obviously equivalent instead of relying on the reader to know that
    ``run_in_threadpool`` (AnyIO's ``to_thread.run_sync``, default
    ``abandon_on_cancel=False``) already blocks a cancelled awaiter from
    observing completion before the worker thread finishes — i.e. there is
    no cancellation-driven early-release hazard here either way.

    Shared by ``_spawn_wake``'s production background task and its test
    replacement (``tests/test_data_apps_proxy.py``'s inline-await fixture)
    so the error-handling and lease-release contract can't drift between
    the two.
    """
    repo = data_apps_repo()

    def _call() -> None:
        try:
            with recorded_deployment(row, sha=row.get("deployed_sha") or "", trigger="wake-redeploy", triggered_by=""):
                fn(row)
        finally:
            release_op_lease(slug, holder)

    try:
        await run_in_threadpool(_call)
    except ServiceAccountUnavailableError:
        await run_in_threadpool(
            lambda: app_alerts.mark_error(repo, row["id"], "service_account_unavailable", reported_by_deploy=True)
        )
    except OwnerNotFoundError:
        await run_in_threadpool(
            lambda: app_alerts.mark_error(repo, row["id"], "owner_not_found", reported_by_deploy=True)
        )
    except (RunnerUnavailable, RunnerError) as exc:
        detail = getattr(exc, "detail", None) or str(exc)
        await run_in_threadpool(lambda: app_alerts.mark_error(repo, row["id"], detail, reported_by_deploy=True))
    except Exception as exc:
        logger.exception("wake redeploy failed for data app %s", row.get("slug"))
        failure = str(exc)
        await run_in_threadpool(lambda: app_alerts.mark_error(repo, row["id"], failure, reported_by_deploy=True))


async def _spawn_wake(fn, row: dict, slug: str, holder: str) -> None:
    """Production seam: schedule ``_run_wake_fn(fn, row, slug, holder)`` as
    a background ``asyncio.Task`` and return immediately — awaiting this
    coroutine costs ~nothing (it only awaits the trivial act of scheduling
    the task, never the task itself), so the request handler's wake
    trigger doesn't block on however long ``fn`` (e.g. ``redeploy_current``'s
    container pull/start) actually takes; the holding page is what the
    caller waits on instead, polling ``/readiness`` until the background
    task's eventual ``set_state`` (success -> readiness flip, failure ->
    "error") becomes visible.

    The ``dataapp:op:{slug}`` lease (``holder``) is released by
    ``_run_wake_fn`` itself, from inside its threadpool worker, once
    ``fn`` actually finishes — never leaving it to the lease's TTL alone
    (the previous behavior) to expire: a redeploy that finishes in a few
    seconds would otherwise still block a manual stop for up to
    ``op_lease_ttl_s()`` (several minutes).

    Tests monkeypatch this module-level symbol to ``await
    _run_wake_fn(fn, row, slug, holder)`` directly instead of backgrounding
    it, so the effect (``fake_runner.up_calls``, the row's new state, the
    lease being free again, ...) is observable synchronously right after
    the request returns — see ``tests/test_data_apps_proxy.py``.
    """
    task = asyncio.create_task(_run_wake_fn(fn, row, slug, holder))
    _WAKE_TASKS.add(task)
    task.add_done_callback(_WAKE_TASKS.discard)


_REDEPLOY_ON_RESUME = frozenset({(404, "absent"), (409, "not_paused")})


async def _trigger_wake(app_row: dict) -> None:
    """Wake a sleeping app — at most one in-flight runner-mutating
    operation per app at a time, enforced by the ``dataapp:op:{slug}``
    lease shared with ``deploy_data_app``/``stop_data_app``
    (``app/api/data_apps.py``). Callers that lose the race (another
    request/replica already holds the lease — a concurrent wake, or a
    manual deploy/stop for the same app) just return — their caller
    renders the holding page regardless, and whichever operation is
    already in flight will flip the state for everyone.

    The lease is released as soon as the wake's actual work is done — never
    left to its TTL (``op_lease_ttl_s()``, several minutes) to expire on its
    own, so a stop/deploy that arrives right after a quick wake isn't stuck
    behind it.

    For the synchronous ``pause`` path below, the release happens from
    INSIDE the threadpool worker that ran ``runner.resume``, strictly
    *after* that same call's own ``set_state(..., "running")`` write.
    Releasing first would open a window where a concurrent ``stop``/
    ``deploy`` acquires the freed lease, mutates the runner and writes its
    own state, and THEN this wake's now-stale success write clobbers it
    back to ``"running"``.

    For the backgrounded ``recreate`` path, ``_spawn_wake``/``_run_wake_fn``
    release the lease the same way — from inside the threadpool worker,
    right after ``fn`` (``redeploy_current``) returns — purely to keep both
    paths structurally identical; ``redeploy_current`` itself makes no
    state write this lease needs to precede (the wake leaves the row in
    ``"deploying"``; a later, lease-independent ``GET .../readiness`` call
    flips it to ``"running"``).

    Either way, releasing only once the underlying work has actually
    returned is what prevents a second concurrent request from re-acquiring
    the lease and firing a duplicate wake, or racing a manual deploy/stop,
    while the first is still going — this isn't guarding against a
    cancellation hazard: ``run_in_threadpool`` (AnyIO's ``to_thread.run_sync``
    with its default ``abandon_on_cancel=False``) already keeps a cancelled
    awaiter from observing completion before the worker thread finishes.
    """
    slug = app_row["slug"]
    acquired, holder = try_acquire_op_lease(slug)
    if not acquired:
        return  # another request/replica already owns this app's wake, or a manual deploy/stop is in flight

    repo = data_apps_repo()
    try:
        renew_on_wake = app_row.get("sleep_mode") == "pause" and await run_in_threadpool(
            lambda: rotation_eligible(app_row) and credential_due(app_row)
        )
    except Exception:
        release_op_lease(slug, holder)
        raise
    if app_row.get("sleep_mode") == "pause" and not renew_on_wake:

        def _resume_and_release() -> bool:
            gone = False
            try:
                try:
                    _runner().resume(slug)
                except (RunnerUnavailable, RunnerError) as exc:
                    if isinstance(exc, RunnerError) and (exc.status_code, exc.detail) in _REDEPLOY_ON_RESUME:
                        fresh = repo.get(app_row["id"])
                        gone = fresh is not None and fresh["state"] == app_row["state"]
                        return gone
                    detail = getattr(exc, "detail", None) or str(exc)
                    app_alerts.mark_error(repo, app_row["id"], detail, reason_code="resume_failed")
                    return False
                repo.set_state(app_row["id"], "running")
                return False
            finally:
                if not gone:
                    release_op_lease(slug, holder)

        if not await run_in_threadpool(_resume_and_release):
            return

    repo.set_state(app_row["id"], "deploying", "waking")
    await _spawn_wake(_renew_or_resume if renew_on_wake else redeploy_current, app_row, slug, holder)


def _claim_gone(app_id: str) -> dict | None:
    repo = data_apps_repo()
    fresh = repo.get(app_id)
    if fresh is None or fresh["state"] != "running":
        return None
    repo.set_state(app_id, "deploying", "waking")
    return fresh


async def _restart_gone(app_row: dict) -> None:
    slug = app_row["slug"]
    acquired, holder = await run_in_threadpool(try_acquire_op_lease, slug)
    if not acquired:
        return
    try:
        fresh = await run_in_threadpool(_claim_gone, app_row["id"])
    except Exception:
        await run_in_threadpool(release_op_lease, slug, holder)
        raise
    if fresh is None:
        await run_in_threadpool(release_op_lease, slug, holder)
        return
    await _spawn_wake(redeploy_current, fresh, slug, holder)


def _renew_or_resume(row: dict) -> None:
    try:
        redeploy_current(row)
    except (RunnerUnavailable, RunnerError, ValueError, OwnerNotFoundError) as renewal_error:
        logger.warning("credential renewal on wake failed for data app %s", row["slug"], exc_info=True)
        try:
            container = _runner().status(row["slug"]).get("container")
        except (RunnerUnavailable, RunnerError):
            container = None
        repo = data_apps_repo()
        if container == "paused":
            try:
                _runner().resume(row["slug"])
            except (RunnerUnavailable, RunnerError):
                raise renewal_error from None
            repo.set_state(row["id"], "running", "credential renewal failed")
        elif container == "running":
            repo.set_state(row["id"], "running", "credential renewal failed")
        elif container is None:
            repo.set_state(row["id"], "sleeping", "credential renewal failed")
        else:
            raise renewal_error from None


_STOPPED_HTML = """<!doctype html>
<title>App unavailable</title>
<style>body{{font-family:system-ui;display:grid;place-items:center;height:100vh;margin:0}}</style>
<div><h2>App is stopped</h2><p>This app ({state}) must be restarted by its owner or an
administrator before it can be reached — it does not wake on request.</p></div>
"""


def _not_running_response(slug: str, state: str, accepts_json: bool) -> Response:
    if accepts_json:
        return JSONResponse({"detail": "app_not_running", "state": state}, status_code=409)
    return Response(_STOPPED_HTML.format(state=state), media_type="text/html", status_code=409)


_SAME_ORIGIN_DISABLED_HTML = """<!doctype html>
<title>App unavailable</title>
<style>body{font-family:system-ui;display:grid;place-items:center;height:100vh;margin:0}
div{max-width:34rem;padding:0 1.5rem;text-align:center}</style>
<div><h2>This app cannot be served here</h2>
<p>Hosted apps are not served on this origin because a hosted app's code would
run with your logged-in session. An administrator must serve them from an
isolated origin (configure <code>data_apps.subdomain_base</code>) or explicitly
allow same-origin serving.</p></div>
"""


def _same_origin_serving_refused(request: Request, accepts_json: bool, via_preview: bool) -> Response | None:
    """Refuse serving a hosted app on the MAIN origin unless explicitly allowed.

    A request rewritten from a data-app subdomain
    (``scope["agnes_data_app_subdomain"]``) is already on an isolated origin,
    where the app's JS cannot read the viewer's ``/api`` — served regardless.
    A request that arrived on the main host serves the app SAME-ORIGIN as the
    Agnes API: the app's user-authored JS shares the viewer's session cookie
    and can read ``/api`` (mint a PAT, read admin config). That is refused
    unless:

    - ``via_preview`` — the caller holds a ``data-app-preview:<slug>`` token
      (per-app, short-TTL, minted only to someone who already passed
      ``_can_view`` for THIS slug). The in-chat preview loads the app
      same-origin in an iframe and needs this; scoping the allowance to the
      preview token — rather than the instance-global flag below — keeps a
      plain drive-by navigation to ``/apps/<other-slug>/`` (no preview token)
      refused, so enabling the preview does NOT re-open same-origin serving for
      every app. The previewer's own session is still exposed to the app they
      chose to preview — an inherent, deliberate, per-app preview risk.
    - the operator set ``data_apps.allow_same_origin`` /
      ``AGNES_DATA_APPS_ALLOW_SAME_ORIGIN`` — serve ALL apps same-origin
      (trusted authors only; see ``app/api/data_apps.py::_CONFIG_DEFAULTS`` for
      why no response header can close a same-origin read).

    Returns the refusal ``Response`` (403) when serving must be refused, else
    ``None`` to proceed. Runs after RBAC so it never reveals an app's
    existence to a caller who would otherwise get a plain 401/403.
    """
    if request.scope.get("agnes_data_app_subdomain"):
        return None
    if via_preview:
        return None
    if same_origin_serving_allowed():
        return None
    if accepts_json:
        return JSONResponse({"detail": "data_app_same_origin_disabled"}, status_code=403)
    return Response(_SAME_ORIGIN_DISABLED_HTML, media_type="text/html", status_code=403)


def _readiness_poll_url(request: Request, slug: str) -> str:
    """Where the holding page should poll for readiness.

    Relative by default — correct for the path-prefix form, and it avoids
    pinning a host into the page.

    ABSOLUTE when the request arrived on an app subdomain and an origin is
    known — preferring the operator's explicit `server.public_url`, then
    falling back to the deployment's own pinned origin (`SERVER_URL` /
    `AGNES_BASE_URL`, the same env pair `app.auth.public_url` already
    resolves OAuth/login redirects from), so most real deployments get a
    real origin without an operator having to configure `public_url`
    separately.

    `DataAppSubdomainMiddleware` rewrites EVERY path on `<slug>.<base>` to
    `/apps/<slug>/…`, with no carve-out for `/api/*` — so a relative poll
    became `/apps/<slug>/api/data-apps/<slug>/readiness`, landed back on the
    proxy, got the holding page's own HTML, threw in `r.json()`, was
    swallowed by the `catch`, and the page spun forever while the app was up
    (Devin Review on this PR). A carve-out in the middleware would be the
    wrong fix: an app may serve its own `/api/*` — the scaffolded dashboard
    does exactly that — so diverting those to Agnes would break the app it
    is hosting.

    An instance with NO origin configured anywhere still gets the relative
    form here (unchanged fallback) rather than guessing a host — safe only
    because `proxy_app`'s own subdomain-readiness bypass (right below)
    answers that relative poll correctly regardless of whether any origin
    is configured, instead of relying on this function alone to prevent the
    loop.
    """
    return f"{_agnes_origin(request) or ''}/api/data-apps/{slug}/readiness"


def _agnes_origin(request: Request) -> str | None:
    if not request.scope.get("agnes_data_app_subdomain"):
        return ""
    from app.auth.public_url import pinned_public_base_url
    from app.instance_config import get_public_url

    return (get_public_url() or pinned_public_base_url() or "").rstrip("/") or None


_WAKING_STYLESHEETS = ("css/design-tokens.css", "css/look-next.css", "css/color-scales.css", "css/color-roles.css")


def _waking_stylesheets(origin: str | None) -> list[str]:
    if origin is None:
        return []
    from app.web.static_assets import static_url

    return [f"{origin}{static_url(path)}" for path in _WAKING_STYLESHEETS]


async def _waking_response(
    request: Request,
    slug: str,
    accepts_json: bool,
    *,
    grace_seconds: int,
    app_name: str | None = None,
    woke: bool = True,
) -> Response:
    """The holding page (or its JSON equivalent).

    ``grace_seconds`` is the page's give-up horizon, decided by the caller
    because the two reasons for showing this page start their clocks at
    different moments: a wake this request just triggered starts booting NOW
    and gets the full window, while a deploy already under way gets only what
    is left of it (:func:`_remaining_start_grace`). Passing it in — rather
    than writing a number into the template — is what keeps the page from
    calling an app "starting" long after this module has stopped.
    """
    if accepts_json:
        return JSONResponse({"status": "waking"}, status_code=503)
    return await run_in_threadpool(_render_waking_page, request, slug, grace_seconds, app_name, woke)


def _render_waking_page(request: Request, slug: str, grace_seconds: int, app_name: str | None, woke: bool) -> Response:
    from app.instance_config import get_instance_theme
    from app.web.shell_templates import templates

    origin = _agnes_origin(request)
    return templates.TemplateResponse(
        request,
        "data_app_waking.html",
        {
            "slug": slug,
            "app_name": app_name,
            "woke": woke,
            "app_page_url": None if origin is None else f"{origin}/apps/detail/{slug}",
            "instance_theme": get_instance_theme(),
            "stylesheets": _waking_stylesheets(origin),
            "readiness_url": f"{origin or ''}/api/data-apps/{slug}/readiness",
            "start_grace_seconds": max(0, int(grace_seconds)),
            # The states this proxy would still serve from. The readiness
            # probe returns the row's `state` alongside `ready`, so handing
            # the page the same set the branch table uses lets it stop the
            # moment a wake FAILS (`_run_wake_fn` writes `error`) instead of
            # reading a dead app as a slow one and waiting out the whole
            # grace under "taking longer than usual" (Devin Review on #2336).
            "reachable_states": sorted(REACHABLE_STATES),
        },
        status_code=503,
    )


#: How long after a deploy a live-but-silent container is still read as
#: "starting" rather than broken. A first deploy clones the repo, runs
#: `npm install` and builds before anything listens — ~90s measured on a real
#: dashboard — so the window has to clear that with room, while staying short
#: enough that a wedged app becomes a diagnosable error rather than a spinner
#: nobody can explain.
_START_GRACE_SECONDS = 420


def _as_utc(value) -> datetime | None:
    """Coerce a DB timestamp to an aware UTC datetime, or None.

    Naive values are read as UTC. Those columns are zoneless `TIMESTAMP`
    written with SQL `now()`, so the value carries the DB session's zone —
    this reading is the codebase's standing convention (`data_apps.py`,
    `collections.py`, ~15 other places) and containers run UTC.
    """
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _within_start_grace(row: dict) -> bool:
    """True while a running container may still legitimately be booting.

    Measured from the LATER of the last deploy and the row's last write, so a
    missing or unparseable clock returns False: without one the honest answer
    is "this is not provably still starting", and the caller records a real
    error rather than serving a holding page forever.

    Why the later of the two rather than the deploy alone: `record_deploy`
    writes `last_deploy_at` only from `POST /{slug}/deploy`, so the auto-wake
    path (`_trigger_wake` → `redeploy_current`) never refreshes it. A woken
    app's grace would be measured from a deploy that could be days old — and
    the boot a wake performs is exactly the slow clone/install/build this
    window exists for (Devin Review on this PR). `updated_at` moves on the
    wake's own `set_state`, so the maximum covers both without inventing a
    deploy that never happened.

    The comparison is symmetric (`abs`). A naive stamp from a session ahead of
    UTC lands in the future, and a one-sided window would treat that as
    already expired; an offset larger than the grace itself is a misconfigured
    host, where the outcome is the diagnosable one — a recorded error, not a
    silent spinner.
    """
    stamps = [s for s in (_as_utc(row.get("last_deploy_at")), _as_utc(row.get("updated_at"))) if s is not None]
    if not stamps:
        return False
    now = datetime.now(UTC)
    return abs((now - max(stamps)).total_seconds()) < _START_GRACE_SECONDS


def _remaining_start_grace(row: dict) -> int:
    """Seconds of the start grace this row has LEFT, floored at zero.

    The holding page's give-up horizon. :func:`_within_start_grace` answers
    the same question as a boolean off the same stamps; this returns the
    remainder, so a viewer arriving late into a deploy is not handed a fresh
    full window. The server counts from the deploy; a page counting from its
    own load let every new viewer restart the deadline (Devin Review on
    #2336).

    No stamps means no provable start time — which :func:`_within_start_grace`
    reads as "not provably still starting" — so the remainder is zero and the
    page says so at once instead of waiting out a window it cannot place.
    """
    stamps = [s for s in (_as_utc(row.get("last_deploy_at")), _as_utc(row.get("updated_at"))) if s is not None]
    if not stamps:
        return 0
    elapsed = abs((datetime.now(UTC) - max(stamps)).total_seconds())
    return max(0, int(_START_GRACE_SECONDS - elapsed))


def _error_response(row: dict) -> Response:
    return JSONResponse(
        {"detail": "app_error", "state_detail": row.get("state_detail") or ""},
        status_code=409,
    )


_NOT_LISTENING_DETAIL = "container not listening"
_RECHECK_INTERVAL_SECONDS = 5.0
_last_recheck: dict[str, float] = {}


def _recheck_due(app_id: str) -> bool:
    now = time.monotonic()
    if now - _last_recheck.get(app_id, float("-inf")) < _RECHECK_INTERVAL_SECONDS:
        return False
    if len(_last_recheck) > 1024:
        _last_recheck.clear()
    _last_recheck[app_id] = now
    return True


async def _serve_if_listening_again(
    request: Request, slug: str, path: str, row: dict, user: dict, via_preview: bool, credential_claims: Any
) -> Response | None:
    viewer_headers = await run_in_threadpool(
        build_viewer_headers,
        row,
        user,
        viewer_via(user, via_preview),
        request_chat_session_id(request, user),
        credential_claims,
    )
    try:
        response = await _proxy(request, slug, path, viewer_headers)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return None
    cleared = False
    try:
        cleared = await run_in_threadpool(data_apps_repo().clear_error, row["id"], _NOT_LISTENING_DETAIL)
    finally:
        if not cleared and response.background is not None:
            await response.background()
    if not cleared:
        return None
    _record_open_if_tracked(request, row, user, via_preview, response, path)
    return response


async def _proxy(
    request: Request,
    slug: str,
    path: str,
    viewer_headers: dict[str, str] | None = None,
    timeout: httpx.Timeout | None = None,
) -> Response:
    """Stream-proxy one request to ``agnes-dataapp-<slug>``'s runtime
    container. ``viewer_headers`` (``build_viewer_headers``) are added after
    the caller's own `x-agnes-viewer*` headers have been stripped.

    Deliberately does NOT use ``async with _upstream_client() as client:
    ...; return StreamingResponse(...)`` (a shape that would close the
    client — and, dependent on the transport, its underlying connection —
    before the response body actually gets streamed by the ASGI server).
    Instead the client is closed from the same ``BackgroundTask`` that
    closes the upstream response, after the streamed body has been fully
    sent to the caller.
    """
    url = f"http://agnes-dataapp-{slug}:8888/{path}"
    headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in _HOP_BY_HOP
        and k.lower() not in _CREDENTIAL_HEADERS
        and not k.lower().startswith(VIEWER_HEADER_PREFIX)
    }
    # A subdomain-origin request (rewritten by
    # app/data_apps_subdomain.py, which stamps this scope marker) serves
    # the app at its own root — there IS no prefix from its point of view,
    # unlike the `/apps/<slug>/...` path-prefix form of the same route.
    if not request.scope.get("agnes_data_app_subdomain"):
        headers["X-Forwarded-Prefix"] = f"/apps/{slug}"
    if viewer_headers:
        headers.update(viewer_headers)

    client = _upstream_client()
    try:
        upstream_request = client.build_request(
            request.method,
            url,
            headers=headers,
            params=request.query_params,
            content=request.stream(),
            timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
        )
        resp = await client.send(upstream_request, stream=True)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        # Connect-phase failures only — a mid-stream ReadTimeout on an
        # otherwise-reachable container is a different failure mode
        # (propagates as-is; the caller doesn't treat it as "container is
        # gone", just as a request that timed out).
        await client.aclose()
        raise
    except Exception:
        await client.aclose()
        raise

    async def _close() -> None:
        await resp.aclose()
        await client.aclose()

    app_path = None if request.scope.get("agnes_data_app_subdomain") else f"/apps/{slug}"
    dropped = {"set-cookie", "clear-site-data"} | (_MAIN_HOST_DROPPED_RESPONSE_HEADERS if app_path else set())
    response = StreamingResponse(
        resp.aiter_raw(),
        status_code=resp.status_code,
        headers={k: v for k, v in resp.headers.items() if k.lower() not in _HOP_BY_HOP and k.lower() not in dropped},
        background=BackgroundTask(_close),
    )
    host = (request.url.hostname or "").lower()
    raw_path = request.scope.get("raw_path") or request.scope["path"].encode()
    default_path_in_app = app_path is None or raw_path.startswith(f"{app_path}/".encode())
    for set_cookie in resp.headers.get_list("set-cookie"):
        if not _cookie_leaves_app_host(set_cookie, host, app_path, default_path_in_app):
            response.headers.append("set-cookie", set_cookie)
    return preserve_error_body(request.scope, response)


async def _stream_object(stream) -> AsyncIterator[bytes]:
    try:
        while True:
            chunk = await run_in_threadpool(next, stream, None)
            if chunk is None:
                return
            yield chunk
    finally:
        close = getattr(stream, "close", None)
        if callable(close):
            await run_in_threadpool(close)


async def _serve_app_file(request: Request, row: dict, file_path: str) -> Response:
    if request.method != "GET":
        return Response(status_code=405, headers={"Allow": "GET"})
    try:
        file_row = await run_in_threadpool(files_service.get_file_row, row["id"], file_path)
    except files_service.FileNotFound:
        return JSONResponse({"detail": "file_not_found"}, status_code=404)
    headers = files.serving_headers(
        file_row["content_type"], file_row["path"], file_row["sha256"], row.get("files_cache_ttl_s")
    )
    if files.etag_matches(request.headers.get("if-none-match"), file_row["sha256"]):
        return Response(
            status_code=304,
            headers={key: headers[key] for key in ("ETag", "Cache-Control", "X-Content-Type-Options")},
        )
    try:
        stream = await run_in_threadpool(files_service.open_file_stream, row["id"], file_row)
    except files_service.FileNotFound:
        return JSONResponse({"detail": "file_not_found"}, status_code=404)
    except files_store.FilesStoreUnavailable as exc:
        return JSONResponse({"detail": "data_app_files_unavailable", "reason": exc.reason}, status_code=503)
    return StreamingResponse(_stream_object(stream), headers=headers)


def _record_open_if_tracked(
    request: Request, row: dict, user: dict, via_preview: bool, response: Response, path: str
) -> None:
    if via_preview or row.get("is_draft") or response.status_code >= 400:
        return
    if not usage.is_document_navigation(request.method, request.headers):
        return
    from app.auth.view_as import active_ticket

    if active_ticket() is not None:
        return
    named = usage.tracking_enabled(row)
    if not named and not usage.counts_every_open():
        return
    loop = asyncio.get_running_loop()
    loop.run_in_executor(None, usage.record_open, row, user["id"], named)
    if usage.path_usage_enabled():
        loop.run_in_executor(None, usage.record_path_open, row, user["id"], path, named)


async def _audit_access(slug: str, user: dict) -> None:
    from app.auth.view_as import active_ticket
    from app.data_apps_subdomain import _SEEN_WINDOW_MINUTES, _should_audit_access

    ticket = active_ticket()
    if not _should_audit_access(ticket.viewer_user_id if ticket else user["id"], slug):
        return
    from src.audit_helpers import log_safe

    await run_in_threadpool(
        log_safe,
        user_id=user["id"],
        action="data_app.access",
        resource=f"data_app:{slug}",
        params={"window_minutes": _SEEN_WINDOW_MINUTES},
    )


_SCREENSHOT_METHODS = frozenset({"GET", "HEAD", "POST"})


def _screenshot_refusal(detail: str, status_code: int = 403, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        {"detail": detail}, status_code=status_code, headers={"Cache-Control": "no-store", **(headers or {})}
    )


def _screenshot_timeout() -> httpx.Timeout:
    from app.render.settings import preview_settings

    return httpx.Timeout(connect=5, read=preview_settings().timeout_seconds, write=30, pool=5)


def _screenshot_forwarding(row: dict[str, Any]) -> tuple[dict[str, str], httpx.Timeout]:
    return build_screenshot_viewer_headers(row), _screenshot_timeout()


async def _check_screenshot(connection: Request | WebSocket, slug: str, token: str) -> AppShotPass | str:
    if connection.scope.get("agnes_data_app_subdomain") != slug:
        return app_screenshot_grants.REFUSED
    return await run_in_threadpool(
        app_screenshot_grants.check_app_screenshot, token, host=connection.url.hostname or "", slug=slug
    )


async def _serve_screenshot_request(request: Request, slug: str, path: str, token: str) -> Response:
    if request.method.upper() not in _SCREENSHOT_METHODS:
        return _screenshot_refusal("method_not_allowed", 405, {"Allow": ", ".join(sorted(_SCREENSHOT_METHODS))})
    checked = await _check_screenshot(request, slug, token)
    if not isinstance(checked, AppShotPass):
        return _screenshot_refusal(checked)
    row = checked.row
    if path == files.FILES_URL_SEGMENT or path.startswith(f"{files.FILES_URL_SEGMENT}/"):
        return await _serve_app_file(request, row, path[len(files.FILES_URL_SEGMENT) + 1 :])
    if row["state"] != "running":
        return _screenshot_refusal("app_not_running", 503)
    viewer_headers, timeout = await run_in_threadpool(_screenshot_forwarding, row)
    try:
        return await _proxy(request, slug, path, viewer_headers, timeout=timeout)
    except (httpx.ConnectError, httpx.TimeoutException):
        return _screenshot_refusal("app_not_running", 503)


@router.get("/apps/{slug}")
async def proxy_redirect_trailing_slash(slug: str, request: Request):
    qs = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(url=f"/apps/{slug}/{qs}", status_code=307)


@router.api_route(
    "/apps/{slug}/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
async def proxy_app(slug: str, path: str, request: Request, conn=Depends(_get_db)):
    """Excluded from OpenAPI (``include_in_schema=False``): a single FastAPI
    route registered against multiple HTTP methods shares ONE
    ``operation_id``/response-schema across all of them (FastAPI's
    ``generate_unique_id`` keys off ``list(route.methods)[0]``, not the
    method actually being documented) — every method would show identical,
    fictional response codes, and DELETE specifically can't honestly
    declare ``204`` (the status is whatever the proxied app's own DELETE
    handler returns, not something this route controls). This endpoint's
    shape is fundamentally undocumentable via a single static OpenAPI
    operation; behaviour is covered in ``tests/test_data_apps_proxy.py``
    instead of the docs/coverage ratchets that key off the schema.

    Auth is resolved via ``_resolve_proxy_caller`` (not a plain
    ``Depends(get_current_user)``) so a request carrying only a
    ``data-app-preview:<slug>`` scoped cookie/bearer — which
    ``get_current_user``'s normal chain rejects outright, same as
    ``data-app-git`` — still gets a chance to authorize this view-only
    serving path (wave 3C, spec §7).
    """
    _feature_gate()

    shot_token = request.cookies.get(app_screenshot_grants.COOKIE_NAME)
    if shot_token is not None and app_screenshot_grants.is_app_shot_token(shot_token):
        return await _serve_screenshot_request(request, slug, path, shot_token)

    # Subdomain-origin requests are rewritten by DataAppSubdomainMiddleware to
    # `/apps/<slug>/<original path>` before they reach this catch-all route —
    # with no carve-out, because an app may legitimately serve its own
    # `/api/*` (see `_readiness_poll_url`'s docstring). The one path that
    # rewrite can turn into a dead end: the holding page's OWN readiness poll,
    # when no `server.public_url` is configured and `_readiness_poll_url`
    # falls back to a relative URL. That poll lands HERE, this route
    # re-evaluates the same not-yet-ready state, and hands back another
    # holding page — the poll can never observe a flip to ready, even once
    # the app genuinely is, because the one request that would tell it never
    # reaches `get_data_app_readiness`. Recognized here and delegated to the
    # real handler regardless of whether `public_url` is set.
    #
    # GET only, and only the exact literal path: the holding page's poll is
    # always a GET (see `data_app_waking.html`), so a real app's own POST/PUT
    # /PATCH/DELETE handler at this same path — unlikely, but this route
    # otherwise preserves every method for the app container — is left alone.
    # A GET collision is still possible in principle (an app choosing this
    # exact path for its own GET route), same as any reserved-path tradeoff;
    # narrower than that needs the app's own opt-out, out of scope here.
    if (
        request.method == "GET"
        and request.scope.get("agnes_data_app_subdomain") == slug
        and path == f"api/data-apps/{slug}/readiness"
    ):
        readiness_response = Response()
        result = await get_data_app_readiness(slug, request, readiness_response)
        json_response = JSONResponse(result)
        # Carry over whatever `get_data_app_readiness` set on its own
        # throwaway `Response` (the CORS headers from `_readiness_cors_headers`)
        # WITHOUT its `content-length`/`content-type` — an empty `Response()`
        # defaults those to the empty body it never got, and blindly copying
        # them over `JSONResponse`'s own correctly computed pair truncates the
        # body to zero bytes on the wire (a real HTTP client honors
        # `content-length`; an in-process `TestClient` does not, which is why
        # this silently passed the first test written against it).
        for key, value in readiness_response.headers.items():
            if key.lower() not in ("content-length", "content-type"):
                json_response.headers[key] = value
        return json_response

    row = _get_row_or_404(slug)
    # Off the event loop: _resolve_proxy_caller does DB-backed auth
    # (get_current_user + resolve_token_to_user), which would otherwise
    # serialize every proxied request behind one blocking lookup (503s under
    # load on Postgres) — same run_in_threadpool discipline as the runner calls.
    user, via_preview, credential_claims = await run_in_threadpool(_resolve_proxy_caller, request, slug, conn)
    if user is None:
        raise HTTPException(status_code=401, detail=MISSING_AUTH_HEADER_DETAIL)
    if not via_preview and not _can_view(user, row):
        raise HTTPException(status_code=403, detail="forbidden")

    accepts_json = _wants_json(request)
    # Refuse same-origin serving unless the request arrived on a data-app
    # subdomain (isolated origin), carries a per-app preview token, or the
    # operator opted in. After RBAC so the refusal never leaks an app's
    # existence to an unauthorized caller.
    refused = _same_origin_serving_refused(request, accepts_json, via_preview)
    if refused is not None:
        return refused

    await _audit_access(slug, user)

    if path == files.FILES_URL_SEGMENT or path.startswith(f"{files.FILES_URL_SEGMENT}/"):
        return await _serve_app_file(request, row, path[len(files.FILES_URL_SEGMENT) + 1 :])

    _touch(row)

    state = row["state"]
    if state == "deploying" and _recheck_due(row["id"]):
        state, _ready = await run_in_threadpool(settle_readiness, row)
        row = {**row, "state": state}

    if state == "running":
        # Minted HERE and nowhere earlier: after RBAC, after the same-origin
        # gate, and only for a request that is actually going to be served
        # from the container — a holding page carries no identity. Off the
        # event loop: the group lookup behind the assertion is a DB read.
        viewer_headers = await run_in_threadpool(
            build_viewer_headers,
            row,
            user,
            viewer_via(user, via_preview),
            request_chat_session_id(request, user),
            credential_claims,
        )
        try:
            response = await _proxy(request, slug, path, viewer_headers)
            _record_open_if_tracked(request, row, user, via_preview, response, path)
            return response
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            # A refused connection is not proof the app is broken, and this
            # is a latch: nothing clears `error` except a redeploy, because
            # the `state == "error"` branch below only reports the stored
            # detail and never re-checks. So one badly-timed request used to
            # brick a healthy app permanently.
            #
            # That window is not narrow. A first deploy clones, runs
            # `npm install` and builds before anything listens on 8888 —
            # ~90s on a real app — and the deploy marks the row `running` as
            # soon as the runner accepts the container, not when it serves.
            # Watched live: the app finished building and served 200 inside
            # the container while Agnes answered `app_error / container
            # unreachable` to every caller, until an unrelated redeploy
            # happened to reset it.
            #
            # The "starting" verdict is TIME-BOUNDED. The runner's status
            # contract is `running | paused | stopped | absent`, so a live
            # container whose app process died or wedged without exiting
            # still reads `running` — and without a bound this would trade a
            # permanent latch for a permanent spinner, which is not obviously
            # better and is harder to diagnose (Devin Review on this PR).
            # Past the grace window a container that still is not listening
            # has stopped being "slow to boot" and become broken.
            try:
                status = await run_in_threadpool(_runner().status, slug)
            except (RunnerUnavailable, RunnerError):
                status = {}
            container = status.get("container")
            if container == "paused":
                # Paused is the pause-mode sleep state, not a fault: fall
                # through to the sleeping branch's wake rather than recording
                # an error the caller would have to redeploy away.
                await _trigger_wake(row)
                # Wake just triggered: the boot starts now, so the full window.
                return await _waking_response(
                    request, slug, accepts_json, grace_seconds=_START_GRACE_SECONDS, app_name=row.get("name")
                )
            if container == "running" and _within_start_grace(row):
                # Already booting when we got here — only the remainder is left.
                return await _waking_response(
                    request,
                    slug,
                    accepts_json,
                    grace_seconds=_remaining_start_grace(row),
                    app_name=row.get("name"),
                    woke=False,
                )
            if comes_back_on_wake(status):
                await _restart_gone(row)
                return await _waking_response(
                    request, slug, accepts_json, grace_seconds=_START_GRACE_SECONDS, app_name=row.get("name")
                )
            if container is not None:
                detail = _NOT_LISTENING_DETAIL if container == "running" else f"container {container}"
                await run_in_threadpool(
                    lambda: app_alerts.mark_error(
                        data_apps_repo(), row["id"], detail, reason_code="container_unreachable"
                    )
                )
            raise HTTPException(status_code=502, detail="container_unreachable") from exc

    if state == "sleeping":
        await _trigger_wake(row)
        # Wake just triggered: the boot starts now, so the full window.
        return await _waking_response(
            request, slug, accepts_json, grace_seconds=_START_GRACE_SECONDS, app_name=row.get("name")
        )

    if state == "deploying":
        # The deploy started before this page load; hand over what is left of
        # its window, not a fresh one per viewer.
        return await _waking_response(
            request,
            slug,
            accepts_json,
            grace_seconds=_remaining_start_grace(row),
            app_name=row.get("name"),
            woke=row.get("state_detail") == "waking",
        )

    if state in ("stopped", "created"):
        return _not_running_response(slug, state, accepts_json)

    if state == "error":
        if row.get("state_detail") == _NOT_LISTENING_DETAIL and _recheck_due(row["id"]):
            recovered = await _serve_if_listening_again(request, slug, path, row, user, via_preview, credential_claims)
            if recovered is not None:
                return recovered
        return _error_response(row)

    # Defensive fallback for any future/unknown state value — fail closed
    # rather than silently proxying to a container the registry has no
    # confirmed-running belief about.
    return _not_running_response(slug, state, accepts_json)


def _ws_resolve_caller(websocket: WebSocket, slug: str) -> tuple[dict | None, bool, dict[str, Any]]:
    """Resolve the caller for a WS handshake through the exact same
    resolution as the HTTP proxy (:func:`_resolve_proxy_caller`) — preview
    token first with the same slug-scoping, then the normal
    session-cookie/PAT chain — so a WS-based app (Streamlit/Dash) reached
    from the in-chat preview authorizes the same way its HTTP assets do.
    Called directly (not via ``Depends``) because FastAPI's dependency
    solver only fills ``Request``-typed params from HTTP scopes; websocket
    routes in this codebase (``app/api/chat.py``,
    ``app/api/notifications_ws.py``) all authenticate by calling into the
    auth helper directly for the same reason. ``WebSocket`` duck-types
    every attribute the resolution chain actually touches (``.cookies``,
    ``.headers``, ``.state``, ``.url``), so passing it in place of a
    ``Request`` is safe.
    """
    from contextlib import contextmanager

    conn_cm = contextmanager(_get_db)
    with conn_cm() as conn:
        return _resolve_proxy_caller(websocket, slug, conn)


_WS_MAX_MESSAGE_BYTES = 200 * 1024 * 1024


@router.websocket("/apps/{slug}/{path:path}")
async def proxy_ws(websocket: WebSocket, slug: str, path: str):
    from app.instance_config import feature_enabled

    if not feature_enabled("data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False):
        await websocket.close(code=4404, reason="data_apps_disabled")
        return

    shot_token = websocket.cookies.get(app_screenshot_grants.COOKIE_NAME)
    if shot_token is not None and app_screenshot_grants.is_app_shot_token(shot_token):
        await _proxy_screenshot_ws(websocket, slug, path, shot_token)
        return

    user, via_preview, credential_claims = await run_in_threadpool(_ws_resolve_caller, websocket, slug)
    if user is None:
        await websocket.close(code=4403, reason="forbidden")
        return

    row = data_apps_repo().get_by_slug(slug)
    if not row:
        await websocket.close(code=4404, reason="data_app_not_found")
        return

    # `via_preview` skips `_can_view` exactly as the HTTP handler does — the
    # mint-time `POST /{slug}/preview-grant` already required it to pass.
    if not via_preview and not _can_view(user, row):
        await websocket.close(code=4403, reason="forbidden")
        return

    # Same-origin serving gate — mirrors the HTTP proxy
    # (`_same_origin_serving_refused`). A WS on the main origin shares the
    # viewer's session with app-authored code; refuse unless the request
    # arrived on a data-app subdomain, carries a per-app preview token (the
    # in-chat preview of a WS-based app — Streamlit/Dash — connects here
    # same-origin), or the operator opted in.
    if not websocket.scope.get("agnes_data_app_subdomain") and not via_preview and not same_origin_serving_allowed():
        await websocket.close(code=4403, reason="same_origin_disabled")
        return

    if row["state"] != "running":
        await websocket.close(code=4404, reason="app_not_running")
        return

    _touch(row)

    # Same placement rule as the HTTP handler: after every gate, only for a
    # handshake that is actually going upstream.
    try:
        viewer_headers = await run_in_threadpool(
            build_viewer_headers,
            row,
            user,
            viewer_via(user, via_preview),
            request_chat_session_id(websocket, user),
            credential_claims,
        )
    except SourceAccessRefusal as refusal:
        await websocket.close(code=4403, reason=refusal.reason)
        return

    await _bridge_ws(websocket, slug, path, viewer_headers)


_SCREENSHOT_WS_RECHECK_S = 5.0


async def _settled(task: asyncio.Future) -> Any:
    while not task.done():
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait({task})
    return None if task.cancelled() or task.exception() is not None else task.result()


async def _screenshot_ws_guard(token: str, still_valid: Callable[[], bool], interval_s: float) -> str:
    loop = asyncio.get_running_loop()
    revoked = asyncio.Event()

    def on_revoke() -> None:
        loop.call_soon_threadsafe(revoked.set)

    registering = asyncio.ensure_future(run_in_threadpool(app_screenshot_grants.watch_ws, token, on_revoke))
    unwatch: Callable[[], None] | None = None
    try:
        unwatch = await asyncio.shield(registering)
        while True:
            if revoked.is_set():
                return "screenshot_revoked"
            if not await run_in_threadpool(still_valid):
                return "screenshot_ended"
            try:
                await asyncio.wait_for(revoked.wait(), timeout=interval_s)
            except TimeoutError:
                continue
    finally:
        if unwatch is None:
            unwatch = await _settled(registering)
        if unwatch is not None:
            await _settled(asyncio.ensure_future(run_in_threadpool(unwatch)))


async def _proxy_screenshot_ws(websocket: WebSocket, slug: str, path: str, token: str) -> None:
    checked = await _check_screenshot(websocket, slug, token)
    if not isinstance(checked, AppShotPass):
        await websocket.close(code=4403, reason=checked)
        return
    if checked.row["state"] != "running":
        await websocket.close(code=4404, reason="app_not_running")
        return
    viewer_headers = await run_in_threadpool(build_screenshot_viewer_headers, checked.row)
    host = websocket.url.hostname or ""

    def still_valid() -> bool:
        return isinstance(app_screenshot_grants.check_app_screenshot(token, host=host, slug=slug), AppShotPass)

    await _bridge_ws(
        websocket, slug, path, viewer_headers, guard=_screenshot_ws_guard(token, still_valid, _SCREENSHOT_WS_RECHECK_S)
    )


async def _bridge_ws(
    websocket: WebSocket,
    slug: str,
    path: str,
    viewer_headers: dict[str, str],
    guard: Coroutine[Any, Any, str] | None = None,
) -> None:
    query = f"?{websocket.url.query}" if websocket.url.query else ""
    upstream_url = f"ws://agnes-dataapp-{slug}:8888/{path}{query}"

    import websockets

    try:
        async with websockets.connect(
            upstream_url,
            additional_headers=viewer_headers,
            subprotocols=list(websocket.scope.get("subprotocols") or []) or None,
            max_size=_WS_MAX_MESSAGE_BYTES,
            max_queue=1,
        ) as upstream:
            await websocket.accept(subprotocol=upstream.subprotocol)

            async def client_to_upstream() -> None:
                try:
                    while True:
                        message = await websocket.receive()
                        if message["type"] == "websocket.disconnect":
                            break
                        text = message.get("text")
                        data = message.get("bytes")
                        if text is not None:
                            await upstream.send(text)
                        elif data is not None:
                            await upstream.send(data)
                finally:
                    await upstream.close()

            async def upstream_to_client() -> None:
                try:
                    async for message in upstream:
                        if isinstance(message, bytes):
                            await websocket.send_bytes(message)
                        else:
                            await websocket.send_text(message)
                finally:
                    try:
                        await websocket.close()
                    except Exception:
                        pass

            pumps = asyncio.gather(client_to_upstream(), upstream_to_client(), return_exceptions=True)
            try:
                if guard is None:
                    await pumps
                else:
                    owned, guard = guard, None
                    await _pump_until_guard_ends(websocket, upstream, pumps, owned)
            finally:
                pumps.cancel()
                await _settled(pumps)
    except Exception:
        # Broad on purpose: covers plain connect failures (OSError — refused/
        # unreachable/DNS) as well as the `websockets` library's own
        # handshake-rejection exceptions (e.g. `InvalidStatus`/
        # `InvalidHandshake` when the container answers but not with a
        # valid WS upgrade). Any of these means the bridge never got a
        # usable upstream connection — close gracefully rather than let an
        # unhandled exception surface as a raw 500-equivalent.
        logger.warning("WS bridge to data app %s failed", slug, exc_info=True)
        try:
            await websocket.close(code=1011, reason="upstream_unreachable")
        except Exception:
            pass
    finally:
        if guard is not None:
            guard.close()


async def _pump_until_guard_ends(websocket: WebSocket, upstream: Any, pumps: asyncio.Future, guard: Coroutine) -> None:
    watcher = asyncio.ensure_future(guard)
    try:
        done, _pending = await asyncio.wait({watcher, pumps}, return_when=asyncio.FIRST_COMPLETED)
        if watcher in done:
            with contextlib.suppress(Exception):
                await websocket.close(code=4403, reason=watcher.result())
            with contextlib.suppress(Exception):
                await upstream.close()
            pumps.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pumps
    finally:
        watcher.cancel()
        await _settled(watcher)
