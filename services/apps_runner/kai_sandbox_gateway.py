"""apps-runner — E2B-wire-compatible sandbox gateway for the kai-agent engine (`/e2b/*`).

Same posture as `/apps/*` and `/sandboxes/*` (``api.py``, ``sandbox_api.py``):
this sidecar is the only process holding the Docker socket and holds no policy
of its own. What differs is the caller. The kai-agent turn engine
(docs/cloud-chat.md → "kai-agent provider") does not know this API exists: it
drives every chat sandbox through the unmodified ``e2b`` SDK and, since
keboola/ui#8516, lets a deployment point that SDK at ANY origin speaking E2B's
control plane (``SANDBOX_KEBOOLA_API_URL`` / ``_SANDBOX_URL`` / ``_API_KEY`` on
the engine). Keboola's own stack answers that wire with a Kubernetes operator
gateway; this module answers it with plain Docker containers of the same
sandbox image, so an Agnes VM runs its chat sandboxes next to the engine
instead of renting an E2B microVM — no Kubernetes, no third-party cloud.

The wire is small, and it is closed: the engine's own contract test pins the
SDK calls it may make, so this is everything a backend has to serve.

  control plane (``X-API-KEY`` = the shared gateway key)
    POST   /sandboxes                 Sandbox.create      → 201
    POST   /sandboxes/{id}/connect    Sandbox.connect     → 200 (201 if it was paused)
    POST   /sandboxes/{id}/timeout    sandbox.setTimeout  → 204 (absolute overwrite)
    GET    /sandboxes/{id}            Sandbox.getInfo     → 200
    DELETE /sandboxes/{id}            Sandbox.kill        → 204 (404 = already gone)
    anything else under /sandboxes, /v2, /templates, /snapshots, /volumes → 501
  data plane (``E2b-Sandbox-Id`` + ``X-Access-Token``)
    everything else is a streaming reverse proxy to envd inside that sandbox's
    container: ``files.*``, ``commands.*`` (Connect-RPC streams) and
    ``isRunning()``, which is envd's ``GET /health`` — a 502 is what the SDK
    reads as "not running".

Semantics follow the operator gateway (keboola-operator ``internal/gateway``)
so an engine build that passes against one passes against the other:

- The SDK access token is HMAC-SHA256 under the gateway key over the sandbox's
  identity (id + container id): stable across sidecar restarts, invalid the
  moment the container is replaced. The proxy swaps it for the container's own
  random envd token, which the SDK never sees.
- envd and the snapshot helper in the image are TLS-only: every container gets
  its own ECDSA keypair and two random tokens at create (in its env, exactly
  as the operator installs them), and the proxy trusts nothing but that one
  certificate for that one container, verified before a byte is sent.
- "Pause" is ``docker pause`` at the deadline the engine arms (``timeout``);
  the container and its ``/home/kai`` stay on disk and ``connect`` unpauses.
  No object-storage archive, so no snapshot machinery either.
- A sandbox that is not reachable answers 502 on every data-plane path, never
  404 or 503: a 404 on a stream becomes ``Code.Unimplemented`` and a 503 on
  ``/files`` is unmapped, both of which the engine misreads.

- ``KAI_SANDBOX_WARM_POOL`` (default 0, off) keeps that many pre-started
  containers around so a create is a ``docker rename`` instead of a container
  start plus envd's TLS boot. Docker cannot re-label a running container, so
  unlike the operator's Pod adoption the rename is the whole mechanism: a
  spare is minted with the sandbox id it will keep and is named
  ``agnes-kaisbx-spare-<id>`` until a create renames it to
  ``agnes-kaisbx-<id>``.

State is the Docker daemon plus one small JSON per sandbox under
``KAI_SANDBOX_STATE_DIR`` (deadline, state, metadata). The sidecar container
is replaced on every auto-upgrade tick, so nothing that matters lives only in
memory; ``reconcile()`` rebuilds the registry from labels + state files.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hmac
import json
import logging
import math
import os
import re
import secrets
import ssl
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

logger = logging.getLogger(__name__)

gateway_app = FastAPI(title="agnes-kai-sandbox-gateway", docs_url=None, redoc_url=None, openapi_url=None)

#: Sandbox ids are ``kai`` + 48 random bits, the operator's own shape. Also the
#: container-name suffix, so it must stay a DNS-1123 label.
SANDBOX_ID_RE = re.compile(r"^kai[0-9a-f]{12}$")
#: The e2b SDK refuses any other key shape client-side before it makes a call.
API_KEY_RE = re.compile(r"^e2b_[0-9a-f]+$")
CONTAINER_NAME_PREFIX = "agnes-kaisbx-"
#: A warm-pool container is named ``agnes-kaisbx-spare-<id>`` and adoption
#: renames it to ``agnes-kaisbx-<id>``. The name carries that distinction
#: because on Docker it is the ONLY thing a running container can change:
#: labels are fixed at create, so the k8s operator's trick of re-labelling a
#: pre-started Pod has no counterpart here. Everything else about a spare is
#: already its future self — the id below is minted when the spare starts, so
#: ``ID_LABEL``, ``KAI_SANDBOX_ID`` in the container's env and the name after
#: the rename all agree, and nothing has to be rewritten at adoption.
SPARE_NAME_INFIX = "spare-"
OWNER_LABEL = "agnes.kai-sandbox"
ID_LABEL = "agnes.kai-sandbox.id"
#: Which gateway a container belongs to. Docker labels are daemon-wide while
#: each compose stack has its own state directory and its own gateway key, so
#: reconcile scopes its "remove what nothing can address" sweep to containers
#: carrying THIS gateway's scope — a fingerprint of the key, never the key.
SCOPE_LABEL = "agnes.kai-sandbox.scope"
#: Reported to the SDK; every value >= 0.6.4 selects identical client behaviour
#: and the image really does run envd 0.7.0.
ENVD_VERSION = "0.7.0"
#: E2B's template concept has no counterpart here — the image is the gateway's
#: configuration — so this stands in wherever the SDK needs a template/client id.
DEFAULT_TEMPLATE_ID = "kai-sandbox"
REPORTED_TTL_S = 3600
#: SAN the image's per-container certificate carries; the proxy verifies it.
TLS_SERVER_NAME = "kai-sandbox.internal"
STATE_RUNNING = "running"
STATE_PAUSED = "paused"
STATE_STOPPED = "stopped"
_PARKED_STATES = (STATE_PAUSED, STATE_STOPPED)
DEFAULT_MAX_TOTAL_SANDBOXES = 20
DEFAULT_STOP_PAUSED_AFTER_S = 3600
_STOP_GRACE_S = 10
_ACCESS_TOKEN_DOMAIN = b"kai-sandbox/envd-access/v1\x00docker\x00"

_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
#: Request headers the proxy never forwards. ``accept-encoding`` so envd never
#: compresses a stream we flush chunk by chunk; ``x-access-token`` is replaced
#: by the container's own; ``host`` is the upstream's; ``x-api-key`` is the
#: SHARED GATEWAY KEY — it belongs to the control plane, and the far end of
#: this proxy is a container running the agent's own code. Nothing sends it on
#: a data-plane call today (the SDK puts it on control-plane calls only), which
#: is exactly why it must be dropped here rather than relied upon not to
#: arrive: a caller that set its headers uniformly would ship the key that
#: creates and kills every sandbox into every sandbox.
_REQUEST_DROP = _HOP_BY_HOP | frozenset({"host", "accept-encoding", "x-access-token", "x-api-key"})
#: Response headers dropped; the body is passed through raw, so ``content-length``
#: and ``content-encoding`` stay correct and are kept.
_RESPONSE_DROP = _HOP_BY_HOP
_ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
_NETWORK_KEYS = frozenset({"allowPublicTraffic", "allowOut", "denyOut", "rules", "maskRequestHost"})
_MAX_METADATA_BYTES = 4096


# ---------------------------------------------------------------------------
# Configuration — read from the process environment at call time, like the rest
# of the sidecar, so a test never fights an import-time snapshot. That is the
# PROCESS environment: a `.env` edit reaches a running apps-runner only when the
# container is recreated (the next auto-upgrade tick, or `compose up -d`).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GatewayConfig:
    api_key: str
    image: str
    network: str
    state_dir: Path
    mem_limit: str
    cpus: float
    pids_limit: int
    default_timeout_s: int
    ready_timeout_s: float
    proxy_ready_timeout_s: float
    paused_max_age_s: float
    envd_port: int
    warm_pool: int
    spare_max_age_s: float
    max_total_sandboxes: int = DEFAULT_MAX_TOTAL_SANDBOXES
    stop_paused_after_s: int = DEFAULT_STOP_PAUSED_AFTER_S
    #: ``KAI_SANDBOX_IMAGES`` — template name -> image (agent execution
    #: profiles). Empty = every ``templateID`` is a label, as before.
    images: dict[str, str] = field(default_factory=dict)
    #: ``KAI_SANDBOX_DEFAULT_TEMPLATE`` — the label the engine sends for the
    #: default image (its ``SANDBOX_KEBOOLA_TEMPLATE``). Default ``kai``.
    default_template: str = "kai"

    @property
    def api_key_valid(self) -> bool:
        return bool(API_KEY_RE.match(self.api_key))

    @property
    def scope(self) -> str:
        import hashlib

        return hashlib.sha256(b"kai-sandbox/scope/v1\x00" + self.api_key.encode()).hexdigest()[:16]


def _env_float(name: str, default: float, *, minimum: float, maximum: float | None = None) -> float:
    """A finite number within bounds, or ``default``. A negative CPU share,
    ``nan`` timeout or port 0 would otherwise reach Docker or a sleep loop."""
    raw = os.environ.get(name, "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        return default
    if math.isnan(value) or math.isinf(value):
        return default
    if value < minimum or (maximum is not None and value > maximum):
        return default
    return value


def _env_images() -> dict[str, str]:
    """``KAI_SANDBOX_IMAGES`` as ``{template: image}``.

    Malformed JSON, a non-object, or non-string entries are dropped with a
    warning rather than failing every create: the map only ever NARROWS what
    a create may ask for, so ignoring a broken one degrades to the pre-map
    behaviour (one image, template as a label), never to something wider.
    """
    raw = os.environ.get("KAI_SANDBOX_IMAGES", "").strip()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        logger.warning("KAI_SANDBOX_IMAGES is not valid JSON; ignoring it")
        return {}
    if not isinstance(value, dict):
        logger.warning("KAI_SANDBOX_IMAGES must be a JSON object of template name -> image; ignoring it")
        return {}
    return {str(k): v.strip() for k, v in value.items() if isinstance(v, str) and v.strip()}


_overlay_cache: dict[str, Any] = {"path": None, "fingerprint": None, "data": {}}


def _overlay_path() -> Path:
    state = os.environ.get("STATE_DIR", "").strip()
    base = Path(state) if state else Path(os.environ.get("DATA_DIR", "").strip() or "/data") / "state"
    return base / "instance.yaml"


def _overlay() -> dict[str, Any]:
    import yaml  # type: ignore[import-untyped]

    path = _overlay_path()
    try:
        stat = path.stat()
    except OSError:
        _overlay_cache.update(path=path, fingerprint=None, data={})
        return {}
    fingerprint = (stat.st_mtime_ns, stat.st_size)
    if _overlay_cache["path"] == path and _overlay_cache["fingerprint"] == fingerprint:
        return _overlay_cache["data"]
    previous = _overlay_cache["data"] if _overlay_cache["path"] == path else {}
    try:
        parsed = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError):
        logger.warning("kai-sandbox: could not read %s; keeping the last good settings", path, exc_info=True)
        _overlay_cache.update(path=path, fingerprint=None, data=previous)
        return previous
    data = parsed if isinstance(parsed, dict) else {}
    _overlay_cache.update(path=path, fingerprint=fingerprint, data=data)
    return data


def _max_total_sandboxes() -> int:
    section = _overlay().get("chat")
    raw = section.get("kai_max_total_sandboxes") if isinstance(section, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return DEFAULT_MAX_TOTAL_SANDBOXES
    return raw


def _stop_paused_after_s() -> int:
    section = _overlay().get("chat")
    raw = section.get("kai_stop_paused_after_s") if isinstance(section, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return DEFAULT_STOP_PAUSED_AFTER_S
    return raw


def _cfg() -> GatewayConfig:
    return GatewayConfig(
        max_total_sandboxes=_max_total_sandboxes(),
        stop_paused_after_s=_stop_paused_after_s(),
        images=_env_images(),
        default_template=os.environ.get("KAI_SANDBOX_DEFAULT_TEMPLATE", "").strip() or "kai",
        api_key=os.environ.get("KAI_SANDBOX_GATEWAY_KEY", "").strip(),
        image=os.environ.get("KAI_SANDBOX_IMAGE", "").strip(),
        network=os.environ.get("KAI_SANDBOX_NETWORK", "").strip() or "agnes-kai-sandbox",
        state_dir=Path(os.environ.get("KAI_SANDBOX_STATE_DIR", "").strip() or "/data/kai-sandbox"),
        mem_limit=os.environ.get("KAI_SANDBOX_MEM_LIMIT", "").strip() or "1g",
        cpus=_env_float("KAI_SANDBOX_CPUS", 1.0, minimum=0.1, maximum=1024),
        pids_limit=int(_env_float("KAI_SANDBOX_PIDS_LIMIT", 512, minimum=0, maximum=1_000_000)),
        default_timeout_s=int(_env_float("KAI_SANDBOX_DEFAULT_TIMEOUT_S", 300, minimum=1, maximum=7 * 86400)),
        ready_timeout_s=_env_float("KAI_SANDBOX_READY_TIMEOUT_S", 50, minimum=0, maximum=600),
        proxy_ready_timeout_s=_env_float("KAI_SANDBOX_PROXY_READY_TIMEOUT_S", 120, minimum=0, maximum=600),
        paused_max_age_s=_env_float("KAI_SANDBOX_PAUSED_MAX_AGE_S", 14 * 24 * 3600, minimum=60),
        envd_port=int(_env_float("KAI_SANDBOX_ENVD_PORT", 49983, minimum=1, maximum=65535)),
        # Off by default, like the operator's own pool: a spare is a container
        # of the sandbox image sitting on the host's memory budget, so an
        # operator opts in per deployment rather than inheriting it.
        warm_pool=int(_env_float("KAI_SANDBOX_WARM_POOL", 0, minimum=0, maximum=64)),
        spare_max_age_s=_env_float("KAI_SANDBOX_SPARE_MAX_AGE_S", 6 * 3600, minimum=60),
    )


def enabled() -> bool:
    """Whether a deployment turned the gateway on (a key is configured)."""
    return bool(os.environ.get("KAI_SANDBOX_GATEWAY_KEY", "").strip())


# ---------------------------------------------------------------------------
# Errors — E2B's control-plane shape, where ``code`` is a NUMBER (openapi-fetch's
# handleApiError reads it as one; the SDK keys ``SandboxNotFoundError`` on 404).
# ---------------------------------------------------------------------------


class _ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _api_error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"code": status, "message": message}, status_code=status)


@gateway_app.exception_handler(_ApiError)
async def _handle_api_error(_request: Request, exc: _ApiError) -> JSONResponse:
    return _api_error(exc.status, exc.message)


def _auth(x_api_key: str | None) -> GatewayConfig:
    cfg = _cfg()
    if not cfg.api_key_valid or not x_api_key or not hmac.compare_digest(x_api_key, cfg.api_key):
        raise _ApiError(401, "invalid API key")
    return cfg


# ---------------------------------------------------------------------------
# Registry — one record per sandbox, persisted as JSON so a sidecar restart
# (every auto-upgrade tick) loses nothing; credentials live in the container.
# ---------------------------------------------------------------------------


@dataclass
class Sandbox:
    id: str
    container_id: str
    container_name: str
    created_at: float
    expires_at: float | None
    state: str
    metadata: dict[str, str]
    template_id: str
    paused_at: float | None = None
    # Loaded from the container's env on first use — never persisted here.
    cert_pem: str = ""
    envd_token: str = ""
    ip: str = ""
    client: httpx.AsyncClient | None = field(default=None, repr=False)
    client_loop: asyncio.AbstractEventLoop | None = field(default=None, repr=False)
    # Serializes the record's mutations (connect / timeout / delete / the
    # reaper) so a deadline pause can never land on top of a connect that just
    # extended the lease. Loop-bound like the client.
    lock: asyncio.Lock | None = field(default=None, repr=False)
    lock_loop: asyncio.AbstractEventLoop | None = field(default=None, repr=False)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "container_id": self.container_id,
            "container_name": self.container_name,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "state": self.state,
            "paused_at": self.paused_at,
            "metadata": self.metadata,
            "template_id": self.template_id,
        }


_registry: dict[str, Sandbox] = {}

#: Serializes warm-pool claims and retirements. A record's own lock cannot do
#: this job: a spare has no record until the create that adopts it, and the
#: thing two concurrent creates would race for is the choice of WHICH
#: container to rename. Loop-bound like the per-record lock, for the same
#: reason (tests drive the app through a fresh portal per request).
_pool_lock_holder: dict[str, Any] = {"lock": None, "loop": None}


_capacity_holder: dict[str, Any] = {"lock": None, "loop": None, "pending": 0}


def reset_state() -> None:
    """Forget every in-memory record (tests; the files and containers stay)."""
    _registry.clear()
    _pool_lock_holder["lock"], _pool_lock_holder["loop"] = None, None
    _capacity_holder.update(lock=None, loop=None, pending=0)
    _overlay_cache.update(path=None, fingerprint=None, data={})
    _reset_pool_cache()


def _lock(rec: Sandbox) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    if rec.lock is None or rec.lock_loop is not loop:
        rec.lock, rec.lock_loop = asyncio.Lock(), loop
    return rec.lock


def _capacity_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    if _capacity_holder["lock"] is None or _capacity_holder["loop"] is not loop:
        _capacity_holder["lock"], _capacity_holder["loop"] = asyncio.Lock(), loop
    return _capacity_holder["lock"]


def _pool_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    if _pool_lock_holder["lock"] is None or _pool_lock_holder["loop"] is not loop:
        _pool_lock_holder["lock"], _pool_lock_holder["loop"] = asyncio.Lock(), loop
    return _pool_lock_holder["lock"]


def _new_sandbox_id() -> str:
    """``kai`` + 48 random bits — the operator's own shape, and a DNS-1123
    label once the container-name prefix is in front of it."""
    return "kai" + secrets.token_hex(6)


def _spare_name(sandbox_id: str) -> str:
    return CONTAINER_NAME_PREFIX + SPARE_NAME_INFIX + sandbox_id


def _is_spare_name(name: str) -> bool:
    return name.startswith(CONTAINER_NAME_PREFIX + SPARE_NAME_INFIX)


def _spare_id(name: str) -> str:
    """The sandbox id a spare container was minted with, or ``""`` if its name
    is not one this gateway wrote."""
    sandbox_id = name[len(CONTAINER_NAME_PREFIX) + len(SPARE_NAME_INFIX) :]
    return sandbox_id if SANDBOX_ID_RE.match(sandbox_id) else ""


def _state_path(cfg: GatewayConfig, sandbox_id: str) -> Path:
    return cfg.state_dir / f"{sandbox_id}.json"


def _save(cfg: GatewayConfig, rec: Sandbox) -> None:
    cfg.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    # A private temp name per write: two writers must never race on one
    # `<id>.json.tmp` (the loser's os.replace would find it gone).
    tmp = cfg.state_dir / f"{rec.id}.{secrets.token_hex(4)}.tmp"
    try:
        tmp.write_text(json.dumps(rec.to_json()))
        os.replace(tmp, _state_path(cfg, rec.id))
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def _close_client(rec: Sandbox) -> None:
    """Close the record's pooled envd client on the loop that owns its
    sockets — callable from that loop, another loop or a worker thread alike
    (``_forget`` runs inside ``to_thread`` when an inspection finds the
    container gone). Nothing to do when the owning loop is already closed."""
    client, loop = rec.client, rec.client_loop
    rec.client, rec.client_loop = None, None
    if client is None or loop is None or loop.is_closed():
        return
    with contextlib.suppress(RuntimeError):
        asyncio.run_coroutine_threadsafe(client.aclose(), loop)


def _forget(cfg: GatewayConfig, sandbox_id: str) -> None:
    rec = _registry.pop(sandbox_id, None)
    if rec is not None:
        _close_client(rec)
    try:
        _state_path(cfg, sandbox_id).unlink()
    except FileNotFoundError:
        pass


def _docker():
    """The shared Docker seam (``api._docker``), imported lazily: ``api``
    mounts this module at its bottom, so a module-level import would cycle —
    and going through the module object keeps the tests' monkeypatch point."""
    from services.apps_runner import api as _mod

    return _mod._docker()


