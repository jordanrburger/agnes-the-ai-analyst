"""Control-plane REST API for hosted data apps (v96 registry).

Composes everything the earlier data-apps tasks built: the ``data_apps``
registry (``src/repositories/data_apps.py``), the container-spec / runtime
config.json builders (``src/data_apps/spec.py``), the git-repo lifecycle
helpers (``src/data_apps/git_repos.py``), the sidecar HTTP client
(``src/data_apps/runner_client.py``), and the secret vault
(``app/secrets_vault.py``).

Endpoints (see ``docs/superpowers/plans/2026-07-21-data-apps-platform.md``
Task 7 for the full design rationale):

  - ``GET    /api/data-apps``                — list apps the caller can see
    (drafts excluded — see the ``{slug}`` detail's inlined ``drafts`` field)
  - ``POST   /api/data-apps``                — create (quota + slug checks)
  - ``GET    /api/data-apps/{slug}``          — detail (RBAC-gated); prod
    apps carry an inlined ``drafts: [...]`` list
  - ``POST   /api/data-apps/{slug}/deploy``   — fast-forward + mint service
    token + build spec + hand to the runner sidecar
  - ``POST   /api/data-apps/{slug}/stop``     — runner stop, state -> stopped
  - ``DELETE /api/data-apps/{slug}``          — runner stop + token revoke +
    row delete; cascades to any
    live drafts
  - ``POST   /api/data-apps/{slug}/drafts``   — create a draft copy on a
    branch (owner/Admin of the parent)
  - ``DELETE /api/data-apps/{slug}/drafts/{draft_slug}`` — tear down one
    draft (owner/Admin of the parent)
  - ``PUT    /api/data-apps/{slug}/secrets``  — encrypt + store secrets
  - ``GET    /api/data-apps/{slug}/logs``     — runner logs (owner/Admin)
  - ``GET    /api/data-apps/{slug}/readiness``— any RBAC-passing caller
  - ``POST   /api/data-apps/{slug}/preview-grant`` — mint a short-TTL
    ``data-app-preview:<slug>`` cookie for the in-chat preview iframe (wave
    3C, spec §7); any RBAC-passing caller (view access is enough)
  - ``POST   /api/data-apps/reap-idle``       — admin-only idle sweep

RBAC: owner of the app, Admin (god-mode), or a group holding a
``resource_grants`` row on ``(data_app, <slug>)`` may *view*; only owner or
Admin may mutate (deploy/stop/delete/secrets/logs).

``_runner()`` is a module-level indirection (not a constructed singleton) so
tests can monkeypatch ``app.api.data_apps._runner`` with a stub — the single
seam the whole feature's tests rely on.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import math
import os
import re as _re
import shutil
import subprocess
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import anyio
import duckdb
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import exc as sa_exc
from starlette.concurrency import run_in_threadpool

from app.api.tokens import MAX_PAT_TTL_DAYS
from app.artifacts.access import require_person
from app.auth.access import (
    access_denied_detail,
    has_resource_access,
    is_user_admin,
    require_admin,
    require_resource_access,
)
from app.auth.data_app_viewer import can_edit_data_app, can_view_data_app, data_app_role, derive_viewer_secret
from app.auth.dependencies import (
    _get_db,
    get_current_user,
    is_agent_surface_credential,
    is_chat_session_credential,
    is_mcp_connector_credential,
    refuse_agent_surface_credential,
    reject_keboola_header_credential,
    request_credential_anchor_claims,
    request_credential_lineage_claims,
)
from app.auth.jwt import create_access_token
from app.auth.pat_resolver import DATA_APP_PREVIEW_SCOPE_PREFIX, DATA_APP_PREVIEW_TOKEN_TTL_S, PARENT_TOKEN_ID_CLAIM
from app.auth.public_url import cookie_secure
from app.instance_config import feature_enabled, get_data_apps_config, get_instance_brand_short, get_public_url
from app.resource_types import ResourceType
from app.secrets_vault import VaultKeyNotConfiguredError, decrypt_secret, encrypt_secret
from src.audit_helpers import log_safe
from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL
from src.data_apps import alerts as app_alerts
from src.data_apps import files, runtime_settings, secret_blob, sizes, usage
from src.data_apps.deploy_check import CheckReport, check_git_ref, skipped_report
from src.data_apps.description import MAX_DESCRIPTION_CHARS, MAX_NAME_CHARS, effective_description
from src.data_apps.external_url import is_safe_operator_link_url
from src.data_apps.git_repos import fast_forward_live, init_app_repo, remove_app_repo, resolve_ref
from src.data_apps.identity import (
    data_identity_of,
    data_identity_value,
    draft_identity_for,
    is_data_identity,
    runtime_principal_id,
    service_account_of,
)
from src.data_apps.ownership_transfer import close_offers, offer_ids_of, settle_deleted_offers
from src.data_apps.packages import (
    broad_share_confirmation_detail,
    broad_share_risk,
    declared_package_ids_of,
)
from src.data_apps.runner_client import (
    RunnerClient,
    RunnerError,
    RunnerUnavailable,
    comes_back_on_wake,
    plain_text_line,
    up_timeout,
)
from src.data_apps.service_sharing import bind_confirmation_detail
from src.data_apps.slug_check import slug_conflict, slug_format_refusal
from src.data_apps.spec import (
    AGNES_INTERNAL_URL,
    EGRESS_PROXY_URL,
    SLUG_RE,
    build_config_json,
    build_container_spec,
)
from src.repositories import (
    RequiresPostgresBackend,
    access_token_repo,
    audit_repo,
    data_app_files_repo,
    data_app_user_tags_repo,
    data_apps_repo,
    use_pg,
    users_repo,
)
from src.repositories.artifact_user_tags_pg import InvalidTag, normalize_tag

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])

# Branch names accepted by `POST /{slug}/drafts` — a conservative git
# ref-component charset (lowercase alnum + `.` `_` `/` `-`), not the full
# git-check-ref-format grammar; good enough to reject shell/path-hostile
# input before it reaches `ensure_branch`'s `update-ref` call. This charset
# check alone still admits several forms `git-check-ref-format` refuses
# (`a..b`, `a//b`, a trailing `/` or `.`, an `x.lock` suffix) — those are
# rejected by `_is_git_valid_branch` below, checked alongside this regex.
_BRANCH_RE = _re.compile(r"^[a-z0-9][a-z0-9._/-]{0,60}$")


def _is_git_valid_branch(branch: str) -> bool:
    """Reject branch names `_BRANCH_RE`'s charset check lets through but
    `git update-ref` itself refuses (``man git-check-ref-format``, abridged
    to the rules a lowercase-alnum-`.`-`_`-`/`-`-` charset can still hit):
    a ``..`` component separator, a ``//`` empty path component, a
    trailing ``/`` or ``.``, and an ``x.lock`` suffix (reserved for git's
    own lockfiles). Checked *before* `ensure_branch` runs so a git-invalid
    name never reaches `subprocess.run(..., check=True)` and surfaces as an
    unhandled `CalledProcessError` (belt-and-braces: `create_draft` also
    catches that exception, in case some other git-invalid form slips past
    this check)."""
    return not (
        ".." in branch or "//" in branch or branch.endswith("/") or branch.endswith(".") or branch.endswith(".lock")
    )


RESERVED_DRAFT_BRANCHES = frozenset({"main", "agnes-live"})


def is_reserved_draft_branch(branch: str | None) -> bool:
    return (branch or "").strip().lower() in RESERVED_DRAFT_BRANCHES


_IDLE_TIMEOUT_MIN = 60
_IDLE_TIMEOUT_MAX = 172800
_STOP_PAUSED_AFTER_MIN = 60
_STOP_PAUSED_AFTER_MAX = 172800
_DRAFT_IDLE_TIMEOUT_S = 1800

_FILES_CACHE_TTL_MIN = 0
_FILES_CACHE_TTL_MAX = 86400

# A row stuck in `deploying` longer than this (updated_at) is recovered by
# reap-idle rather than left wedged forever — see reap_idle_data_apps. Covers
# both wake paths: the ingress proxy's fire-and-forget recreate-mode wake
# (`app/api/data_apps_proxy.py::_spawn_wake`) whose background task died
# without a caller left to notice, and an operator-triggered `POST .../deploy`
# whose request process crashed mid-flight. 10 minutes is generous relative to
# a normal container pull/start, short enough that an operator doesn't wait a
# full idle_timeout_s cycle to find out a wake silently failed.
_DEPLOY_STALE_TIMEOUT_S = 600
_DEPLOY_RECOVER_AFTER_S = 60

# Marker the reconcile scan leaves in `state_detail` on the FIRST sweep that
# finds a `running` row's container dead, so `error` is only written once a
# second sweep agrees. Written with state unchanged (`running`), which bumps
# `updated_at` and therefore defers the confirming look by a whole start grace —
# the spacing that keeps Docker's restart backoff from reading as a dead app.
_RECONCILE_PENDING = "reconcile-pending"
CONTAINER_GONE_DETAIL = "container gone; the app starts again on its next visit"
CONTAINER_STOPPED_DETAIL = "container stopped; the app starts again on its next visit"
PAUSE_RELEASED_DETAIL = "memory freed after the pause limit; the app starts again on its next visit"
_DOWN_ERROR_DETAILS = frozenset(
    {
        "container absent while state=running",
        "container absent",
        "absent",
        "container stopped while state=running",
        "container stopped",
    }
)

# Fallback values for keys instance.yaml's `data_apps:` block may omit —
# mirrors the documented defaults in config/instance.yaml.example so an
# operator who only sets `enabled: true` still gets a working feature.
_CONFIG_DEFAULTS = {
    "runtime_image": "keboolapublic.azurecr.io/data-app-python-js:1.6.5_python-3.13_node-24",
    "subdomain_base": "",
    # Serve hosted apps on the MAIN origin (same origin as the Agnes `/api`)?
    # OFF by default, deliberately: a hosted app runs user-authored JS, and on
    # the main origin that JS shares the viewer's browsing context — it can
    # `fetch('/api/...', {credentials:'include'})` with the viewer's own Agnes
    # session cookie and READ the response (mint a PAT, read admin config),
    # because same-origin reads need no CORS and the `CsrfOriginMiddleware`
    # only refuses CROSS-origin state changes. No response header closes this
    # (a same-origin `window.open`/`<iframe>` to `/api` is DOM-readable and
    # ungoverned by CSP), so the only real fix is origin isolation. Configure
    # `subdomain_base` to serve apps from their own origin (where the existing
    # CORS + CsrfOrigin defenses contain the attack); requests that arrive on a
    # data-app subdomain are always served. The in-chat preview does NOT need
    # this flag — it is served same-origin only for a caller holding a per-app
    # `data-app-preview:<slug>` token (see `data_apps_proxy._same_origin_serving_
    # refused`). This flag is the explicit escape hatch for serving ALL apps
    # same-origin to everyone (trusted authors only) — see
    # `app/api/data_apps_proxy.py` and docs/architecture.md#hosted-data-apps.
    "allow_same_origin": False,
    "default_idle_timeout_s": 1800,
    "default_sleep_mode": "recreate",
    "default_mem_limit": "1g",
    "default_cpus": 1.0,
    "max_apps_per_user": 3,
    "max_idle_timeout_s": 172800,
    "stop_paused_after_s": 14400,
    "code_open_max_bytes": 524288,
    "code_tree_max_entries": 5000,
    "code_upload_max_file_bytes": 5242880,
    "code_upload_max_bytes": 26214400,
    "code_upload_max_files": 500,
    # Container-hardening posture — instance-wide, never per-app-overridable
    # (an app author choosing their own sandbox escape hatch would defeat the
    # point). `cap_drop: ALL` / `no-new-privileges` are unconditional and have
    # no knob; only these two are configurable. `container_read_only` is off
    # by default because the read-only rootfs needs a tmpfs list verified
    # against the shipped nginx+supervisord runtime image — see
    # `src/data_apps/spec.py::build_container_spec`.
    "container_read_only": False,
    "container_pids_limit": 512,
    # Where a hosted app's outbound traffic goes. The allowlist the proxy
    # applies is static (`docker-compose.yml`); only the address is read here.
    "egress_proxy_url": EGRESS_PROXY_URL,
    # Deploy-time exposure scan (#1946, `src/data_apps/deploy_check.py`) —
    # warn-first: `warn` surfaces findings alongside a deploy that still
    # runs, `block` refuses the deploy on any finding, `off` skips the scan
    # entirely. A plain config key, not a switches.py entry — it's a
    # three-way mode, not a feature flag (see `_deploy_check_mode`).
    "deploy_checks": "warn",
    "deploy_wait_seconds": 30,
    "credential_refresh_days": 30,
    "credential_expiry_warning_days": 14,
    # App-owned tables (data-apps write-back path, task C) — flat integer
    # caps read by `src.data_apps.tables_service.TableLimits.from_config`.
    # Plain ints, not switches — see `config/instance.yaml.example`'s
    # `data_apps:` block for the documented meaning of each.
    "tables_max_tables_per_app": 20,
    "tables_max_columns_per_table": 200,
    "tables_max_rows_per_request": 1000,
    "tables_max_request_bytes": 5242880,
    "tables_max_bytes_per_app": 2147483648,
    "tables_inline_compact_threshold": 256,
    "tables_max_parts_per_table": 4096,
    "tables_compact_after_hours": 6,
    "tables_compact_max_bytes": 4294967296,
    "files_max_file_bytes": 10485760,
    "files_max_files_per_app": 1000,
    "files_max_total_bytes_per_app": 1073741824,
}

# `POST /api/data-apps` quota-check-then-create serialization. Short TTL —
# the lease is only held for the duration of one create request, never
# renewed; ttl_s is a crash-safety backstop, not the expected hold time.
_CREATE_LEASE_TTL_S = 10
_CREATE_LEASE_RETRIES = 3
_CREATE_LEASE_RETRY_DELAY_S = 0.1


def _runner() -> RunnerClient:
    return RunnerClient()


def _acquire_create_lease(user_id: str) -> tuple[bool, str, str]:
    """Serialize concurrent `POST /api/data-apps` calls for the same user so
    the count-then-create quota check can't race (two concurrent requests
    both observe `count < max_apps_per_user` and both proceed, landing the
    user over quota).

    Returns `(held, lease_name, holder)`. `held=False` with no exception
    means either the coordination backend is unavailable (single-process
    dev fallback: proceed unserialized rather than hard-fail create
    entirely) — logged, not raised. Once retries are exhausted against a
    lease actually held by a concurrent request, raises 409
    `create_in_progress` instead of returning.
    """
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from app.coordination.leases import default_holder_id

    lease_name = f"dataapp:create:{user_id}"
    holder = default_holder_id()
    try:
        for attempt in range(_CREATE_LEASE_RETRIES):
            if coordination().lease_acquire(lease_name, holder, ttl_s=_CREATE_LEASE_TTL_S):
                return True, lease_name, holder
            if attempt < _CREATE_LEASE_RETRIES - 1:
                time.sleep(_CREATE_LEASE_RETRY_DELAY_S)
    except CoordinationUnavailable:
        logger.warning("create-lease: coordination backend unavailable; proceeding unserialized")
        return False, lease_name, holder
    raise HTTPException(status_code=409, detail="create_in_progress")


def _release_create_lease(lease_name: str, holder: str) -> None:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        coordination().lease_release(lease_name, holder)
    except CoordinationUnavailable:
        pass


# `POST /{slug}/deploy`, `POST /{slug}/stop`, `DELETE /{slug}`, the
# scheduler's idle-reap sweep, and the ingress proxy's wake-on-request path
# (`_trigger_wake` in `app/api/data_apps_proxy.py`) all end up calling the
# runner sidecar's `up()`/`stop()` for the same slug.
# `services/apps_runner/api.py::up()` does an unlocked check-then-act (get
# old container -> remove -> run new) — two of these calls racing for the
# same slug can both observe the same "old" container and both call
# `containers.run(...)`, landing two containers fighting over the same
# name/network. `dataapp:op:{slug}` is the single lease shared by all these
# call sites so at most one runner-mutating operation is ever in flight per
# app. The idle-reap sweep uses the non-blocking `try_acquire_op_lease`
# directly (skip-and-retry-next-tick) rather than `require_op_lease`
# (retry-then-409) since it has no HTTP caller to return an error to.
#
# It intentionally lives here rather than inside `redeploy_current`:
# `_trigger_wake` and `deploy_data_app` both call `redeploy_current`, and
# each already holds this lease itself before doing so — acquiring it
# again inside `redeploy_current` would be a self-deadlock (`lease_acquire`
# is not reentrant for the same holder, see `CoordinationBackend`'s
# docstring).
#
# The TTL is DERIVED from the runner client's `up` budget rather than being a
# flat number of its own: the lease has to outlive the longest operation it
# serializes, or it stops serializing anything. A cold host pulls the ~1.3 GB
# runtime image inside `runner.up()` — budgeted at `up_timeout()` (600 s by
# default, `APPS_RUNNER_UP_TIMEOUT` for slower links) — so a flat 120 s lease
# would lapse mid-deploy and let a concurrent deploy/stop/delete/wake in on
# exactly the app whose container is still being created: the unlocked
# check-then-act race in `services/apps_runner/api.py::up()` that this lease
# exists to prevent. The wake path (`_trigger_wake`) releases the lease
# explicitly once its own work completes (see that function's docstring),
# but only THEN — for as long as the wake is actually in flight, the TTL
# is still the only thing holding the lease, so an under-sized TTL is not
# merely a narrow window there but the whole guarantee.
#
# The margin covers everything `deploy_data_app` does around the runner call
# (token mint, spec build, state writes) inside the same lease.
_OP_LEASE_MARGIN_S = 60.0
_OP_LEASE_RETRIES = 3
_OP_LEASE_RETRY_DELAY_S = 0.1


def op_lease_ttl_s() -> float:
    """TTL for `dataapp:op:{slug}`, always above the runner's `up` budget.

    Read at acquire time (not import time) so an operator's
    `APPS_RUNNER_UP_TIMEOUT` is honored without a code change.
    """
    return up_timeout() + _DEPLOY_WAIT_MAX_S + _OP_LEASE_MARGIN_S


def _op_lease_name(slug: str) -> str:
    return f"dataapp:op:{slug}"


def try_acquire_op_lease(slug: str) -> tuple[bool, str]:
    """One non-blocking attempt to acquire the per-slug op lease.

    Used by `_trigger_wake`, which must never block the ingress request
    on another in-flight operation — losing the race just means
    returning immediately (the caller renders the holding page either
    way), same as the wake-specific lease this replaces. Synchronous
    endpoints that need retry-then-409 semantics instead call
    `require_op_lease`.

    Returns `(acquired, holder)`. On `CoordinationUnavailable` (no
    cross-process backend configured), treats the lease as acquired —
    single-process dev fallback: proceed unserialized rather than
    refusing the operation just because coordination happens to be down.
    """
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from app.coordination.leases import default_holder_id

    holder = default_holder_id()
    try:
        acquired = coordination().lease_acquire(_op_lease_name(slug), holder, ttl_s=op_lease_ttl_s())
    except CoordinationUnavailable:
        logger.warning("data app %s: op lease unavailable, proceeding unserialized", slug, exc_info=True)
        return True, holder
    return acquired, holder


def release_op_lease(slug: str, holder: str) -> None:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        coordination().lease_release(_op_lease_name(slug), holder)
    except CoordinationUnavailable:
        pass


def require_op_lease(slug: str) -> str:
    """Synchronous-endpoint policy for `deploy_data_app`/`stop_data_app`: a
    few quick retries against `try_acquire_op_lease`, then 409
    `operation_in_progress` if the lease is still held by someone else
    (a concurrent deploy/stop request, or an in-flight wake). The retries
    only smooth over near-simultaneous requests about to release on their
    own — a genuinely in-flight operation (e.g. a wake's backgrounded
    redeploy, held for up to `op_lease_ttl_s()`) is expected to make the
    caller retry later, not block the request for the full TTL.

    Returns the holder id to pass to `release_op_lease` in a `finally`.
    """
    holder = ""
    for attempt in range(_OP_LEASE_RETRIES):
        acquired, holder = try_acquire_op_lease(slug)
        if acquired:
            return holder
        if attempt < _OP_LEASE_RETRIES - 1:
            time.sleep(_OP_LEASE_RETRY_DELAY_S)
    raise HTTPException(status_code=409, detail="operation_in_progress")


def _deploy_lease(slug: str, row: dict) -> str:
    if not row.get("is_draft"):
        return require_op_lease(slug)
    from app.services.data_app_code import pause_for_reload, reload_running

    deadline = time.monotonic() + op_lease_ttl_s()
    while True:
        try:
            return require_op_lease(slug)
        except HTTPException:
            if not reload_running(slug) or time.monotonic() >= deadline:
                raise
            pause_for_reload()


def _audience_lease_name(slug: str) -> str:
    return f"dataapp:audience:{slug}"


@contextlib.contextmanager
def audience_lease(slug: str) -> Iterator[None]:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from app.coordination.leases import default_holder_id

    holder = default_holder_id()
    name = _audience_lease_name(slug)
    acquired = False
    try:
        for attempt in range(_OP_LEASE_RETRIES):
            acquired = coordination().lease_acquire(name, holder, ttl_s=op_lease_ttl_s())
            if acquired:
                break
            if attempt < _OP_LEASE_RETRIES - 1:
                time.sleep(_OP_LEASE_RETRY_DELAY_S)
        else:
            raise HTTPException(status_code=409, detail="operation_in_progress")
    except CoordinationUnavailable:
        logger.warning("data app %s: audience lease unavailable, proceeding unserialized", slug, exc_info=True)
    try:
        yield
    finally:
        if acquired:
            with contextlib.suppress(CoordinationUnavailable):
                coordination().lease_release(name, holder)


def _effective_config() -> dict:
    return {**_CONFIG_DEFAULTS, **get_data_apps_config()}


def _deploy_check_mode() -> str:
    """`data_apps.deploy_checks` — `warn` (default) / `block` / `off`. Any
    other configured value falls back to `warn` rather than silently
    disabling the scan on a typo."""
    mode = _effective_config().get("deploy_checks", "warn")
    return mode if mode in ("warn", "block", "off") else "warn"


_DEPLOY_WAIT_MAX_S = 120.0
_DEPLOY_WAIT_DEFAULT_S = 30.0
_DEPLOY_POLL_INTERVAL_S = 1.0
_DEPLOY_DEAD_GRACE_S = 5.0


def _deploy_wait_seconds() -> float:
    raw = _effective_config().get("deploy_wait_seconds", _DEPLOY_WAIT_DEFAULT_S)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return _DEPLOY_WAIT_DEFAULT_S
    if not math.isfinite(value):
        return _DEPLOY_WAIT_DEFAULT_S
    return max(0.0, min(value, _DEPLOY_WAIT_MAX_S))


def _await_container_ready(slug: str, budget_s: float) -> str:
    if budget_s <= 0:
        return "starting"
    deadline = time.monotonic() + budget_s
    dead_grace = min(_DEPLOY_DEAD_GRACE_S, budget_s / 2)
    dead_since: float | None = None
    while True:
        try:
            status = _runner().status(slug)
        except (RunnerUnavailable, RunnerError):
            status = None
        if status is not None and status.get("ready"):
            return "ready"
        if status is not None and status.get("container") in ("stopped", "absent"):
            now = time.monotonic()
            dead_since = now if dead_since is None else dead_since
            if now - dead_since >= dead_grace:
                return "failed"
        else:
            dead_since = None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "starting"
        time.sleep(min(_DEPLOY_POLL_INTERVAL_S, remaining))


def same_origin_serving_allowed() -> bool:
    """Whether hosted apps may be served on the MAIN origin (same origin as
    the Agnes `/api`), where a hosted app's JS shares the viewer's session.

    Off by default (`data_apps.allow_same_origin`, or
    ``AGNES_DATA_APPS_ALLOW_SAME_ORIGIN``); see `_CONFIG_DEFAULTS` for why
    same-origin serving is unsafe. The proxy calls this to decide whether a
    request that did NOT arrive on a data-app subdomain may be served
    (`app/api/data_apps_proxy.py`). A request that arrived on a subdomain is
    already on an isolated origin and is served regardless of this flag.

    Resolved through the switch registry (`app/switches.py::SWITCHES`,
    entry ``data_apps_allow_same_origin``) rather than a hand-rolled
    env/config pair — the CONTRIBUTING.md sync-map's "new user-visible
    switch" rule, and what puts the flag in the `/admin/server-config`
    inventory with its lock reason.
    """
    from app.switches import switch_value

    return bool(switch_value("data_apps_allow_same_origin"))


def hosted_serving_possible() -> bool:
    """Whether this deployment can serve a hosted app to a browser AT ALL,
    independent of any one app's state.

    ``data_apps_proxy._same_origin_serving_refused`` runs BEFORE the per-state
    branches, so with neither an isolated origin nor the operator's same-origin
    opt-in it refuses a ``running`` app exactly as readily as a sleeping one:
    every request lands on the main origin and gets the 403 "cannot be served
    here" page. An instance with ``subdomain_base`` set is fine, because that is
    the host ``_app_url`` then hands out — the click arrives on the subdomain.

    (The proxy also lets a ``data-app-preview:<slug>`` token through, but that
    is the in-chat preview iframe minting its own short-TTL token, not anything
    a link on a page can carry — so it has no bearing on whether offering that
    link is honest.)

    Two callers, one definition: :func:`same_origin_serving_warning` reports
    this at startup, and ``_serialize``'s ``reachable`` uses it so the UI never
    offers a link the gate would refuse (Devin Review on #2336).
    """
    if same_origin_serving_allowed():
        return True
    return bool((_effective_config().get("subdomain_base") or "").strip())


def same_origin_serving_warning() -> str | None:
    """A startup warning when hosted apps are enabled but will be refused at
    serve time for lack of an isolated origin, else ``None``.

    Fires when ``data_apps.enabled`` is on and :func:`hosted_serving_possible`
    is false. Kept pure so it is unit-testable; the app lifespan logs it
    (`app/main.py`).
    """
    if not feature_enabled("data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False):
        return None
    if hosted_serving_possible():
        return None
    return (
        "data_apps.enabled is on but hosted apps will NOT be served: same-origin "
        "serving is disabled and no data_apps.subdomain_base is configured. Serve apps "
        "from an isolated origin (set data_apps.subdomain_base), or accept same-origin "
        "serving with data_apps.allow_same_origin=true / "
        "AGNES_DATA_APPS_ALLOW_SAME_ORIGIN=1 (a hosted app's JS then runs with the "
        "viewer's session — trusted authors only)."
    )


def _audit(
    conn: duckdb.DuckDBPyConnection,
    actor_id: str,
    action: str,
    resource: str,
    params: dict | None = None,
) -> None:
    try:
        audit_repo().log(user_id=actor_id, action=action, resource=resource, params=params)
    except Exception:
        logger.warning("audit log failed for %s/%s", action, resource)


def _purge_app_files(app_id: str) -> dict[str, int]:
    from src.data_apps import files_service
    from src.repositories import RequiresPostgresBackend

    try:
        return files_service.purge_all_for_app(app_id)
    except RequiresPostgresBackend:
        return {"deleted": 0, "failed": 0}
    except Exception as exc:  # noqa: BLE001
        logger.warning("_purge_app_files: lookup failed for app %s: %s", app_id, exc)
        return {"deleted": 0, "failed": 0}


def _purge_app_screenshots(app_id: str) -> int:
    from app.render import app_screenshots

    if not use_pg():
        return 0
    return app_screenshots.purge_app(app_id)


def _deployment_mode(row: dict) -> str:
    return "dev" if row.get("is_draft") else "prod"


def _deployment_ref(row: dict) -> str:
    if row.get("is_draft"):
        return row.get("draft_branch") or ""
    return row.get("repo_branch") or "main"


def _begin_deployment(
    row: dict,
    *,
    sha: str,
    trigger: str,
    triggered_by: str,
    rollback_of: str | None = None,
) -> str | None:
    from src.data_apps import deployments
    from src.repositories import RequiresPostgresBackend, data_app_deployments_repo

    try:
        record = data_app_deployments_repo().begin(
            app_id=row["id"],
            sha=deployments.cap_sha(sha),
            mode=_deployment_mode(row),
            ref=_deployment_ref(row),
            trigger=trigger,
            triggered_by=triggered_by,
            rollback_of=rollback_of,
            keep=deployments.keep_limit(),
        )
    except RequiresPostgresBackend:
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not record deployment start for data app %s: %s", row.get("slug"), exc)
        return None
    return record["id"]


def _capture_log_tail(slug: str) -> str:
    from src.data_apps import deployments

    try:
        return deployments.cap_log_tail(_runner().logs(slug, deployments.LOG_TAIL_LINES))
    except Exception:  # noqa: BLE001
        return ""


def _finish_deployment(
    deployment_id: str | None,
    row: dict,
    *,
    state: str,
    sha: str | None = None,
    error: str = "",
    deploy_check: dict | None = None,
) -> bool:
    if deployment_id is None:
        return False
    from src.data_apps import deployments
    from src.repositories import data_app_deployments_repo

    try:
        finished = data_app_deployments_repo().finish(
            deployment_id,
            state=state,
            sha=deployments.cap_sha(sha) if sha is not None else None,
            error=deployments.cap_error(error),
            deploy_check=deployments.summarize_deploy_check(deploy_check),
            log_tail=_capture_log_tail(row["slug"]),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not record deployment result for data app %s: %s", row.get("slug"), exc)
        return False
    app_alerts.emit_deploy_result(row, finished)
    from app.render import app_screenshots

    app_screenshots.on_deployment_finished(finished)
    return True


def _op_lease_held(slug: str) -> bool:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        return coordination().lease_owner(_op_lease_name(slug)) is not None
    except CoordinationUnavailable:
        return False


def _finish_pending_deployment(row: dict) -> None:
    from src.repositories import data_app_deployments_repo

    try:
        if _op_lease_held(row["slug"]):
            return
        latest = data_app_deployments_repo().latest(row["id"])
        if latest is not None and latest["state"] == "deploying":
            _finish_deployment(latest["id"], row, state="succeeded", sha=row.get("deployed_sha") or latest["sha"])
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not finalize pending deployment for data app %s: %s", row.get("slug"), exc)


def _fail_pending_deployment(row: dict, error: str) -> bool:
    from src.repositories import data_app_deployments_repo

    try:
        latest = data_app_deployments_repo().latest(row["id"])
        if latest is not None and latest["state"] == "deploying":
            return _finish_deployment(latest["id"], row, state="failed", error=error)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not fail pending deployment for data app %s: %s", row.get("slug"), exc)
    return False


@contextlib.contextmanager
def recorded_deployment(row: dict, *, sha: str, trigger: str, triggered_by: str):
    from src.data_apps import deployments

    deployment_id = _begin_deployment(row, sha=sha, trigger=trigger, triggered_by=triggered_by)
    try:
        with app_alerts.deploy_scope(deployment_id is not None):
            yield
    except BaseException as exc:
        _finish_deployment(deployment_id, row, state="failed", error=deployments.failure_text(exc))
        raise
    _finish_deployment(deployment_id, row, state="succeeded")


def _purge_app_deployments(app_id: str) -> None:
    from src.repositories import RequiresPostgresBackend, data_app_deployments_repo

    try:
        data_app_deployments_repo().delete_for_app(app_id)
    except RequiresPostgresBackend:
        return
    except Exception as exc:  # noqa: BLE001
        logger.warning("_purge_app_deployments: delete failed for app %s: %s", app_id, exc)


def _purge_app_jobs(row: dict) -> int:
    from app.services import data_app_jobs

    try:
        return data_app_jobs.purge_for_app(row)
    except Exception as exc:
        logger.warning("_purge_app_jobs: purge failed for app %s: %s", row.get("slug"), exc)
        return 0


def _stop_job_runs(row: dict) -> None:
    from app.services import data_app_jobs

    try:
        data_app_jobs.stop_running_runs(row)
    except Exception as exc:
        logger.warning("_stop_job_runs: stopping runs failed for app %s: %s", row.get("slug"), exc)


def _revoke_job_credentials(row: dict) -> None:
    from app.services.data_app_jobs import revoke_running_run_credentials

    revoke_running_run_credentials(row)


def _apply_jobs(row: dict, payload: DeployRequest, sha: str, deployment_id: str | None, actor_id: str) -> dict:
    from app.services import data_app_jobs

    return data_app_jobs.apply_on_deploy(
        row, dev_mode=payload.mode == "dev", sha=sha, deployment_id=deployment_id, actor_id=actor_id
    )


def _purge_app_collaborators(app_id: str) -> None:
    from src.repositories import RequiresPostgresBackend, data_app_collaborators_repo

    try:
        data_app_collaborators_repo().delete_for_app(app_id)
    except RequiresPostgresBackend:
        return
    except Exception as exc:  # noqa: BLE001
        logger.warning("_purge_app_collaborators: delete failed for app %s: %s", app_id, exc)


def _purge_app_nav_pins(slug: str) -> None:
    from src.repositories import RequiresPostgresBackend, nav_pins_repo

    try:
        nav_pins_repo().delete_for_app(slug)
    except RequiresPostgresBackend:
        return
    except Exception as exc:
        logger.warning("_purge_app_nav_pins: delete failed for app %s: %s", slug, exc)


def _purge_app_menu_section(slug: str) -> None:
    from src.repositories import RequiresPostgresBackend, app_menu_sections_repo

    try:
        app_menu_sections_repo().delete_for_app(slug)
    except RequiresPostgresBackend:
        return
    except Exception as exc:
        logger.warning("_purge_app_menu_section: delete failed for app %s: %s", slug, exc)


def _last_deployment_summary(app_id: str, *, viewer: bool) -> dict | None:
    from src.repositories import RequiresPostgresBackend, data_app_deployments_repo

    try:
        latest = data_app_deployments_repo().latest(app_id)
    except RequiresPostgresBackend:
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("_last_deployment_summary failed for app %s: %s", app_id, exc)
        return None
    if latest is None:
        return None
    finished = latest["finished_at"]
    summary = {
        "sha": latest["sha"],
        "state": latest["state"],
        "finished_at": finished.isoformat() if finished is not None else None,
    }
    if not viewer:
        summary = {"id": latest["id"], **summary}
    return summary


def _purge_app_tables(row: dict, actor_id: str) -> list[str]:
    from src.data_apps import tables_service

    try:
        return tables_service.purge_all_for_app(
            row, actor_id, limits=tables_service.TableLimits.from_config(_effective_config())
        )
    except RequiresPostgresBackend:
        return []
    except Exception as exc:  # noqa: BLE001
        logger.warning("delete_data_app: table purge failed for %s (continuing): %s", row.get("slug"), exc)
        return []


def _tables_left_in_catalog(app_id: str) -> list[str]:
    """View names of any `data_app_tables` rows still declared for `app_id`
    after the delete's table purge — informational only for the
    `data_app.delete` audit row (a table that could not be removed, e.g. one
    that is a member of a data package, stays for an admin to purge via
    `DELETE .../tables/{table}`).

    `[]` on a DuckDB app-state instance, where the PG-only `data_app_tables`
    repo raises `RequiresPostgresBackend` (A3 PG-first ratchet) — audit
    enrichment must never turn a working delete into a 500.
    """
    from src.repositories import RequiresPostgresBackend, data_app_tables_repo

    try:
        return [row["view_name"] for row in data_app_tables_repo().list_for_app(app_id)]
    except RequiresPostgresBackend:
        return []
    except Exception as exc:  # noqa: BLE001 — audit enrichment must not break delete
        logger.warning("_tables_left_in_catalog: lookup failed for app %s: %s", app_id, exc)
        return []


#: Default-deny; admins short-circuit. Rationale and the full list of
#: surfaces: docs/RBAC.md -> "Authoring an app is its own capability".
_AUTHORING_RESOURCE_ID = "data_app_authoring"
require_data_app_authoring = require_resource_access(ResourceType.DATA_APP_AUTHORING, _AUTHORING_RESOURCE_ID)


def _has_data_app_authoring(user: dict) -> bool:
    """Whether *user* holds the authoring capability. One definition, in
    ``app.auth.access``; see ``has_resource_access`` for why the async callers
    reach it through ``run_in_threadpool``."""
    return has_resource_access(user, ResourceType.DATA_APP_AUTHORING, _AUTHORING_RESOURCE_ID)


def _require_data_app_authoring(user: dict) -> None:
    """The gate, for a handler that must read the body before it knows the
    gate applies. See ``require_data_app_authoring`` for what it protects."""
    if not _has_data_app_authoring(user):
        raise HTTPException(
            status_code=403,
            detail=access_denied_detail(ResourceType.DATA_APP_AUTHORING, _AUTHORING_RESOURCE_ID),
        )


def _feature_gate() -> None:
    if not feature_enabled("data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False):
        raise HTTPException(status_code=404, detail="data_apps_disabled")


def _can_view(user: dict, row: dict) -> bool:
    """Owner | Admin | group grant — delegates to the one shared definition
    (``app.auth.data_app_viewer.can_view_data_app``) so the viewer-token
    resolver's live re-check and this control plane can never drift."""
    return can_view_data_app(user["id"], row)


def _require_owner_or_admin(user: dict, row: dict) -> None:
    if user["id"] == row["owner_user_id"] or is_user_admin(user["id"]):
        return
    raise HTTPException(status_code=403, detail="forbidden")


def _can_edit(user: dict, row: dict) -> bool:
    return can_edit_data_app(user["id"], row)


def _require_app_editor(user: dict, row: dict) -> None:
    if not _can_edit(user, row):
        raise HTTPException(status_code=403, detail="forbidden")


def _my_role(user: dict, row: dict) -> str:
    return data_app_role(user["id"], row)


def _collaborator_blocked_from_data_packages(user: dict, row: dict) -> bool:
    return (
        _my_role(user, row) == "collaborator" and row.get("repo_mode") != "linked" and data_identity_of(row) == "owner"
    )


def _collaborating_app_ids(user: dict) -> set[str]:
    from src.repositories import RequiresPostgresBackend, data_app_collaborators_repo, user_group_members_repo

    try:
        return data_app_collaborators_repo().app_ids_for_user(
            user["id"], user_group_members_repo().list_groups_for_user(user["id"])
        )
    except RequiresPostgresBackend:
        return set()


def _role_from_parts(user_id: str, row: dict, is_admin: bool, collaborates: bool) -> str:
    if user_id == row["owner_user_id"]:
        return "owner"
    if is_admin:
        return "admin"
    return "collaborator" if collaborates else "viewer"


def _trash_visible_to(user: dict | None, row: dict) -> bool:
    from app.auth.elevation import admin_reach

    if not isinstance(user, dict):
        return False
    return user["id"] == row["owner_user_id"] or admin_reach(user)


def _get_row_or_404(
    slug: str, *, allow_hidden: bool = False, user: dict | None = None, allow_trashed: bool = False
) -> dict:
    row = data_apps_repo().get_by_slug(slug, include_trashed=True)
    if not row:
        raise HTTPException(status_code=404, detail="data_app_not_found")
    if row.get("trashed_at") is not None:
        if not _trash_visible_to(user, row):
            raise HTTPException(status_code=404, detail="data_app_not_found")
        if not allow_trashed:
            raise HTTPException(
                status_code=409,
                detail={"error": "data_app_trashed", "message": "The app is in trash. Restore it first."},
            )
    # A soft-deleted linked app (its upstream config disappeared) is hidden from
    # the list; keep it hidden from every by-slug surface too (detail, PATCH,
    # and the hosted-only op endpoints, which linked rows never reach anyway),
    # so a stale grant can't still read/operate on a gone app. Its row + grants
    # persist for a lossless re-link when the upstream app reappears.
    #
    # `allow_hidden` is for DELETE alone: purging a retired row (and its
    # lingering grants) is exactly what an admin needs to do to a hidden app,
    # so the read-side 404 must not make it permanently undeletable (Devin
    # Review on #1116).
    if row.get("state") == "linked_hidden" and not allow_hidden:
        raise HTTPException(status_code=404, detail="data_app_not_found")
    return row


def _trash_gate() -> None:
    _require_trash_backend()


def _require_trash_backend() -> None:
    if not use_pg():
        raise HTTPException(status_code=501, detail="postgres_backend_required")


def _reject_linked(row: dict) -> None:
    """400 for hosted-only lifecycle actions on an externally-hosted row.

    `state` doubles as the reconciler's scope filter (`state='linked'`), so a
    stop/deploy that rewrote it would knock the row out of the sync's control
    permanently — the app could never be retired (`linked_hidden`) again after
    disappearing upstream, leaving users a dead Open link (Devin Review on
    #1116). Agnes hosts nothing for a linked app anyway; the runner has no
    container to act on.
    """
    if row.get("repo_mode") == "linked":
        raise HTTPException(
            status_code=400,
            detail=f"linked_app_not_hosted: this app runs outside {get_instance_brand_short()} — deploy/stop/logs do not apply",
        )


def _app_url(slug: str, cfg: dict) -> str:
    base = (cfg.get("subdomain_base") or "").strip()
    if base:
        return f"https://{slug}.{base}/"
    return f"/apps/{slug}/"


#: App states the ingress proxy will actually serve a viewer from — straight
#: through (``running``) or via the holding page while the container comes up
#: (``sleeping`` wakes on request, ``deploying`` is already on its way). Every
#: other state answers 409 there and can only be left by a redeploy, which is
#: owner/Admin-only — so a viewer offered a link to one has nothing to click
#: and no way to fix it.
#:
#: Mirrors the branch table in ``app/api/data_apps_proxy.py::proxy_app``, and
#: is pinned against it by
#: ``tests/test_data_apps_proxy.py::test_reachable_states_matches_what_the_proxy_actually_serves``.
#: The UI reads this through ``_serialize``'s ``reachable`` rather than
#: restating it: both app templates used to test ``state == 'running'`` alone,
#: so a sleeping app — the one non-running state a viewer CAN wake — rendered a
#: dead ``<code>`` instead of a link.
REACHABLE_STATES: frozenset[str] = frozenset({"running", "sleeping", "deploying"})


_STATE_LABELS: dict[str, str] = {
    "created": "not deployed",
}


def state_label(state: str | None) -> str:
    return _STATE_LABELS.get(state or "", state or "")


def _size_fields(row: dict) -> tuple[str, dict]:
    try:
        name, size = sizes.resolve(row)
    except ValueError:
        return sizes.CUSTOM_SIZE, {
            "memory": row.get("mem_limit") or sizes.SIZES[sizes.DEFAULT_SIZE].mem_limit,
            "cpus": None,
        }
    return name, sizes.resources(size)


def _service_account_ref(account_id: str | None) -> dict | None:
    if account_id is None:
        return None
    account = users_repo().get_by_id(account_id)
    return {
        "id": account_id,
        "name": account.get("name") if account else None,
        "active": bool(account.get("active", True)) if account else False,
    }


def _serialize(row: dict, cfg: dict | None = None, *, include_env: bool = False) -> dict:
    cfg = cfg if cfg is not None else _effective_config()
    out = {k: v for k, v in row.items() if k not in ("secrets_enc", "service_token_id")}
    if not include_env:
        out["env"] = None
    kind = "linked" if row.get("repo_mode") == "linked" else "hosted"
    out["kind"] = kind
    out["state_label"] = state_label(row.get("state"))
    # A linked app opens at its external URL (Agnes doesn't proxy it); a hosted
    # app opens at the reverse-proxy path. `effective_description` lets the admin
    # override the synced description without the next sync clobbering it.
    out["url"] = (row.get("external_url") or "") if kind == "linked" else _app_url(row["slug"], cfg)
    # One definition of "the description a reader sees" — an empty override is
    # a deliberate clear, and the inline `or` chain that used to sit here
    # silently disagreed with it (Devin Review on #2549).
    out["effective_description"] = effective_description(row)
    # Whether offering this app's URL as a link is honest. A linked app opens at
    # its external URL and is never proxied by us, so its reachability is not
    # ours to judge. A hosted app has to clear BOTH of the proxy's gates: the
    # deployment must be able to serve hosted apps at all
    # (`hosted_serving_possible`, checked first there and state-independent),
    # and this app's own state must be one the proxy serves from
    # (REACHABLE_STATES).
    out["reachable"] = (
        True if kind == "linked" else (row.get("state") in REACHABLE_STATES and hosted_serving_possible())
    )
    out["data_identity"] = data_identity_of(row)
    out["service_account"] = _service_account_ref(service_account_of(row))
    # Declarative claim of which data package(s) this app is built on — IDs
    # only, NEVER expanded into package names/descriptions/table lists here:
    # `GET /api/data-packages/*` is admin-gated, this endpoint isn't, and
    # expanding would leak package existence/contents to a viewer with no
    # grant on it (issue #2554, M3). Resolve an ID's contents analyst-side
    # (`agnes stack add data_package <id>` already answers `403 no_grant`).
    out["data_package_ids"] = declared_package_ids_of(row)
    out["usage_tracking"] = usage.tracking_enabled(row)
    out["criticality"] = (row.get("criticality") or 3) if kind == "hosted" else None
    out["size"], out["resources"] = _size_fields(row) if kind == "hosted" else (None, None)
    out["sleep_limits"] = _sleep_limits(cfg) if kind == "hosted" else None
    out["parent_slug"] = None
    if row.get("is_draft") and row.get("parent_app_id"):
        parent = data_apps_repo().get(row["parent_app_id"])
        if parent:
            out["parent_slug"] = parent["slug"]
    return out


#: Fields on ``CreateDataAppRequest`` that only mean something for an app
#: Agnes HOSTS. A ``repo_mode='linked'`` create that SUPPLIES any of them is
#: refused rather than silently dropped: a caller who passed ``repo_url``
#: believes Agnes will clone and serve that repo, and the row it would get
#: back does none of that.
_HOSTED_ONLY_CREATE_FIELDS: tuple[str, ...] = (
    "repo_url",
    "repo_branch",
    "idle_timeout_s",
    "sleep_mode",
    "stop_paused_after_s",
    "size",
)


def _validated_name(raw: str) -> str:
    name = (raw or "").strip()
    if not name:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_name", "message": "The app name cannot be empty.", "max_length": MAX_NAME_CHARS},
        )
    if len(name) > MAX_NAME_CHARS:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invalid_name",
                "message": f"The app name can be at most {MAX_NAME_CHARS} characters.",
                "max_length": MAX_NAME_CHARS,
            },
        )
    return name