def _container_env(container) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in (container.attrs.get("Config") or {}).get("Env") or []:
        key, sep, value = str(line).partition("=")
        if sep:
            env[key] = value
    return env


def _container_ip(container, network: str) -> str:
    nets = (container.attrs.get("NetworkSettings") or {}).get("Networks") or {}
    return str((nets.get(network) or {}).get("IPAddress") or "")


def _hydrate(rec: Sandbox, container, cfg: GatewayConfig) -> None:
    env = _container_env(container)
    rec.cert_pem = env.get("KAI_POD_TLS_CERT", "")
    rec.envd_token = env.get("KAI_ENVD_ACCESS_TOKEN", "")
    rec.ip = _container_ip(container, cfg.network)


def _remove_container(container) -> None:
    import docker.errors  # type: ignore[import-untyped]

    try:
        container.remove(force=True)
    except docker.errors.NotFound:
        pass


def _is_ours(container, cfg: GatewayConfig, sandbox_id: str) -> bool:
    """Whether this container is one THIS gateway started for THIS sandbox.

    The record says which container to address, and the record comes from a
    file in the `/data` volume several containers share. The container id check
    alone answers "is this the one the file named", which is not the same
    question: a file naming a container by a name and id its writer knows would
    pass it. These three labels are written by ``_run_container`` and cannot be
    changed afterwards, so they are what makes the answer ours to give."""
    labels = getattr(container, "labels", None) or (container.attrs or {}).get("Config", {}).get("Labels") or {}
    return (
        labels.get(OWNER_LABEL) == "1" and labels.get(ID_LABEL) == sandbox_id and labels.get(SCOPE_LABEL) == cfg.scope
    )


def _inspect(cfg: GatewayConfig, rec: Sandbox) -> str | None:
    """The live status of ``rec``'s container — ``running`` or ``paused`` — or
    ``None`` once it is not ours to serve any more, with the cleanup done:

    - gone, or a same-named container that is not the one we started (never
      addressed, never removed): the record is dropped;
    - one whose labels say it is not this gateway's container for this sandbox
      (same: never addressed, never removed);

    Reads through to the daemon every time, like the operator gateway reads
    through to the API server: a cached record must never outlive its
    container. Sync; call via ``to_thread``."""
    import docker.errors  # type: ignore[import-untyped]

    try:
        container = _docker().containers.get(rec.container_name)
    except docker.errors.NotFound:
        logger.info("kai-sandbox %s: container is gone; dropping its record", rec.id)
        _forget(cfg, rec.id)
        return None
    if str(container.id) != rec.container_id:
        logger.warning("kai-sandbox %s: container id changed under its record; dropping the record", rec.id)
        _forget(cfg, rec.id)
        return None
    if not _is_ours(container, cfg, rec.id):
        # Not ours to pause, remove or proxy to — so it is not touched, only
        # let go of.
        logger.warning("kai-sandbox %s: its container is not this gateway's; dropping the record", rec.id)
        _forget(cfg, rec.id)
        return None
    status = str(container.status or "")
    if status == "exited" and rec.state in _PARKED_STATES:
        _hydrate(rec, container, cfg)
        return STATE_STOPPED
    if status not in (STATE_RUNNING, STATE_PAUSED):
        logger.info("kai-sandbox %s: container is %s; removing it", rec.id, status or "absent")
        _remove_container(container)
        _forget(cfg, rec.id)
        return None
    _hydrate(rec, container, cfg)
    return status


def _adopt_status(rec: Sandbox, status: str, *, authoritative: bool) -> None:
    """Make the record agree with what the daemon says (a pause or unpause
    that happened outside this process — an operator's hand, a restart).

    Only a holder of the record's lock may move it towards ``running``: an
    inspection that raced the reaper (read "running" a moment before the
    pause, applied after it) would otherwise flip a paused record back and
    connect would skip the unpause. Moving towards ``paused`` is always safe —
    an unpause of a running container is a no-op the code tolerates."""
    if status == STATE_STOPPED and rec.state != STATE_STOPPED:
        rec.state, rec.paused_at = STATE_STOPPED, rec.paused_at or time.time()
    elif status == STATE_PAUSED and rec.state != STATE_PAUSED:
        rec.state, rec.paused_at = STATE_PAUSED, rec.paused_at or time.time()
    elif authoritative and status == STATE_RUNNING and rec.state != STATE_RUNNING:
        rec.state, rec.paused_at = STATE_RUNNING, None


def _quarantine(path: Path, sandbox_id: str, reason: str) -> None:
    """Move an unusable state file aside, keeping it for a look.

    Leaving it is not an option: ``_sweepable`` reads "a state file exists" as
    "a record addresses this container", so a file we refuse to load would keep
    its container off the sweep forever — an orphan that nothing can address
    and nothing will remove. The suffix takes it out of ``_list_state_ids``,
    which only ever reads ``.json``.

    Deleting is the fallback, because getting the file out of the way is the
    part that matters and keeping a copy is only a convenience. If even that
    fails the state directory itself is broken; say so loudly and name what it
    costs, rather than leaving a silent orphan behind."""
    logger.warning("kai-sandbox %s: quarantining its state file — %s", sandbox_id, reason)
    try:
        path.replace(path.with_suffix(".json.invalid"))
        return
    except OSError:
        logger.warning("kai-sandbox %s: could not rename %s aside; deleting it", sandbox_id, path, exc_info=True)
    try:
        path.unlink()
    except OSError:
        logger.exception(
            "kai-sandbox %s: could not move or delete %s — its container will stay unsweepable until this is fixed",
            sandbox_id,
            path,
        )