def _validated_description(raw: str) -> str:
    if len(raw) > MAX_DESCRIPTION_CHARS:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invalid_description",
                "message": f"The description can be at most {MAX_DESCRIPTION_CHARS} characters.",
                "max_length": MAX_DESCRIPTION_CHARS,
            },
        )
    return raw


def _validate_linked_create(payload: CreateDataAppRequest) -> str:
    """Check a ``repo_mode='linked'`` create body; return the URL to store.

    A linked row is a catalogue entry: an external URL, grants, and nothing
    else. So the URL is mandatory (there is no other way to reach the app),
    it must be an ``http(s)`` URL with a host — it is rendered as a raw href,
    see ``src/data_apps/external_url.py`` — and every hosted-runtime field is
    refused by name.

    Refusal keys on ``model_fields_set`` — what the request actually carried —
    not on comparing the parsed value against the field's default. Comparing
    values cannot tell an omitted field from one supplied with its default, so
    ``{"repo_mode": "linked", "repo_branch": "main"}`` slipped through: the
    caller stated a branch, which is precisely the wrong belief this refusal
    exists to correct, and the value check silently agreed with them (Devin
    Review on #2549). It is also the fragile spelling — changing a default
    would quietly stop rejecting the old one.
    """
    supplied = payload.model_fields_set
    for field in _HOSTED_ONLY_CREATE_FIELDS:
        if field in supplied:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"linked_app_has_no_runtime: '{field}' does not apply to a linked app"
                    f" — it runs outside {get_instance_brand_short()}, which hosts nothing for it"
                ),
            )
    url = (payload.external_url or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="external_url_required")
    if not is_safe_operator_link_url(url):
        raise HTTPException(status_code=400, detail="invalid_external_url")
    return url


def _validated_sleep_mode(value: str | None) -> str | None:
    if value is not None and value not in runtime_settings.SLEEP_MODES:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_sleep_mode", "valid": list(runtime_settings.SLEEP_MODES)},
        )
    return value


_DEPLOY_MODES = ("prod", "dev")
_SHA_RE = _re.compile(r"^[0-9a-fA-F]{4,64}$")


def _validate_deploy_request(payload: DeployRequest) -> None:
    if payload.mode is not None and payload.mode not in _DEPLOY_MODES:
        raise HTTPException(status_code=422, detail={"error": "invalid_deploy_mode", "valid": list(_DEPLOY_MODES)})
    if payload.sha is not None and not _SHA_RE.match(payload.sha):
        raise HTTPException(status_code=400, detail={"error": "invalid_sha"})


def _validated_data_package_ids(ids: list[str]) -> None:
    from src.repositories import data_packages_repo

    seen: set[str] = set()
    duplicates: list[str] = []
    unknown: list[str] = []
    packages = data_packages_repo()
    for package_id in ids:
        if package_id in seen:
            if package_id not in duplicates:
                duplicates.append(package_id)
            continue
        seen.add(package_id)
        if not package_id.strip() or packages.get(package_id) is None:
            unknown.append(package_id)
    if unknown or duplicates:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_data_package_ids", "unknown": unknown, "duplicates": duplicates},
        )


def _reject_env_unset_conflict(payload: PatchDataAppRequest) -> None:
    conflict = sorted(set(payload.env or {}) & set(payload.unset_env or []))
    if conflict:
        raise HTTPException(status_code=422, detail={"error": "env_unset_conflict", "names": conflict})


def _clamp_idle_timeout(value: int | None) -> int | None:
    if value is None:
        return None
    if value < _IDLE_TIMEOUT_MIN or value > _IDLE_TIMEOUT_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"idle_timeout_s must be between {_IDLE_TIMEOUT_MIN} and {_IDLE_TIMEOUT_MAX}",
        )
    return value


def _clamp_stop_paused_after(value: int | None) -> int | None:
    if value is None or value == 0:
        return value
    if value < _STOP_PAUSED_AFTER_MIN or value > _STOP_PAUSED_AFTER_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"stop_paused_after_s must be 0 or between {_STOP_PAUSED_AFTER_MIN} and {_STOP_PAUSED_AFTER_MAX}",
        )
    return value


def _clamp_files_cache_ttl(value: int | None) -> int | None:
    if value is None:
        return None
    if value < _FILES_CACHE_TTL_MIN or value > _FILES_CACHE_TTL_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"files_cache_ttl_s must be between {_FILES_CACHE_TTL_MIN} and {_FILES_CACHE_TTL_MAX}",
        )
    return value


_RUNTIME_SETTING_FIELDS = (
    "idle_timeout_s",
    "sleep_mode",
    "files_cache_ttl_s",
    "criticality",
    "size",
    "env",
    "unset_env",
)


def _runtime_settings_requested(payload: PatchDataAppRequest) -> bool:
    return "stop_paused_after_s" in payload.model_fields_set or any(
        getattr(payload, field) is not None for field in _RUNTIME_SETTING_FIELDS
    )


def _invalid_size(name: str) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={"error": "invalid_app_size", "valid_sizes": list(sizes.SIZES), "got": name},
    )


def _require_pg_for_size() -> None:
    from src.repositories import RequiresPostgresBackend, use_pg

    if not use_pg():
        raise RequiresPostgresBackend("data_app.size")


def _require_admin_for_size(user: dict, name: str) -> None:
    if not is_user_admin(user["id"]):
        raise HTTPException(status_code=403, detail="admin_required_for_app_size")
    if not sizes.is_valid(name):
        raise _invalid_size(name)


def _owner_idle_timeout_limit(cfg: dict) -> int:
    try:
        value = int(cfg.get("max_idle_timeout_s", _IDLE_TIMEOUT_MAX))
    except (TypeError, ValueError):
        return _IDLE_TIMEOUT_MAX
    return max(_IDLE_TIMEOUT_MIN, min(value, _IDLE_TIMEOUT_MAX))


def _owner_pause_allowed() -> bool:
    from app.switches import switch_value

    return bool(switch_value("data_app_owner_pause"))


def _instance_stop_paused_after_s(cfg: dict) -> int:
    default = _CONFIG_DEFAULTS["stop_paused_after_s"]
    raw = cfg.get("stop_paused_after_s", default)
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if value <= 0:
        return 0
    return max(_STOP_PAUSED_AFTER_MIN, min(value, _STOP_PAUSED_AFTER_MAX))


def _stop_paused_after_s(row: dict, cfg: dict) -> int:
    value = row.get("stop_paused_after_s")
    return _instance_stop_paused_after_s(cfg) if value is None else int(value)


def _pause_held_longer(value: int | None, limit: int) -> bool:
    if value is None or limit == 0:
        return False
    return value == 0 or value > limit


def _sleep_limits(cfg: dict) -> dict:
    return {
        "max_idle_timeout_s": _owner_idle_timeout_limit(cfg),
        "owner_pause_allowed": _owner_pause_allowed(),
        "stop_paused_after_s": _instance_stop_paused_after_s(cfg),
        "stop_paused_after_per_app": use_pg(),
    }


def _require_admin_for_sleep_setting(
    user: dict,
    cfg: dict,
    idle_timeout_s: int | None,
    sleep_mode: str | None,
    stop_paused_after_s: int | None = None,
) -> None:
    limit = _owner_idle_timeout_limit(cfg)
    above_limit = idle_timeout_s is not None and idle_timeout_s > limit
    pause_refused = sleep_mode == "pause" and not _owner_pause_allowed()
    pause_limit = _instance_stop_paused_after_s(cfg)
    held_longer = _pause_held_longer(stop_paused_after_s, pause_limit)
    if not (above_limit or pause_refused or held_longer):
        return
    from app.auth.elevation import admin_reach

    if admin_reach(user):
        return
    if above_limit:
        raise HTTPException(
            status_code=403,
            detail={"error": "idle_timeout_above_limit", "max_idle_timeout_s": limit},
        )
    if pause_refused:
        raise HTTPException(status_code=403, detail={"error": "admin_required_for_pause"})
    raise HTTPException(
        status_code=403,
        detail={"error": "stop_paused_after_above_limit", "stop_paused_after_s": pause_limit},
    )


def _plan_runtime_settings(row: dict, payload: PatchDataAppRequest, user: dict) -> tuple[dict, dict, list[str]]:
    _reject_linked(row)
    updates: dict[str, Any] = {}
    changes: dict[str, Any] = {}
    cfg = _effective_config()
    if payload.idle_timeout_s is not None:
        value = _clamp_idle_timeout(payload.idle_timeout_s)
        if value != row.get("idle_timeout_s"):
            _require_admin_for_sleep_setting(user, cfg, value, None)
            updates["idle_timeout_s"] = value
            changes["idle_timeout_s"] = {"from": row.get("idle_timeout_s"), "to": value}
    if payload.sleep_mode is not None and payload.sleep_mode != row.get("sleep_mode"):
        _require_admin_for_sleep_setting(user, cfg, None, payload.sleep_mode)
        updates["sleep_mode"] = payload.sleep_mode
        changes["sleep_mode"] = {"from": row.get("sleep_mode"), "to": payload.sleep_mode}
    if "stop_paused_after_s" in payload.model_fields_set:
        value = _clamp_stop_paused_after(payload.stop_paused_after_s)
        if not use_pg():
            raise RequiresPostgresBackend("data_app.stop_paused_after_s")
        if value != row.get("stop_paused_after_s"):
            _require_admin_for_sleep_setting(user, cfg, None, None, value)
            updates["stop_paused_after_s"] = value
            changes["stop_paused_after_s"] = {"from": row.get("stop_paused_after_s"), "to": value}
    if payload.files_cache_ttl_s is not None:
        value = _clamp_files_cache_ttl(payload.files_cache_ttl_s)
        if not use_pg():
            raise RequiresPostgresBackend("data_app.files_cache_ttl_s")
        if value != (row.get("files_cache_ttl_s") or 0):
            updates["files_cache_ttl_s"] = value
            changes["files_cache_ttl_s"] = {"from": row.get("files_cache_ttl_s") or 0, "to": value}
    if payload.criticality is not None:
        if payload.criticality not in (1, 2, 3):
            raise HTTPException(status_code=400, detail="criticality must be 1, 2 or 3")
        if not use_pg():
            raise RequiresPostgresBackend("data_app.criticality")
        if payload.criticality != (row.get("criticality") or 3):
            updates["criticality"] = payload.criticality
            changes["criticality"] = {"from": row.get("criticality") or 3, "to": payload.criticality}
    redeploy_fields: list[str] = []
    if payload.size is not None:
        _require_admin_for_size(user, payload.size)
        _require_pg_for_size()
        current_name, current = sizes.resolve(row)
        if payload.size != row.get("size"):
            updates["size"] = payload.size
            changes["size"] = {"from": current_name, "to": payload.size}
            if sizes.SIZES[payload.size] != current:
                redeploy_fields.append("size")
    try:
        if payload.env is not None or payload.unset_env is not None:
            to_set = payload.env or {}
            to_unset = payload.unset_env or []
            before = runtime_settings.stored_env(row.get("env"))
            merged = runtime_settings.merge_env(row.get("env"), to_set, to_unset)
            if merged != before:
                updates["env"] = json.dumps(merged)
                changes["env"] = runtime_settings.env_audit_summary(before, to_set, to_unset)
    except runtime_settings.SettingsError as exc:
        raise HTTPException(status_code=422, detail=exc.code) from exc
    if "env" in changes:
        redeploy_fields.append("env")
    return updates, changes, redeploy_fields