def _recover(cfg: GatewayConfig, sandbox_id: str) -> Sandbox | None:
    """Rebuild one record from its state file + the live container, or clean up
    what is left when either half is gone. Sync; call via ``to_thread``."""
    path = _state_path(cfg, sandbox_id)
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except ValueError:
        _quarantine(path, sandbox_id, "it is not readable JSON")
        return None
    # The filename IS the id. Without this, ``rec.id`` would be whatever the
    # file says, and ``_forget`` builds a path out of it — so a state file
    # naming ``../../something`` would unlink outside the state directory. The
    # directory sits in the `/data` volume several containers share, so "only
    # we write here" is a property to enforce, not to assume.
    if not isinstance(raw, dict) or str(raw.get("id") or "") != sandbox_id:
        _quarantine(path, sandbox_id, "it is not this sandbox's record")
        return None
    try:
        rec = Sandbox(
            id=sandbox_id,
            container_id=str(raw["container_id"]),
            container_name=str(raw.get("container_name") or CONTAINER_NAME_PREFIX + sandbox_id),
            created_at=float(raw.get("created_at") or 0),
            expires_at=(float(raw["expires_at"]) if raw.get("expires_at") is not None else None),
            state=str(raw.get("state") or STATE_RUNNING),
            metadata={str(k): str(v) for k, v in (raw.get("metadata") or {}).items()},
            template_id=str(raw.get("template_id") or DEFAULT_TEMPLATE_ID),
            paused_at=(float(raw["paused_at"]) if raw.get("paused_at") is not None else None),
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        # Well-formed JSON is not the same as a record: a list, a string, a
        # missing container_id, a non-numeric deadline all parse and then raise
        # here. Unhandled, that propagates out of `reconcile`, which the
        # background loop retries forever on the same file — no record ever
        # recovered, no deadline ever enforced, and every orphan left unswept.
        _quarantine(path, sandbox_id, "its fields are not readable")
        return None
    status = _inspect(cfg, rec)
    if status is None:
        return None
    # Authoritative: nothing else holds this record yet. Also stamps paused_at
    # for a container the daemon paused but whose record was never saved as
    # such (sidecar gone between `docker pause` and `_save`) — without the
    # stamp the paused-age reaper could never retire it.
    _adopt_status(rec, status, authoritative=True)
    return rec


async def _get(cfg: GatewayConfig, sandbox_id: str) -> Sandbox | None:
    rec = _registry.get(sandbox_id)
    if rec is None:
        rec = await asyncio.to_thread(_recover, cfg, sandbox_id)
        if rec is not None:
            _registry[sandbox_id] = rec
        return rec
    # Cached is not trusted: a container can exit under a live record, and a
    # connect that then answered 200 would deny the engine the 404 it needs.
    status = await asyncio.to_thread(_inspect, cfg, rec)
    if status is None:
        return None
    _adopt_status(rec, status, authoritative=False)
    return rec


async def _require(cfg: GatewayConfig, sandbox_id: str) -> Sandbox:
    rec = await _get(cfg, sandbox_id) if SANDBOX_ID_RE.match(sandbox_id or "") else None
    if rec is None:
        raise _ApiError(404, "sandbox not found")
    return rec


def _list_state_ids(cfg: GatewayConfig) -> list[str]:
    """Every persisted sandbox id. An unreadable directory RAISES: "no records"
    and "cannot tell which records exist" must never look the same to the
    sweep below, which removes what it cannot find a record for."""
    if not cfg.state_dir.exists():
        return []
    return sorted(p.stem for p in cfg.state_dir.iterdir() if p.suffix == ".json" and SANDBOX_ID_RE.match(p.stem))


def _list_labelled_containers(cfg: GatewayConfig):
    return _docker().containers.list(all=True, filters={"label": [f"{OWNER_LABEL}=1", f"{SCOPE_LABEL}={cfg.scope}"]})


#: A labelled container younger than this is never swept: a create in flight
#: has started its container but may not have written its record yet.
_SWEEP_GRACE_S = 120.0


def _container_age_s(container, now: float) -> float | None:
    raw = str((container.attrs or {}).get("Created") or "")
    if not raw:
        return None
    try:
        # Docker: RFC 3339 with nanoseconds ("2026-09-10T10:00:00.123456789Z").
        head, _, _frac = raw.rstrip("Z").partition(".")
        created = dt.datetime.fromisoformat(head).replace(tzinfo=dt.UTC)
    except ValueError:
        return None
    return now - created.timestamp()


def _sweepable(cfg: GatewayConfig, container, known: set[str], now: float) -> bool:
    """Whether reconcile may remove this labelled container: ours by name, not
    known to any record (persisted or in memory — re-read now, not from the
    snapshot taken before the listing), and old enough that no create can
    still be about to write its record."""
    name = str(getattr(container, "name", "") or "")
    if not name.startswith(CONTAINER_NAME_PREFIX) or name in known:
        return False
    if _is_spare_name(name):
        # A pool container is deliberately nobody's sandbox, so the "no record
        # can address it" test says nothing about it; `maintain_pool` retires
        # it by age and state instead. It IS unaddressable once there is no
        # pool, and that is also how a pool drains: `KAI_SANDBOX_WARM_POOL`
        # reaches this process only on a container recreate, and reconcile
        # runs once per start.
        return cfg.warm_pool <= 0
    sandbox_id = name[len(CONTAINER_NAME_PREFIX) :]
    if sandbox_id in _registry or _state_path(cfg, sandbox_id).exists():
        return False
    age = _container_age_s(container, now)
    return age is None or age >= _SWEEP_GRACE_S


async def reconcile() -> bool:
    """Rebuild the registry after a restart: every state file is re-checked
    against its container, and a container of THIS gateway (scope label) with
    no state file — a crash between ``run`` and ``_save`` — is removed, since
    nothing can address it. ``False`` when either side could not be read; the
    caller retries, and nothing is removed on a pass that could not see the
    records."""
    cfg = _cfg()
    try:
        ids = await asyncio.to_thread(_list_state_ids, cfg)
    except OSError:
        logger.warning(
            "kai-sandbox reconcile: state directory %s unreadable; retrying later", cfg.state_dir, exc_info=True
        )
        return False
    known: set[str] = set()
    for sandbox_id in ids:
        rec = await _get(cfg, sandbox_id)
        if rec is not None:
            known.add(rec.container_name)
    try:
        containers = await asyncio.to_thread(_list_labelled_containers, cfg)
    except Exception:
        logger.warning("kai-sandbox reconcile: could not list containers; retrying later", exc_info=True)
        return False
    now = time.time()
    for container in containers:
        if await asyncio.to_thread(_sweepable, cfg, container, known, now):
            logger.info("kai-sandbox reconcile: removing unaddressable container %s", getattr(container, "name", "?"))
            await asyncio.to_thread(_remove_container, container)
    return True


# ---------------------------------------------------------------------------
# Credentials + the per-container TLS client
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Credentials:
    cert_pem: str
    key_pem: str
    envd_token: str
    helper_token: str


def mint_credentials() -> Credentials:
    """One ECDSA P-256 self-signed certificate (SAN ``kai-sandbox.internal``,
    valid a year, CA:TRUE so a strict verifier accepts it as its own trust
    anchor) plus two independent random tokens — what the image's entrypoint
    requires, and exactly what the operator installs per Pod."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, TLS_SERVER_NAME)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(TLS_SERVER_NAME)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    return Credentials(
        cert_pem=cert.public_bytes(serialization.Encoding.PEM).decode(),
        key_pem=key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode(),
        envd_token=secrets.token_hex(32),
        helper_token=secrets.token_hex(32),
    )


def access_token(api_key: str, sandbox_id: str, container_id: str) -> str:
    """The token the SDK carries on the data plane: bound to this sandbox's
    container incarnation and to the gateway key, so a rotated key or a
    replaced container invalidates it — and it is never the envd token."""
    mac = hmac.new(
        api_key.encode(), _ACCESS_TOKEN_DOMAIN + sandbox_id.encode() + b"\x00" + container_id.encode(), "sha256"
    )
    return mac.hexdigest()


def _tls_context(cert_pem: str) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cadata=cert_pem)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    return ctx


#: Between-chunk ceiling on an upstream stream. Above the SDK's negotiated
#: keepalive (``Keepalive-Ping-Interval: 50``) and below undici's 300 s
#: bodyTimeout, the real client-side ceiling — the operator's proxy uses the
#: same 240 s as its idle timeout.
_PROXY_READ_TIMEOUT_S = 240.0
_PROXY_CONNECT_TIMEOUT_S = 10.0


def _client(rec: Sandbox) -> httpx.AsyncClient:
    # A pooled connection belongs to the loop that opened it; under uvicorn
    # that is the process's one loop, but a loop change (tests drive the app
    # through a fresh portal per request) must start a fresh pool rather than
    # touch sockets a closed loop owns.
    loop = asyncio.get_running_loop()
    if rec.client is not None and rec.client_loop is not loop:
        _close_client(rec)  # its sockets belong to that loop; close them there
    if rec.client is None:
        rec.client_loop = loop
        rec.client = httpx.AsyncClient(
            verify=_tls_context(rec.cert_pem),
            timeout=httpx.Timeout(connect=_PROXY_CONNECT_TIMEOUT_S, read=_PROXY_READ_TIMEOUT_S, write=None, pool=None),
            limits=httpx.Limits(
                max_connections=64, max_keepalive_connections=16, keepalive_expiry=_PROXY_READ_TIMEOUT_S
            ),
            follow_redirects=False,
        )
    return rec.client


def _envd_url(rec: Sandbox, cfg: GatewayConfig, path: str, query: str = "") -> str:
    url = f"https://{rec.ip}:{cfg.envd_port}/{path.lstrip('/')}"
    return f"{url}?{query}" if query else url


async def _envd_healthy(rec: Sandbox, cfg: GatewayConfig) -> bool:
    if not rec.ip:
        return False
    try:
        resp = await _client(rec).get(
            _envd_url(rec, cfg, "health"), extensions={"sni_hostname": TLS_SERVER_NAME}, timeout=2.0
        )
    except httpx.HTTPError:
        return False
    return resp.status_code < 400


def _refresh_ip(cfg: GatewayConfig, rec: Sandbox) -> None:
    import docker.errors  # type: ignore[import-untyped]

    try:
        container = _docker().containers.get(rec.container_name)
    except docker.errors.NotFound:
        return
    if str(container.id) == rec.container_id:
        _hydrate(rec, container, cfg)


async def _await_ready(rec: Sandbox, cfg: GatewayConfig, timeout_s: float) -> bool:
    """Poll envd's health until it answers or ``timeout_s`` passes: 200 ms for
    the first five seconds (the create/resume critical path), then once a
    second. ``False`` on timeout — create and connect still answer, and the
    first data-plane call waits again."""
    started = time.monotonic()
    while True:
        if rec.state not in _PARKED_STATES:
            if not rec.ip:
                await asyncio.to_thread(_refresh_ip, cfg, rec)
            if await _envd_healthy(rec, cfg):
                return True
        elapsed = time.monotonic() - started
        if elapsed >= timeout_s:
            return False
        await asyncio.sleep(0.2 if elapsed < 5 else 1.0)


# ---------------------------------------------------------------------------
# Docker operations (sync — always behind ``asyncio.to_thread``)
# ---------------------------------------------------------------------------


def _resolve_image(cfg: GatewayConfig, template_id: str) -> str:
    """The image a create for ``template_id`` runs.

    Without ``KAI_SANDBOX_IMAGES`` every ``templateID`` is a label and the
    answer is ``KAI_SANDBOX_IMAGE`` — the behaviour before per-agent
    templates existed, kept so no deployment changes by upgrading. With the
    map it is an allowlist: a mapped template runs its image, a default
    label (``""``, ``kai-sandbox``, ``KAI_SANDBOX_DEFAULT_TEMPLATE``) runs the
    default image, and anything else is refused ``400`` — serving the default
    sandbox to a chat that asked for a different one would look applied and
    not be.
    """
    if template_id in cfg.images:
        return cfg.images[template_id]
    if not cfg.images or template_id in ("", DEFAULT_TEMPLATE_ID, cfg.default_template):
        return cfg.image
    raise _ApiError(400, f"unknown templateID {template_id!r}; this gateway serves only its KAI_SANDBOX_IMAGES entries")


def _run_container(
    cfg: GatewayConfig, sandbox_id: str, creds: Credentials, *, spare: bool = False, image: str | None = None
):
    """Start one sandbox container. A spare differs in its NAME and nothing
    else — same image, same credentials, same limits, same labels including
    ``ID_LABEL`` — because a rename is the only part of this a running
    container can be made to change later. ``image`` (a create for a mapped
    template) overrides ``KAI_SANDBOX_IMAGE``; spares never pass it."""
    client = _docker()
    nets = [n for n in client.networks.list(names=[cfg.network]) if getattr(n, "name", None) == cfg.network]
    if not nets:
        # The sidecar reaches containers by IP on a shared bridge; creating one
        # here would leave the sidecar itself outside it. docker-compose.yml
        # defines the network and attaches apps-runner to it.
        raise _ApiError(503, f"sandbox network {cfg.network!r} does not exist; define it in docker-compose.yml")
    name = _spare_name(sandbox_id) if spare else CONTAINER_NAME_PREFIX + sandbox_id
    from services.apps_runner.memory_budget import admission

    with admission(client, cfg.mem_limit):
        container = client.containers.run(
            image or cfg.image,
            name=name,
            detach=True,
            init=True,
            environment={
                "KAI_ENVD_ACCESS_TOKEN": creds.envd_token,
                "KAI_SNAPSHOTD_ACCESS_TOKEN": creds.helper_token,
                "KAI_POD_TLS_CERT": creds.cert_pem,
                "KAI_POD_TLS_KEY": creds.key_pem,
                "KAI_SANDBOX_ID": sandbox_id,
            },
            labels={OWNER_LABEL: "1", ID_LABEL: sandbox_id, SCOPE_LABEL: cfg.scope},
            network=cfg.network,
            mem_limit=cfg.mem_limit,
            nano_cpus=int(cfg.cpus * 1e9),
            pids_limit=cfg.pids_limit or None,
            security_opt=["no-new-privileges:true"],
            tmpfs={"/tmp": ""},
        )
    container.reload()
    return container


def _pause_container(rec: Sandbox) -> bool:
    """``docker pause``; False when the container is not there to pause."""
    import docker.errors  # type: ignore[import-untyped]

    try:
        container = _docker().containers.get(rec.container_name)
        if str(container.id) != rec.container_id:
            return False
        if container.status == STATE_PAUSED:
            return True
        container.pause()
        return True
    except docker.errors.NotFound:
        return False
    except docker.errors.APIError as exc:
        # 409: already paused / not running — a status re-read decides.
        logger.info("kai-sandbox %s: pause answered %s", rec.id, exc)
        return False


def _stop_container(rec: Sandbox) -> bool:
    import docker.errors  # type: ignore[import-untyped]

    try:
        container = _docker().containers.get(rec.container_name)
        if str(container.id) != rec.container_id:
            return False
        if container.status == STATE_PAUSED:
            container.unpause()
        container.stop(timeout=_STOP_GRACE_S)
        return True
    except docker.errors.NotFound:
        return False
    except docker.errors.APIError as exc:
        logger.info("kai-sandbox %s: stop answered %s", rec.id, exc)
        return False


def _start_container(rec: Sandbox) -> None:
    import docker.errors  # type: ignore[import-untyped]

    container = _docker().containers.get(rec.container_name)
    if str(container.id) != rec.container_id:
        raise docker.errors.NotFound(f"{rec.container_name} was replaced")
    from services.apps_runner.memory_budget import admission

    with admission(_docker(), (container.attrs.get("HostConfig") or {}).get("Memory"), start_container=container):
        container.start()


def _unpause_container(rec: Sandbox) -> None:
    import docker.errors  # type: ignore[import-untyped]

    container = _docker().containers.get(rec.container_name)
    if str(container.id) != rec.container_id:
        raise docker.errors.NotFound(f"{rec.container_name} was replaced")
    if container.status == STATE_PAUSED:
        try:
            container.unpause()
        except docker.errors.APIError as exc:
            if exc.status_code != 409:  # 409 = a concurrent connect won the race
                raise


# ---------------------------------------------------------------------------
# Warm pool — pre-started containers a create can adopt instead of starting one
#
# A create costs a container start plus envd's TLS boot (~1.5 s on a small VM),
# and that whole cost is on the wire in front of a user who has just sent their
# first message. The k8s operator answers this with pre-started Pods it adopts
# by re-labelling; Docker cannot re-label a running container, so adoption here
# is a RENAME — see SPARE_NAME_INFIX for why that is enough.
#
# Off by default (`KAI_SANDBOX_WARM_POOL=0`): a spare is a container of the
# sandbox image holding its share of the host's memory whether or not anyone
# chats.
# ---------------------------------------------------------------------------


#: A spare younger than this is not offered to a create. Its envd is probably
#: still booting, and the create would then either wait for it (no faster than
#: a cold start, but with a rename in front) or read the failed probe as a
#: broken container and destroy one that was about to be fine. Below the
#: pool's refill interval, so a replacement started right after a claim is
#: claimable again by the tick after next.
_SPARE_CLAIMABLE_AFTER_S = 5.0
#: How many spares one create may try before giving up and starting its own.
#: Every attempt past the first costs a health probe on the critical path.
_SPARE_CLAIM_ATTEMPTS = 2


def _wanted_image_id(cfg: GatewayConfig) -> str:
    """The image id ``KAI_SANDBOX_IMAGE`` resolves to right now, or ``""`` when
    the daemon cannot say.

    Resolved, not compared by name: an image bump is delivered here as a new
    `.env` value AND, on a mutable tag, as the same name pointing somewhere
    else — ``agnes-auto-upgrade`` re-pulls the tag on every tick. Only the id
    catches both."""
    try:
        return str(_docker().images.get(cfg.image).id or "")
    except Exception:
        # Never retire or refuse a pool on a lookup that failed: an unresolvable
        # image is a problem for `containers.run`, not a reason to throw away
        # working containers.
        logger.warning(
            "kai-sandbox pool: could not resolve image %r; skipping the image check", cfg.image, exc_info=True
        )
        return ""


def _container_image_id(container) -> str:
    return str((container.attrs or {}).get("Image") or "")


def _list_spare_containers(cfg: GatewayConfig) -> list:
    """This gateway's pool containers, oldest first (so the pool drains in the
    order it filled and no spare quietly rots at the back). Sync."""
    spares = [c for c in _list_labelled_containers(cfg) if _is_spare_name(str(getattr(c, "name", "") or ""))]
    now = time.time()
    spares.sort(key=lambda c: _container_age_s(c, now) or 0.0, reverse=True)
    return spares


#: What the last pool pass saw: the image ``KAI_SANDBOX_IMAGE`` resolved to, and
#: the spares it left behind, oldest first. A create reads this instead of
#: asking the daemon, because asking is most of what a warm create would cost —
#: measured on a dev VM, `images.get` is 77 ms and the labelled `containers.list`
#: 40 ms, against 11 ms for the rename that is the actual work. The pass refills
#: it every tick under the pool lock.
#:
#: Nothing here is trusted on its own. Every candidate is re-fetched by name and
#: re-checked (ours, this sandbox's, this image, running, old enough) before it
#: is renamed, so a stale entry costs a skipped candidate and never a wrong
#: adoption. An EMPTY cache means "no pass has run yet" and a create simply
#: starts its own container — which is also what closes the window after an
#: image bump delivered the normal way: the process is recreated for the new
#: `.env`, so its cache starts empty and the first pass is what fills it.
#:
#: The one thing a create takes on trust is WHICH image is current, and it is
#: at most one tick (5 s) out of date — the case being a mutable tag re-pulled
#: under a running sidecar, which `agnes-auto-upgrade` does every tick. The
#: exposure is one create adopting a spare of the image that was current a
#: moment ago; the pass then retires the rest. Resolving it per create instead
#: costs 77 ms of the ~100 ms a warm create takes (measured on a dev VM), which
#: is a poor trade for closing a five-second window on a self-correcting fault.
_pool_cache: dict[str, Any] = {"image_id": "", "spares": [], "at": 0.0}


def _reset_pool_cache() -> None:
    _pool_cache.update({"image_id": "", "spares": [], "at": 0.0})


def _spare_is_ours(container, cfg: GatewayConfig, sandbox_id: str) -> bool:
    """Whether this really is this gateway's pool container for this id.

    The cache holds names, and a name can be reused. These three labels are
    written by ``_run_container`` and cannot be changed afterwards, so they are
    what makes the answer ours to give."""
    labels = getattr(container, "labels", None) or (container.attrs or {}).get("Config", {}).get("Labels") or {}
    return (
        labels.get(OWNER_LABEL) == "1" and labels.get(ID_LABEL) == sandbox_id and labels.get(SCOPE_LABEL) == cfg.scope
    )


def _claim_spare(cfg: GatewayConfig) -> Sandbox | None:
    """Rename the oldest usable pool container into a sandbox, register it, and
    return its record.

    The rename IS the claim, and it happens under the pool lock: two creates
    must never rename the same container, which Docker would happily let them
    do (docker-py renames by container id, so the loser would not even get a
    conflict — it would just win, and one of the two records would point at a
    container that is no longer named what the record says).

    The record is built and registered HERE, in the same thread and before this
    returns, because a container that has been renamed but is not yet in the
    registry looks to ``reconcile`` like a sandbox whose record nobody wrote —
    and the sweep's grace period cannot save it, since that reads the
    container's AGE and a spare is old on purpose. Doing it in the caller once
    the thread returns leaves a window: the loop is free to run the reconcile
    task before this coroutine resumes.

    Anything unusable found on the way is removed rather than skipped: a
    container this function refuses is one nothing will ever address again.
    Sync; call via ``to_thread`` while holding the lock."""
    import docker.errors  # type: ignore[import-untyped]

    now = time.time()
    wanted_image = str(_pool_cache["image_id"] or "")
    candidates: list[str] = list(_pool_cache["spares"] or [])
    if not wanted_image or not candidates:
        return None  # no pass has run yet, or it left nothing — start a container
    for name in candidates:
        sandbox_id = _spare_id(name)
        if not sandbox_id:
            _pool_cache["spares"].remove(name)
            continue
        try:
            # By name, not from the cached object: the cache is a hint, and one
            # inspect is what turns it back into a fact. Also the only place the
            # container's env and IP come from — a listing carries neither.
            container = _docker().containers.get(name)
            if not _spare_is_ours(container, cfg, sandbox_id):
                # A name we no longer own. Not ours to remove, only to forget.
                _pool_cache["spares"].remove(name)
                continue
            age = _container_age_s(container, now)
            if _container_image_id(container) != wanted_image:
                # A deploy bumped the image. Cold creates would already be on
                # the new one, so adopting this would serve the previous sandbox
                # build to a chat — the deployment would look applied and not be.
                _retire(name, sandbox_id, "it runs the previous image", container)
                continue
            if age is not None and age >= cfg.spare_max_age_s:
                _retire(name, sandbox_id, f"older than {cfg.spare_max_age_s:.0f}s", container)
                continue
            if age is not None and age < _SPARE_CLAIMABLE_AFTER_S:
                continue  # still booting; leave it for a later create
            if str(container.status or "") != STATE_RUNNING:
                _retire(name, sandbox_id, f"it is {container.status}", container)
                continue
            container.rename(CONTAINER_NAME_PREFIX + sandbox_id)
        except docker.errors.NotFound:
            _pool_cache["spares"].remove(name)  # gone under us; the next one will do
            continue
        except docker.errors.APIError:
            logger.warning("kai-sandbox pool: could not claim spare %s", sandbox_id, exc_info=True)
            continue
        # Claimed. Out of the cache under the same lock that put it there, so a
        # second create cannot pick it up between here and the next pass.
        _pool_cache["spares"].remove(name)
        rec = Sandbox(
            id=sandbox_id,
            container_id=str(container.id),
            container_name=CONTAINER_NAME_PREFIX + sandbox_id,
            created_at=time.time(),  # the sandbox starts now, whatever the container's age
            expires_at=None,
            state=STATE_RUNNING,
            metadata={},
            template_id=DEFAULT_TEMPLATE_ID,
        )
        _hydrate(rec, container, cfg)
        # Registered before this returns — see the docstring. Nothing can
        # address the id yet either way: the engine only learns it from the 201
        # that has not been sent.
        _registry[sandbox_id] = rec
        return rec
    return None


def _retire(name: str, sandbox_id: str, reason: str, container) -> None:
    """Remove a spare and forget it, from either the claim path or a pass.

    Best-effort by design. This runs on the create path, and `_remove_container`
    suppresses only ``NotFound`` — so a transient daemon error on a cleanup
    nobody asked for would otherwise escape the claim and turn
    ``POST /sandboxes`` into a 500. Forgetting it is the part that matters; the
    next pass retires it again, and counts what it still holds."""
    import docker.errors  # type: ignore[import-untyped]

    logger.info("kai-sandbox pool: removing spare %s — %s", sandbox_id or name, reason)
    with contextlib.suppress(ValueError):
        _pool_cache["spares"].remove(name)
    try:
        _remove_container(container)
    except docker.errors.DockerException:
        logger.warning("kai-sandbox pool: could not remove spare %s", sandbox_id or name, exc_info=True)


async def _adopt_spare(cfg: GatewayConfig) -> Sandbox | None:
    """A pool container turned into a running sandbox record, or ``None`` when
    the pool has nothing to give and the caller should start its own.

    envd is verified AFTER the claim, not before: the claim has to be one
    locked step, and a spare old enough to be offered has had well over a
    second to finish booting — so a failed probe here means genuinely broken,
    and the container is removed rather than handed to a chat that would find
    nothing listening."""
    for _ in range(_SPARE_CLAIM_ATTEMPTS):
        try:
            async with _pool_lock():
                rec = await asyncio.to_thread(_claim_spare, cfg)
        except Exception:
            # The pool is an optimization and must never be the reason a chat
            # fails to start. Anything it cannot handle — an unreachable daemon
            # included — falls back to starting a container, which is what a
            # deployment without a pool does anyway and which will surface the
            # real error itself if the daemon truly is gone.
            logger.warning("kai-sandbox pool: claim failed; falling back to a cold start", exc_info=True)
            return None
        if rec is None:
            return None
        if await _envd_healthy(rec, cfg):
            return rec
        logger.warning("kai-sandbox pool: spare %s has no working envd; removing it", rec.id)
        _forget(cfg, rec.id)  # drops the record and closes its client
        await asyncio.to_thread(_remove_by_record, rec)
    return None


def _remove_spare_by_name(name: str) -> bool:
    """Remove one pool container by name. ``False`` when it is still there —
    the daemon refused, and the caller has to account for what it still holds.
    Sync; call via ``to_thread``."""
    import docker.errors  # type: ignore[import-untyped]

    try:
        container = _docker().containers.get(name)
    except docker.errors.NotFound:
        return True  # already gone, which is what we wanted
    except docker.errors.DockerException:
        logger.warning("kai-sandbox pool: could not reach spare %s", name, exc_info=True)
        return False
    try:
        _remove_container(container)
    except docker.errors.DockerException:
        logger.warning("kai-sandbox pool: could not remove spare %s", name, exc_info=True)
        return False
    return True


def _start_spare(cfg: GatewayConfig) -> str:
    """Start one pool container, already carrying the identity it will keep."""
    sandbox_id = _new_sandbox_id()
    _run_container(cfg, sandbox_id, mint_credentials(), spare=True)
    return sandbox_id


async def maintain_pool() -> None:
    """One pool pass: retire what is not usable, then start at most one spare.

    One per pass on purpose. A pool of three refills over three ticks instead
    of pulling three containers of a ~1.2 GB image into memory at once, which
    on the small VMs this runs on competes with the very chat the pool exists
    to speed up. Does nothing at all when the pool is off — a leftover spare
    is then removed by ``reconcile`` at the next start, which is also when a
    changed ``KAI_SANDBOX_WARM_POOL`` reaches this process."""
    cfg = _cfg()
    if cfg.warm_pool <= 0:
        _reset_pool_cache()
        return
    now = time.time()
    async with _pool_lock():
        try:
            spares = await asyncio.to_thread(_list_spare_containers, cfg)
        except Exception:
            logger.warning("kai-sandbox pool: could not list spares; retrying next pass", exc_info=True)
            return
        wanted_image = await asyncio.to_thread(_wanted_image_id, cfg)
        alive: list[str] = []
        # Containers this pass wanted gone and could not remove. They are not
        # offered to a create — the reason they are being retired has not gone
        # away — but they are still holding their memory and CPU share, so they
        # count against the budget. Without that, a daemon refusing one removal
        # would have the pool start a replacement every pass and grow without
        # bound, each one over the ceiling an operator set.
        occupying = 0
        for container in spares:
            name = str(getattr(container, "name", "") or "")
            age = _container_age_s(container, now)
            status = str(getattr(container, "status", "") or "")
            if wanted_image and _container_image_id(container) != wanted_image:
                reason = "it runs the previous image"
            elif age is not None and age >= cfg.spare_max_age_s:
                reason = f"older than {cfg.spare_max_age_s:.0f}s"
            elif status and status != STATE_RUNNING:
                reason = f"it is {status}"
            else:
                alive.append(name)
                continue
            logger.info("kai-sandbox pool: removing spare %s — %s", _spare_id(name) or name, reason)
            try:
                await asyncio.to_thread(_remove_container, container)
            except Exception:
                # A transient daemon error on one retirement must not end the
                # pass, let alone the loop this runs in. The spare stays, and
                # the next pass tries again.
                occupying += 1
                logger.warning("kai-sandbox pool: could not remove spare %s", _spare_id(name) or name, exc_info=True)
        # Over target — the knob was lowered. Shed from the oldest end: those
        # are the ones closest to their max age, so the pool keeps the capacity
        # that will last longest. Without this the excess would sit there until
        # age retirement six hours later, well over the ceiling just set.
        target = _pool_target(cfg)
        excess = len(alive) + occupying - target
        for name in alive[:excess] if excess > 0 else []:
            logger.info("kai-sandbox pool: removing spare %s — pool is over its target", _spare_id(name) or name)
            if await asyncio.to_thread(_remove_spare_by_name, name):
                alive.remove(name)
            # If it could not be removed it simply stays in the pool: unlike a
            # retirement, there is nothing wrong with this container — there
            # are just too many of them, and the next pass tries again.
        # What a create will read instead of asking the daemon itself. Only ever
        # written here, under the lock, and only with what this pass just
        # verified — an unresolvable image leaves the id empty, which reads as
        # "do not adopt" rather than "adopt anything".
        _pool_cache.update({"image_id": wanted_image, "spares": alive, "at": now})
        short = target - len(alive) - occupying
    if short <= 0:
        return
    # Outside the lock: starting a container takes about as long as the create
    # this pool exists to shorten, and a create arriving meanwhile must not
    # queue behind it. At worst the count is stale by one and the next pass
    # corrects it — only ever downwards, since a pass starts one spare.
    try:
        sandbox_id = await asyncio.to_thread(_start_spare, cfg)
    except Exception:
        logger.warning("kai-sandbox pool: could not start a spare; retrying next pass", exc_info=True)
        return
    logger.info("kai-sandbox pool: started spare %s (%d of %d)", sandbox_id, target - short + 1, target)


def _remove_by_record(rec: Sandbox) -> None:
    import docker.errors  # type: ignore[import-untyped]

    try:
        container = _docker().containers.get(rec.container_name)
    except docker.errors.NotFound:
        return
    if str(container.id) == rec.container_id:
        _remove_container(container)


class _Slot:
    def __init__(self) -> None:
        self.held = True

    def release(self) -> None:
        if self.held:
            self.held = False
            _capacity_holder["pending"] -= 1


def _sandbox_counts() -> dict[str, int]:
    states = [rec.state for rec in _registry.values()]
    return {
        "running": states.count(STATE_RUNNING),
        "paused": states.count(STATE_PAUSED),
        "stopped": states.count(STATE_STOPPED),
    }


async def _evict_oldest_paused(cfg: GatewayConfig) -> bool:
    paused = [rec for rec in _registry.values() if rec.state in _PARKED_STATES]
    for rec in sorted(paused, key=lambda r: (r.paused_at if r.paused_at is not None else 0.0, r.created_at)):
        try:
            async with _lock(rec):
                if rec.state not in _PARKED_STATES or _registry.get(rec.id) is not rec:
                    continue
                paused_at = rec.paused_at
                await asyncio.to_thread(_remove_by_record, rec)
                _forget(cfg, rec.id)
        except Exception:
            logger.warning("kai-sandbox %s: capacity eviction failed", rec.id, exc_info=True)
            continue
        logger.info(
            "kai-sandbox %s: evicted to stay within %d sandboxes (paused %.0f s)",
            rec.id,
            cfg.max_total_sandboxes,
            time.time() - paused_at if paused_at is not None else 0,
        )
        return True
    return False


def _pool_target(cfg: GatewayConfig) -> int:
    cap = cfg.max_total_sandboxes
    if cap <= 0:
        return cfg.warm_pool
    return max(0, min(cfg.warm_pool, cap - len(_registry) - _capacity_holder["pending"]))


async def _admit_create(cfg: GatewayConfig) -> _Slot:
    async with _capacity_lock():
        cap = cfg.max_total_sandboxes
        while cap > 0 and len(_registry) + _capacity_holder["pending"] >= cap:
            if not await _evict_oldest_paused(cfg):
                counts = _sandbox_counts()
                raise _ApiError(
                    503,
                    f"sandbox capacity reached ({counts['running']} running, {counts['paused']} paused, "
                    f"{counts['stopped']} stopped, "
                    f"limit {cap}); no paused sandbox can be evicted",
                )
        _capacity_holder["pending"] += 1
        return _Slot()


async def _trim_to_cap(cfg: GatewayConfig) -> None:
    async with _capacity_lock():
        cap = cfg.max_total_sandboxes
        while cap > 0 and len(_registry) + _capacity_holder["pending"] > cap:
            if not await _evict_oldest_paused(cfg):
                return


# ---------------------------------------------------------------------------
# Control plane
# ---------------------------------------------------------------------------


def _deadline(cfg: GatewayConfig, timeout_s: int | None) -> float | None:
    seconds = cfg.default_timeout_s if not timeout_s or timeout_s <= 0 else int(timeout_s)
    return time.time() + seconds if seconds > 0 else None


def _rfc3339(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _response(cfg: GatewayConfig, rec: Sandbox, template_id: str = "") -> dict[str, Any]:
    started = rec.created_at
    return {
        "sandboxID": rec.id,
        "templateID": template_id or rec.template_id or DEFAULT_TEMPLATE_ID,
        "clientID": DEFAULT_TEMPLATE_ID,
        "envdVersion": ENVD_VERSION,
        "envdAccessToken": access_token(cfg.api_key, rec.id, rec.container_id),
        "trafficAccessToken": None,
        "domain": None,
        "alias": None,
        "name": None,
        "state": STATE_PAUSED if rec.state == STATE_STOPPED else rec.state,
        "startedAt": _rfc3339(started),
        "endAt": _rfc3339(rec.expires_at if rec.expires_at is not None else started + REPORTED_TTL_S),
        "metadata": rec.metadata,
    }


async def _json_body(request: Request, *, optional: bool) -> dict[str, Any]:
    raw = await request.body()
    if not raw.strip():
        if optional:
            return {}
        raise _ApiError(400, "malformed request body")
    try:
        body = json.loads(raw)
    except ValueError:
        raise _ApiError(400, "malformed request body") from None
    if not isinstance(body, dict):
        raise _ApiError(400, "malformed request body")
    return body


def _int_field(body: dict[str, Any], key: str, *, required: bool) -> int | None:
    value = body.get(key)
    if value is None:
        if required:
            raise _ApiError(400, "malformed request body")
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise _ApiError(400, "malformed request body")
    return int(value)


def _validate_network(body: dict[str, Any]) -> None:
    """Mirror of the operator's ``validateNetwork``: a network restriction the
    Docker bridge cannot express is refused, never silently dropped."""
    if body.get("allow_internet_access") is False or body.get("allowInternetAccess") is False:
        raise _ApiError(400, "allow_internet_access:false is not supported")
    if "allowOut" in body or "denyOut" in body:
        raise _ApiError(400, "per-sandbox egress rules are not supported")
    network = body.get("network")
    if network is None:
        return
    if not isinstance(network, dict) or set(network) - _NETWORK_KEYS:
        raise _ApiError(400, "malformed request body")
    unsupported = any(k in network for k in ("allowOut", "denyOut", "rules", "maskRequestHost"))
    if unsupported or network.get("allowPublicTraffic") is True:
        raise _ApiError(400, "only network.allowPublicTraffic:false is supported")


def _metadata(body: dict[str, Any]) -> dict[str, str]:
    raw = body.get("metadata") or {}
    if not isinstance(raw, dict):
        raise _ApiError(400, "malformed request body")
    metadata = {str(k): str(v) for k, v in raw.items()}
    if len(json.dumps(metadata)) > _MAX_METADATA_BYTES:
        raise _ApiError(400, "metadata too large")
    return metadata


@gateway_app.get("/healthz")
async def healthz() -> Response:
    # Own liveness, on a path the SDK never uses: ``/health`` belongs to envd
    # and is proxied per sandbox (it is the SDK's isRunning discriminator).
    return Response(status_code=200)


def _network_exists(cfg: GatewayConfig) -> bool:
    return any(getattr(n, "name", None) == cfg.network for n in _docker().networks.list(names=[cfg.network]))


async def _live_spare_count(cfg: GatewayConfig) -> int | None:
    if cfg.warm_pool <= 0:
        return 0
    try:
        return len(await asyncio.to_thread(_list_spare_containers, cfg))
    except Exception:
        logger.warning("kai-sandbox readyz: could not list spares", exc_info=True)
        return None


@gateway_app.get("/readyz")
async def readyz() -> JSONResponse:
    """Readiness: could a create succeed right now? Checks what ``/healthz``
    deliberately does not — a well-formed key, an image, a reachable daemon
    with the sandbox bridge present. 503 with the failing checks otherwise.
    Unauthenticated like ``/healthz``: it names no secret, only which
    preconditions hold."""
    cfg = _cfg()
    checks = {"api_key": cfg.api_key_valid, "image": bool(cfg.image)}
    try:
        checks["network"] = await asyncio.to_thread(_network_exists, cfg)
    except Exception:
        logger.warning("kai-sandbox readyz: the daemon did not answer a network listing", exc_info=True)
        checks["network"] = False
    ready = all(checks.values())
    sandboxes = {**_sandbox_counts(), "spares": await _live_spare_count(cfg), "max_total": cfg.max_total_sandboxes}
    return JSONResponse({"ready": ready, "checks": checks, "sandboxes": sandboxes}, status_code=200 if ready else 503)


@gateway_app.post("/sandboxes")
async def create_sandbox(request: Request, x_api_key: str | None = Header(default=None)) -> JSONResponse:
    cfg = _auth(x_api_key)
    body = await _json_body(request, optional=False)
    _validate_network(body)
    metadata = _metadata(body)
    timeout_s = _int_field(body, "timeout", required=False)
    template_id = str(body.get("templateID") or "")
    if not cfg.image:
        raise _ApiError(503, "gateway has no KAI_SANDBOX_IMAGE configured")
    # Refused BEFORE anything starts: an unknown template must not cost a
    # container (or a spare) on its way to a 400.
    image = _resolve_image(cfg, template_id)
    slot = await _admit_create(cfg)
    try:
        return await _create_admitted(cfg, slot, image, template_id, timeout_s, metadata)
    finally:
        slot.release()


async def _create_admitted(
    cfg: GatewayConfig, slot: _Slot, image: str, template_id: str, timeout_s: int | None, metadata: dict[str, str]
) -> JSONResponse:
    is_default_image = image == cfg.image
    started = time.monotonic()
    # Spares are containers of the DEFAULT image, so only a default-image
    # create may adopt one; a mapped template always cold-starts its own.
    rec = await _adopt_spare(cfg) if cfg.warm_pool > 0 and is_default_image else None
    warm = rec is not None
    if rec is not None:
        rec.metadata = metadata
        rec.template_id = template_id or DEFAULT_TEMPLATE_ID
        rec.expires_at = _deadline(cfg, timeout_s)
    else:
        sandbox_id = _new_sandbox_id()
        creds = mint_credentials()
        container = await asyncio.to_thread(
            _run_container, cfg, sandbox_id, creds, image=None if is_default_image else image
        )
        rec = Sandbox(
            id=sandbox_id,
            container_id=str(container.id),
            container_name=CONTAINER_NAME_PREFIX + sandbox_id,
            created_at=time.time(),
            expires_at=_deadline(cfg, timeout_s),
            state=STATE_RUNNING,
            metadata=metadata,
            template_id=template_id or DEFAULT_TEMPLATE_ID,
            cert_pem=creds.cert_pem,
            envd_token=creds.envd_token,
            ip=_container_ip(container, cfg.network),
        )
    sandbox_id = rec.id
    try:
        await asyncio.to_thread(_save, cfg, rec)
    except Exception:
        # Nothing can address a sandbox whose record was never written, and
        # the engine never learned its id: remove it now rather than leave a
        # running container per retry until the next restart's reconcile.
        logger.exception("kai-sandbox %s: could not persist its record; removing the container", sandbox_id)
        await asyncio.to_thread(_remove_by_record, rec)
        # An adopted spare is already in the registry (see `_adopt_spare`);
        # a cold one never was, and `_forget` tolerates both.
        _forget(cfg, sandbox_id)
        raise _ApiError(500, "failed to create sandbox") from None
    _registry[sandbox_id] = rec
    slot.release()
    # Logged before the readiness wait below, as it always was: a create that
    # then sits for the full ready timeout must not be invisible while it does.
    # The duration is therefore time-to-registered-sandbox — for an adopted
    # spare that is the whole story (its envd answered inside the claim), for a
    # cold start it excludes the envd boot the next line reports on.
    logger.info(
        "kai-sandbox %s: created (%s, %d ms, container %s)",
        sandbox_id,
        "adopted from the pool" if warm else "cold start",
        (time.monotonic() - started) * 1000,
        rec.container_id[:12],
    )
    # An adopted spare answered a health probe a moment ago, inside the claim —
    # waiting for readiness again would only put another round trip on the very
    # path the pool exists to shorten.
    if not warm and not await _await_ready(rec, cfg, cfg.ready_timeout_s):
        logger.warning("kai-sandbox %s: envd not ready after %.0fs; answering anyway", sandbox_id, cfg.ready_timeout_s)
    return JSONResponse(_response(cfg, rec, template_id), status_code=201)


@gateway_app.get("/sandboxes/{sandbox_id}")
async def get_sandbox(sandbox_id: str, x_api_key: str | None = Header(default=None)) -> JSONResponse:
    cfg = _auth(x_api_key)
    rec = await _require(cfg, sandbox_id)
    return JSONResponse(_response(cfg, rec))


@gateway_app.delete("/sandboxes/{sandbox_id}")
async def delete_sandbox(sandbox_id: str, x_api_key: str | None = Header(default=None)) -> Response:
    cfg = _auth(x_api_key)
    # A gone sandbox answers 404, which the SDK turns into ``false`` — what the
    # engine's fire-and-forget teardown expects. Never an error.
    rec = await _require(cfg, sandbox_id)
    async with _lock(rec):
        await asyncio.to_thread(_remove_by_record, rec)
        _forget(cfg, sandbox_id)
    logger.info("kai-sandbox %s: deleted", sandbox_id)
    return Response(status_code=204)


@gateway_app.post("/sandboxes/{sandbox_id}/connect")
async def connect_sandbox(
    sandbox_id: str, request: Request, x_api_key: str | None = Header(default=None)
) -> JSONResponse:
    import docker.errors  # type: ignore[import-untyped]

    cfg = _auth(x_api_key)
    # An absent body is legal (E2B's own callers omit it); a malformed one is 400.
    body = await _json_body(request, optional=True)
    timeout_s = _int_field(body, "timeout", required=False)
    rec = await _require(cfg, sandbox_id)
    async with _lock(rec):
        # Under the lock: a reaper pass that was pausing this sandbox has
        # finished (and left it paused for us to resume) or has not started
        # (and will see the extended lease). Then read the daemon once more,
        # authoritatively — the unlocked lookup above may have raced a pause.
        status = await asyncio.to_thread(_inspect, cfg, rec)
        if status is None:
            raise _ApiError(404, "sandbox not found")
        _adopt_status(rec, status, authoritative=True)
        was_paused = rec.state in _PARKED_STATES
        if rec.state == STATE_STOPPED:
            try:
                await asyncio.to_thread(_start_container, rec)
            except docker.errors.NotFound:
                _forget(cfg, sandbox_id)
                raise _ApiError(404, "sandbox not found") from None
            except docker.errors.APIError:
                logger.warning("kai-sandbox %s: start after stop failed; removing it", sandbox_id, exc_info=True)
                await asyncio.to_thread(_remove_by_record, rec)
                _forget(cfg, sandbox_id)
                raise _ApiError(404, "sandbox not found") from None
            rec.ip = ""
            rec.state, rec.paused_at = STATE_RUNNING, None
        elif was_paused:
            try:
                await asyncio.to_thread(_unpause_container, rec)
            except docker.errors.NotFound:
                _forget(cfg, sandbox_id)
                raise _ApiError(404, "sandbox not found") from None
            rec.state, rec.paused_at = STATE_RUNNING, None
        # Outwards only: connect must never shorten a deadline setTimeout
        # armed; the engine re-arms its real TTL right afterwards anyway.
        want = _deadline(cfg, timeout_s)
        if want is not None and (rec.expires_at is None or want > rec.expires_at):
            rec.expires_at = want
        await asyncio.to_thread(_save, cfg, rec)
    await _await_ready(rec, cfg, cfg.ready_timeout_s)
    return JSONResponse(_response(cfg, rec), status_code=201 if was_paused else 200)


@gateway_app.post("/sandboxes/{sandbox_id}/timeout")
async def set_timeout(sandbox_id: str, request: Request, x_api_key: str | None = Header(default=None)) -> Response:
    cfg = _auth(x_api_key)
    body = await _json_body(request, optional=False)
    timeout_s = _int_field(body, "timeout", required=True)
    rec = await _require(cfg, sandbox_id)
    async with _lock(rec):
        # Absolute overwrite from now — what lets the engine SHORTEN a deadline
        # it already armed (its 60 s end-of-turn grace is the only pause it
        # knows).
        rec.expires_at = _deadline(cfg, timeout_s)
        await asyncio.to_thread(_save, cfg, rec)
    return Response(status_code=204)


_NOT_IMPLEMENTED = "this gateway serves only the sandbox lifecycle; template, snapshot, volume, list and webhook APIs are not implemented"


async def _not_implemented(x_api_key: str | None = Header(default=None)) -> JSONResponse:
    _auth(x_api_key)
    return _api_error(501, _NOT_IMPLEMENTED)


# Refuse the surfaces we do not serve, so a caller that needs them fails loudly
# instead of being reverse-proxied into a sandbox — the data plane carries no
# API key, so falling through would also drop the auth. Registered AFTER the
# lifecycle routes above (FastAPI matches in registration order) and BEFORE the
# catch-all proxy below.
for _path in (
    "/sandboxes",
    "/sandboxes/{rest:path}",
    "/v2/sandboxes",
    "/v2/sandboxes/{rest:path}",
    "/templates",
    "/templates/{rest:path}",
    "/v2/templates",
    "/v2/templates/{rest:path}",
    "/v3/templates",
    "/v3/templates/{rest:path}",
    "/snapshots",
    "/snapshots/{rest:path}",
    "/volumes",
    "/volumes/{rest:path}",
    "/events/webhooks",
    "/events/webhooks/{rest:path}",
):
    gateway_app.add_api_route(_path, _not_implemented, methods=_ALL_METHODS, include_in_schema=False)


# ---------------------------------------------------------------------------
# Data plane — the envd reverse proxy
# ---------------------------------------------------------------------------


def _upstream_headers(request: Request, rec: Sandbox) -> list[tuple[str, str]]:
    headers = [(k, v) for k, v in request.headers.items() if k.lower() not in _REQUEST_DROP]
    headers.append(("x-access-token", rec.envd_token))
    # Explicit, because httpx would otherwise offer its own gzip/deflate: a
    # compressed stream cannot be flushed frame by frame.
    headers.append(("accept-encoding", "identity"))
    return headers


def _has_body(request: Request) -> bool:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return "content-length" in request.headers or "transfer-encoding" in request.headers
    return True


@gateway_app.api_route("/{path:path}", methods=_ALL_METHODS, include_in_schema=False)
async def proxy_envd(path: str, request: Request) -> Response:
    sandbox_id = request.headers.get("e2b-sandbox-id", "")
    if not sandbox_id:
        return _api_error(400, "missing E2b-Sandbox-Id header")
    if not SANDBOX_ID_RE.match(sandbox_id):
        # Refused before any lookup, in the data-plane dialect (502, never
        # 400/404), and below WARNING: a caller can produce it at will.
        logger.info("kai-sandbox proxy: malformed sandbox id %r", sandbox_id[:40])
        return _api_error(502, "sandbox is not reachable")
    cfg = _cfg()
    token = request.headers.get("x-access-token", "")
    if len(token) != 64 or not cfg.api_key_valid:
        return _api_error(401, "invalid access token")
    rec = await _get(cfg, sandbox_id)
    if rec is None:
        # Always 502 for "gone", on every data-plane path.
        return _api_error(502, "sandbox is not reachable")
    if not hmac.compare_digest(token, access_token(cfg.api_key, rec.id, rec.container_id)):
        return _api_error(401, "invalid access token")
    if rec.state in _PARKED_STATES:
        # A frozen container would hang the request; the SDK reads 502 as
        # "not running" and the engine connects (unpauses) first anyway.
        return _api_error(502, "sandbox is not reachable")
    if not await _await_ready(rec, cfg, cfg.proxy_ready_timeout_s):
        return _api_error(502, "sandbox is not reachable")

    client = _client(rec)
    upstream_request = client.build_request(
        request.method,
        _envd_url(rec, cfg, path, request.url.query),
        headers=_upstream_headers(request, rec),
        content=request.stream() if _has_body(request) else None,
        extensions={"sni_hostname": TLS_SERVER_NAME},
    )
    try:
        upstream = await client.send(upstream_request, stream=True)
    except httpx.HTTPError as exc:
        logger.warning("kai-sandbox %s: proxy to envd failed: %s", rec.id, exc)
        return _api_error(502, "sandbox is not reachable")
    # No buffering: the engine's agent stream has no deadline and every chunk
    # is a frame the host is waiting on. Headers are copied as a raw list so a
    # repeated header survives (a dict would keep one value).
    response = StreamingResponse(
        upstream.aiter_raw(), status_code=upstream.status_code, background=BackgroundTask(upstream.aclose)
    )
    response.raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in upstream.headers.multi_items()
        if k.lower() not in _RESPONSE_DROP
    ]
    return response


# ---------------------------------------------------------------------------
# Lifecycle — the deadline reaper
# ---------------------------------------------------------------------------


async def reap_once(now: float | None = None) -> None:
    """One pass: pause every running sandbox past its deadline, remove every
    paused one past ``KAI_SANDBOX_PAUSED_MAX_AGE_S``. Idempotent."""
    cfg = _cfg()
    now = time.time() if now is None else now
    for rec in list(_registry.values()):
        try:
            async with _lock(rec):
                # Re-read under the lock: a connect or timeout that ran while
                # we waited may have extended the lease, and then there is
                # nothing to pause.
                if rec.state == STATE_RUNNING and rec.expires_at is not None and rec.expires_at <= now:
                    if await asyncio.to_thread(_pause_container, rec):
                        rec.state, rec.paused_at = STATE_PAUSED, now
                        await asyncio.to_thread(_save, cfg, rec)
                        logger.info("kai-sandbox %s: paused at deadline", rec.id)
                    else:
                        # Could not pause: gone (then _inspect has cleaned up
                        # and dropped the record) or a transient daemon error
                        # (then the record STAYS, expired, and the next pass
                        # tries again — the reaper only ever sees the registry).
                        status = await asyncio.to_thread(_inspect, cfg, rec)
                        if status is not None:
                            _adopt_status(rec, status, authoritative=True)
                            logger.warning("kai-sandbox %s: pause at deadline failed; retrying next pass", rec.id)
                elif (
                    rec.state in _PARKED_STATES
                    and rec.paused_at is not None
                    and now - rec.paused_at > cfg.paused_max_age_s
                ):
                    await asyncio.to_thread(_remove_by_record, rec)
                    _forget(cfg, rec.id)
                    logger.info("kai-sandbox %s: removed after %.0f days paused", rec.id, (now - rec.paused_at) / 86400)
                elif (
                    rec.state == STATE_PAUSED
                    and rec.paused_at is not None
                    and cfg.stop_paused_after_s > 0
                    and now - rec.paused_at > cfg.stop_paused_after_s
                ):
                    if await asyncio.to_thread(_stop_container, rec):
                        rec.state, rec.ip = STATE_STOPPED, ""
                        _close_client(rec)
                        await asyncio.to_thread(_save, cfg, rec)
                        logger.info("kai-sandbox %s: stopped after %.0f s paused", rec.id, now - rec.paused_at)
                    else:
                        status = await asyncio.to_thread(_inspect, cfg, rec)
                        if status == STATE_RUNNING and await asyncio.to_thread(_pause_container, rec):
                            logger.warning("kai-sandbox %s: stop failed; paused again, retrying next pass", rec.id)
                        elif status is not None:
                            _adopt_status(rec, status, authoritative=True)
        except Exception:
            logger.warning("kai-sandbox %s: reaper pass failed", rec.id, exc_info=True)
    await _trim_to_cap(cfg)


async def background_loop(interval_s: float = 5.0) -> None:
    """Reconcile until it succeeds (the daemon or the state volume may still be
    coming up when the sidecar starts), then reap every ``interval_s`` until
    cancelled. Started from the sidecar's lifespan when the gateway is enabled.
    The reaper only sees what reconcile restored, so a single failed attempt
    would leave every persisted sandbox without a deadline until the next
    restart — hence the retry."""
    reconciled = False
    while True:
        # Each step is boundaried on its own. This task is the ONLY thing that
        # enforces a deadline or maintains a pool, so one unhandled error from
        # any of them would silently leave every sandbox running forever until
        # the sidecar is next recreated. `except Exception` lets
        # `CancelledError` through, which is how the lifespan stops us.
        if not reconciled:
            try:
                reconciled = await reconcile()
            except Exception:
                logger.warning("kai-sandbox reconcile failed; retrying", exc_info=True)
        try:
            await reap_once()
        except Exception:
            logger.warning("kai-sandbox reaper pass failed; retrying", exc_info=True)
        try:
            await maintain_pool()
        except Exception:
            logger.warning("kai-sandbox pool pass failed; retrying", exc_info=True)
        await asyncio.sleep(interval_s)