def _decrypt_secrets(row: dict) -> dict:
    enc = row.get("secrets_enc")
    if not enc:
        return {}
    try:
        return secret_blob.load(decrypt_secret(enc.encode("ascii")))[0]
    except Exception:
        logger.warning("failed to decrypt secrets for data app %s; deploying with none", row["slug"])
        return {}


def _revoke_service_token(row: dict) -> None:
    """Revoke everything this app's container authenticates with.

    Both credentials, because both callers (an explicit stop and a delete)
    mean "this app is not coming back on its own". The container git token
    used to be left behind here, and being expiry-less it then outlived the
    app itself — a deleted app's repository stayed reachable with a live
    credential. (Devin Review on this PR.)
    """
    _revoke_container_git_tokens_for_row(row)
    token_id = row.get("service_token_id")
    if not token_id:
        return
    try:
        access_token_repo().revoke(token_id)
    except Exception:
        logger.warning("failed to revoke previous service token %s for data app %s", token_id, row["slug"])


def revoke_app_credentials_or_raise(row: dict) -> None:
    _revoke_container_git_tokens_for_row(row, strict=True)
    token_id = row.get("service_token_id")
    if token_id:
        access_token_repo().revoke(token_id)


def _revoke_container_git_tokens_for_row(
    row: dict, *, holders: tuple[str | None, ...] = (), strict: bool = False
) -> None:
    """``_revoke_container_git_tokens`` with the slugs resolved off an app row.

    A draft clones its PARENT's repo, so the scope half of the name is the
    parent's slug — the same resolution `_deploy` does before minting.
    """
    repo_slug = row.get("slug") or ""
    if row.get("is_draft") and row.get("parent_app_id"):
        parent = data_apps_repo().get(row["parent_app_id"])
        if parent:
            repo_slug = parent["slug"]
    if not repo_slug:
        return
    for holder in container_token_holders(row, *holders):
        _revoke_container_git_tokens(holder, repo_slug, row.get("slug") or "", strict=strict)


def container_token_holders(row: dict, *also: str | None) -> list[str]:
    return [h for h in dict.fromkeys((row.get("owner_user_id"), service_account_of(row), *also)) if h]


def _rmtree_config_dir(slug: str) -> None:
    """Best-effort removal of the RUNTIME config dir (``${DATA_DIR}/apps/<slug>``,
    holding the ``config.json`` apps-runner wrote — see ``_resolve_host_path``
    in ``services/apps_runner/api.py``). It carries the now-revoked service
    JWT in plaintext, so it's removed as hygiene on both a full app delete
    (``delete_data_app``) and a single draft delete/cascade
    (``_teardown_draft``). Shared so the two call sites can't drift."""
    apps_dir = os.path.join(os.environ.get("DATA_DIR", "/data"), "apps")
    config_dir = os.path.join(apps_dir, slug)
    # `${DATA_DIR}/apps/git` is the shared bare-repo store, not any one app's
    # config directory (`src.data_apps.git_repos.repo_path`). "git" is refused at
    # create time (`RESERVED_SLUGS`), but a row written before that guard existed
    # would still reach this line, and deleting one app must never be able to
    # destroy every app's git history.
    if os.path.realpath(config_dir) == os.path.realpath(os.path.join(apps_dir, "git")):
        logger.error(
            "refusing to remove the shared bare-repo store for slug %r; "
            "remove the app's row by hand if it really is stale",
            slug,
        )
        return
    try:
        shutil.rmtree(config_dir, ignore_errors=False)
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("failed to remove config dir %s (continuing)", config_dir)


def _drop_slug_grants(slug: str) -> None:
    from src.repositories import resource_grants_repo

    resource_grants_repo().delete_by_resource(ResourceType.DATA_APP.value, slug)


def _claim_fresh_slug(slug: str) -> None:
    remove_app_repo(slug)
    _drop_slug_grants(slug)


def _release_slug(slug: str) -> bool:
    try:
        _drop_slug_grants(slug)
    except (sa_exc.SQLAlchemyError, duckdb.Error):
        logger.warning("failed to remove grants of data app %s", slug, exc_info=True)
    try:
        remove_app_repo(slug)
    except (OSError, ValueError):
        logger.warning("failed to remove git repo of data app %s", slug, exc_info=True)
        return False
    return True


def _mint_service_token(slug: str, holder: dict) -> tuple[str, str]:
    """Mint a PAT for this app's owner, store it via `access_token_repo().create`,
    and return the new token id.

    The `scope: "data-app:<slug>"` claim is ENFORCED: `app/auth/pat_resolver.py`
    admits it only on the data surface an app actually uses (see
    `_DATA_APP_ALLOWED_EXACT` / `_DATA_APP_ALLOWED_SUBTREES` there) and
    fail-closed refuses it everywhere else.

    What the gate does NOT change: within that surface the app still reads
    with the OWNER's grants, evaluated live per request. That is the
    documented trade-off in docs/DEPLOYMENT.md ("granting access to view/open
    an app is an act of publication"), not something a scope can narrow. Table
    access policies also apply as the owner, never as an admin bypass: the
    token is minted with `surface="stack"` (not the repository's `"all"`
    default), so an app owned by an Admin is filtered by any policy attached
    to a table it reads instead of skipping it outright (`src.access_policy
    .is_admin_bypass` follows the credential surface, not merely group
    membership — see docs/table-access-policies.md, "The admin bypass").

    Mirrors `app/api/tokens.py::create_token`'s minting lines exactly (JWT +
    sha256 hash + prefix) — the raw JWT is only handed to `build_config_json`
    (as `#password`/`AGNES_TOKEN`), never returned to the caller.
    """
    token_id = str(uuid.uuid4())
    ttl = timedelta(days=MAX_PAT_TTL_DAYS)
    expires_at = datetime.now(UTC) + ttl
    jwt_token = create_access_token(
        user_id=holder["id"],
        email=holder["email"],
        token_id=token_id,
        typ="pat",
        expires_delta=ttl,
        extra_claims={"scope": f"data-app:{slug}"},
    )
    prefix = token_id.replace("-", "")[:8]
    token_hash = hashlib.sha256(jwt_token.encode()).hexdigest()
    access_token_repo().create(
        id=token_id,
        user_id=holder["id"],
        name=f"data-app:{slug}",
        token_hash=token_hash,
        prefix=prefix,
        expires_at=expires_at,
        surface="stack",
    )
    return token_id, jwt_token


def _mint_container_git_token(
    repo_slug: str,
    app_slug: str,
    owner: dict,
    *,
    lifetime: timedelta | None = None,
    name: str | None = None,
) -> tuple[str, str]:
    """Mint the credential the CONTAINER clones its repo with.

    This has to exist separately from `_mint_service_token`, and the deploy
    path used to reuse that one — which could never work. The git surface
    (`app/api/data_apps_git.py`) is the only caller of `resolve_token_to_user`
    that passes `allow_data_app_git_scope=True`, and it admits exactly the
    `data-app-git:<slug>` scope; a `data-app:<slug>` service token is rejected
    there like anywhere else. So every hosted app's entrypoint got
    ``remote: authentication required`` on its first clone and crash-looped
    forever. Watched end to end on a live instance before this fix: the
    container restarting every few seconds, `git clone` failing, the app row
    stuck in `error`, and nothing in the Agnes log to say why — the rejection
    happens inside the git surface, which does not log a denial.

    - **Scope follows the REPO, not the app.** A draft shares its parent's
      repository, and the git surface pins `scope`'s slug to the repo being
      requested — a token minted for the draft's own slug is refused against
      the parent's repo. Callers pass `repo_slug`, already resolved.
    """
    token_id = str(uuid.uuid4())
    ttl = lifetime or timedelta(days=MAX_PAT_TTL_DAYS)
    expires_at = datetime.now(UTC) + ttl
    jwt_token = create_access_token(
        user_id=owner["id"],
        email=owner["email"],
        token_id=token_id,
        typ="pat",
        expires_delta=ttl,
        extra_claims={"scope": f"data-app-git:{repo_slug}", "git_write": False},
    )
    access_token_repo().create(
        id=token_id,
        user_id=owner["id"],
        name=name or _container_git_token_name(repo_slug, app_slug),
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=expires_at,
    )
    return token_id, jwt_token


def _container_git_token_name(repo_slug: str, app_slug: str) -> str:
    """The name every container git token is created under.

    One literal, because it is also the *key* these tokens are found by when
    they have to be revoked: unlike the service token, whose id is kept on the
    app row (`service_token_id`), this credential had nowhere to be recorded,
    so nothing could revoke it. Keying the sweep on the name avoids a column,
    a migration on both ladders and a parity sibling for a value only this
    module reads.

    It carries BOTH slugs on purpose. The *scope* follows the repo — a draft
    clones its parent's repository, so its token must be minted against the
    parent's slug — but the *ownership* follows the app: a parent and each of
    its drafts hold distinct, simultaneously-live tokens against that one
    repo. Keying only on `repo_slug` would make a draft's deploy revoke the
    parent's live container credential, breaking the parent the next time it
    woke and re-cloned.
    """
    return f"data-app-git:{repo_slug} (container {app_slug})"


def _revoke_container_git_tokens(
    owner_id: str, repo_slug: str, app_slug: str, *, keep: str | None = None, strict: bool = False
) -> None:
    """Revoke this app's container git tokens, optionally sparing the newest.

    Best-effort per token: on the deploy path this runs after a deploy the
    caller already considers successful, and a bookkeeping failure must not
    turn it into an error. (Devin Review on this PR.)
    """
    name = _container_git_token_name(repo_slug, app_slug)
    try:
        tokens = access_token_repo().list_for_user(owner_id, include_revoked=False)
    except Exception:
        if strict:
            raise
        logger.warning("could not list tokens to revoke container git credentials for %s", app_slug, exc_info=True)
        return
    for token in tokens:
        if token.get("name") == name and token.get("id") != keep:
            if strict:
                access_token_repo().revoke(token["id"])
            else:
                _revoke_quietly(token["id"])


def _credential_window_days(key: str) -> int:
    try:
        value = int(_effective_config()[key])
    except (TypeError, ValueError, OverflowError):
        value = _CONFIG_DEFAULTS[key]
    return max(1, min(value, MAX_PAT_TTL_DAYS - 1))


def _credential_datetime(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def rotation_eligible(row: dict) -> bool:
    return (
        not row.get("is_draft")
        and row.get("repo_mode") == "internal"
        and row.get("state") not in ("linked", "linked_hidden")
        and _live_branch_is_deployed(row)
    )


def _live_branch_is_deployed(row: dict) -> bool:
    deployed_sha = row.get("deployed_sha")
    if not deployed_sha:
        return False
    try:
        return resolve_ref(row["slug"], "agnes-live") == deployed_sha
    except Exception:
        logger.warning("could not resolve agnes-live for data app %s", row["slug"], exc_info=True)
        return False


def _container_confirmed_dead(slug: str) -> bool:
    try:
        status = _runner().status(slug)
    except (RunnerUnavailable, RunnerError):
        return False
    return not status.get("ready") and status.get("container") in ("stopped", "absent")


def _app_credentials(row: dict) -> list[tuple[str, dict]]:
    tokens = access_token_repo()
    result = []
    if row.get("service_token_id"):
        service = tokens.get_by_id(row["service_token_id"])
        if service:
            result.append(("service", service))
    repo_slug = row["slug"]
    if row.get("is_draft") and row.get("parent_app_id"):
        parent = data_apps_repo().get(row["parent_app_id"])
        if parent:
            repo_slug = parent["slug"]
    name = _container_git_token_name(repo_slug, row["slug"])
    result.extend(
        ("container_git", token)
        for token in tokens.list_for_user(runtime_principal_id(row), include_revoked=False)
        if token.get("name") == name
    )
    return result


def credential_due(row: dict) -> bool:
    credentials = _app_credentials(row)
    live_kinds = {kind for kind, token in credentials if not token.get("revoked_at")}
    if not {"service", "container_git"} <= live_kinds:
        return True
    now = datetime.now(UTC)
    refresh = _credential_window_days("credential_refresh_days")
    for _, token in credentials:
        if token.get("revoked_at"):
            continue
        expires_at = _credential_datetime(token.get("expires_at"))
        if expires_at is not None:
            if expires_at <= now + timedelta(days=refresh):
                return True
        else:
            created_at = _credential_datetime(token.get("created_at"))
            if created_at is not None and created_at <= now - timedelta(days=MAX_PAT_TTL_DAYS - refresh):
                return True
    return False


_GIT_CREDENTIAL_TTL = timedelta(hours=24)


def mint_git_token(row: dict, *, lineage: dict | None = None, for_user: dict | None = None) -> tuple[str, str]:
    """Mint the raw `data-app-git:<slug>` PAT that `_mint_git_credential`
    embeds, and return ``(token_id, jwt)``.

    Split out because the broker's git leg needs the token WITHOUT a URL: it
    proxies an in-sandbox `git` request to the git surface and attaches the
    credential itself, so the sandbox never holds one (see
    `app/api/broker.py::data_apps_git_broker`). The token id comes back so
    that caller can revoke it the moment the request is done — a per-request
    credential that outlived the request would pile up rows for nothing.
    """
    owner = for_user or users_repo().get_by_id(row["owner_user_id"])
    if not owner:
        raise OwnerNotFoundError(row["owner_user_id"])
    slug = row["slug"]
    token_id = str(uuid.uuid4())
    expires_at = datetime.now(UTC) + _GIT_CREDENTIAL_TTL
    jwt_token = create_access_token(
        user_id=owner["id"],
        email=owner["email"],
        token_id=token_id,
        typ="pat",
        expires_delta=_GIT_CREDENTIAL_TTL,
        extra_claims={"scope": f"data-app-git:{slug}", **(lineage or {})},
    )
    access_token_repo().create(
        id=token_id,
        user_id=owner["id"],
        name=f"data-app-git:{slug}",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=expires_at,
    )
    return token_id, jwt_token


def _collaborator_subject(row: dict, user: dict | None) -> dict | None:
    if user is None or user["id"] == row["owner_user_id"] or is_user_admin(user["id"]):
        return None
    return user


def _require_owner_can_author(row: dict, for_user: dict | None = None) -> None:
    """Refuse to hand out a push credential for an app whose OWNER may not
    author.

    The credential carries the owner's identity, not the caller's, so the git
    surface checks the owner's capability and would refuse the push. Without
    this an admin minting for such an owner gets 200 and a token that cannot
    push. Deliberately NOT inside ``mint_git_token``: the broker mints that
    same token for clone and fetch, and reading an app's source is not
    authoring — ``data_apps_git`` keeps ``upload-pack`` open to the owner for
    exactly that reason.
    """
    if for_user is not None:
        return
    owner = users_repo().get_by_id(row["owner_user_id"])
    if owner is None:
        raise OwnerNotFoundError(row["owner_user_id"])
    if not _has_data_app_authoring(owner):
        raise HTTPException(status_code=409, detail="owner_cannot_author")


def _git_base_url() -> str:
    base = get_public_url() or (os.environ.get("SERVER_URL") or "").strip().rstrip("/") or AGNES_INTERNAL_URL
    if "://" not in base:
        base = f"https://{base}"
    return base


def _mint_git_credential(row: dict, *, lineage: dict | None = None, for_user: dict | None = None) -> str:
    """Mint a PAT scoped `data-app-git:<slug>` for this app's owner and
    return a clone URL with it embedded as `agnes:<jwt>@` basic-auth.

    This is the *agent's* push credential for working on the app's repo —
    independent of (and never stored as) the container's own
    `service_token_id` runtime credential minted by `_mint_service_token`.
    Unlike that one (deliberately unbounded, mirrors upstream's "unlimited
    per-app credentials"), this credential is scoped to a single authoring
    session — it expires after `_GIT_CREDENTIAL_TTL` (24h), stored on both
    the JWT's `exp` claim (via `expires_delta`) and the DB row's
    `expires_at`, kept in sync so neither outlives the other.

    The base URL is `get_public_url()` (same helper `create_data_app` uses
    for its own `git_url`) so the clone URL works from an analyst laptop,
    the MCP tool, or a remote sandbox — none of which can resolve
    `AGNES_INTERNAL_URL` (the in-cluster hostname). Unlike `create_data_app`,
    which falls back to a root-relative path when no public URL is
    configured, this credential must embed `agnes:<jwt>@` into an absolute
    URL with a scheme+host to put the basic-auth in, so an unconfigured
    public URL falls back to `AGNES_INTERNAL_URL` instead (the previous,
    always-internal behavior) rather than a schemeless path. This is
    unrelated to `redeploy_current`'s own `clone_url`, which stays on
    `AGNES_INTERNAL_URL` unconditionally — that one is used *inside* the
    container's config.json, which only ever runs in-cluster.
    """
    _require_owner_can_author(row, for_user)
    _token_id, jwt_token = mint_git_token(row, lineage=lineage, for_user=for_user)
    return _clone_url_with_credential(_git_base_url(), jwt_token, row["slug"])


def _agent_token_reaching_as_admin(row: dict, request: Request, user: dict | None) -> bool:
    return user is not None and is_agent_surface_credential(request) and _my_role(user, row) == "admin"


def _git_url_for_caller(row: dict, request: Request, user: dict | None = None) -> str:
    for_user = _collaborator_subject(row, user)
    if is_chat_session_credential(request):
        _require_owner_can_author(row, for_user)
        return f"$AGNES_SERVER_BASE/data-apps.git/{row['slug']}"
    if is_mcp_connector_credential(request) or _agent_token_reaching_as_admin(row, request, user):
        _require_owner_can_author(row, for_user)
        return f"{_git_base_url()}/data-apps.git/{row['slug']}"
    return _mint_git_credential(row, lineage=request_credential_lineage_claims(request), for_user=for_user)


def _clone_url_with_credential(base: str, jwt_token: str, slug: str) -> str:
    """`<scheme>://agnes:<jwt>@<host>/data-apps.git/<slug>`.

    Its own function so the assembly can be tested without minting a token
    against a real owner. The scheme guard is the reason it needs testing: a
    schemeless base (`host:port`, which compose files do carry in
    ``SERVER_URL``) has nothing for the credential to be injected after, so
    the `replace("://", …)` was a silent no-op and the clone URL went out
    authenticating as nobody — the failure the ``SERVER_URL`` fallback exists
    to prevent, one step further along. Defaulted to https rather than
    rejected: this is a fallback for a value the operator set for something
    else, and refusing it would take away the only working address on that
    box. (Devin Review on this PR.)
    """
    if "://" not in base:
        base = f"https://{base}"
    return f"{base.replace('://', f'://agnes:{jwt_token}@')}/data-apps.git/{slug}"


_PREVIEW_COOKIE_NAME = "adp_preview"


def preview_cookie_name(slug: str, *, secure: bool = False) -> str:
    """Browser cookie name carrying ``slug``'s preview credential.

    Per-app, and that is load-bearing: a browser keys a cookie on
    ``(name, domain, path)``, and the cookie must be ``Path=/`` to reach the
    readiness poll (see `_mint_preview_token`). One shared name at that path
    is therefore ONE jar slot for the whole instance — minting a preview for a
    second app evicts the first app's credential, and because the slug pin
    lives in the token scope the survivor resolves to nothing for the other
    app: its poll 401s forever while the app is healthy. Two chat tabs
    previewing two apps is the ordinary case, not a corner (Devin Review on
    this PR).

    Read-side helper too (`_resolve_proxy_caller`), so it is deliberately
    total — an unknown/malformed slug just yields a name no cookie carries.
    Header-safety is enforced where the header is actually built, at mint.
    """
    return f"{'__Host-' if secure else ''}{_PREVIEW_COOKIE_NAME}_{slug}"


# What a slug may contain before it is interpolated into a `Set-Cookie` NAME.
# Deliberately a character class and not `SLUG_RE`: the only question at that
# point is header safety (no CR/LF, `;`, `=`, space, quote), and `SLUG_RE` also
# imposes a length/shape that legitimately-created rows need not satisfy —
# `keboola_adapter._sanitize` can yield a single character, and refusing to
# serve those apps' previews would be a bug of this fix's own making.
_COOKIE_NAME_SAFE_RE = _re.compile(r"^[A-Za-z0-9_-]+$")


class SlugNotCookieSafeError(ValueError):
    """The mint's deliberate header-safety refusal — and ONLY that.

    A dedicated type so the preview-grant handler can map exactly this
    refusal to 400 ``slug_not_cookie_safe``; a blanket ``except ValueError``
    also swallowed unrelated ``ValueError``s from ``create_access_token`` or
    the repo insert, presenting a 5xx-class backend fault as a bad app name
    (Devin Review on #1321)."""


# Q4 (spec §7/§11): 30-minute default TTL, renewed on every
# `agnes_data_app_preview` call, hard-capped by SessionEnd's best-effort
# revoke (`revoke_preview_tokens_for_user`, called from `app/chat/manager.py`).
_PREVIEW_TOKEN_TTL_S = DATA_APP_PREVIEW_TOKEN_TTL_S


def _preview_claims(
    slug: str, chat_session_id: str | None, parent_token_id: str | None, anchor_claims: dict[str, Any] | None = None
) -> dict[str, Any]:
    from app.auth.session_binding import CARRIED_SESSION_CLAIM

    claims: dict[str, Any] = {"scope": f"{DATA_APP_PREVIEW_SCOPE_PREFIX}{slug}", **(anchor_claims or {})}
    if chat_session_id:
        claims[CARRIED_SESSION_CLAIM] = chat_session_id
    if parent_token_id:
        claims[PARENT_TOKEN_ID_CLAIM] = parent_token_id
    return claims


def _mint_preview_token(
    row: dict,
    requester: dict,
    *,
    ttl_s: int = _PREVIEW_TOKEN_TTL_S,
    chat_session_id: str | None = None,
    parent_token_id: str | None = None,
    anchor_claims: dict[str, Any] | None = None,
    secure: bool = False,
) -> tuple[str, str]:
    """Mint a short-TTL `data-app-preview:<slug>` scoped token for the
    ``requester`` (the RBAC-approved caller who asked for the grant — owner,
    Admin, or a granted viewer, NOT necessarily the app owner) and return
    `(jwt, set_cookie_header)`. Minting under the caller — not the app owner —
    is what lets the SessionEnd revoke (keyed on the chat session's user) find
    and tear down the grant, and keeps proxy-side attribution honest.

    Migration-free by design (Q4): reuses the existing `access_tokens` table
    (`scopes`/`expires_at` already exist) rather than adding TTL state to the
    durable `resource_grants` model. Mirrors `_mint_git_credential` almost
    exactly — same mint-then-persist shape, same JWT `exp` / DB `expires_at`
    pairing so neither outlives the other — except the credential here is a
    view-only capability accepted ONLY by the ingress proxy's serving path
    (`app/api/data_apps_proxy.py`), never the JSON control-plane API (see
    `DATA_APP_PREVIEW_SCOPE_PREFIX`'s fail-closed default in
    `app.auth.pat_resolver.resolve_token_to_user`).

    The cookie is delivered to the browser, never a URL query parameter (an
    iframe `src`'s history/referrer would leak it) — a per-app NAME
    (`preview_cookie_name`) scopes it to exactly the app it authorizes;
    `HttpOnly` keeps it out of the hosted app's own (less-trusted) JS;
    `SameSite=Lax` is enough since the iframe navigation that sends it is a
    plain top-level-adjacent GET, not a cross-site POST.
    """
    slug = row["slug"]
    # BEFORE any side effect. The slug is interpolated into the `Set-Cookie`
    # NAME below, so it is re-checked at mint rather than trusted: every row
    # reaches this through a validated create, and a header built from an
    # unvalidated name is exactly the shape a CRLF injection needs. The check
    # sat after the mint at first, which made the refusal side-effectful — a
    # rejected slug still left a live, unrevoked 30-minute credential row in
    # `access_tokens` that nothing would ever hand out or clean up (Devin
    # Review on this PR). Validate-first makes the refusal free of both the
    # JWT and the row.
    if not _COOKIE_NAME_SAFE_RE.match(slug or ""):
        raise SlugNotCookieSafeError(f"data app slug is not safe in a cookie name: {slug!r}")
    token_id = str(uuid.uuid4())
    ttl = timedelta(seconds=ttl_s)
    expires_at = datetime.now(UTC) + ttl
    jwt_token = create_access_token(
        user_id=requester["id"],
        email=requester["email"],
        token_id=token_id,
        typ="pat",
        expires_delta=ttl,
        extra_claims=_preview_claims(slug, chat_session_id, parent_token_id, anchor_claims),
    )
    access_token_repo().create(
        id=token_id,
        user_id=requester["id"],
        name=f"{DATA_APP_PREVIEW_SCOPE_PREFIX}{slug}",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=expires_at,
    )
    # `Path=/` rather than `/apps/<slug>/`, and the reason is load-bearing: the
    # holding page polls `/api/data-apps/<slug>/readiness`, which is NOT under
    # `/apps/<slug>/`. A browser only attaches a cookie whose `Path` is a prefix
    # of the request path, so the narrower scoping meant the poll went out
    # unauthenticated, 401'd, was swallowed by the template's `catch`, and the
    # preview spun forever while the app was up — the very failure this loop
    # exists to fix (Devin Review on this PR).
    #
    # Widening the path does NOT widen authority: the slug pin lives in the
    # token's own scope (`data-app-preview:<slug>`, checked by
    # `_resolve_proxy_caller`), never in the cookie path, so a cookie sent on
    # more routes still authorizes exactly one app's preview. It stays HttpOnly
    # + SameSite=Lax.
    #
    # What the path WAS silently doing is keeping two apps' cookies apart, so
    # the per-app scoping moves to the cookie NAME instead — see
    # `preview_cookie_name`. The name embeds the slug, which is why the
    # header-safety check at the top of this function exists.
    #
    # Still path-prefix ingress only (the verified default; `subdomain_base`
    # unset). In subdomain mode the app is served on a different origin whose
    # paths start at `/`, so subdomain-mode preview remains a follow-up — it
    # needs a cross-origin cookie the same-origin fetch cannot set.
    name = preview_cookie_name(slug, secure=secure)
    cookie = f"{name}={jwt_token}; Max-Age={max(ttl_s, 0)}; Path=/; SameSite=Lax; HttpOnly"
    if secure:
        cookie += "; Secure"
    return jwt_token, cookie


def revoke_preview_tokens_for_user(user_id: str) -> None:
    """Best-effort revoke of every live `data-app-preview:*` token belonging
    to ``user_id`` — the SessionEnd hard cap alongside
    ``ticket_repo().revoke_session`` (Q4). The 30-minute ``expires_at`` is
    the real backstop (this only tightens the window a chat session's
    preview grants stay usable after the session ends); a failure here must
    never block the caller's own teardown, so every exception is swallowed.

    Reuses ``access_token_repo().list_for_user`` + ``.revoke`` — both
    already dual-backend (DuckDB/Postgres) via the repo factory — so no new
    repository method is needed for this task.
    """
    try:
        repo = access_token_repo()
        for tok in repo.list_for_user(user_id, include_revoked=False):
            if (tok.get("name") or "").startswith(DATA_APP_PREVIEW_SCOPE_PREFIX):
                with contextlib.suppress(Exception):
                    repo.revoke(tok["id"])
    except Exception:
        logger.warning("revoke_preview_tokens_for_user: best-effort revoke failed for user %s", user_id)


def _handle_runner_failure(repo, app_id: str, exc: Exception) -> None:
    detail = getattr(exc, "detail", None) or str(exc)
    app_alerts.mark_error(repo, app_id, plain_text_line(detail), reason_code="runner_failure")


def _runner_http_error(exc: Exception) -> HTTPException:
    """Map a runner-call failure to the 502 the caller sees, WITHOUT
    flattening the two very different causes into one word.

    ``RunnerUnavailable`` means the transport failed — the sidecar is down,
    unreachable, or slower than the client timeout. ``runner_unavailable``
    is then literally true and the operator should go look at the process.

    ``RunnerError`` means the sidecar answered, with its own diagnosis
    (``image_not_found``, ``image_not_allowed``, ``bad_runner_token``,
    ``docker_error: ...``). Reporting *that* as "unavailable" is a lie that
    has now cost two investigations: both times a healthy, responding
    sidecar was blamed while its actual answer — which named the problem
    outright — was discarded here. Pass its words through instead.
    """
    if isinstance(exc, RunnerError):
        detail = getattr(exc, "detail", None) or str(exc)
        return HTTPException(status_code=502, detail=f"runner_error: {plain_text_line(detail)}")
    return HTTPException(status_code=502, detail="runner_unavailable")


class OwnerNotFoundError(Exception):
    """Raised by :func:`redeploy_current` when ``app_row['owner_user_id']``
    no longer resolves to a live user row. Distinct from ``ValueError``
    (spec-build failures) so callers can tell "deploy target row is
    internally inconsistent" (500) apart from "spec inputs are invalid"
    (400) without string-matching the exception message."""


class ServiceAccountUnavailableError(Exception):
    def __init__(self, account_id: str):
        self.account_id = account_id
        super().__init__(account_id)


def service_account_unavailable(exc: ServiceAccountUnavailableError) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "error": "service_account_unavailable",
            "service_account_id": exc.account_id,
            "message": "The service account this app runs as is deactivated or gone. An admin turns it back on, "
            "or binds the app to another service account or back to its owner.",
        },
    )


def _runtime_identity(row: dict) -> dict:
    from src.service_accounts import active_service_account

    account_id = service_account_of(row)
    if account_id is not None:
        account = active_service_account(account_id)
        if account is None:
            raise ServiceAccountUnavailableError(account_id)
        return account
    owner = users_repo().get_by_id(row["owner_user_id"])
    if not owner:
        raise OwnerNotFoundError(row["owner_user_id"])
    return owner


def _refuse_if_account_left(row: dict, repo, new_token_id: str, previous_token_id: str, git_token_id: str) -> None:
    from src.service_accounts import active_service_account

    account_id = service_account_of(row)
    if account_id is None or active_service_account(account_id) is not None:
        return
    _rollback_new_service_token(repo, row["id"], new_token_id, previous_token_id)
    _revoke_quietly(git_token_id)
    raise ServiceAccountUnavailableError(account_id)


class DraftParentMissingError(Exception):
    """Raised by :func:`redeploy_current` when a draft row's
    ``parent_app_id`` no longer resolves to a live parent row (the parent
    app was deleted out from under a still-live draft). Without this
    check, ``redeploy_current`` would silently fall back to cloning the
    draft's own (nonexistent) repo slug and the deploy would appear to
    succeed. ``deploy_data_app`` maps this to HTTP 409 ``parent_not_found``."""


def _revoke_quietly(token_id: str) -> None:
    """Best-effort revoke of a token no container ever received.

    Never raises: this runs on the failure path of a deploy that is already
    reporting an error, and a bookkeeping problem must not replace the real
    one in the caller's traceback.
    """
    try:
        access_token_repo().revoke(token_id)
    except Exception:
        logger.warning("could not revoke unused container git token %s", token_id, exc_info=True)


def _rollback_new_service_token(repo, app_id: str, new_token_id: str, previous_token_id: str) -> None:
    """Undo a tentatively-minted+stored service token after a deploy step
    following the mint fails (spec build or runner `up`).

    Revokes the just-minted token (it was never handed to a running
    container — no container ever saw it in its config.json — so it's
    pure dead weight if left live) and restores the row's
    `service_token_id` to whatever it was before this deploy attempt
    (`""` if the app had never deployed before). The previously-working
    token itself is never touched here — a failed redeploy must leave a
    still-sleeping-but-deployed app able to wake with its last-known-good
    credential.
    """
    try:
        access_token_repo().revoke(new_token_id)
    except Exception:
        logger.warning("failed to revoke rolled-back service token %s for data app %s", new_token_id, app_id)
    repo.update(app_id, service_token_id=previous_token_id)


_HOST_MEMORY_RECLAIM_ATTEMPTS = 3


def _up_with_host_memory_reclaim(slug: str, spec: dict, config_json: dict) -> None:
    from app.chat.manager import reclaim_paused_sandbox_from_thread

    attempts = 0
    while True:
        try:
            _runner().up(slug, spec, config_json)
            return
        except RunnerError as exc:
            if exc.status_code != 503 or exc.detail != "host_memory_capacity_exceeded":
                raise
            attempts += 1
            if attempts > _HOST_MEMORY_RECLAIM_ATTEMPTS or not reclaim_paused_sandbox_from_thread():
                raise
            logger.info("data app %s: freed a paused chat sandbox to make room, retrying", slug)


def redeploy_current(row: dict) -> None:
    """Mint a fresh service token, build the runtime spec/config off
    ``row`` as it stands (i.e. whatever ``agnes-live`` currently points at
    — this function never touches the git ref itself), and hand it to the
    runner sidecar's ``up``.

    This is the shared mint -> config -> ``runner.up`` pipeline extracted
    from ``deploy_data_app``'s body (Task 7) so both the operator-triggered
    ``POST /{slug}/deploy`` (which fast-forwards ``agnes-live`` to a new sha
    *before* calling this) and the wake-on-request path (``_trigger_wake``
    in ``app/api/data_apps_proxy.py``, redeploying a sleeping
    ``sleep_mode="recreate"`` app at its last-deployed sha) go through
    exactly one implementation — no drift between the two call sites'
    mint/rollback semantics.

    Token mint/rollback semantics are preserved byte-for-byte from the
    original inline body: the new token is stored on the row TENTATIVELY,
    before it's known the runner call will succeed. On any failure below
    (`ValueError` from spec building, or `RunnerUnavailable`/`RunnerError`
    from the runner call) the tentative token is revoked and the row's
    `service_token_id` is restored to whatever it was before this call —
    never leaving a still-sleeping-but-deployed app without a working
    credential. The previous token is only revoked (this function's own
    side effect on success) once the runner has actually accepted the
    deploy.

    Raises `OwnerNotFoundError`, `DraftParentMissingError`, `ValueError`,
    `RunnerUnavailable`, or `RunnerError` on failure; each already left the
    row in "error" state (via `_handle_runner_failure`) for the runner-call
    case, or with an untouched state for the owner/parent/spec-build cases —
    callers decide how to surface that (HTTP response for `deploy_data_app`,
    `set_state("error", ...)` for `_trigger_wake`) without this function
    taking an opinion on HTTP status codes or wake-vs-deploy framing.
    """
    slug = row["slug"]
    repo = data_apps_repo()

    # A draft whose parent has since been deleted must fail loudly rather
    # than silently falling back (below) to cloning the draft's own
    # (nonexistent) repo slug — checked before any side effect (token mint)
    # so there's nothing to roll back on this path.
    if row.get("is_draft") and row.get("parent_app_id") and not repo.get(row["parent_app_id"]):
        raise DraftParentMissingError(row["parent_app_id"])

    identity = _runtime_identity(row)

    previous_token_id = row.get("service_token_id") or ""
    new_token_id, jwt_token = _mint_service_token(slug, identity)
    repo.update(row["id"], service_token_id=new_token_id)
    row = repo.get(row["id"])  # refresh — carries the new (tentative) service_token_id

    secrets = _decrypt_secrets(row)
    # Drafts share the parent app's git repo (they never get one of their
    # own — see `create_draft`'s docstring), so the clone URL must point at
    # the PARENT's slug, not the draft's own. `build_config_json` already
    # selects the draft's pinned `draft_branch` off `row` via `is_draft`;
    # this only fixes which repo that branch is cloned from.
    repo_slug = slug
    if row.get("is_draft") and row.get("parent_app_id"):
        parent = repo.get(row["parent_app_id"])
        if parent:
            repo_slug = parent["slug"]
    clone_url = f"{AGNES_INTERNAL_URL}/data-apps.git/{repo_slug}"

    # NOT `jwt_token` (the service token). The git surface admits only the
    # `data-app-git:<slug>` scope, so handing the container its `data-app:`
    # service token made every first clone fail with `remote: authentication
    # required` and the container crash-loop forever. Minted against
    # `repo_slug` — a draft clones its PARENT's repo, and the scope's slug is
    # pinned to the repo being requested. See `_mint_container_git_token`.
    git_token_id, git_token = _mint_container_git_token(repo_slug, slug, identity)
    _refuse_if_account_left(row, repo, new_token_id, previous_token_id, git_token_id)

    try:
        config_json = build_config_json(
            row,
            secrets=secrets,
            clone_url=clone_url,
            clone_token=git_token,
            # The RUNTIME credential, not the clone one: `AGNES_TOKEN` is what
            # the app calls the Agnes API with, and a git-scoped token is
            # refused by every data endpoint. (Devin Review on this PR.)
            service_token=jwt_token,
            # The per-app key the container verifies the proxy's viewer
            # assertion with — derived from the SAME `new_token_id` the row
            # now carries, which is what the proxy derives from per request.
            viewer_secret=derive_viewer_secret(slug, new_token_id),
        )
        spec = build_container_spec(row, defaults=_effective_config(), data_dir=os.environ.get("DATA_DIR", "/data"))
    except ValueError:
        _rollback_new_service_token(repo, row["id"], new_token_id, previous_token_id)
        # Same reasoning as the service token above: no container ever saw
        # this credential, so leaving it live is pure dead weight.
        _revoke_quietly(git_token_id)
        raise

    try:
        _up_with_host_memory_reclaim(slug, spec, config_json)
    except (RunnerUnavailable, RunnerError) as exc:
        _rollback_new_service_token(repo, row["id"], new_token_id, previous_token_id)
        _revoke_quietly(git_token_id)
        _handle_runner_failure(repo, row["id"], exc)
        raise

    # The runner accepted the deploy — only now is it safe to revoke the
    # previous token. Had we revoked it eagerly (before the runner call),
    # any failure above would have left the app with NO working credential
    # at all, even though the previously-deployed container is still
    # running/sleeping and may need to wake using it.
    if previous_token_id:
        try:
            access_token_repo().revoke(previous_token_id)
        except Exception:
            logger.warning("failed to revoke previous service token %s for data app %s", previous_token_id, slug)
    # The container git token gets the same treatment, and for the same
    # reason it has to happen *here* rather than before the runner call: the
    # previously-deployed container may still be running or asleep and will
    # re-clone with the old credential if it wakes. Sparing the one we just
    # handed to the runner, everything older for this repo goes.
    for holder in container_token_holders(row):
        _revoke_container_git_tokens(holder, repo_slug, slug, keep=git_token_id)


class CreateDataAppRequest(BaseModel):
    """Body of ``POST /api/data-apps``. Two shapes, selected by ``repo_mode``:

    - hosted (``internal``/``external``) — Agnes hosts the app: a git repo it
      serves, or one it clones. ``external_url`` does not apply.
    - ``linked`` — the app runs somewhere else and Agnes only catalogues and
      governs it (#2345). ``external_url`` is REQUIRED and every hosted-runtime
      field is refused: there is no repo, no container, no idle timeout.
    """

    slug: str
    name: str
    description: str = ""
    repo_mode: str = "internal"
    repo_url: str = ""
    repo_branch: str = "main"
    # repo_mode='linked' only: where the app actually runs. http(s) only —
    # it is rendered as a raw href (src/data_apps/external_url.py).
    external_url: str = ""
    idle_timeout_s: int | None = None
    sleep_mode: str | None = None
    stop_paused_after_s: int | None = None
    size: str | None = None


class DeployRequest(BaseModel):
    sha: str | None = None
    mode: str | None = None


class SecretsRequest(BaseModel):
    secrets: dict[str, str] = {}


class CreateDraftRequest(BaseModel):
    branch: str = "init"


class PublishDraftRequest(BaseModel):
    expected_head: str = ""


class PublishDraftOut(BaseModel):
    sha: str
    deployment_id: str | None = None
    draft_removed: bool
    deploying: bool = False
    draft_has_newer: bool = False


class PatchDataAppRequest(BaseModel):
    """Body of ``PATCH /{slug}``. All fields optional; an empty body is a
    400 ``nothing_to_update`` rather than a silent no-op (or, as before this
    model grew a second field, a silent description WIPE — ``description``
    used to default to ``""``)."""

    description: str | None = None
    # Whose grants the app reads Agnes data with — see
    # ``src/data_apps/identity.py`` / ``app/auth/data_app_viewer.py``.
    data_identity: str | None = Field(
        default=None,
        max_length=100,
        description="`owner`, `viewer`, or `service_account:<id or slug>` to run the app as that service account "
        "(an admin only).",
    )
    # Declarative claim of which data package(s) a **linked** app is built
    # on — see ``src/data_apps/packages.py``. A hosted app sources this from
    # its own repo's ``agnes-config/tables.json`` at deploy time instead
    # (``src.data_apps.tables_service.apply_tables_file``); this write path
    # exists only because a linked app has no repo in Agnes to read it from.
    data_package_ids: list[str] | None = None
    # Required when this PATCH would leave the app BROADLY shared, in
    # 'owner' data_identity, with non-empty data_package_ids — the same
    # risky state `_guard_data_app_broad_share` (`app/api/sharing.py`)
    # blocks at share-time, reachable here too by setting either field on an
    # already-shared app (issue #2554).
    confirm_broad_share: bool = False
    idle_timeout_s: int | None = None
    sleep_mode: str | None = None
    stop_paused_after_s: int | None = Field(
        default=None,
        description="Seconds the app keeps its memory while paused before it is removed; 0 keeps it paused, "
        "null uses the instance setting.",
    )
    files_cache_ttl_s: int | None = None
    criticality: int | None = None
    size: str | None = None
    env: dict[str, str] | None = None
    unset_env: list[str] | None = None
    usage_tracking: bool | None = None

    @field_validator("data_package_ids")
    @classmethod
    def _bound_data_package_ids(cls, value: list[str] | None) -> list[str] | None:
        """Reasonable size bounds (Devin Review on #2599): every id is
        interpolated verbatim into API responses, MCP tool results, and
        `_guard_data_app_broad_share`'s hint string, so an unbounded list or
        id is a real resource/readability risk. Mirrors
        `src/data_apps/tables.py::parse_data_package_ids`'s bounds so the two
        write paths (this PATCH, and a hosted app's deploy-time
        ``agnes-config/tables.json``) agree on what's allowed."""
        if value is None:
            return value
        from src.data_apps.tables import MAX_DATA_PACKAGE_ID_LENGTH, MAX_DATA_PACKAGE_IDS

        if len(value) > MAX_DATA_PACKAGE_IDS:
            raise ValueError(f"data_package_ids: at most {MAX_DATA_PACKAGE_IDS} ids allowed, got {len(value)}")
        for v in value:
            if len(v) > MAX_DATA_PACKAGE_ID_LENGTH:
                raise ValueError(f"data_package_ids: each id must be at most {MAX_DATA_PACKAGE_ID_LENGTH} chars")
        return value

    @field_validator("data_identity")
    @classmethod
    def _known_data_identity(cls, value: str | None) -> str | None:
        if value is None or is_data_identity(value):
            return value
        raise ValueError("data_identity must be owner, viewer or service_account:<id or slug>")


class DataAppServiceAccountRef(BaseModel):
    id: str
    name: str | None = None
    active: bool = Field(description="Whether the account is active; while it is not, the app cannot read data.")


class DataAppResources(BaseModel):
    """Container resources an app runs with — see ``src/data_apps/sizes.py``."""

    memory: str
    cpus: float | None = None


class DataAppSleepLimits(BaseModel):
    """What an owner may choose for the app's sleep settings; an Admin is not bound by it."""

    max_idle_timeout_s: int
    owner_pause_allowed: bool
    stop_paused_after_s: int = Field(
        description="The instance's time a paused app keeps its memory, which an owner may shorten; 0 keeps "
        "paused apps paused."
    )
    stop_paused_after_per_app: bool = Field(
        description="Whether an app can carry its own `stop_paused_after_s`; false on DuckDB app-state, where "
        "every app uses the instance's time."
    )


class DataAppSerialized(BaseModel):
    """Public shape of one data app row — mirrors ``_serialize()`` exactly,
    minus the dropped ``secrets_enc``/``service_token_id`` columns."""

    id: str
    slug: str
    name: str
    description: str | None = None
    owner_user_id: str
    repo_mode: str
    repo_url: str | None = None
    repo_branch: str | None = None
    deployed_sha: str | None = None
    runtime_tag: str | None = None
    state: str
    state_detail: str | None = None
    env: str | None = None
    cpu_limit: str | None = None
    mem_limit: str | None = None
    size: str | None = None
    resources: DataAppResources | None = None
    sleep_limits: DataAppSleepLimits | None = Field(
        default=None,
        description="The longest idle timeout an owner may choose and whether an owner may choose pause mode; "
        "null for a linked app.",
    )
    idle_timeout_s: int | None = None
    sleep_mode: str | None = None
    stop_paused_after_s: int | None = Field(
        default=None,
        description="This app's own time a paused app keeps its memory; null when it uses the instance setting "
        "in `sleep_limits.stop_paused_after_s`.",
    )
    files_cache_ttl_s: int | None = None
    criticality: int | None = None
    parent_app_id: str | None = None
    parent_slug: str | None = None
    is_draft: bool | None = None
    draft_branch: str | None = None
    external_url: str | None = None
    source_ref: str | None = None
    managed: bool
    description_override: str | None = None
    last_request_at: datetime | None = None
    last_deploy_at: datetime | None = None
    trashed_at: datetime | None = None
    data_identity: Literal["owner", "viewer", "service_account"] = Field(
        description="Whose grants the app reads data with: its owner's, each viewer's, or those of the service "
        "account an admin bound it to (named in `service_account`)."
    )
    service_account: DataAppServiceAccountRef | None = Field(
        default=None, description="The service account the app runs as; null when it is not bound to one."
    )
    data_package_ids: list[str] = []
    usage_tracking: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None
    kind: Literal["hosted", "linked"]
    url: str
    effective_description: str
    reachable: bool
    state_label: str


class DataAppOut(DataAppSerialized):
    """Body of one row in `GET /api/data-apps` — adds the owner's email the
    route resolves alongside `_serialize()` (the Jinja `/apps` list page
    resolved the same lookup itself; this is the first JSON caller)."""

    owner_email: str
    owner_name: str | None = None
    visibility: Literal["private", "shared", "workspace"] | None = None
    sent_to_me: bool = False
    cover_url: str | None = None
    cover_source: Literal["author", "rendered"] | None = None
    visible_as_admin: bool = False
    opens_total: int | None = None
    opens_unique: int | None = None
    my_role: Literal["owner", "admin", "collaborator", "viewer"]
    can_edit: bool
    my_labels: list[str] | None = None


class DataAppLabelsUpdate(BaseModel):
    labels: list[str] | None = Field(default=None, max_length=100)
    add: list[str] = Field(default_factory=list, max_length=100)
    remove: list[str] = Field(default_factory=list, max_length=100)


class DataAppLabelCount(BaseModel):
    label: str
    count: int


class DataAppLabelsOut(BaseModel):
    data: list[DataAppLabelCount]


class DataAppLabelsUpdateOut(BaseModel):
    slug: str
    labels: list[str]


class DataAppDraftOut(BaseModel):
    """One entry of a prod app's inlined ``drafts`` list — see
    `get_data_app`."""

    id: str
    slug: str
    branch: str | None = None
    state: str
    url: str


class DataAppLastDeploymentOut(BaseModel):
    id: str | None = None
    sha: str
    state: str
    finished_at: str | None = None


class DataAppDetailOut(DataAppOut):
    """Body of `GET /api/data-apps/{slug}` — adds the owner/Admin-only
    inlined drafts list and the resource's sharing visibility (the Jinja
    detail page resolved both itself; this is the first JSON caller)."""

    drafts: list[DataAppDraftOut] | None = None
    visibility: Literal["private", "shared", "workspace"]
    last_deployment: DataAppLastDeploymentOut | None = None
    alerts_available: bool | None = None
    can_author: bool | None = None
    opens_in_admin: bool | None = Field(
        default=None,
        description="True for a service app the caller reaches only as an admin (not shared with them); "
        "its page is `/admin/apps/{slug}`. Absent otherwise.",
    )


class DataAppPatchOut(DataAppSerialized):
    """Body of `PATCH /api/data-apps/{slug}` — the bare `_serialize()`
    shape (no `owner_email`/`visibility`: patch never adds them), plus the
    optional `redeploy` sub-object a `data_identity` flip can trigger."""

    redeploy: dict[str, Any] | None = None
    redeploy_required: bool | None = None
    redeploy_required_fields: list[str] | None = None


class DataAppDeployOut(BaseModel):
    """Body of `POST /api/data-apps/{slug}/deploy`."""

    state: Literal["running", "deploying"]
    state_label: str
    ready: bool
    deployed_sha: str
    tables: dict[str, Any]
    jobs: dict[str, Any] | None = Field(
        default=None,
        description="What the deploy did with the app's `agnes-config/jobs.json`: `status` `applied`, `skipped` "
        "(no file, an external repository or a draft) or `error` (the file was refused and the app has no jobs), "
        "the jobs it now has and which were added, changed, removed or left unchanged, and `enabled`, whether new "
        "job runs start on this instance.",
    )
    deploy_check: dict[str, Any] | None = None


class DataAppTrashOut(BaseModel):
    """Body of `POST /api/data-apps/{slug}/trash` and `POST /api/data-apps/{slug}/restore`."""

    slug: str
    trashed_at: datetime | None = None


class DataAppStopOut(BaseModel):
    """Body of `POST /api/data-apps/{slug}/stop`."""

    state: Literal["created", "stopped"]


class DataAppLogsOut(BaseModel):
    """Body of `GET /api/data-apps/{slug}/logs`."""

    logs: str


def _refuse_taken_slug(slug: str, user: dict, repo: Any) -> None:
    from app.auth.elevation import admin_reach

    code = slug_conflict(slug, repo=repo, viewer_id=user["id"], viewer_is_admin=admin_reach(user))
    if code:
        raise HTTPException(status_code=409, detail=code)


def _draft_slug(parent_slug: str, branch: str) -> str:
    """Derive the draft's own slug from its parent + branch:
    ``<parent>--<branch>``, lowercased, non-``SLUG_RE`` characters folded to
    ``-``, truncated to 40 chars. Raises 400 ``invalid_slug`` if the result
    still fails ``SLUG_RE`` (e.g. an all-symbol branch name collapsing to
    nothing usable, or a leading/trailing ``-`` after truncation) — or if it
    collapses to the parent's own slug, which the 40-char truncation can do
    for near-max-length parent slugs (a 38-40 char parent leaves no room for
    ``--<branch>`` before truncation cuts it back down to just the parent).
    That case must not fall through to ``create_draft``'s UNIQUE constraint:
    it would surface as a misleading 409 ``slug_exists`` that has nothing to
    do with an actual name collision and is the same for every branch."""
    raw = f"{parent_slug}--{branch}".lower()
    cleaned = _re.sub(r"[^a-z0-9-]", "-", raw)[:40].strip("-")
    if not SLUG_RE.match(cleaned) or cleaned == parent_slug:
        raise HTTPException(status_code=400, detail="invalid_slug")
    return cleaned


def _fold_text(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


def _cover_paths(app_ids: list[str]) -> dict[str, str]:
    try:
        return data_app_files_repo().cover_paths(app_ids)
    except RequiresPostgresBackend:
        return {}


def _cover_url(slug: str, path: str | None, cfg: dict) -> str | None:
    return f"{_app_url(slug, cfg)}{files.FILES_URL_SEGMENT}/{path}" if path else None


def _app_covers(rows: list[dict], cfg: dict) -> dict[str, tuple[str, str]]:
    from app.render import app_screenshots

    hosted = [r for r in rows if r.get("repo_mode") != "linked"]
    authors = _cover_paths([r["id"] for r in hosted])
    pictures = app_screenshots.pictures_for(hosted, set(authors))
    out: dict[str, tuple[str, str]] = {}
    for r in hosted:
        if r["id"] in authors:
            out[r["id"]] = (_cover_url(r["slug"], authors[r["id"]], cfg) or "", "author")
        elif r["id"] in pictures:
            out[r["id"]] = (app_screenshots.picture_url(r["slug"], pictures[r["id"]]), "rendered")
    return out


def _apply_cover(out: dict, cover: tuple[str, str] | None) -> None:
    out["cover_url"], out["cover_source"] = cover if cover is not None else (None, None)


def _granted_data_app_slugs(user_id: str) -> set[str]:
    from src.grant_scopes import grants_reaching_user

    return {g["resource_id"] for g in grants_reaching_user(user_id) if g["resource_type"] == "data_app"}


def opens_in_admin(user: dict, row: dict) -> bool:
    from app.auth.access import is_admin_session

    if service_account_of(row) is None or not is_admin_session(user):
        return False
    return row["slug"] not in _granted_data_app_slugs(user["id"])


def _matches_query(app: dict, terms: list[str]) -> bool:
    haystack = _fold_text(
        " ".join(str(app.get(field) or "") for field in ("name", "slug", "effective_description", "owner_email"))
    )
    return all(term in haystack for term in terms)


def _app_ids_with_label(person_id: str, tag: str) -> list[str] | None:
    try:
        return data_app_user_tags_repo().app_ids_for_tag(person_id, tag)
    except RequiresPostgresBackend:
        return None


def _my_labels_for(person_id: str, app_ids: list[str]) -> dict[str, list[str]] | None:
    try:
        return data_app_user_tags_repo().tags_for(person_id, app_ids)
    except RequiresPostgresBackend:
        return None


def _person_id(user: Any) -> str | None:
    try:
        return require_person(user)
    except HTTPException:
        return None


@router.get("", response_model=list[DataAppOut])
async def list_data_apps(
    user: dict = Depends(get_current_user),
    kind: str | None = None,
    source: str | None = None,
    q: str | None = None,
    view: str | None = None,
    label: str | None = None,
    trashed: bool = False,
):
    _feature_gate()
    if trashed:
        _trash_gate()
    wanted_label: str | None = None
    if label:
        require_person(user)
        try:
            wanted_label = normalize_tag(label)
        except InvalidTag as exc:
            raise _invalid_label(exc) from exc
    if kind is not None and kind not in ("hosted", "linked"):
        raise HTTPException(status_code=400, detail="invalid_kind")
    if view not in (None, "", "mine", "shared", "all", "instance"):
        raise HTTPException(status_code=400, detail="invalid_view")
    caller_is_admin = is_user_admin(user["id"])
    instance_view = view == "instance"
    if instance_view and not caller_is_admin:
        raise HTTPException(
            status_code=403,
            detail={"error": "admin_required", "message": "the instance-wide view is for admins"},
        )
    cfg = _effective_config()
    # Drafts are working copies layered on a parent app, not independent
    # apps a caller should stumble onto in the human-facing/CLI list —
    # they're reached via `GET /{slug}`'s inlined `drafts` field instead.
    # Hidden linked rows (app removed upstream) are excluded from `list()` by
    # the `state='linked_hidden'` filter below only when filtering to linked;
    # the default list already omits them since callers key off visible state.
    repo = data_apps_repo()
    collaborating_ids = _collaborating_app_ids(user)
    personal_scope = caller_is_admin and view in ("mine", "shared")
    service_apps_need_a_share = not trashed and not instance_view
    if trashed:
        rows = repo.list(include_drafts=False, trashed_only=True)
    elif kind == "linked":
        # Filter in SQL, not post-fetch: linked rows are created per upstream
        # app by the ingest reconciler, so their count is data-driven and can
        # exceed list()'s page cap — post-filtering a capped page could return
        # an incomplete (or empty) pool to the wizard/CLI/MCP even though
        # matching rows exist (Devin Review on #1116). list_linked() already
        # excludes linked_hidden and scopes by connection prefix; source_ref
        # is "<connection_id>:<external_app_id>".
        rows = repo.list_linked(source_ref_prefix=f"{source}:" if source is not None else None)
    elif wanted_label:
        tagged_ids = _app_ids_with_label(_person_id(user) or "", wanted_label)
        if tagged_ids is None:
            raise HTTPException(status_code=501, detail="postgres_backend_required")
        rows = repo.list(include_drafts=False, ids=tagged_ids) if tagged_ids else []
    else:
        rows = repo.list(include_drafts=False)
    needs_grants = caller_is_admin or (
        service_apps_need_a_share and any(service_account_of(r) is not None for r in rows)
    )
    granted_slugs = await run_in_threadpool(_granted_data_app_slugs, user["id"]) if needs_grants else set()
    visible: list[tuple[dict, str]] = []
    for r in rows:
        if r.get("state") == "linked_hidden":
            continue  # soft-deleted linked app — not shown
        if trashed and not _trash_visible_to(user, r):
            continue
        if service_apps_need_a_share and service_account_of(r) is not None and r["slug"] not in granted_slugs:
            continue
        collaborates = r["id"] in collaborating_ids
        mine = collaborates or r["owner_user_id"] == user["id"]
        if view == "mine" and not mine:
            continue
        if view == "shared" and mine:
            continue
        if personal_scope:
            if not (mine or r["slug"] in granted_slugs):
                continue
        elif not trashed and not (collaborates or _can_view(user, r)):
            continue
        serialized = _serialize(r, cfg)
        if kind is not None and serialized["kind"] != kind:
            continue
        # Filter to one ingest connection (see above; kept for the non-linked
        # branch and as a belt-and-braces check on the SQL-filtered rows).
        if source is not None and not str(r.get("source_ref") or "").startswith(f"{source}:"):
            continue
        serialized["my_role"] = _role_from_parts(user["id"], r, caller_is_admin, collaborates)
        serialized["can_edit"] = serialized["my_role"] != "viewer"
        serialized["_collaborates"] = collaborates
        serialized["visible_as_admin"] = caller_is_admin and not (mine or r["slug"] in granted_slugs)
        visible.append((serialized, r["owner_user_id"]))
    from app.services.library_sharing import share_group_ids_by_resource, visibility_from_group_ids
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.repositories import user_group_members_repo

    shares = share_group_ids_by_resource(ResourceType.DATA_APP.value)
    my_groups = set(user_group_members_repo().list_groups_for_user(user["id"]))
    owners = users_repo().get_info_by_ids(list({owner_id for _, owner_id in visible}))
    for serialized, owner_id in visible:
        owner = owners.get(owner_id) or {}
        serialized["owner_email"] = owner.get("email") or owner_id
        serialized["owner_name"] = owner.get("name") or None
        granted = shares.get(serialized["slug"], set())
        serialized["visibility"] = visibility_from_group_ids(granted)
        collaborates = serialized.pop("_collaborates")
        serialized["sent_to_me"] = owner_id != user["id"] and (
            collaborates or bool((set(granted) - {EVERYONE_TARGET_ID}) & my_groups)
        )
    terms = _fold_text(q).split() if q else []
    result = [serialized for serialized, _ in visible if not terms or _matches_query(serialized, terms)]
    person_id = _person_id(user)
    if person_id:
        app_ids = [a["id"] for a in result]
        mine_labels = await run_in_threadpool(_my_labels_for, person_id, app_ids)
        if mine_labels is not None:
            for app in result:
                app["my_labels"] = mine_labels.get(app["id"], [])
            if wanted_label:
                result = [app for app in result if wanted_label in app["my_labels"]]
        elif wanted_label:
            raise HTTPException(status_code=501, detail="postgres_backend_required")
    raw_rows = {r["id"]: r for r in rows}
    covers = await run_in_threadpool(_app_covers, [raw_rows[a["id"]] for a in result if a["kind"] == "hosted"], cfg)
    for app in result:
        _apply_cover(app, covers.get(app["id"]))
    usage.attach_totals(result, user["id"], caller_is_admin)
    return result


@router.get("/labels", response_model=DataAppLabelsOut)
async def list_my_app_labels(user: dict = Depends(get_current_user)):
    _feature_gate()
    person_id = require_person(user)
    rows = await run_in_threadpool(lambda: data_app_user_tags_repo().list_tags(person_id))
    return {"data": [{"label": row["tag"], "count": row["count"]} for row in rows]}


async def _redeploy_for_data_identity_locked(row: dict) -> dict:
    """Re-bake the container after a ``data_identity`` flip. The CALLER holds
    the per-slug op lease (``require_op_lease``) around both the column write
    and this call — see ``patch_data_app`` — so a concurrent deploy/stop/wake
    is refused with 409 BEFORE anything is written, never after.

    ``AGNES_DATA_IDENTITY`` and the viewer secret are baked into the
    container at ``build_container_spec``/``build_config_json`` time, so a
    running (or sleeping — a paused container resumes as-is) app would keep
    serving the OLD mode after the row changed: owner→viewer stale means
    viewers see owner data under a "viewer" label; viewer→owner stale means
    the app keeps demanding a token the proxy no longer sends. So a reachable
    app is redeployed synchronously, minus the git fast-forward —
    ``redeploy_current`` serves whatever ``agnes-live`` already points at.

    Returns the ``redeploy`` sub-object the caller puts on the response:
    ``{"triggered": False}`` for an app with no container to re-bake (its
    next deploy/wake builds the new spec), ``{"triggered": True, "ok":
    True}`` on success, ``{"triggered": True, "ok": False, "detail": ...}``
    when the redeploy failed — the setting stays persisted (the row is the
    source of truth) and the app is left in ``error`` so the proxy answers
    409 instead of serving a container whose mode contradicts the registry.
    """
    repo = data_apps_repo()
    if row.get("state") not in REACHABLE_STATES:
        return {"triggered": False}
    try:
        await run_in_threadpool(redeploy_current, row)
    except (RunnerUnavailable, RunnerError) as exc:
        # `redeploy_current` already recorded state=error via
        # `_handle_runner_failure`.
        return {"triggered": True, "ok": False, "detail": f"runner_error: {exc}"}
    except (OwnerNotFoundError, ServiceAccountUnavailableError, DraftParentMissingError, ValueError) as exc:
        # These leave the row's state untouched — but a container still
        # running the old mode IS the failure here, so record it.
        await run_in_threadpool(
            app_alerts.mark_error,
            repo,
            row["id"],
            f"data_identity redeploy failed: {exc}",
            reason_code="data_identity_redeploy_failed",
        )
        return {"triggered": True, "ok": False, "detail": str(exc)}
    repo.set_state(row["id"], "deploying", "starting")
    readiness = await run_in_threadpool(_await_container_ready, row["slug"], _deploy_wait_seconds())
    if readiness == "failed":
        await run_in_threadpool(
            app_alerts.mark_error,
            repo,
            row["id"],
            "container exited during redeploy",
            reason_code="container_exited_during_redeploy",
        )
        return {"triggered": True, "ok": False, "detail": "app_failed_to_start"}
    if readiness == "ready":
        repo.set_state(row["id"], "running")
    return {"triggered": True, "ok": True}


async def _propagate_data_identity_to_drafts(repo, parent: dict, data_identity: str) -> list[dict]:
    outcomes: list[dict] = []
    for draft in repo.list_drafts(parent["id"]):
        draft_slug = draft["slug"]
        if data_identity_value(draft) == data_identity:
            continue
        acquired, holder = try_acquire_op_lease(draft_slug)
        if not acquired:
            outcomes.append(
                {
                    "slug": draft_slug,
                    "redeploy": {"triggered": False, "detail": "busy"},
                    "data_identity": data_identity_of(draft),
                }
            )
            continue
        try:
            repo.set_data_identity(draft_slug, data_identity)
            fresh = repo.get_by_slug(draft_slug) or draft
            if fresh.get("state") in REACHABLE_STATES:
                result = await _redeploy_for_data_identity_locked(fresh)
            else:
                result = {"triggered": False}
        finally:
            release_op_lease(draft_slug, holder)
        outcomes.append({"slug": draft_slug, "redeploy": result})
    return outcomes


@router.patch("/{slug}", response_model=DataAppPatchOut, response_model_exclude_unset=True)
async def patch_data_app(
    slug: str,
    payload: PatchDataAppRequest,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Update an app's description, data identity, and/or declared data
    packages — owner or Admin.

    **description** (hosted or linked): for a **linked** app the stored
    ``description`` is refreshed by the ingest sync, and this writes an
    override the sync won't clobber. For a **hosted** app there is no sync,
    so the same column simply holds its current description: ``POST
    /api/data-apps`` seeds one at create time and this is the only way to
    change it afterwards. One column serves both because every data-app
    reader already resolves through ``effective_description``
    (``description_override or description``).

    **data_identity** (hosted, non-draft only): ``'owner'`` (default — the
    app reads data with its owner's grants, "sharing is publication") or
    ``'viewer'`` (the proxy hands the container a per-request viewer token
    and reads are authorized as ``owner ∩ viewer``, row policies bound to
    the viewer — ``app/auth/data_app_viewer.py``). Only the owner or an Admin
    may change it; a collaborator is refused (403
    ``collaborator_cannot_change_data_identity``). Postgres-backed instances only: the column is PG-only (A3),
    so on DuckDB the repo raises ``RequiresPostgresBackend`` → 501 before
    anything else is touched. A reachable app is redeployed synchronously
    (see ``_redeploy_for_data_identity_locked``); the response carries the outcome
    under ``redeploy``. A draft follows its parent app's identity: it is
    set on the parent and propagated to every draft (their outcomes are
    under ``redeploy.drafts``), and a direct PATCH on a draft is refused
    (400 ``draft_has_no_data_identity``); linked apps have no container (400, after authz so the
    distinct code never leaks an app's kind to a caller who'd get 403). Binding an app that is
    already shared with a group to a service account answers 409
    ``service_app_share_needs_confirmation`` unless ``confirm_broad_share`` is set, because
    everyone it is shared with then sees what the account may see.

    **data_package_ids** (**linked and external-hosted apps only**, issue
    #2554): an **internal-hosted** app sources this declarative claim from
    its own repo's ``agnes-config/tables.json`` at deploy time
    (``src.data_apps.tables_service.apply_tables_file``) — this write path
    exists for the two shapes that have no repo in Agnes for that hook to
    read: a ``linked`` app has no repo at all, and a ``repo_mode='external'``
    app's repo is cloned by the RUNNER, never fetched into Agnes, so
    ``deploy_data_app`` skips the tables hook for it too. An internal-hosted
    app rejects it here with 400 ``hosted_app_data_package_ids_via_deploy``
    rather than silently accepting a value the next deploy would overwrite.
    Postgres-backed instances only: the column is PG-only (A3), so on
    DuckDB the repo raises ``RequiresPostgresBackend`` → 501.

    **Runtime settings** (hosted apps; owner or Admin): ``idle_timeout_s``,
    ``sleep_mode`` (``recreate``|``pause``), ``stop_paused_after_s`` and
    ``files_cache_ttl_s`` take effect live. An owner may raise
    ``idle_timeout_s`` only up to ``sleep_limits.max_idle_timeout_s``
    (``403 idle_timeout_above_limit``) and may choose ``pause`` only while
    ``sleep_limits.owner_pause_allowed`` is true (``403
    admin_required_for_pause``); an Admin sets either on any app, and a value
    an app already has stays. ``stop_paused_after_s`` is how long the app keeps
    its memory while paused before its container is removed (0, or 60-172800;
    ``null`` returns it to the instance's ``sleep_limits.stop_paused_after_s``).
    An owner may set at most the instance's time, and 0 only where the instance
    keeps paused apps paused (``403 stop_paused_after_above_limit``); Postgres
    app-state only (501 otherwise). ``env`` (merge ``env``, drop ``unset_env``) and ``size`` are
    baked into the container, so the response carries ``redeploy_required``
    and ``redeploy_required_fields`` and a redeploy applies them. ``size`` is
    one of ``xsmall``, ``small``, ``medium``, ``large`` and is set by an Admin
    only (``403 admin_required_for_app_size``; an unknown name is ``422
    invalid_app_size``); owners read it from ``GET /{slug}`` (``size`` and
    ``resources``). ``files_cache_ttl_s`` (0-86400, 0 = off) sets the
    ``Cache-Control`` max-age the app's own ``/_files/*`` route sends for
    Files-feature content; Postgres app-state only (501 otherwise), same as
    ``size``. ``env`` is NOT for secrets: it is stored in clear and readable
    by the owner and Admins in ``GET /{slug}``; use
    ``PUT /{slug}/secrets/{name}`` for credentials.
    """
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _require_app_editor(user, row)
    if (
        payload.description is None
        and payload.data_identity is None
        and payload.data_package_ids is None
        and payload.usage_tracking is None
        and not _runtime_settings_requested(payload)
    ):
        raise HTTPException(status_code=400, detail="nothing_to_update")
    if payload.description is not None:
        payload.description = _validated_description(payload.description)
    _validated_sleep_mode(payload.sleep_mode)
    _reject_env_unset_conflict(payload)
    runtime_updates: dict[str, Any] = {}
    runtime_changes: dict[str, Any] = {}
    redeploy_fields: list[str] = []

    from src.repositories import RequiresPostgresBackend, use_pg

    repo = data_apps_repo()
    redeploy: dict | None = None
    # Setting EITHER data_identity or data_package_ids re-checks the exact
    # broad-share/missing-grant risk below against a snapshot of the row and
    # its current shares. Without serialization, two concurrent PATCH
    # requests on the SAME app can each read the OTHER's pre-mutation value:
    # e.g. request A sets data_identity="owner" while data_package_ids is
    # still empty (passes — no packages declared yet), request B
    # concurrently declares a package while identity is still "viewer"
    # (passes — not owner mode yet); both writes land and the app ends up
    # broadly shared, owner-mode, with packages declared — exactly the state
    # `confirm_broad_share` exists to gate, reached without either request
    # ever seeing it (Devin Review on #2599). The per-slug op lease already
    # used to serialize a PATCH against a concurrent deploy/stop/wake
    # (`require_op_lease`) closes this gap too: acquire it up front whenever
    # this request can change either guarded field, re-read the row once the
    # lease is held (Phase 1 must validate the LATEST state, not the one
    # fetched before the lock), and hold it through the write.
    mutates_env = payload.env is not None or payload.unset_env is not None
    mutates_guarded_fields = payload.data_identity is not None or payload.data_package_ids is not None or mutates_env
    op_lease_holder: str | None = None
    if mutates_guarded_fields:
        op_lease_holder = require_op_lease(slug)
        row = repo.get_by_slug(slug) or row

    audience = contextlib.ExitStack()
    try:
        if payload.data_identity is not None:
            audience.enter_context(audience_lease(slug))
            row = repo.get_by_slug(slug) or row
        if _runtime_settings_requested(payload):
            runtime_updates, runtime_changes, redeploy_fields = await run_in_threadpool(
                _plan_runtime_settings, row, payload, user
            )

        # --- Phase 1: validate EVERY requested field before writing ANYTHING. ---
        # A mixed body (e.g. {"description": ..., "data_package_ids": ...}) must
        # either apply in full or not at all — interleaving a check with an
        # earlier field's write let the earlier write persist while the request
        # as a whole still failed (Devin Review on #2599).
        from app.api.data_apps_identity import apply_identity_change, plan_identity_change

        previous_identity = data_identity_of(row)
        identity_change = None
        if payload.data_identity is not None:
            # Only a real change redeploys, and only a redeploy re-clones the
            # app's branch — resending the current value alongside a
            # description edit changes nothing and must not need authoring.
            # Ahead of the backend check below so an unauthorised caller reads
            # 403 rather than a 501 about Postgres.
            if payload.data_identity != data_identity_value(row):
                await run_in_threadpool(_require_data_app_authoring, user)
            _reject_linked(row)
            if row.get("is_draft"):
                raise HTTPException(status_code=400, detail="draft_has_no_data_identity")
            # The column is Postgres-only. Refuse HERE, before the no-op check
            # below: on DuckDB a request for `'owner'` matches the implicit
            # default and would otherwise skip `set_data_identity` (the only
            # other place the backend is checked) and report success for a
            # setting this instance cannot hold at all (Devin Review on #2383).
            if not use_pg():
                raise RequiresPostgresBackend("data_app.data_identity")
            identity_change = await run_in_threadpool(plan_identity_change, user, row, payload.data_identity)

        if payload.data_package_ids is not None:
            # An internal-hosted app declares this in its own repo's
            # agnes-config/tables.json, applied at deploy time — a PATCH here
            # would silently be overwritten by the next deploy, so refuse rather
            # than accept a value that won't stick. `linked` and `external`
            # apps have no repo Agnes ever reads, so this is their only write
            # path (issue #2554; external added on Devin Review on #2599).
            if row.get("repo_mode") not in ("linked", "external"):
                raise HTTPException(status_code=400, detail="hosted_app_data_package_ids_via_deploy")
            if not use_pg():
                raise RequiresPostgresBackend("data_app.data_package_ids")
            _validated_data_package_ids(payload.data_package_ids)

        if payload.usage_tracking is not None:
            _reject_linked(row)
            if not use_pg():
                raise RequiresPostgresBackend("data_app.usage_tracking")

        confirmed_risks: dict[str, Any] = {}
        if payload.data_identity is not None or payload.data_package_ids is not None:
            # Re-check the exact risks `_guard_data_app_broad_share`
            # (`app/api/sharing.py`) guards at share-time: setting EITHER field
            # here can reach the same "broadly shared + owner mode + packages
            # declared" state, or newly declare a package the existing audience
            # has no grant on, on an app that was already shared BEFORE either
            # field was set — states the sharing endpoint never sees again
            # (issue #2554 — the sharing-time-only check has this exact gap).
            from app.services.library_sharing import current_share_group_ids
            from src.data_apps.packages import missing_package_grants, packages_with_row_policy

            previous_package_ids = declared_package_ids_of(row)
            effective_identity = identity_change.target_kind if identity_change is not None else previous_identity
            effective_package_ids = (
                payload.data_package_ids if payload.data_package_ids is not None else previous_package_ids
            )
            share_group_ids = list(current_share_group_ids("data_app", slug))
            # Both checks below only fire when THIS mutation actually WIDENS the
            # risk — an unchanged identity (resending the already-stored value)
            # or a narrowed/unchanged package list introduces nothing new, and
            # demanding confirmation for a no-op made the endpoint impossible to
            # PATCH idempotently (Devin Review on #2599, round 5).
            identity_newly_becomes_owner = effective_identity == "owner" and previous_identity != "owner"
            identity_changes = identity_change is not None and identity_change.changes
            if identity_changes and _my_role(user, row) == "collaborator":
                raise HTTPException(
                    status_code=403,
                    detail={
                        "error": "collaborator_cannot_change_data_identity",
                        "hint": "Only the app's owner or an Admin can change whose data the app reads.",
                    },
                )
            newly_bound_account = (
                identity_change.target_account
                if identity_change is not None
                and identity_changes
                and identity_change.target_account != identity_change.previous_account
                else None
            )
            if newly_bound_account is not None and share_group_ids:
                if not payload.confirm_broad_share:
                    raise HTTPException(
                        status_code=409,
                        detail=bind_confirmation_detail(newly_bound_account, sorted(share_group_ids)),
                    )
                confirmed_risks.setdefault("data_package_ids", effective_package_ids)
                confirmed_risks["group_ids"] = share_group_ids
                confirmed_risks["service_account_id"] = newly_bound_account
            if (
                payload.data_package_ids is not None
                and sorted(payload.data_package_ids) != sorted(previous_package_ids)
                and _collaborator_blocked_from_data_packages(user, row)
            ):
                raise HTTPException(
                    status_code=403,
                    detail={
                        "error": "collaborator_cannot_change_data_packages",
                        "hint": "On an app that reads the owner's data, only the owner or an Admin can change the data packages it is built on.",
                    },
                )
            newly_added_package_ids = (
                [p for p in payload.data_package_ids if p not in previous_package_ids]
                if payload.data_package_ids is not None
                else []
            )
            mutation_widens_owner_risk = identity_newly_becomes_owner or bool(newly_added_package_ids)
            linked_app = row.get("repo_mode") == "linked"
            if mutation_widens_owner_risk and broad_share_risk(
                effective_package_ids, effective_identity, share_group_ids
            ):
                if not payload.confirm_broad_share:
                    if linked_app:
                        lead = (
                            "This app is already shared broadly, and this update declares data "
                            f"package(s) {', '.join(effective_package_ids)}."
                        )
                    else:
                        lead = (
                            "This app is already shared broadly, and this update would leave it in "
                            "'owner' data identity with data packages declared: every viewer will see "
                            f"the OWNER's own row-level slice of {', '.join(effective_package_ids)}, not "
                            "their own."
                        )
                    raise HTTPException(
                        status_code=409,
                        detail=broad_share_confirmation_detail(
                            effective_package_ids,
                            lead,
                            " Resend with confirm_broad_share=true to proceed anyway.",
                            linked=linked_app,
                        ),
                    )
                confirmed_risks["rls_package_ids"] = packages_with_row_policy(effective_package_ids)
                confirmed_risks["data_package_ids"] = effective_package_ids
                confirmed_risks["group_ids"] = share_group_ids
            # The missing-grant check is identity-independent (an app queries
            # real package tables in either mode) and only cares about PACKAGES
            # newly declared by this mutation, not the full resulting list — a
            # narrowed or unchanged list can never introduce a new ungranted
            # package, and checking the full list re-flagged an already-declared
            # package the caller had already confirmed past (Devin Review on
            # #2599, round 5).
            if newly_added_package_ids:
                missing = missing_package_grants(newly_added_package_ids, share_group_ids)
                if payload.confirm_broad_share and missing:
                    confirmed_risks["missing_package_grants"] = sorted(missing)
                    confirmed_risks["data_package_ids"] = effective_package_ids
                    confirmed_risks["group_ids"] = share_group_ids
                if not payload.confirm_broad_share and missing:
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "error": "recipient_missing_package_grant",
                            "missing_package_grants": missing,
                            "hint": (
                                "This app is already shared broadly, and this update would newly declare "
                                "data package(s) that one or more of the existing audience's groups do not "
                                "hold a grant on: "
                                + "; ".join(
                                    f"{package_id} (missing for {', '.join(sorted(groups))})"
                                    for package_id, groups in sorted(missing.items())
                                )
                                + ". Resend with confirm_broad_share=true to proceed anyway, or grant those "
                                "groups access to the missing package(s) first."
                            ),
                        },
                    )

        # --- Phase 2: every check passed — now write. ---
        # Identity FIRST: a redeploy failure leaves the row in `error`, which a
        # subsequent description/package write should still be allowed to land
        # on top of (they're independent columns) — order here is not a
        # validation concern anymore, just a legacy write ordering kept as-is.
        if identity_change is not None:
            redeploy = await apply_identity_change(repo, conn, user, row, identity_change)

        if payload.description is not None:
            repo.set_description_override(slug, payload.description)
            _audit(conn, user["id"], "data_app.set_description", f"data_app:{slug}", {})

        if payload.usage_tracking is not None and payload.usage_tracking != usage.tracking_enabled(row):
            repo.set_usage_tracking(slug, payload.usage_tracking)
            log_safe(
                user_id=user["id"],
                action="data_app.usage_tracking",
                resource=f"data_app:{slug}",
                params={"enabled": payload.usage_tracking},
            )

        if runtime_updates:
            new_size = runtime_updates.pop("size", None)
            if new_size is not None:
                repo.set_size(slug, new_size)
            new_criticality = runtime_updates.pop("criticality", None)
            if new_criticality is not None:
                repo.set_criticality(slug, new_criticality)
            new_files_cache_ttl_s = runtime_updates.pop("files_cache_ttl_s", None)
            if new_files_cache_ttl_s is not None:
                repo.set_files_cache_ttl_s(slug, new_files_cache_ttl_s)
            if "stop_paused_after_s" in runtime_updates:
                repo.set_stop_paused_after_s(slug, runtime_updates.pop("stop_paused_after_s"))
            if runtime_updates:
                repo.update(row["id"], **runtime_updates)
            left_pause_mode = runtime_changes.get("sleep_mode", {}).get("from") == "pause"
            if left_pause_mode and row.get("state") == "sleeping":
                free = _free_paused_container_held if op_lease_holder is not None else _free_paused_container
                await run_in_threadpool(free, repo, row, _left_pause_mode)
            log_safe(
                user_id=user["id"],
                action="data_app.settings_update",
                resource=f"data_app:{slug}",
                params={"changes": runtime_changes, "redeploy_fields": redeploy_fields},
            )

        if payload.data_package_ids is not None:
            repo.set_data_package_ids(slug, payload.data_package_ids)
            _audit(
                conn,
                user["id"],
                "data_app.set_data_package_ids",
                f"data_app:{slug}",
                {"count": len(payload.data_package_ids)},
            )

        if confirmed_risks:
            _audit(
                conn,
                user["id"],
                "data_app.broad_share_confirmed",
                f"data_app:{slug}",
                {
                    "data_package_ids": confirmed_risks["data_package_ids"],
                    "group_ids": confirmed_risks["group_ids"],
                    "rls_package_ids": confirmed_risks.get("rls_package_ids", []),
                    "missing_package_grants": confirmed_risks.get("missing_package_grants", []),
                    **(
                        {"service_account_id": confirmed_risks["service_account_id"]}
                        if "service_account_id" in confirmed_risks
                        else {}
                    ),
                },
            )
    finally:
        audience.close()
        if op_lease_holder is not None:
            release_op_lease(slug, op_lease_holder)

    fresh = _get_row_or_404(slug, user=user)
    out = _serialize(fresh, include_env=True)
    if redeploy is not None:
        out["redeploy"] = redeploy
    if _runtime_settings_requested(payload):
        out["redeploy_required"] = bool(redeploy_fields) and fresh.get("state") in REACHABLE_STATES
        out["redeploy_required_fields"] = redeploy_fields
    return out


@router.post("", status_code=201, dependencies=[Depends(reject_keboola_header_credential)])
async def create_data_app(
    payload: CreateDataAppRequest,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Create a data app — one Agnes HOSTS, or one it only links to.

    ``repo_mode='internal'`` (default) serves the app's git repo itself;
    ``'external'`` clones the repo at ``repo_url``. Both end in a container
    Agnes runs.

    ``repo_mode='linked'`` (#2345) is the third shape: the app already runs
    somewhere else and Agnes catalogues and governs it — an ``external_url``,
    RBAC grants, a description, and nothing else. The row is ``managed=false``
    with no ``source_ref``, which is what separates it from a linked row the
    MCP-source ingest reconciler created: an operator's link has no upstream to
    disappear, so ``soft_delete_missing_linked`` must never retire it. There is
    no repo, container, service token, git credential or idle reaping — the
    hosted-only routes answer 400 ``linked_app_not_hosted`` (``_reject_linked``)
    and the hosted-only create fields are refused here by name.
    """
    _feature_gate()
    format_refusal = slug_format_refusal(payload.slug)
    if format_refusal:
        raise HTTPException(status_code=400, detail=format_refusal)
    payload.name = _validated_name(payload.name)
    payload.description = _validated_description(payload.description)
    if payload.repo_mode not in ("internal", "external", "linked"):
        raise HTTPException(status_code=400, detail="invalid_repo_mode")
    linked = payload.repo_mode == "linked"
    if not linked:
        await run_in_threadpool(_require_data_app_authoring, user)
    if linked:
        external_url = _validate_linked_create(payload)
    elif (payload.external_url or "").strip():
        # Not a silent drop: a hosted app's URL is the one Agnes serves it at,
        # so a caller who passed external_url meant a linked app and would
        # otherwise get a hosted row whose URL is not the one they gave.
        #
        # Value-based on purpose, unlike the linked side's `model_fields_set`
        # check above: `""` is this field's spelling of "absent", so a client
        # that posts a full body with empty strings states no intent to link —
        # whereas `repo_branch: "main"` on a linked create states a branch.
        raise HTTPException(status_code=400, detail="external_url_requires_linked")
    _validated_sleep_mode(payload.sleep_mode)
    idle_timeout_s = _clamp_idle_timeout(payload.idle_timeout_s)
    stop_paused_after_s = _clamp_stop_paused_after(payload.stop_paused_after_s)
    if stop_paused_after_s is not None and not use_pg():
        raise RequiresPostgresBackend("data_app.stop_paused_after_s")

    is_admin = is_user_admin(user["id"])
    requested_size = payload.size if payload.size not in (None, sizes.DEFAULT_SIZE) else None
    if requested_size is not None:
        _require_admin_for_size(user, requested_size)
        _require_pg_for_size()

    cfg = _effective_config()
    if not linked:
        await run_in_threadpool(
            _require_admin_for_sleep_setting, user, cfg, idle_timeout_s, payload.sleep_mode, stop_paused_after_s
        )
    # Quota is admin-exempt, so the race this lease guards against (two
    # concurrent requests both observing count < max_apps_per_user) only
    # exists for non-admin callers — skip the lease entirely for Admin.
    lease_held = False
    lease_name = holder = ""
    if not is_admin:
        lease_held, lease_name, holder = _acquire_create_lease(user["id"])

    try:
        if not is_admin:
            max_apps = cfg["max_apps_per_user"]
            existing = data_apps_repo().list(owner_user_id=user["id"], include_drafts=False)
            if len(existing) >= max_apps:
                raise HTTPException(status_code=403, detail="app_quota_exceeded")

        repo = data_apps_repo()
        _refuse_taken_slug(payload.slug, user, repo)
        if linked:
            try:
                app_id = repo.create_linked(
                    slug=payload.slug,
                    name=payload.name,
                    description=payload.description,
                    external_url=external_url,
                    # No ingest provenance: nothing syncs this row. NULL rather
                    # than '' so two hand-linked rows never collide in
                    # get_by_source_ref.
                    source_ref=None,
                    owner_user_id=user["id"],
                    managed=False,
                )
            except (duckdb.ConstraintException, sa_exc.IntegrityError) as exc:
                raise HTTPException(status_code=409, detail="slug_exists") from exc
            try:
                await run_in_threadpool(_claim_fresh_slug, payload.slug)
            except Exception:
                repo.delete(app_id)
                raise
            _audit(
                conn,
                user["id"],
                "data_app.link_create",
                f"data_app:{payload.slug}",
                {"name": payload.name, "external_url": external_url},
            )
            # No git_url: there is no repo to push to. `url` is where the app
            # actually lives, matching `_serialize`'s `url` for a linked row.
            return {"id": app_id, "slug": payload.slug, "kind": "linked", "url": external_url}

        kwargs: dict[str, Any] = dict(
            slug=payload.slug,
            name=payload.name,
            owner_user_id=user["id"],
            description=payload.description,
            repo_mode=payload.repo_mode,
            repo_url=payload.repo_url,
            repo_branch=payload.repo_branch,
        )
        default_idle_timeout_s = min(cfg["default_idle_timeout_s"], _owner_idle_timeout_limit(cfg))
        default_sleep_mode = cfg["default_sleep_mode"] if _owner_pause_allowed() else "recreate"
        kwargs["idle_timeout_s"] = idle_timeout_s if idle_timeout_s is not None else default_idle_timeout_s
        kwargs["sleep_mode"] = payload.sleep_mode if payload.sleep_mode is not None else default_sleep_mode

        try:
            app_id = repo.create(**kwargs)
        except (duckdb.ConstraintException, sa_exc.IntegrityError) as exc:
            raise HTTPException(status_code=409, detail="slug_exists") from exc
        try:
            await run_in_threadpool(_claim_fresh_slug, payload.slug)
        except Exception:
            repo.delete(app_id)
            raise

        if requested_size is not None:
            repo.set_size(payload.slug, requested_size)
        if stop_paused_after_s is not None:
            repo.set_stop_paused_after_s(payload.slug, stop_paused_after_s)

        if payload.repo_mode == "internal":
            init_app_repo(payload.slug)

        create_params: dict[str, Any] = {"name": payload.name}
        if requested_size is not None:
            create_params["size"] = requested_size
        _audit(conn, user["id"], "data_app.create", f"data_app:{payload.slug}", create_params)

        public = get_public_url()
        git_url = f"{public}/data-apps.git/{payload.slug}" if public else f"/data-apps.git/{payload.slug}"
        return {"id": app_id, "slug": payload.slug, "kind": "hosted", "git_url": git_url}
    finally:
        if lease_held:
            _release_create_lease(lease_name, holder)


def app_detail_payload(slug: str, user: dict, conn) -> dict | None:
    """The hosted-app Library detail: state and URL (spec §3.3), same shape
    `GET /api/data-apps/{slug}` returns. Returns ``None`` for a missing,
    hidden, or unviewable app rather than raising — the two 404/403 cases
    the route distinguishes collapse to one "not found" for the Library
    (RBAC-hidden rows must not leak existence), matching every other
    `_DETAIL_BUILDERS` entry. `conn` is accepted for signature symmetry and
    unused — `data_apps_repo()`/`can_view_data_app` manage their own
    connections.
    """
    if not _feature_enabled_for_library():
        return None
    row = data_apps_repo().get_by_slug(slug)
    if not row or row.get("state") == "linked_hidden":
        return None
    if not _can_view(user, row):
        return None
    out = _serialize(row)
    out["my_role"] = _my_role(user, row)
    out["can_edit"] = out["my_role"] != "viewer"
    if not row.get("is_draft") and out["can_edit"]:
        out["drafts"] = [
            {
                "id": d["id"],
                "slug": d["slug"],
                "branch": d["draft_branch"],
                "state": d["state"],
                "url": _app_url(d["slug"], _effective_config()),
            }
            for d in data_apps_repo().list_drafts(row["id"])
        ]
    return out


def _feature_enabled_for_library() -> bool:
    """Same gate `_feature_gate()` enforces (`data_apps.enabled`), without
    the `HTTPException` — `app_detail_payload` reports "not found" for a
    disabled feature exactly like a missing row, never a raised error the
    Library's shared `_not_found()` wrapper would have to catch."""
    try:
        _feature_gate()
    except HTTPException:
        return False
    return True


def _invalid_label(exc: InvalidTag) -> HTTPException:
    message = _re.sub(r"\btags\b", "labels", _re.sub(r"\btag\b", "label", str(exc)))
    return HTTPException(status_code=400, detail={"error": "invalid_label", "message": message})


@router.put("/{slug}/labels", response_model=DataAppLabelsUpdateOut)
async def set_my_app_labels(slug: str, body: DataAppLabelsUpdate, user: dict = Depends(get_current_user)):
    _feature_gate()
    person_id = require_person(user)
    row = _get_row_or_404(slug, user=user)
    if not _can_view(user, row):
        raise HTTPException(status_code=404, detail="data_app_not_found")
    try:
        labels = await run_in_threadpool(
            lambda: data_app_user_tags_repo().update_tags(
                person_id, row["id"], replace=body.labels, add=body.add, remove=body.remove
            )
        )
    except InvalidTag as exc:
        raise _invalid_label(exc) from exc
    return {"slug": slug, "labels": labels}


@router.get("/{slug}", response_model=DataAppDetailOut, response_model_exclude_unset=True)
async def get_data_app(slug: str, user: dict = Depends(get_current_user)):
    from app.services.library_sharing import visibility_for

    _feature_gate()
    row = _get_row_or_404(slug, user=user, allow_trashed=True)
    if row.get("trashed_at") is None and not _can_view(user, row):
        raise HTTPException(status_code=403, detail="forbidden")
    out = _serialize(row, include_env=_can_edit(user, row))
    out["my_role"] = _my_role(user, row)
    out["can_edit"] = out["my_role"] != "viewer"
    owner = users_repo().get_by_id(row["owner_user_id"])
    out["owner_email"] = (owner or {}).get("email") or row["owner_user_id"]
    out["owner_name"] = (owner or {}).get("name") or None
    out["visibility"] = visibility_for(ResourceType.DATA_APP.value, slug)
    person_id = _person_id(user)
    if person_id:
        mine_labels = await run_in_threadpool(_my_labels_for, person_id, [row["id"]])
        if mine_labels is not None:
            out["my_labels"] = mine_labels.get(row["id"], [])
    if out["kind"] == "hosted":
        covers = await run_in_threadpool(_app_covers, [row], _effective_config())
        _apply_cover(out, covers.get(row["id"]))
    out["last_deployment"] = _last_deployment_summary(row["id"], viewer=not out["can_edit"])
    if await run_in_threadpool(opens_in_admin, user, row):
        out["opens_in_admin"] = True
    if out["can_edit"] and out["kind"] == "hosted":
        out["can_author"] = await run_in_threadpool(_has_data_app_authoring, user)
    if out["kind"] == "hosted" and not row.get("is_draft") and out["my_role"] in ("owner", "admin") and use_pg():
        out["alerts_available"] = True
    # Drafts are hidden from the list endpoint (`include_drafts=False`);
    # this is where they surface instead — inlined on their PROD parent's
    # detail response. Empty for a draft's own detail (drafts don't have
    # drafts — `create_draft` rejects `parent_is_draft`). Gated the same as
    # the draft-mutating endpoints (owner/Admin only, not any grantee that
    # merely passed `_can_view`) — a read grant on the parent app is not
    # meant to expose in-progress draft branch/state/URL metadata.
    if not row.get("is_draft") and out["can_edit"]:
        out["drafts"] = [
            {
                "id": d["id"],
                "slug": d["slug"],
                "branch": d["draft_branch"],
                "state": d["state"],
                "url": _app_url(d["slug"], _effective_config()),
            }
            for d in data_apps_repo().list_drafts(row["id"])
        ]
    return out


_SCREENSHOT_HEADERS = {
    "cache-control": "private, no-cache",
    "x-content-type-options": "nosniff",
    "content-security-policy": "default-src 'none'; sandbox",
}


@router.get(
    "/{slug}/screenshot",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}, 304: {"description": "The caller's copy is current"}},
)
def get_data_app_screenshot(slug: str, request: Request, user: dict = Depends(get_current_user)) -> Response:
    """The app screenshot taken of a hosted app's first screen after a deployment: a 1200x900 JPEG.

    Served only to someone who may open the app, while the app has no uploaded cover, still runs the same deployed code and reads data as the same identity it had when the screenshot was taken, and the screenshot switch is on; otherwise 404. Revalidated on every use (``ETag``); ``cover_url`` carries it with an ``h`` query parameter that changes with the picture.
    """
    from app.render import app_screenshots

    _feature_gate()
    row = _get_row_or_404(slug, user=user, allow_trashed=True)
    if row.get("trashed_at") is not None or not _can_view(user, row):
        raise HTTPException(status_code=404, detail="data_app_not_found")
    authors = set(_cover_paths([row["id"]]))
    picture = app_screenshots.pictures_for([row], authors).get(row["id"])
    if picture is None:
        raise HTTPException(status_code=404, detail="screenshot_not_found")
    etag = f'"{picture["cover_sha256"]}"'
    if etag in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers={**_SCREENSHOT_HEADERS, "etag": etag})
    data = app_screenshots.read_picture(str(picture["cover_key"]))
    if not data:
        raise HTTPException(status_code=404, detail="screenshot_not_found")
    return Response(content=data, media_type="image/jpeg", headers={**_SCREENSHOT_HEADERS, "etag": etag})


@router.post(
    "/{slug}/deploy",
    dependencies=[Depends(reject_keboola_header_credential)],
    response_model=DataAppDeployOut,
    response_model_exclude_unset=True,
    responses={202: {"model": DataAppDeployOut}},
)
async def deploy_data_app(
    slug: str,
    payload: DeployRequest,
    user: dict = Depends(require_data_app_authoring),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _require_app_editor(user, row)
    # AFTER authz — the distinct 400 must not leak an app's kind/existence
    # to callers who would otherwise get a plain 403 (Devin Review on #1116).
    _reject_linked(row)
    _validate_deploy_request(payload)

    return await run_recorded_deploy(slug, payload, user, conn, row, trigger="manual")


def _owner_changed_since(row: dict) -> bool:
    current = data_apps_repo().get(row["id"])
    return current is not None and current.get("owner_user_id") != row.get("owner_user_id")


async def run_recorded_deploy(
    slug: str,
    payload: DeployRequest,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    row: dict,
    *,
    trigger: str,
    rollback_of: str | None = None,
    audit_action: str = "data_app.deploy",
    recorded_ids: list | None = None,
) -> dict:
    from src.data_apps import deployments

    holder = await run_in_threadpool(_deploy_lease, slug, row)
    try:
        if await run_in_threadpool(_owner_changed_since, row):
            raise HTTPException(status_code=409, detail="app_ownership_changed")
        deployment_id = await run_in_threadpool(
            _begin_deployment,
            row,
            sha=payload.sha or "",
            trigger=trigger,
            triggered_by=user.get("email") or user["id"],
            rollback_of=rollback_of,
        )
        if recorded_ids is not None:
            recorded_ids.append(deployment_id)
    except BaseException:
        with anyio.CancelScope(shield=True):
            await run_in_threadpool(release_op_lease, slug, holder)
        raise
    try:
        with app_alerts.deploy_scope(deployment_id is not None):
            result = await _deploy_locked(
                slug,
                payload,
                user,
                conn,
                row,
                holder,
                audit_action,
                {"rollback_of": rollback_of} if rollback_of else {},
                deployment_id=deployment_id,
            )
    except BaseException as exc:
        detail = getattr(exc, "detail", None)
        failed_check = detail.get("deploy_check") if isinstance(detail, dict) else None
        await run_in_threadpool(
            _finish_deployment,
            deployment_id,
            row,
            state="failed",
            error=deployments.failure_text(exc),
            deploy_check=failed_check,
        )
        raise
    body = json.loads(result.body) if isinstance(result, JSONResponse) else result
    if body.get("ready"):
        await run_in_threadpool(
            _finish_deployment,
            deployment_id,
            row,
            state="succeeded",
            sha=body["deployed_sha"],
            deploy_check=body.get("deploy_check"),
        )
    return result


async def _deploy_locked(
    slug: str,
    payload: DeployRequest,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    row: dict,
    holder: str,
    audit_action: str,
    audit_params: dict,
    *,
    deployment_id: str | None = None,
) -> dict | JSONResponse:
    try:
        repo = data_apps_repo()
        deploy_check_result: CheckReport | None = None
        if payload.mode == "dev":
            # Dev-mode deploys serve the draft's pinned `draft_branch` straight
            # from the parent's repo — `build_config_json` already selects it
            # (`is_draft`) and `redeploy_current` already clones from the
            # parent's slug for draft rows, so there is no ref to fast-forward
            # here at all (drafts never advance `agnes-live`).
            if not row.get("is_draft"):
                raise HTTPException(status_code=400, detail="dev_requires_draft")
            sha = ""
        elif row.get("is_draft"):
            # A draft has no `agnes-live` ref of its own to fast-forward to —
            # only `mode="dev"` deploys are valid for a draft row.
            raise HTTPException(status_code=400, detail="prod_on_draft")
        elif row["repo_mode"] == "external":
            # External repos have no internal bare repo (`init_app_repo` is
            # internal-only at create) — nothing for `fast_forward_live` to
            # fast-forward. The runtime clones HEAD of `repo_branch` at boot
            # (spec §2: external repos are HEAD-at-wake; sha pinning is future
            # work), so an explicit sha in the request can't be honored.
            if payload.sha:
                raise HTTPException(status_code=400, detail="external_repo_sha_unsupported")
            sha = ""
            # An external repo's source never reaches Agnes, so it can never
            # be scanned (#1946). `warn`/`off` say so in the response; `block`
            # refuses the deploy rather than silently exempting it from a
            # policy the operator deliberately opted into.
            check_mode = _deploy_check_mode()
            if check_mode == "block":
                raise HTTPException(status_code=422, detail={"error": "deploy_check_unavailable_external_repo"})
            if check_mode != "off":
                deploy_check_result = skipped_report("external_repo")
        else:
            # Deploy-time exposure scan (#1946) — resolve the SAME target the
            # fast-forward below will land on (explicit sha, else the default
            # branch) and lint it BEFORE `fast_forward_live` ever runs, so a
            # `block`-mode finding never advances `agnes-live` or reaches the
            # runner. `target_sha` is None only when there's nothing valid to
            # check (no commits yet, or a bogus sha) — `fast_forward_live`
            # below raises its own, already-handled error for that.
            check_mode = _deploy_check_mode()
            target_sha = (
                resolve_ref(slug, payload.sha)
                if payload.sha
                else (resolve_ref(slug, "main") or resolve_ref(slug, "HEAD"))
            )
            if check_mode != "off" and target_sha:
                deploy_check_result = await run_in_threadpool(check_git_ref, slug, target_sha, secret_names=())
                _audit(
                    conn,
                    user["id"],
                    "data_app.deploy_check",
                    f"data_app:{slug}",
                    {
                        "status": deploy_check_result["status"],
                        "finding_count": len(deploy_check_result["findings"]),
                        "rule_ids": sorted({f["rule_id"] for f in deploy_check_result["findings"]}),
                    },
                )
                if check_mode == "block" and deploy_check_result["findings"]:
                    raise HTTPException(
                        status_code=422,
                        detail={"error": "deploy_check_failed", "deploy_check": deploy_check_result},
                    )
            if not target_sha:
                if payload.sha:
                    raise HTTPException(status_code=400, detail=f"commit {payload.sha!r} not found in app repo {slug}")
                raise HTTPException(status_code=409, detail="deploy_empty_repo")
            try:
                sha = fast_forward_live(slug, target_sha)
            except ValueError as exc:
                if "no commits to deploy" in str(exc):
                    raise HTTPException(status_code=409, detail="deploy_empty_repo") from exc
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        # Deploy-time `agnes-config/tables.json` (soft-fail, never blocks the
        # deploy below): applied BEFORE `redeploy_current` so any table it
        # declares already exists by the time the container boots. External
        # repos never reach Agnes at all, so there is nothing to read.
        # Lazily imported — avoids a module-level import cycle risk between
        # this control-plane router and the service layer it now reaches into.
        from src.data_apps import tables_service

        if row["repo_mode"] == "external":
            tables_result: dict = {"status": "skipped", "reason": "external_repo"}
        else:
            if payload.mode == "dev":
                # Mirrors `redeploy_current`'s own clone-slug resolution: a
                # draft shares its parent's repo and is pinned to its own
                # iteration branch, never `agnes-live`.
                tables_repo_slug = slug
                if row.get("is_draft") and row.get("parent_app_id"):
                    parent = repo.get(row["parent_app_id"])
                    if parent:
                        tables_repo_slug = parent["slug"]
                tables_ref = row.get("draft_branch") or ""
            else:
                tables_repo_slug = slug
                tables_ref = sha
            try:
                tables_result = await run_in_threadpool(
                    tables_service.apply_tables_file,
                    row,
                    tables_repo_slug,
                    tables_ref,
                    user["id"],
                    limits=tables_service.TableLimits.from_config(_effective_config()),
                    may_change_data_packages=not _collaborator_blocked_from_data_packages(user, row),
                )
            except Exception as exc:
                logger.exception("deploy_data_app: apply_tables_file failed for %s", slug)
                tables_result = {"status": "error", "error": "internal_error", "error_class": type(exc).__name__}

        jobs_result = await run_in_threadpool(_apply_jobs, row, payload, sha, deployment_id, user["id"])

        try:
            # OFF the event loop. `redeploy_current` ends in a synchronous
            # httpx call to the runner sidecar budgeted at `up_timeout()`
            # (600 s by default, for a cold ~1.3 GB image pull). Called inline
            # from this `async def`, one first-deploy-on-a-cold-host would
            # freeze the single uvicorn event loop for that whole window —
            # no /api/health, no sign-in, every other request queued behind
            # an image download. `_run_wake_fn` in `data_apps_proxy.py`
            # already offloads the very same callable for the wake path.
            if row.get("is_draft"):
                from app.services.data_app_code import clear_pending_reload

                await run_in_threadpool(clear_pending_reload, slug)
            await run_in_threadpool(redeploy_current, row)
        except ServiceAccountUnavailableError as exc:
            raise service_account_unavailable(exc) from exc
        except OwnerNotFoundError as err:
            raise HTTPException(status_code=500, detail="owner_not_found") from err
        except DraftParentMissingError as err:
            raise HTTPException(status_code=409, detail="parent_not_found") from err
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (RunnerUnavailable, RunnerError) as exc:
            # `redeploy_current` already recorded state=error + state_detail
            # via `_handle_runner_failure`; this only decides what the caller
            # of THIS request is told.
            raise _runner_http_error(exc) from exc

        repo.record_deploy(row["id"], sha)
        repo.set_state(row["id"], "deploying", "starting")
        readiness = await run_in_threadpool(_await_container_ready, slug, _deploy_wait_seconds())
        if readiness == "failed":
            await run_in_threadpool(
                app_alerts.mark_error,
                repo,
                row["id"],
                "container exited during deploy",
                reason_code="container_exited_during_deploy",
            )
            _audit(
                conn, user["id"], audit_action, f"data_app:{slug}", {"sha": sha, "outcome": "failed", **audit_params}
            )
            raise HTTPException(
                status_code=502,
                detail={"error": "app_failed_to_start", "state": "error", "deployed_sha": sha},
            )
        if readiness == "ready":
            repo.set_state(row["id"], "running")
        _audit(conn, user["id"], audit_action, f"data_app:{slug}", {"sha": sha, **audit_params})

        state = "running" if readiness == "ready" else "deploying"
        result: dict = {
            "state": state,
            "state_label": state_label(state),
            "ready": readiness == "ready",
            "deployed_sha": sha,
            "tables": tables_result,
            "jobs": jobs_result,
        }
        if deploy_check_result is not None:
            result["deploy_check"] = deploy_check_result
        if readiness == "ready":
            return result
        return JSONResponse(result, status_code=202)
    finally:
        release_op_lease(slug, holder)


@router.post("/{slug}/git-credential", dependencies=[Depends(reject_keboola_header_credential)])
async def mint_git_credential(
    slug: str,
    request: Request,
    user: dict = Depends(require_data_app_authoring),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Return a git clone URL for the app; for a PAT or browser caller it embeds the app owner's 24-hour `data-app-git:<slug>` push credential.

    An Admin reaching someone else's app on an MCP connector or
    chat token gets `403 sandbox_credential_not_allowed`, even when also a
    collaborator: that credential would carry the owner's identity and outlive
    the token that asked for it. The app's owner and a collaborator who is not
    an Admin keep this route on those tokens.

    A chat-session caller gets the credential-free relay URL
    (`$AGNES_SERVER_BASE/data-apps.git/<slug>`) and nothing is minted, so no
    push token reaches the conversation transcript. An MCP client connected
    through OAuth gets the plain repository URL with no credential and nothing
    is minted; git then signs in with the user's own personal access token.

    Deliberately gated by `get_current_user`, NOT `require_session_token`:
    `agnes app git-credential` authenticates with the PAT `agnes login` wrote
    (`cli/config.py::get_token`), and the same is true of this route's MCP
    tool over the PAT-authenticated SSE transport. Refusing a PAT here would
    break a shipped command while changing nothing an attacker can do — the
    git surface admits a plain PAT for a push directly
    (`app/api/data_apps_git.py`: `allowed = is_owner or admin`, pinned by
    `tests/test_data_apps_git.py::test_push_allowed_for_owner`), so a PAT
    holder reaches the same repo one `git push` away with no mint call at all.
    The mint is a convenience wrapper over authority the caller already holds,
    not the gate that grants it.
    """
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _require_app_editor(user, row)
    if _my_role(user, row) == "admin":
        refuse_agent_surface_credential(request)
    # AFTER authz — the distinct 400 must not leak an app's kind/existence
    # to callers who would otherwise get a plain 403 (Devin Review on #1116).
    _reject_linked(row)
    try:
        url = await run_in_threadpool(_git_url_for_caller, row, request, user)
    except OwnerNotFoundError as exc:
        raise HTTPException(status_code=500, detail="owner_not_found") from exc
    _audit(conn, user["id"], "data_app.git_credential", f"data_app:{slug}", {})
    return {"git_clone_url": url}


class PreviewGrantRequest(BaseModel):
    purpose: Literal["view"] | None = None


@router.post("/{slug}/preview-grant", dependencies=[Depends(reject_keboola_header_credential)])
async def create_preview_grant(
    slug: str,
    request: Request,
    payload: PreviewGrantRequest | None = None,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Mint a short-TTL `data-app-preview:<slug>` cookie for the in-chat
    preview iframe (wave 3C, spec §7 / Q4).

    Chat-surface-internal: this is what `agnes_data_app_preview`'s live-URL
    call hits server-side to hand the iframe a same-origin cookie so it can
    load `/apps/<slug>/` without a cross-origin login. Any caller who can
    already *view* the app (owner, Admin, or a group grant — same predicate
    as `GET /{slug}`) may request one; unlike `git-credential`, this is not
    owner/Admin-only, since a granted viewer previewing a draft is a normal
    part of the review loop. No REST/CLI analogue is expected — see
    `_EXEMPT` in `tests/test_documentation_api_triple_surface.py`.
    """
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    if not _can_view(user, row):
        raise HTTPException(status_code=403, detail="forbidden")
    if payload is not None and payload.purpose == "view":
        from app.instance_config import get_agent_data_app_access_enabled

        if not get_agent_data_app_access_enabled() or _my_role(user, row) != "owner":
            raise HTTPException(status_code=403, detail="preview_owner_only")
    _reject_linked(row)
    from app.auth.data_app_viewer import refuse_viewer_data_for_a_refused_session
    from app.auth.session_binding import request_chat_session_id
    from src.data_apps.identity import viewer_mode

    chat_session_id = request_chat_session_id(request, user)
    if viewer_mode(row):
        refuse_viewer_data_for_a_refused_session(chat_session_id, user)
    try:
        _token, cookie = _mint_preview_token(
            row,
            user,
            chat_session_id=chat_session_id,
            parent_token_id=request_credential_lineage_claims(request).get(PARENT_TOKEN_ID_CLAIM),
            anchor_claims=request_credential_anchor_claims(request),
            secure=cookie_secure(request),
        )
    except SlugNotCookieSafeError as exc:
        # The mint's own header-safety refusal (slug unsafe in a cookie name)
        # is deliberate and side-effect-free — surface it as a clean 400, not
        # an unhandled 500. Caught by its dedicated type only: a blanket
        # ValueError catch also relabelled unrelated backend faults
        # (create_access_token claims, repo validation) as a bad app name;
        # those must keep surfacing as 500s (Devin Review on this PR).
        raise HTTPException(status_code=400, detail="slug_not_cookie_safe") from exc
    expires_at = datetime.now(UTC) + timedelta(seconds=_PREVIEW_TOKEN_TTL_S)
    _audit(conn, user["id"], "data_app.preview_grant", f"data_app:{slug}", {})
    # Install the cookie via a real Set-Cookie response header, not just the JSON
    # body: the cookie is `HttpOnly`, and a browser silently discards an HttpOnly
    # cookie set through `document.cookie` (RFC 6265bis). The chat frontend makes
    # a same-origin `fetch()` to this endpoint (the browser is already the chat
    # user), so this header lands the cookie on the app origin for the iframe to
    # send — HttpOnly intact. `preview_cookie` stays in the body for callers/tests.
    resp = JSONResponse({"preview_cookie": cookie, "expires_at": expires_at.isoformat()})
    resp.headers.append("set-cookie", cookie)
    return resp


@router.post("/{slug}/drafts", status_code=201, dependencies=[Depends(reject_keboola_header_credential)])
async def create_draft(
    slug: str,
    payload: CreateDraftRequest,
    request: Request,
    user: dict = Depends(require_data_app_authoring),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Create a draft copy of the prod app ``slug`` on ``payload.branch``.

    The draft row (Task 1's ``create_draft``) is a full ``data_apps`` row
    with ``is_draft=True`` and ``parent_app_id`` pointing at the prod app —
    it is deployed/stopped/deleted like any other app, just excluded from
    the default list (Task 6). ``ensure_branch`` (Task 2) creates the
    branch on the *prod* app's git repo (drafts don't get their own repo —
    they're a ref + a registry row layered on top of the parent's); the
    clone URL handed back points at the parent's repo, since that's the repo
    the branch — and thus any push — actually lives in; it carries a minted
    credential only for a PAT or browser caller, and never for a
    chat token of an Admin who does not own the app
    (``_git_url_for_caller``).

    The draft starts with its parent's data identity and follows later changes
    to it (``patch_data_app``).

    Ordering is deliberate: the registry row is inserted BEFORE the git
    branch is created. Doing it the other way round would leave an orphaned
    branch on the parent's repo whenever ``create_draft`` hits a slug
    collision (409 ``slug_exists``) — a git side effect with no
    corresponding row, invisible to any registry-driven cleanup. With the
    row created first, a slug collision has no git side effect at all; if
    ``ensure_branch`` then fails (409 ``parent_has_no_main``), the
    just-inserted row is deleted so a failed create-draft call never leaves
    a dangling draft behind either.
    """
    _feature_gate()
    parent = _get_row_or_404(slug, user=user)
    _require_app_editor(user, parent)
    _reject_linked(parent)
    if parent.get("is_draft"):
        raise HTTPException(status_code=400, detail="parent_is_draft")
    if (
        not _BRANCH_RE.match(payload.branch)
        or not _is_git_valid_branch(payload.branch)
        or is_reserved_draft_branch(payload.branch)
    ):
        raise HTTPException(status_code=400, detail="invalid_branch")
    # Before the row and the branch exist: this call ends in a push credential
    # for the PARENT's owner, and a refusal after the write would leave an
    # orphaned draft whose retry then reads as `slug_exists`. A missing owner
    # keeps its documented 500 `owner_not_found` — moving the check earlier
    # must not change WHICH error a caller sees, only when.
    try:
        await run_in_threadpool(_require_owner_can_author, parent, _collaborator_subject(parent, user))
    except OwnerNotFoundError as exc:
        raise HTTPException(status_code=500, detail="owner_not_found") from exc
    draft_slug = _draft_slug(slug, payload.branch)

    repo = data_apps_repo()
    _refuse_taken_slug(draft_slug, user, repo)
    try:
        cfg = await run_in_threadpool(_effective_config)
        draft_id = repo.create_draft(
            parent_app_id=parent["id"],
            slug=draft_slug,
            branch=payload.branch,
            owner_user_id=parent["owner_user_id"],
            idle_timeout_s=min(_DRAFT_IDLE_TIMEOUT_S, _owner_idle_timeout_limit(cfg)),
        )
    except (duckdb.ConstraintException, sa_exc.IntegrityError) as exc:
        raise HTTPException(status_code=409, detail="slug_exists") from exc
    latest_parent = repo.get_by_slug(slug, include_trashed=True)
    if latest_parent is None or latest_parent.get("trashed_at") is not None:
        repo.delete(draft_id)
        raise HTTPException(
            status_code=409,
            detail={"error": "data_app_trashed", "message": "The app is in trash. Restore it first."},
        )
    try:
        await run_in_threadpool(_claim_fresh_slug, draft_slug)
    except Exception:
        repo.delete(draft_id)
        raise

    if use_pg():
        repo.set_data_identity(draft_slug, draft_identity_for(data_identity_value(parent)))

    from src.data_apps.git_repos import delete_branch, ensure_branch

    try:
        ensure_branch(slug, payload.branch, base="main")
    except ValueError as exc:
        repo.delete(draft_id)
        raise HTTPException(status_code=409, detail="parent_has_no_main") from exc
    except subprocess.CalledProcessError as exc:
        # Belt-and-braces: `_is_git_valid_branch` should already reject
        # everything `git update-ref` refuses, but if some other
        # git-invalid form ever slips past it, fail the same way (400
        # `invalid_branch`, draft row rolled back) rather than surfacing an
        # unhandled 500 and leaving an orphaned draft row that would turn a
        # retry into a misleading 409 `slug_exists`.
        repo.delete(draft_id)
        raise HTTPException(status_code=400, detail="invalid_branch") from exc

    try:
        # Push credential is against the PROD repo — and bound to the caller's
        # own credential, exactly as `mint_git_credential` does it: this route
        # hands back the same 24-hour token and must not be the one surface
        # that forgets the binding.
        git_url = await run_in_threadpool(_git_url_for_caller, parent, request, user)
    except OwnerNotFoundError as exc:
        # Same rollback contract as the two failure paths above — a failed
        # create-draft call must never leave the row or the branch behind,
        # or a retry gets a misleading 409 `slug_exists`.
        repo.delete(draft_id)
        with contextlib.suppress(ValueError):
            delete_branch(slug, payload.branch)
        raise HTTPException(status_code=500, detail="owner_not_found") from exc

    _audit(
        conn,
        user["id"],
        "data_app.draft_create",
        f"data_app:{draft_slug}",
        {"parent": slug, "branch": payload.branch},
    )
    return {"id": draft_id, "slug": draft_slug, "branch": payload.branch, "git_clone_url": git_url}


async def _teardown_draft(
    repo,
    parent_slug: str,
    draft: dict,
    conn: duckdb.DuckDBPyConnection,
    actor_id: str,
    held_holders: dict[str, str] | None = None,
    expected_head: str | None = None,
) -> bool:
    """Shared draft-teardown body: best-effort container stop, service-token
    revoke, draft-branch delete on the PARENT repo, registry row delete,
    and config-dir cleanup. Used by both ``delete_draft`` (single draft) and
    ``delete_data_app``'s cascade (all drafts of a deleted parent) so the two
    call sites can't drift on what "delete a draft" actually tears down.

    A deployed draft has its own slug and container reachable via
    ``/apps/<draft_slug>/``, so the container-stop step takes the SAME
    ``dataapp:op:{draft_slug}`` lease every other runner-mutating operation
    serializes on (``deploy_data_app``/``stop_data_app``/``delete_data_app``/
    the ingress proxy's wake path) — without it, a concurrent wake-on-request
    for the draft could race ``runner.up()`` against this teardown's
    ``runner.stop()``, the exact unlocked check-then-act corruption the
    lease exists to prevent (see CHANGELOG 0.76.23).

    ``async`` only so the runner call can be offloaded — both call sites are
    already `async def` handlers, and a blocking sidecar call left inline
    there runs on the single event loop.
    """
    return await run_in_threadpool(
        _teardown_draft_sync, repo, parent_slug, draft, conn, actor_id, held_holders, expected_head
    )


def _teardown_draft_sync(
    repo,
    parent_slug: str,
    draft: dict,
    conn: duckdb.DuckDBPyConnection,
    actor_id: str,
    held_holders: dict[str, str] | None,
    expected_head: str | None,
) -> bool:
    draft_slug = draft["slug"]
    holder = (held_holders.pop(draft_slug, None) if held_holders is not None else None) or require_op_lease(draft_slug)
    try:
        current = repo.get_by_slug(draft_slug)
        if current is None or current["id"] != draft["id"]:
            return False
        if expected_head and not is_reserved_draft_branch(draft.get("draft_branch")):
            from src.data_apps.git_repos import delete_branch

            if not delete_branch(parent_slug, draft["draft_branch"], expected_head):
                return False
        try:
            _runner().stop(draft_slug, "purge")
        except (RunnerUnavailable, RunnerError):
            logger.warning("_teardown_draft: runner stop failed for %s (continuing)", draft_slug)
        _remove_draft_records(repo, parent_slug, draft, current, actor_id)
    finally:
        release_op_lease(draft_slug, holder)
    _purge_app_files(draft["id"])
    _purge_app_deployments(draft["id"])
    _audit(conn, actor_id, "data_app.draft_delete", f"data_app:{draft_slug}", {"parent": parent_slug})
    return True


def _remove_draft_records(repo, parent_slug: str, draft: dict, current: dict, actor_id: str) -> None:
    from src.data_apps import tables_service
    from src.data_apps.git_repos import delete_branch

    draft_slug = draft["slug"]
    _revoke_service_token(current)
    if not is_reserved_draft_branch(draft.get("draft_branch")):
        try:
            delete_branch(parent_slug, draft["draft_branch"])
        except ValueError:
            pass
    try:
        tables_service.purge_all_for_app(
            draft, actor_id, limits=tables_service.TableLimits.from_config(_effective_config())
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("_teardown_draft: purge_all_for_app failed for %s (continuing): %s", draft_slug, exc)
    _release_slug(draft_slug)
    repo.delete(draft["id"])
    _rmtree_config_dir(draft_slug)


@router.delete("/{slug}/drafts/{draft_slug}", status_code=204)
async def delete_draft(
    slug: str,
    draft_slug: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Tear down a single draft: owner/Admin of the PARENT app; 400
    ``not_a_draft`` if ``draft_slug`` isn't a draft of ``slug`` (including
    ``draft_slug == slug`` itself); 404 if ``draft_slug`` doesn't exist at
    all. Mirrors ``delete_data_app``'s teardown via the shared
    ``_teardown_draft`` helper — container stop, token revoke, branch
    delete, row delete, config-dir cleanup.
    """
    _feature_gate()
    parent = _get_row_or_404(slug, user=user)
    _require_app_editor(user, parent)

    repo = data_apps_repo()
    draft = repo.get_by_slug(draft_slug)
    if draft is None:
        raise HTTPException(status_code=404, detail="data_app_not_found")
    if not draft.get("is_draft") or draft.get("parent_app_id") != parent["id"]:
        raise HTTPException(status_code=400, detail="not_a_draft")

    await _teardown_draft(repo, slug, draft, conn, user["id"])


def _load_draft_for_publish(slug: str, draft_slug: str, user: dict):
    parent = _get_row_or_404(slug, user=user)
    _require_app_editor(user, parent)
    repo = data_apps_repo()
    draft = repo.get_by_slug(draft_slug)
    if draft is None:
        raise HTTPException(status_code=404, detail="data_app_not_found")
    if (
        not draft.get("is_draft")
        or draft.get("parent_app_id") != parent["id"]
        or is_reserved_draft_branch(draft.get("draft_branch"))
    ):
        raise HTTPException(status_code=400, detail="not_a_draft")
    return repo, parent, draft


def _fast_forward_main_to_draft(slug: str, branch: str, expected_head: str) -> tuple[str, str]:
    from src.data_apps import code_store

    head = resolve_ref(slug, branch)
    if head is None:
        raise HTTPException(status_code=404, detail="data_app_not_found")
    if expected_head and expected_head != head:
        raise HTTPException(status_code=409, detail="draft_moved")
    main = resolve_ref(slug, "main")
    if main is None:
        raise HTTPException(status_code=409, detail="deploy_empty_repo")
    if not code_store.is_ancestor(slug, main, head):
        raise HTTPException(status_code=409, detail="draft_behind")
    try:
        code_store.fast_forward_branch(slug, "main", head, expected_old=main)
    except code_store.BranchMoved as exc:
        raise HTTPException(status_code=409, detail="draft_moved") from exc
    except code_store.CodeStoreError as exc:
        raise HTTPException(status_code=409, detail="draft_behind") from exc
    return main, head


@router.post(
    "/{slug}/drafts/{draft_slug}/publish",
    response_model=PublishDraftOut,
    responses={202: {"model": PublishDraftOut}},
    dependencies=[Depends(reject_keboola_header_credential)],
)
async def publish_draft(
    slug: str,
    draft_slug: str,
    payload: PublishDraftRequest,
    user: dict = Depends(require_data_app_authoring),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Publishes a draft: moves main to the draft, deploys it, removes the
    draft. Owner, collaborator or admin; fast-forward only. 409
    ``draft_moved`` when the draft is not at ``expected_head``; 409
    ``draft_behind`` when ``main`` has commits the draft lacks. A failed
    deploy keeps the draft and answers with the deploy error and
    ``draft_removed: false``; a deploy still starting answers 202 with
    ``deploying: true`` and keeps the draft. A draft that got newer commits
    while it went live stays too, with ``draft_has_newer: true``."""
    _feature_gate()
    repo, parent, draft = await run_in_threadpool(_load_draft_for_publish, slug, draft_slug, user)
    _, head = await run_in_threadpool(_fast_forward_main_to_draft, slug, draft["draft_branch"], payload.expected_head)

    recorded: list = []
    publish_audit = {"draft": draft_slug, "sha": head}

    async def audit_publish(**extra) -> None:
        await run_in_threadpool(
            _audit,
            conn,
            user["id"],
            "data_app.draft_publish",
            f"data_app:{slug}",
            {**publish_audit, **extra},
        )

    try:
        result = await run_recorded_deploy(
            slug,
            DeployRequest(sha=head),
            user,
            conn,
            parent,
            trigger="publish",
            audit_action="data_app.deploy",
            recorded_ids=recorded,
        )
    except HTTPException as exc:
        await audit_publish(deployment_id=recorded[0] if recorded else None, draft_removed=False)
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail, "draft_removed": False})

    deployment_id = recorded[0] if recorded else None
    body = json.loads(result.body) if isinstance(result, JSONResponse) else result
    if not body.get("ready"):
        await audit_publish(deployment_id=deployment_id, draft_removed=False)
        return JSONResponse(
            status_code=202,
            content={"sha": head, "deployment_id": deployment_id, "deploying": True, "draft_removed": False},
        )

    removed = await _teardown_draft(repo, slug, draft, conn, user["id"], expected_head=head)
    if not removed:
        await audit_publish(deployment_id=deployment_id, draft_removed=False, draft_has_newer=True)
        return {"sha": head, "deployment_id": deployment_id, "draft_removed": False, "draft_has_newer": True}
    await audit_publish(deployment_id=deployment_id, draft_removed=True)
    return {"sha": head, "deployment_id": deployment_id, "draft_removed": True}


@router.post("/{slug}/stop", response_model=DataAppStopOut)
async def stop_data_app(
    slug: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _require_app_editor(user, row)
    # AFTER authz — the distinct 400 must not leak an app's kind/existence
    # to callers who would otherwise get a plain 403 (Devin Review on #1116).
    _reject_linked(row)

    if row.get("state") == "created" and not row.get("deployed_sha"):
        return {"state": "created"}

    holder = require_op_lease(slug)
    try:
        repo = data_apps_repo()
        try:
            await run_in_threadpool(_runner().stop, slug, "recreate")
        except (RunnerUnavailable, RunnerError) as exc:
            await run_in_threadpool(_handle_runner_failure, repo, row["id"], exc)
            raise _runner_http_error(exc) from exc

        repo.set_state(row["id"], "stopped")
        # Spec §8/§10: an explicit stop revokes the service token — unlike
        # reap-idle's sleep transition (see reap_idle_data_apps), which leaves
        # it live so the app can wake later. A stop is an operator decision that
        # the app isn't coming back on its own; the credential goes with it.
        _revoke_service_token(row)
        repo.update(row["id"], service_token_id="")
        _revoke_job_credentials(row)
        _audit(conn, user["id"], "data_app.stop", f"data_app:{slug}")
        return {"state": "stopped"}
    finally:
        release_op_lease(slug, holder)


def _apps_repo():
    return data_apps_repo()


def _trashed_rows() -> list[dict]:
    return data_apps_repo().list(include_drafts=False, trashed_only=True, limit=100000)


@router.post("/{slug}/trash", response_model=DataAppTrashOut)
async def trash_data_app(
    slug: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    _feature_gate()
    _trash_gate()
    row = _get_row_or_404(slug, user=user, allow_trashed=True)
    _require_owner_or_admin(user, row)
    if row.get("is_draft"):
        raise HTTPException(status_code=400, detail="use_draft_delete_route")
    if row.get("trashed_at") is not None:
        return {"slug": slug, "trashed_at": row["trashed_at"]}

    repo = await run_in_threadpool(_apps_repo)
    holder = require_op_lease(slug)
    draft_holders: dict[str, str] = {}
    try:
        current = await run_in_threadpool(repo.get_by_slug, slug, include_trashed=True)
        if current is None or current["id"] != row["id"]:
            raise HTTPException(status_code=404, detail="data_app_not_found")
        if current.get("trashed_at") is not None:
            return {"slug": slug, "trashed_at": current["trashed_at"]}
        if current.get("repo_mode") != "linked":
            drafts = await run_in_threadpool(repo.list_drafts, current["id"])
            for draft in drafts:
                draft_holders[draft["slug"]] = await run_in_threadpool(require_op_lease, draft["slug"])
            never_ran = current.get("state") == "created" and not current.get("deployed_sha")
            if not never_ran and current.get("state") != "stopped":
                try:
                    await run_in_threadpool(_runner().stop, slug, "recreate")
                except (RunnerUnavailable, RunnerError) as exc:
                    raise _runner_http_error(exc) from exc
            await run_in_threadpool(_stop_job_runs, current)
            _revoke_service_token(current)
            await run_in_threadpool(repo.update, current["id"], service_token_id="")
            _rmtree_config_dir(slug)
            if not never_ran:
                await run_in_threadpool(repo.set_state, current["id"], "stopped")
            for draft in drafts:
                await _teardown_draft(repo, slug, draft, conn, user["id"], draft_holders)
        if not await run_in_threadpool(repo.trash, current["id"], user["id"]):
            raise HTTPException(status_code=409, detail="operation_in_progress")
        if current.get("repo_mode") != "linked":
            for draft in await run_in_threadpool(repo.list_drafts, current["id"]):
                await _teardown_draft(repo, slug, draft, conn, user["id"])
        await run_in_threadpool(close_offers, current["id"], "trashed")
        _audit(conn, user["id"], "data_app.trash", f"data_app:{slug}")
        trashed = await run_in_threadpool(repo.get_by_slug, slug, include_trashed=True)
        return {"slug": slug, "trashed_at": trashed["trashed_at"] if trashed else None}
    finally:
        while draft_holders:
            draft_slug, draft_holder = draft_holders.popitem()
            release_op_lease(draft_slug, draft_holder)
        release_op_lease(slug, holder)


@router.post("/{slug}/restore", response_model=DataAppTrashOut)
def restore_data_app(
    slug: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    _feature_gate()
    _require_trash_backend()
    row = _get_row_or_404(slug, user=user, allow_trashed=True)
    _require_owner_or_admin(user, row)
    if row.get("trashed_at") is None:
        raise HTTPException(
            status_code=409,
            detail={"error": "data_app_not_trashed", "message": "The app is not in trash."},
        )
    from app.auth.elevation import admin_reach

    reach = admin_reach(user)
    create_held = False
    create_lease = create_holder = ""
    if not reach:
        create_held, create_lease, create_holder = _acquire_create_lease(row["owner_user_id"])
    holder = None
    try:
        holder = require_op_lease(slug)
        latest = data_apps_repo().get_by_slug(slug, include_trashed=True)
        if latest is None or latest["id"] != row["id"]:
            raise HTTPException(status_code=404, detail="data_app_not_found")
        if latest.get("trashed_at") is None:
            raise HTTPException(
                status_code=409,
                detail={"error": "data_app_not_trashed", "message": "The app is not in trash."},
            )
        if not reach:
            live = data_apps_repo().list(owner_user_id=row["owner_user_id"], include_drafts=False)
            if len(live) >= _effective_config()["max_apps_per_user"]:
                raise HTTPException(status_code=403, detail="app_quota_exceeded")
        data_apps_repo().restore(row["id"])
        _audit(conn, user["id"], "data_app.restore", f"data_app:{slug}")
    finally:
        if holder is not None:
            release_op_lease(slug, holder)
        if create_held:
            _release_create_lease(create_lease, create_holder)
    return {"slug": slug, "trashed_at": None}


@router.delete("/{slug}", status_code=204)
async def delete_data_app(
    slug: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    delete_tables: bool | None = None,
):
    """Runner stop + service-token revoke + git repo, sharing and registry row delete for a hosted app.

    204 No Content, no body (project convention — see
    ``tests/test_api_design_rules.py::test_delete_returns_204``). The git
    repo directory under ``${DATA_DIR}/apps/git/<slug>.git`` and the
    ``(data_app, <slug>)`` grants are removed, so an app created later under
    the same slug starts with an empty repository and is shared with nobody.
    The RUNTIME config dir (``${DATA_DIR}/apps/<slug>``, holding the
    ``config.json`` apps-runner wrote — see ``_resolve_host_path`` in
    ``services/apps_runner/api.py``) is different: it carries the
    now-revoked service JWT in plaintext, so it's removed best-effort as
    hygiene.

    A linked app (``repo_mode='linked'``) only loses its registry row and its
    collaborators: Agnes hosts nothing for it, and its ``(data_app, <slug>)``
    grants (the groups that can open it) are kept, so a lister sync that
    lists it again under the same slug shares it with the same groups; a
    linked app created again under the slug through ``POST /api/data-apps``
    drops them and starts shared with nobody.

    Cascades to any live drafts: a prod app's drafts share its git repo and
    reference its id as ``parent_app_id``, so deleting the parent without
    tearing them down first would leave orphaned draft rows/branches/
    containers behind. Each draft is torn down via the same
    ``_teardown_draft`` helper ``delete_draft`` uses, BEFORE this app's own
    teardown. (Drafts can't themselves have drafts — ``create_draft``
    rejects ``parent_is_draft`` — so this loop is a no-op when ``row`` is
    itself a draft — which can't happen anyway, see below.)

    A draft ``slug`` is rejected outright (400 ``use_draft_delete_route``)
    rather than falling through to this function's own teardown below,
    which — unlike ``_teardown_draft`` — never deletes the draft's branch
    on the PARENT's repo; going through here would silently orphan it.
    ``DELETE /{slug}/drafts/{draft_slug}`` is the only path that tears a
    draft down correctly.

    Without ``delete_tables`` the app-owned tables are kept while the
    Postgres-backed instance (their data and declarations stay in the
    catalog as orphans an admin can still read and purge) and deleted with the
    app on a DuckDB-backed one. ``delete_tables=true`` or ``false`` decides either way.
    """
    _feature_gate()
    purge_tables = delete_tables if delete_tables is not None else not use_pg()
    await _delete_data_app_row(slug, user, conn, purge_tables, require_trashed=False)


def _aware_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.max.replace(tzinfo=UTC)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


async def _delete_data_app_row(
    slug: str,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    delete_tables: bool,
    require_trashed: bool,
    trashed_before: datetime | None = None,
) -> None:
    # allow_hidden: a retired linked row (and its lingering grants) is exactly
    # what an admin needs to purge — see _get_row_or_404.
    row = _get_row_or_404(slug, allow_hidden=True, user=user, allow_trashed=True)
    _require_owner_or_admin(user, row)
    if row.get("is_draft"):
        raise HTTPException(status_code=400, detail="use_draft_delete_route")

    repo = data_apps_repo()
    # Linked rows: registry-only removal — Agnes hosts nothing for them, so
    # there is no runner container, service token, git repo, or config dir to
    # tear down, and running the hosted teardown would 500 on the synthetic
    # 'system' owner. This is the admin's ONLY retire path for a row orphaned
    # by unregistering its MCP source/lister (the reconciler can no longer
    # hide it); on a still-syncing source the next lister run recreates the
    # row under the same deterministic slug, grants intact — a harmless no-op
    # loop rather than data loss (Devin Review on #1116).
    if row.get("repo_mode") == "linked":
        linked_holder = require_op_lease(slug) if require_trashed else None
        try:
            if require_trashed:
                latest = repo.get_by_slug(slug, include_trashed=True)
                if latest is None or latest["id"] != row["id"] or latest.get("trashed_at") is None:
                    raise HTTPException(status_code=409, detail="data_app_not_trashed")
                if trashed_before is not None and _aware_utc(latest["trashed_at"]) > trashed_before:
                    raise HTTPException(status_code=409, detail="data_app_not_trashed")
            repo.delete(row["id"])
            await run_in_threadpool(_purge_app_collaborators, row["id"])
            await run_in_threadpool(_purge_app_nav_pins, slug)
            await run_in_threadpool(_purge_app_menu_section, slug)
            _audit(
                conn,
                user["id"],
                "data_app.delete",
                f"data_app:{slug}",
                {"linked": True, "source_ref": row.get("source_ref")},
            )
        finally:
            if linked_holder is not None:
                release_op_lease(slug, linked_holder)
        return
    # Drafts live on the parent's repo and have their own containers/branches;
    # tear them down first so deleting a prod app can't strand them.
    for draft in repo.list_drafts(row["id"]):
        await _teardown_draft(repo, slug, draft, conn, user["id"])

    holder = require_op_lease(slug)
    try:
        current = repo.get_by_slug(slug, include_trashed=True)
        if current is None or current["id"] != row["id"]:
            raise HTTPException(status_code=404, detail="data_app_not_found")
        if require_trashed and current.get("trashed_at") is None:
            raise HTTPException(status_code=409, detail="data_app_not_trashed")
        if trashed_before is not None and _aware_utc(current.get("trashed_at")) > trashed_before:
            raise HTTPException(status_code=409, detail="data_app_not_trashed")
        # Best-effort: a dead runner must not block deleting the registry row
        # (there'd otherwise be no way to remove an app whose container host is
        # gone).
        try:
            await run_in_threadpool(_runner().stop, slug, "purge")
        except (RunnerUnavailable, RunnerError):
            logger.warning("delete_data_app: runner stop failed for %s (continuing)", slug)

        _revoke_service_token(current)
        await run_in_threadpool(_purge_app_jobs, current)
        tables_deleted = await run_in_threadpool(_purge_app_tables, row, user["id"]) if delete_tables else []
        repo_removed = await run_in_threadpool(_release_slug, slug)
        open_offer_ids = await run_in_threadpool(offer_ids_of, row["id"])
        repo.delete(row["id"])
        await run_in_threadpool(settle_deleted_offers, open_offer_ids, row["id"])
        try:
            from src.data_apps import notifications_service

            await run_in_threadpool(notifications_service.close_all, row)
        except Exception:
            logger.warning("delete_data_app: closing the notifications of %s failed (continuing)", slug, exc_info=True)

        _rmtree_config_dir(slug)

        files_outcome = await run_in_threadpool(_purge_app_files, row["id"])
        await run_in_threadpool(_purge_app_screenshots, row["id"])
        await run_in_threadpool(_purge_app_deployments, row["id"])
        await run_in_threadpool(_purge_app_collaborators, row["id"])
        await run_in_threadpool(_purge_app_nav_pins, slug)
        await run_in_threadpool(_purge_app_menu_section, slug)

        _audit(
            conn,
            user["id"],
            "data_app.delete",
            f"data_app:{slug}",
            {
                "files_deleted": files_outcome["deleted"],
                "files_left_for_sweep": files_outcome["failed"],
                "repo_dir_left_on_disk": not repo_removed,
                "tables_deleted": tables_deleted,
                "tables_left_in_catalog": _tables_left_in_catalog(row["id"]),
                "trashed": row.get("trashed_at") is not None,
            },
        )
    finally:
        release_op_lease(slug, holder)


@router.put("/{slug}/secrets")
async def set_data_app_secrets(
    slug: str,
    payload: SecretsRequest,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _require_app_editor(user, row)
    # AFTER authz — the distinct 400 must not leak an app's kind/existence
    # to callers who would otherwise get a plain 403 (Devin Review on #1116).
    _reject_linked(row)

    try:
        previous_values: dict[str, Any] = {}
        previous_stamps: dict[str, str] = {}
        if row.get("secrets_enc"):
            try:
                previous_values, previous_stamps = secret_blob.load(decrypt_secret(row["secrets_enc"].encode("ascii")))
            except Exception:  # noqa: BLE001
                previous_values, previous_stamps = {}, {}
        now = datetime.now(UTC).isoformat()
        stamps = {
            name: previous_stamps.get(name) if previous_values.get(name) == value and previous_stamps.get(name) else now
            for name, value in payload.secrets.items()
        }
        enc = encrypt_secret(secret_blob.dump(payload.secrets, stamps))
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc

    data_apps_repo().update(row["id"], secrets_enc=enc.decode("ascii"))
    _audit(conn, user["id"], "data_app.secrets_update", f"data_app:{slug}", {"keys": sorted(payload.secrets)})
    return {"updated": True}


@router.get("/{slug}/logs", response_model=DataAppLogsOut)
async def get_data_app_logs(slug: str, tail: int = 200, user: dict = Depends(get_current_user)):
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _require_app_editor(user, row)
    # AFTER authz — the distinct 400 must not leak an app's kind/existence
    # to callers who would otherwise get a plain 403 (Devin Review on #1116).
    _reject_linked(row)

    try:
        logs = await run_in_threadpool(_runner().logs, slug, tail)
    except (RunnerUnavailable, RunnerError) as exc:
        raise _runner_http_error(exc) from exc
    return {"logs": logs}


def _readiness_cors_headers(request: Request, slug: str) -> dict[str, str]:
    """CORS response headers for ``slug``'s OWN subdomain origin, or ``{}``.

    On a subdomain-served instance the holding page is rendered on
    ``https://<slug>.<subdomain_base>`` and its readiness poll goes to the
    main host (`_readiness_poll_url`) with ``credentials: "include"`` — a
    cross-origin GET whose *response* the page's JS must be allowed to read.

    That allowance is deliberately NOT the app-wide ``CORSMiddleware``'s job.
    A first cut added an ``allow_origin_regex`` over every data-app subdomain
    there, paired with ``allow_credentials=True`` — but those subdomains serve
    USER-AUTHORED app code, and the session cookie already rides to the main
    host from them (``Domain=.<parent>``, and subdomains are same-site so
    ``SameSite`` does not block the send). An app-wide credentialed allowance
    therefore let any hosted app's JS read every authenticated Agnes endpoint
    as whoever is viewing it; CORS was the one barrier left, and the regex
    removed it (Devin Review on this PR). So the grant is scoped twice
    instead: to THIS route only (headers attached by the handler, no
    middleware policy), and to THIS app's own origin only — ``a.<base>``
    cannot read ``b``'s readiness, let alone anything else.

    The poll is a "simple" CORS request (GET, no custom headers), so no
    preflight ever fires and response headers are the entire surface needed.
    Only the success path attaches them: an unreadable cross-origin error
    response behaves exactly like a readable non-ready one — the page's
    ``catch`` swallows it and the poll continues — so errors stay uniform
    with the path-prefix form. Port is deliberately ignored in the match
    (origins carry one on non-default-port deployments, as the old regex's
    ``(:\\d+)?`` acknowledged); scheme is pinned to http(s).

    Known dependency: ``CORS_ORIGINS='*'`` defeats this grant. With a
    wildcard, the app-wide middleware runs with ``allow_all_origins`` and
    stamps ``Access-Control-Allow-Origin: *`` (credential-less — main.py
    drops credentials for wildcards) OVER these headers, so the credentialed
    poll response becomes unreadable and the holding page spins.
    ``app/main.py`` logs a loud error for exactly that combination
    (wildcard + ``subdomain_base``); the fix is an explicit origin
    allowlist, never re-adding a subdomain grant to the middleware
    (Devin Review on #1321).
    """
    # `Vary: Origin` on EVERY path, refusals included: the response's headers
    # differ by Origin, and a cache keyed only on the URL could store the
    # header-less refusal variant and replay it to the app's own origin —
    # the browser then refuses the read, the holding page's `catch` swallows
    # it, and the poll spins forever with the app up (Devin Review on this
    # PR). Starlette's own CORSMiddleware emits it unconditionally for
    # explicit-origin policies for the same reason.
    vary_only = {"Vary": "Origin"}
    origin = request.headers.get("origin") or ""
    if not origin:
        return vary_only
    base = (get_data_apps_config().get("subdomain_base") or "").strip().strip(".")
    if not base:
        return vary_only
    # With CORS_ORIGINS='*' the app-wide middleware stamps a credential-less
    # `Access-Control-Allow-Origin: *` OVER whatever this returns, while a
    # handler-set `Allow-Credentials: true` would survive — shipping the
    # browser-invalid `*`+credentials pair. The poll is broken under the
    # wildcard either way (main.py logs a dedicated error for wildcard +
    # subdomain_base); don't emit half a grant into that response.
    # The wildcard verdict is captured on app.state at build time, from the
    # SAME read the middleware was configured with — a request-time env
    # re-read could diverge on overlay-configured instances, where
    # create_app loads overlay env after the middleware is registered
    # (Devin on #1321). Env is only the fallback for app objects built
    # outside create_app (unit-test shims).
    wildcard = getattr(request.app.state, "cors_has_wildcard", None)
    if wildcard is None:
        wildcard = "*" in (o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(","))
    if wildcard:
        return vary_only
    try:
        from urllib.parse import urlsplit

        parts = urlsplit(origin)
    except ValueError:
        return vary_only
    if parts.scheme not in ("http", "https"):
        return vary_only
    if (parts.hostname or "") != f"{slug}.{base}".lower():
        return vary_only
    return {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Credentials": "true",
        "Vary": "Origin",
    }


@router.get("/{slug}/readiness")
async def get_data_app_readiness(slug: str, request: Request, response: Response, serving: bool = False):
    """Runner-backed readiness probe. Doubles as the wake-completion flip:
    when a `deploying` app's runner reports `ready`, this call itself
    transitions the row to `running` — the ingress proxy's holding page
    (`app/api/data_apps_proxy.py``, ``data_app_waking.html``'s poll loop)
    is the only caller that hits this endpoint on a cadence, so the flip
    happening here (rather than a dedicated poller) is what actually
    surfaces "the app is up" back to the browser tab that triggered the
    wake. See that module's docstring for the other half of this contract.

    The caller is resolved through the PROXY's chain, not a plain
    ``Depends(get_current_user)``. The holding page this serves is rendered
    by the proxy, which accepts a ``data-app-preview:<slug>`` scoped token —
    the credential the in-chat preview iframe carries — while
    ``get_current_user`` rejects it outright. So a preview iframe used to get
    a holding page whose poll 401'd forever and never noticed the app come
    up (Devin Review on this PR; pre-existing for the `sleeping`/`deploying`
    branches, but the starting-app branch added here reaches it far more
    often). Serving the page and refusing its only poll is half a fix.

    Resolved BEFORE the registry read: with auth moved out of the ``Depends``
    chain into the handler body, a lookup-first ordering answered anonymous
    probes 404 for a made-up slug and 401 for a real one — letting a caller
    with no credentials at all enumerate which hosted apps exist (Devin
    Review on this PR). Anonymous now gets a uniform 401 either way, the
    same shape the old ``Depends(get_current_user)`` signature enforced.

    Imported inside the function: `data_apps_proxy` imports this module, so a
    module-level import would be circular.
    """
    from app.api.data_apps_proxy import _resolve_proxy_caller

    _feature_gate()
    user, via_preview, _credential_claims = await run_in_threadpool(_resolve_proxy_caller, request, slug, None)
    if user is None:
        raise HTTPException(status_code=401, detail=MISSING_AUTH_HEADER_DETAIL)
    row = _get_row_or_404(slug, user=user)
    # `via_preview` is already pinned to THIS slug by the resolver's scope
    # check, which is what makes skipping the grant check safe here.
    if not via_preview and not _can_view(user, row):
        raise HTTPException(status_code=403, detail="forbidden")
    _reject_linked(row)

    # Subdomain-mode poll: let THIS app's own origin read the answer.
    response.headers.update(_readiness_cors_headers(request, slug))

    state, ready, checked = await run_in_threadpool(settle_readiness_checked, row, serving)
    return {"state": state, "ready": ready, "checked": checked}


def settle_readiness(row: dict) -> tuple[str, bool]:
    state, ready, _checked = settle_readiness_checked(row)
    return state, ready


def settle_readiness_checked(row: dict, serving: bool = False) -> tuple[str, bool, bool]:
    state = row["state"]
    ready = False
    checked = False
    if state in ("running", "deploying"):
        try:
            if serving and state == "running":
                status = _runner().status(row["slug"], serving=True)
                ready = bool(status.get("ready")) and bool(status.get("serving"))
            else:
                ready = bool(_runner().status(row["slug"]).get("ready"))
            checked = True
        except (RunnerUnavailable, RunnerError):
            ready = False
    if state == "deploying" and ready:
        data_apps_repo().set_state(row["id"], "running")
        state = "running"
    if ready:
        _finish_pending_deployment(row)
    return state, ready, checked


# Actions apps-runner may report through `record_runner_event` below — a
# server-side whitelist so a compromised/buggy sidecar can't write an
# arbitrary action string, no matter what its token can authenticate.
RUNNER_REPORTED_ACTIONS = frozenset({"data_app.container_up", "data_app.container_stop", "data_app.container_resume"})


class RunnerEventPayload(BaseModel):
    action: str
    params: dict[str, Any] = {}


# Mirrors app/auth/scheduler_token.py: a secret shorter than this is treated
# as "auth disabled" rather than as a weak secret, so an operator typo can
# never leave a guessable token standing in front of this route.
RUNNER_TOKEN_MIN_LENGTH = 32

# Same cap the sibling client-reported audit endpoint applies to its params
# (app/api/upload.py) — this route also ingests a semi-trusted caller's dict.
_MAX_RUNNER_EVENT_PARAMS_BYTES = 2048


def _check_runner_token(x_runner_token: str | None) -> None:
    """Constant-time shared-secret check.

    This route sits on the public ``/api/data-apps`` router, not a
    compose-internal one, so the token is internet-reachable and a plain
    ``!=`` would leak it a byte at a time under timing analysis. Same
    contract as ``app.auth.scheduler_token.is_scheduler_token``.
    """
    expected = os.environ.get("APPS_RUNNER_TOKEN", "").strip()
    if not expected or len(expected) < RUNNER_TOKEN_MIN_LENGTH:
        raise HTTPException(status_code=401, detail="bad_runner_token")
    if not x_runner_token or not hmac.compare_digest(x_runner_token, expected):
        raise HTTPException(status_code=401, detail="bad_runner_token")


@router.post("/runner-events", status_code=204)
async def record_runner_event(
    payload: RunnerEventPayload,
    x_runner_token: str | None = Header(default=None),
) -> Response:
    """Receive a best-effort container-lifecycle event report from
    apps-runner (Wave 2 — audit-coverage plan, Task 3).

    apps-runner holds the Docker socket but no database access — see
    ``services/apps_runner/audit_report.py`` — so this is its ONLY path to
    an ``audit_log`` row. Authenticated with the SAME shared
    ``X-Runner-Token`` the control plane already presents TO the runner
    (``APPS_RUNNER_TOKEN``), just in the reverse direction. Not gated by
    ``_feature_gate()``/user auth — this is a system-to-system channel, not
    a user-facing route, and a report about a container that could only
    exist if the feature were on is harmless to accept either way.
    """
    _check_runner_token(x_runner_token)
    if payload.action not in RUNNER_REPORTED_ACTIONS:
        raise HTTPException(status_code=400, detail="unknown_action")
    try:
        params_size = len(json.dumps(payload.params, default=str).encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="params_not_serializable") from exc
    if params_size > _MAX_RUNNER_EVENT_PARAMS_BYTES:
        raise HTTPException(status_code=400, detail="params_too_large")
    slug = payload.params.get("slug")
    resource = f"data_app:{slug}" if slug else None
    log_safe(action=payload.action, resource=resource, params=payload.params, client_kind="system")
    return Response(status_code=204)


@router.post("/rotate-credentials")
def rotate_data_app_credentials(user: dict = Depends(require_admin)) -> dict[str, int]:
    """Renew expiring credentials by redeploying internal apps whose live branch is the deployed commit; audit unrotated credentials near expiry."""
    _feature_gate()
    repo = data_apps_repo()
    counts = {"rotated": 0, "skipped_ineligible": 0, "skipped_busy": 0, "failed": 0, "warned": 0}
    for row in repo.list(limit=100000):
        if row.get("repo_mode") == "linked" or row["state"] in ("linked", "linked_hidden"):
            continue
        rotated = False
        reason = "not_running"
        try:
            eligible = row["state"] == "running" and rotation_eligible(row)
            due = row["state"] == "running" and credential_due(row)
            if eligible and not due:
                reason = "not_due"
            elif row["state"] == "running" and not eligible:
                reason = "ineligible"
                if due:
                    counts["skipped_ineligible"] += 1
            elif row["state"] == "running":
                acquired, holder = try_acquire_op_lease(row["slug"])
                if not acquired:
                    counts["skipped_busy"] += 1
                    reason = "busy"
                    logger.info("rotate-credentials: skipping %s; another operation is in flight", row["slug"])
                else:
                    try:
                        fresh = repo.get(row["id"])
                        if fresh and fresh["state"] == "running" and rotation_eligible(fresh) and credential_due(fresh):
                            reason = "rotation_failed"
                            repo.set_state(row["id"], "deploying", "renewing credentials")
                            try:
                                redeploy_current(fresh)
                                repo.set_state(row["id"], "deploying", "starting")
                                readiness = _await_container_ready(row["slug"], _deploy_wait_seconds())
                                if readiness == "failed":
                                    raise RuntimeError("container exited after credential rotation")
                                if readiness == "ready":
                                    repo.set_state(row["id"], "running")
                            except Exception:
                                current = repo.get(row["id"])
                                if current and current["state"] in ("deploying", "error"):
                                    if _container_confirmed_dead(row["slug"]):
                                        app_alerts.mark_error(
                                            repo,
                                            row["id"],
                                            "credential rotation failed",
                                            reason_code="credential_rotation_failed",
                                        )
                                    else:
                                        repo.set_state(row["id"], "running", "credential rotation failed")
                                raise
                            rotated = True
                            counts["rotated"] += 1
                            log_safe(
                                user_id=user["id"],
                                action="data_app.credentials_rotate",
                                resource=f"data_app:{row['slug']}",
                                params={"slug": row["slug"]},
                            )
                    finally:
                        release_op_lease(row["slug"], holder)
        except Exception:
            counts["failed"] += 1
            reason = "rotation_failed"
            logger.exception("credential rotation failed for data app %s", row["slug"])
        if rotated or reason == "not_due":
            continue
        try:
            current = repo.get(row["id"])
            if not current or current.get("repo_mode") == "linked" or current["state"] in ("linked", "linked_hidden"):
                continue
            deadline = datetime.now(UTC) + timedelta(days=_credential_window_days("credential_expiry_warning_days"))
            for kind, token in _app_credentials(current):
                expires_at = _credential_datetime(token.get("expires_at"))
                if not token.get("revoked_at") and expires_at is not None and expires_at <= deadline:
                    log_safe(
                        user_id=user["id"],
                        action="data_app.credential_expiring",
                        resource=f"data_app:{row['slug']}",
                        params={
                            "slug": row["slug"],
                            "kind": kind,
                            "expires_at": expires_at.isoformat(),
                            "reason": reason,
                        },
                    )
                    counts["warned"] += 1
        except Exception:
            logger.exception("credential expiry audit failed for data app %s", row["slug"])
    return counts


class DataAppTrashCleanupOut(BaseModel):
    """Body of `POST /api/data-apps/purge-trash`."""

    skipped: bool
    retention_days: int
    deleted: list[str] = []
    failed: list[dict[str, str]] = []


@router.post("/purge-trash", response_model=DataAppTrashCleanupOut)
async def purge_trashed_data_apps(
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    _feature_gate()
    from src.data_apps.trash import retention_days

    days = retention_days()
    if not use_pg() or days <= 0:
        return DataAppTrashCleanupOut(skipped=True, retention_days=days)
    cutoff = datetime.now(UTC) - timedelta(days=days)
    deleted: list[str] = []
    failed: list[dict[str, str]] = []
    for row in await run_in_threadpool(_trashed_rows):
        trashed_at = row["trashed_at"]
        if trashed_at.tzinfo is None:
            trashed_at = trashed_at.replace(tzinfo=UTC)
        if trashed_at > cutoff:
            continue
        try:
            await _delete_data_app_row(row["slug"], user, conn, False, require_trashed=True, trashed_before=cutoff)
            deleted.append(row["slug"])
        except HTTPException as exc:
            failed.append({"slug": row["slug"], "error": str(exc.detail)})
        except Exception as exc:  # noqa: BLE001
            logger.warning("purge-trash: could not delete %s: %s", row["slug"], exc)
            failed.append({"slug": row["slug"], "error": "internal_error"})
    log_safe(
        user_id=user["id"],
        action="data_app.trash_cleanup",
        resource="data_app:*",
        params={"retention_days": days, "automatic": True, "deleted": deleted, "failed": [f["slug"] for f in failed]},
    )
    return DataAppTrashCleanupOut(skipped=False, retention_days=days, deleted=deleted, failed=failed)


_PAUSE_REFUSAL_PREFIXES = ("docker_error:", "reap-idle stop failed: docker_error:")
_PAUSE_REFUSALS = (("/unpause: ", "is not paused"), ("/pause: ", "is not running"))


def _pause_refused(detail: str) -> bool:
    return detail.startswith(_PAUSE_REFUSAL_PREFIXES) and any(
        call in detail and refusal in detail for call, refusal in _PAUSE_REFUSALS
    )


def _down_error(row: dict) -> bool:
    detail = row.get("state_detail") or ""
    return detail in _DOWN_ERROR_DETAILS or (row.get("sleep_mode") == "pause" and _pause_refused(detail))


def _down_detail(status: dict) -> str:
    return CONTAINER_GONE_DETAIL if status.get("container") == "absent" else CONTAINER_STOPPED_DETAIL


def _sleep_if_still_down(repo: Any, app_id: str, detail: str) -> bool:
    fresh = repo.get(app_id)
    if fresh is None or fresh["state"] != "error" or not _down_error(fresh):
        return False
    repo.set_state(app_id, "sleeping", detail)
    return True


def _idle_since(row: dict) -> datetime | None:
    stamps = [_aware_utc(row[key]) for key in ("last_request_at", "last_deploy_at") if row.get(key) is not None]
    return max(stamps, default=None)


def _left_pause_mode(row: dict) -> bool:
    return row.get("sleep_mode") != "pause"


def _asleep_since(row: dict) -> datetime | None:
    stamp = row.get("asleep_since") or row.get("updated_at")
    return _aware_utc(stamp) if stamp is not None else None


def _pause_expired(row: dict, cfg: dict, now: datetime) -> bool:
    if row.get("sleep_mode") != "pause" or row.get("state_detail") == PAUSE_RELEASED_DETAIL:
        return False
    hold = _stop_paused_after_s(row, cfg)
    asleep_since = _asleep_since(row)
    return hold > 0 and asleep_since is not None and (now - asleep_since).total_seconds() > hold


def _free_paused_container_held(repo: Any, row: dict, eligible: Callable[[dict], bool]) -> bool:
    fresh = repo.get(row["id"])
    if fresh is None or fresh["state"] != "sleeping" or not eligible(fresh):
        return False
    try:
        if _runner().status(row["slug"]).get("container") != "paused":
            return False
        _runner().stop(row["slug"], "recreate")
    except (RunnerUnavailable, RunnerError) as exc:
        logger.warning("could not free paused %s: %s", row["slug"], exc)
        return False
    repo.set_state(row["id"], "sleeping", PAUSE_RELEASED_DETAIL)
    return True


def _free_paused_container(repo: Any, row: dict, eligible: Callable[[dict], bool]) -> bool:
    acquired, holder = try_acquire_op_lease(row["slug"])
    if not acquired:
        logger.info("leaving paused %s for the next sweep; another operation is in flight", row["slug"])
        return False
    try:
        return _free_paused_container_held(repo, row, eligible)
    finally:
        release_op_lease(row["slug"], holder)


def _release_long_paused(repo: Any, now: datetime) -> list[str]:
    released: list[str] = []
    for row in repo.list(state="sleeping", limit=100000):
        if not _pause_expired(row, _effective_config(), now):
            continue
        if _free_paused_container(repo, row, lambda fresh: _pause_expired(fresh, _effective_config(), now)):
            released.append(row["slug"])
            logger.info("reap-idle: %s was paused past its limit; container removed", row["slug"])
    return released


@router.post("/reap-idle")
async def reap_idle_data_apps(
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Admin-only idle sweep (called by the scheduler, whose synthetic user
    is Admin). `idle_timeout_s` is per-app, so each `running` row is
    compared, in Python, against its *own* configured threshold rather than
    one shared value — a single `repo.list(state="running", ...)` scan
    (`list_idle` stays on the repo for callers that want SQL-side filtering
    against one shared threshold — e.g. any future admin/ops tooling — and
    remains contract-tested, but reap-idle itself no longer calls it per row).

    A runner failure on one app is recorded (state -> "error",
    state_detail carries the runner's message) and does not abort the rest
    of the sweep — one dead container must not wedge every other reap.

    Also checks `deploying` rows stuck longer than `_DEPLOY_STALE_TIMEOUT_S`
    (a wake or operator-deploy that never finished — e.g. the ingress
    proxy's backgrounded `_spawn_wake` task died without anything left to
    observe it, or a `POST .../deploy` request process crashed mid-flight)
    against the runner before declaring the app dead: if the runner reports
    the container is actually up and ready, the row is recovered to
    `running` (reported as `recovered`) rather than errored out from under
    a deploy that in fact succeeded; only when the runner says otherwise
    (or can't be reached) is the row flipped to `error` (reported as
    `timed_out`).
    """
    _feature_gate()
    repo = data_apps_repo()
    reaped: list[str] = []
    now = datetime.now(UTC)
    for row in repo.list(state="running", limit=100000):
        idle_since = _idle_since(row)
        if idle_since is None:
            continue
        if (now - idle_since).total_seconds() <= row["idle_timeout_s"]:
            continue
        # Non-blocking: a row with a deploy/stop/wake already in flight is
        # left running and picked up on the next scheduler tick rather than
        # having this sweep block or race the in-flight operation's own
        # runner.stop()/up() call (see the op-lease invariant above).
        acquired, holder = try_acquire_op_lease(row["slug"])
        if not acquired:
            logger.info("reap-idle: skipping %s — another operation is in flight", row["slug"])
            continue
        stopped = False
        try:
            await run_in_threadpool(_runner().stop, row["slug"], row.get("sleep_mode") or "recreate")
            stopped = True
        except (RunnerUnavailable, RunnerError) as exc:
            detail = getattr(exc, "detail", None) or str(exc)
            await run_in_threadpool(
                app_alerts.mark_error,
                repo,
                row["id"],
                f"reap-idle stop failed: {detail}",
                reason_code="reap_idle_stop_failed",
            )
            logger.warning("reap-idle: runner stop failed for %s: %s", row["slug"], detail)
        finally:
            # The state write must happen while still holding the lease —
            # releasing first (as a bare `finally: release_op_lease(...)`
            # would) opens a window where a concurrent deploy/wake grabs the
            # freed lease, starts a container, and then this sweep's
            # "sleeping" write lands after it and clobbers that state.
            #
            # Guarded on `stopped`, because `finally` also runs on the way out
            # of the `except` arm: writing "sleeping" unconditionally there
            # overwrote the `error` just recorded for a stop that FAILED, and
            # reported the slug as reaped while its container was still live —
            # the opposite of what this endpoint's docstring promises.
            if stopped:
                repo.set_state(row["id"], "sleeping")
                reaped.append(row["slug"])
            release_op_lease(row["slug"], holder)

    recovered: list[str] = []
    timed_out: list[str] = []
    for row in repo.list(state="deploying"):
        updated_at = row.get("updated_at")
        if updated_at is None:
            continue
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=UTC)
        age = (now - updated_at).total_seconds()
        if age <= _DEPLOY_RECOVER_AFTER_S:
            continue
        stale = age > _DEPLOY_STALE_TIMEOUT_S
        if not stale and _op_lease_held(row["slug"]):
            continue
        ready = False
        try:
            status = await run_in_threadpool(_runner().status, row["slug"])
            ready = bool(status.get("ready"))
        except (RunnerUnavailable, RunnerError) as exc:
            logger.warning("reap-idle: status check failed for %s: %s", row["slug"], exc)
        if ready:
            repo.set_state(row["id"], "running")
            await run_in_threadpool(_finish_pending_deployment, row)
            logger.info("reap-idle: %s was actually ready; recovered to running", row["slug"])
            recovered.append(row["slug"])
            continue
        if not stale:
            continue
        reported = await run_in_threadpool(_fail_pending_deployment, row, "wake/deploy timed out")
        await run_in_threadpool(
            app_alerts.mark_error,
            repo,
            row["id"],
            "wake/deploy timed out",
            reason_code="start_timeout",
            reported_by_deploy=reported,
        )
        logger.warning("reap-idle: %s stuck in deploying past %ds; marked error", row["slug"], _DEPLOY_STALE_TIMEOUT_S)
        timed_out.append(row["slug"])

    reconciled: list[str] = []
    gone: list[str] = []
    for row in repo.list(state="running", limit=100000):
        updated_at = row.get("updated_at")
        if updated_at is None:
            continue
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=UTC)
        if (now - updated_at).total_seconds() <= _DEPLOY_STALE_TIMEOUT_S:
            continue
        # Probe WITHOUT the op lease. `updated_at` is only bumped by
        # `set_state`/`record_deploy` — never by `touch_last_request` — so
        # "stale `updated_at` while running" describes essentially every
        # healthy long-lived app, not a suspicious one. Taking the lease for
        # each of them would contend with a concurrent `POST /{slug}/deploy`
        # or `/stop` on a perfectly healthy app, and `require_op_lease` gives
        # up after a few 100 ms retries with 409 `operation_in_progress`. A
        # live container answers "running" here and costs no lease at all.
        try:
            status = await run_in_threadpool(_runner().status, row["slug"])
        except (RunnerUnavailable, RunnerError) as exc:
            logger.warning("reap-idle: reconcile status check failed for %s: %s", row["slug"], exc)
            continue
        if status.get("container") not in ("stopped", "absent"):
            # Alive. Drop a pending note from an earlier sweep so a single
            # transient restart cannot accumulate towards an `error` later.
            #
            # Guarded exactly like the dead path below, and for the same reason:
            # `row` came from a `repo.list(state="running")` snapshot taken
            # before this loop began, so a stop or a second sweep may have moved
            # the row to `sleeping`/`stopped` since — and the container is not
            # removed until that stop completes, so the probe above can still
            # report "running". An unguarded write would put `running` back over
            # it, leaving the registry claiming a container that is gone and the
            # proxy latching `error` on the next request. The lease is only taken
            # when there is actually a note to clear, so a healthy app still
            # costs no lease on the common path.
            if _RECONCILE_PENDING in (row.get("state_detail") or ""):
                acquired, holder = try_acquire_op_lease(row["slug"])
                if not acquired:
                    logger.info(
                        "reap-idle: leaving %s's pending note for the next sweep — an operation is in flight",
                        row["slug"],
                    )
                    continue
                try:
                    fresh = repo.get(row["id"])
                    if (
                        fresh is not None
                        and fresh["state"] == "running"
                        and _RECONCILE_PENDING in (fresh.get("state_detail") or "")
                    ):
                        repo.set_state(row["id"], "running", "")
                        logger.info(
                            "reap-idle: %s recovered before confirmation; cleared the pending note", row["slug"]
                        )
                finally:
                    release_op_lease(row["slug"], holder)
            continue

        # It looks dead — now the lease is required before judging it, and
        # only now. `deploy_data_app` holds the lease for the whole deploy
        # while leaving the row in `running` with an arbitrarily old
        # `updated_at` (it writes "running" again only once `redeploy_current`
        # returns, up to `up_timeout()` = 600 s on a cold image pull), and the
        # runner's `up()` removes the old container BEFORE creating the new
        # one. So a mid-deploy app reports `absent` entirely legitimately, and
        # flipping it to `error` would stick: the ingress proxy latches on
        # `error` and never re-checks, leaving only a manual redeploy.
        acquired, holder = try_acquire_op_lease(row["slug"])
        if not acquired:
            logger.info("reap-idle: skipping reconcile of %s — another operation is in flight", row["slug"])
            continue
        try:
            try:
                # Re-probe under the lease. A deploy or stop that finished
                # between the probe above and this acquisition released the
                # lease, so the container can be up again even though the row
                # never left `running` — one more round-trip, paid only for an
                # app that already looked dead.
                status = await run_in_threadpool(_runner().status, row["slug"])
            except (RunnerUnavailable, RunnerError) as exc:
                logger.warning("reap-idle: reconcile status check failed for %s: %s", row["slug"], exc)
                continue
            container = status.get("container")
            if container not in ("stopped", "absent"):
                continue
            # And re-read the row: `absent` is the correct container state for
            # the `sleeping` row a concurrent stop just produced, not an error
            # to record over it.
            fresh = repo.get(row["id"])
            if fresh is None or fresh["state"] != "running":
                continue
            # One dead reading is not proof. The runner folds Docker's
            # `restarting` into "stopped", so a healthy app that exited once and
            # is inside Docker's restart backoff (delay doubles up to ~1 min)
            # reads dead — and both probes above are milliseconds apart, so the
            # second one does not decorrelate that. Writing `error` there would
            # latch a container that was about to come back on its own, and the
            # ingress proxy never re-checks `error`.
            #
            # So the first sighting only records a note, leaving the row
            # `running`. That write bumps `updated_at`, which puts the row back
            # outside this scan's start grace — so the confirming look happens a
            # grace period later (10 min, an order of magnitude past Docker's
            # backoff cap) without needing any state of its own. A container that
            # recovered reports "running" then and the note is cleared; one still
            # dead is dead.
            if _RECONCILE_PENDING not in (fresh.get("state_detail") or ""):
                repo.set_state(row["id"], "running", f"{_RECONCILE_PENDING}: container {container}")
                logger.info(
                    "reap-idle: %s state=running but container %s; confirming on the next sweep",
                    row["slug"],
                    container,
                )
                continue
            if comes_back_on_wake(status):
                await run_in_threadpool(repo.set_state, row["id"], "sleeping", _down_detail(status))
                logger.info("reap-idle: %s state=running but container %s; put to sleep", row["slug"], container)
                gone.append(row["slug"])
                continue
            await run_in_threadpool(
                app_alerts.mark_error,
                repo,
                row["id"],
                f"container {container} while state=running",
                reason_code="container_not_running",
            )
            logger.warning("reap-idle: %s state=running but container %s; marked error", row["slug"], container)
            reconciled.append(row["slug"])
        finally:
            release_op_lease(row["slug"], holder)

    for row in await run_in_threadpool(repo.list, state="error", limit=100000):
        if not _down_error(row):
            continue
        if row.get("trashed_at") is not None or row.get("last_deploy_at") is None:
            continue
        try:
            status = await run_in_threadpool(_runner().status, row["slug"])
        except (RunnerUnavailable, RunnerError) as exc:
            logger.warning("reap-idle: status check failed for %s: %s", row["slug"], exc)
            continue
        if not comes_back_on_wake(status):
            continue
        acquired, holder = await run_in_threadpool(try_acquire_op_lease, row["slug"])
        if not acquired:
            continue
        try:
            if await run_in_threadpool(_sleep_if_still_down, repo, row["id"], _down_detail(status)):
                logger.info("reap-idle: %s was in error because its container was down; put to sleep", row["slug"])
                gone.append(row["slug"])
        finally:
            await run_in_threadpool(release_op_lease, row["slug"], holder)

    released = await run_in_threadpool(_release_long_paused, repo, now)

    outcome = {
        "reaped": reaped,
        "timed_out": timed_out,
        "recovered": recovered,
        "reconciled": reconciled,
        "gone": gone,
        "released": released,
    }
    _audit(conn, user["id"], "data_app.reap_idle", "data_app:*", outcome)
    return outcome
