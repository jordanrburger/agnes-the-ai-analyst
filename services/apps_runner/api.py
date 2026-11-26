from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import functools
import hmac
import json
import logging
import os
import re
import shutil
import socket
import threading
from pathlib import Path, PurePosixPath

from fastapi import Body, FastAPI, Header, HTTPException

from services.apps_runner.audit_report import report_event
from services.apps_runner.memory_budget import admission, helper_memory_options, memory_bytes

logger = logging.getLogger(__name__)


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI):
    """Run the kai-sandbox gateway's reconcile + deadline reaper for the life of
    the process — only when a deployment configured the gateway (a key is
    set); the `/apps/*` and `/sandboxes/*` halves need no background work.
    Imported lazily: the gateway module is mounted at the bottom of this file
    and reaches back into it for the Docker seam."""
    from services.apps_runner import kai_sandbox_gateway as _gw
    from services.apps_runner import preview_api as _preview
    from services.apps_runner import render_api as _render

    task = asyncio.create_task(_gw.background_loop()) if _gw.enabled() else None
    render_task = asyncio.create_task(_render.reconcile_loop())
    preview_task = asyncio.create_task(_preview.reconcile_loop())
    try:
        yield
    finally:
        for running in (task, render_task, preview_task):
            if running is not None:
                running.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await running


app = FastAPI(title="agnes-apps-runner", docs_url=None, redoc_url=None, lifespan=_lifespan)


# docker-py defaults every daemon call to a 60 s HTTP timeout. That is fine
# for the calls this sidecar mostly makes (inspect/stop/logs) but not for
# `containers.run`, which pulls the image inline when it is missing locally:
# the runtime image is ~1.3 GB, so on a host that has never run a data app
# those 60 s have to cover the whole fetch. When they ran out the daemon tore
# the pull down ("failed to cleanup extract-…", "Error deleting lease") and
# docker-py's retried `create` raised ImageNotFound — so the sidecar reported
# a missing image for what was really a truncated download. Pre-pulling the
# runtime image (startup script + agnes-auto-upgrade) is the actual fix; this
# is the backstop, tunable because link speed is a per-deployment fact.
_DOCKER_TIMEOUT_ENV = "APPS_RUNNER_DOCKER_TIMEOUT"
_DOCKER_TIMEOUT_DEFAULT = 600


def _docker():
    import docker

    try:
        timeout = int(os.environ.get(_DOCKER_TIMEOUT_ENV, "") or _DOCKER_TIMEOUT_DEFAULT)
    except ValueError:
        timeout = _DOCKER_TIMEOUT_DEFAULT
    return docker.from_env(timeout=timeout)


# Defined here rather than imported: this sidecar is deliberately free of
# `app.`/`src.` imports (it is the only process holding the Docker socket).
# Must stay in lockstep with RUNNER_TOKEN_MIN_LENGTH in app/api/data_apps.py.
RUNNER_TOKEN_MIN_LENGTH = 32


def _check_token(x_runner_token: str | None) -> None:
    """Constant-time check of the shared control-plane secret.

    Same contract (and same secret) as the control plane's own
    ``_check_runner_token`` in ``app/api/data_apps.py``: a plain ``!=``
    leaks the token a byte at a time under timing analysis, and a secret
    below the length floor is treated as "auth disabled" rather than as a
    weak secret. Fixing only one direction would leave the same key
    guessable through the other door.
    """
    expected = os.environ.get("APPS_RUNNER_TOKEN", "").strip()
    if not expected or len(expected) < RUNNER_TOKEN_MIN_LENGTH:
        raise HTTPException(status_code=401, detail="bad_runner_token")
    if not x_runner_token or not hmac.compare_digest(x_runner_token, expected):
        raise HTTPException(status_code=401, detail="bad_runner_token")


def _safe_report(action: str, params: dict) -> None:
    """Belt-and-braces on top of ``report_event``'s own internal swallow: a
    container action (start/stop/resume) must never fail because reporting
    it did, even if a future change to ``report_event`` reintroduces a raise."""
    try:
        report_event(action, params)
    except Exception:
        logger.warning("apps-runner: report_event raised for %r; container action unaffected", action, exc_info=True)


def _container(name: str):
    import docker.errors

    try:
        return _docker().containers.get(name)
    except docker.errors.NotFound:
        return None


# The upstream runtime image runs its entire entrypoint as a fixed non-root
# `app` user (uid/gid 1000) — it never runs as, or elevates to, root.
_CACHE_VOLUME_OWNER = "1000:1000"


#: The bridge hosted apps run on (`src.data_apps.spec.NETWORK`). Named here
#: rather than imported so the sidecar keeps no dependency on the app package,
#: and pinned by a test so the two cannot drift.
_INTERNAL_APP_NETWORK = "agnes-dataapps-internal"


_APP_ID_LABEL = "agnes.data-app"


def cache_volume_name(slug: str) -> str:
    return f"agnes-dataapp-cache-{slug}"


def _volume_owner(volume) -> str | None:
    return ((getattr(volume, "attrs", None) or {}).get("Labels") or {}).get(_APP_ID_LABEL)


def _remove_cache_volume(client, slug: str) -> bool:
    import docker.errors

    try:
        client.volumes.get(cache_volume_name(slug)).remove(force=True)
    except docker.errors.NotFound:
        return False
    return True


def _reusable_cache_volume(client, spec: dict):
    import docker.errors

    try:
        volume = client.volumes.get(spec["cache_volume"])
    except docker.errors.NotFound:
        return None, False
    owner = (spec.get("labels") or {}).get(_APP_ID_LABEL)
    return volume, owner is None or _volume_owner(volume) == owner


def _create_cache_volume(client, spec: dict) -> None:
    name = spec["cache_volume"]
    owner = (spec.get("labels") or {}).get(_APP_ID_LABEL)
    client.volumes.create(name, labels={_APP_ID_LABEL: owner} if owner else None)
    client.containers.run(
        spec["image"],
        entrypoint=["chown", "-R", _CACHE_VOLUME_OWNER, "/cache"],
        user="0:0",
        volumes={name: {"bind": "/cache", "mode": "rw"}},
        remove=True,
        **helper_memory_options("64m"),
    )


def _resolve_host_path(container_path: str) -> str:
    """Translate a path inside *this* apps-runner container to the path the
    Docker daemon must use as a bind-mount *source* for a new container.

    Docker resolves bind-mount sources against the daemon's host filesystem
    namespace, never the calling container's — but in production apps-runner
    is itself a container whose own ``/data`` is the named volume ``data``
    (see docker-compose.yml), so a path like ``/data/apps/<slug>`` computed
    inside this process is meaningless to the daemon as a bind source and
    silently resolves to an empty, unrelated directory.

    Finds *this* container (Docker sets the container hostname to its own
    id; ``HOSTNAME`` carries the same value) via the daemon, and walks its
    ``Mounts`` for the entry whose ``Destination`` is the longest prefix of
    ``container_path`` — that mount's ``Source`` is what the daemon
    understands (a named-volume mountpoint or a host directory, either
    way). Returns ``container_path`` unchanged when this process isn't
    itself a container the daemon knows about (bare host/dev/E2E process
    talking to the same daemon) — the historical, already-correct behavior
    for that case.
    """
    import docker.errors

    hostname = os.environ.get("HOSTNAME") or socket.gethostname()
    try:
        self_container = _docker().containers.get(hostname)
    except (docker.errors.NotFound, docker.errors.APIError):
        return container_path

    best_dest = ""
    best_source = ""
    for mount in self_container.attrs.get("Mounts", []) or []:
        dest = (mount.get("Destination") or "").rstrip("/")
        if not dest:
            continue
        if container_path == dest or container_path.startswith(dest + "/"):
            if len(dest) > len(best_dest):
                best_dest, best_source = dest, mount.get("Source") or ""

    if not best_dest:
        return container_path
    return best_source + container_path[len(best_dest) :]


def _docker_errors(fn):
    """Map Docker SDK / transport errors to structured HTTP responses.

    ``docker.errors.ImageNotFound`` -> 400 ``image_not_found`` (bad spec, the
    caller's fault). Anything else that means "couldn't talk to Docker" —
    ``docker.errors.APIError`` (covers ``NotFound`` races too),
    ``docker.errors.DockerException``, or a raw
    ``requests.exceptions.ConnectionError`` from the transport — becomes a
    502 ``docker_error: <message>``. ``HTTPException`` raised deliberately by
    the handler (401/400/404) passes through unchanged.

    Async handlers (the chat-sandbox attach stream) get an async wrapper so
    FastAPI still awaits them — a sync wrapper would return the coroutine
    object instead of running it.
    """
    import asyncio

    def _map(exc: Exception):
        import docker.errors
        import requests.exceptions

        if isinstance(exc, docker.errors.ImageNotFound):
            return HTTPException(status_code=400, detail="image_not_found")
        if isinstance(
            exc, (docker.errors.APIError, docker.errors.DockerException, requests.exceptions.ConnectionError)
        ):
            return HTTPException(status_code=502, detail=f"docker_error: {exc}")
        return None

    if asyncio.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def awrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except Exception as exc:
                mapped = _map(exc)
                if mapped is not None:
                    raise mapped from exc
                raise

        return awrapper

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            mapped = _map(exc)
            if mapped is not None:
                raise mapped from exc
            raise

    return wrapper


@app.post("/apps/{slug}/up")
@_docker_errors
def up(slug: str, payload: dict = Body(...), x_runner_token: str | None = Header(default=None)):
    """Start (or replace) the container for ``slug``.

    ``spec["ports"]`` is an optional Docker port-publish mapping (e.g.
    ``{"8888/tcp": 18888}``, the same shape `docker-py`'s
    ``containers.run(ports=...)`` accepts) — a test-only escape hatch so
    ``tests/test_data_apps_e2e_docker.py`` can reach the runtime container's
    nginx directly from the host without standing up the ingress proxy.
    Production specs (`src/data_apps/spec.py::build_container_spec`) never
    set this key; apps are reached exclusively through the ingress proxy.
    """
    _check_token(x_runner_token)
    spec, config_json = payload["spec"], payload["config_json"]
    prefix = os.environ.get("APPS_RUNNER_IMAGE_PREFIX", "")
    if not prefix or not str(spec["image"]).startswith(prefix + ":"):
        raise HTTPException(status_code=400, detail="image_not_allowed")
    cfg_dir = Path(spec["config_dir"])
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(json.dumps(config_json, indent=2))
    client = _docker()
    # Exact name only: Docker's `name` filter is a SUBSTRING match, so asking
    # for `agnes-apps` also matches `agnes-apps-internal` and the network the
    # app actually needs would never be created — every run then fails on an
    # unknown network. Same hazard the sandbox path hit (Devin Review on #1148).
    existing_nets = [
        n for n in client.networks.list(names=[spec["network"]]) if getattr(n, "name", n) == spec["network"]
    ]
    # NOT `spec["internal_network"]` alone. The spec comes from the control
    # plane, and during a rolling upgrade an older one sends neither the flag
    # nor the new network name -- taking the caller's word would let that spec
    # put an app back on a routable bridge. The name this runner knows is
    # isolated is the authority; the flag can only ask for MORE.
    internal = spec["network"] == _INTERNAL_APP_NETWORK or bool(spec.get("internal_network"))
    if not existing_nets:
        net_kwargs: dict = {"driver": "bridge"}
        if internal:
            # No route off the host. Creating it as a plain bridge would hand
            # the container open egress, which is the opposite of what the
            # spec asked for -- and compose is not always what creates it.
            net_kwargs["internal"] = True
        client.networks.create(spec["network"], **net_kwargs)
    elif internal:
        # The isolation has to hold for a network that already exists too: a
        # same-named non-internal bridge, pre-created by an operator or left
        # by an older version, would silently restore full egress. Fail
        # closed, the same way the sandbox path does.
        attrs = getattr(existing_nets[0], "attrs", None) or {}
        if not attrs.get("Internal"):
            raise HTTPException(status_code=400, detail="network_not_internal")
    cache_volume, reusable = _reusable_cache_volume(client, spec)
    if cache_volume is None:
        with admission(client, "64m"):
            _create_cache_volume(client, spec)
    with admission(client, spec["mem_limit"], replace_name=spec["name"]) as old:
        if old is not None:
            old.remove(force=True)
        if cache_volume is not None and not reusable:
            cache_volume.remove(force=True)
            _create_cache_volume(client, spec)
        client.containers.run(
            spec["image"],
            name=spec["name"],
            detach=True,
            labels=spec["labels"],
            network=spec["network"],
            environment=spec["env"],
            mem_limit=spec["mem_limit"],
            nano_cpus=int(float(spec["cpus"]) * 1e9),
            cap_drop=spec.get("cap_drop") or ["ALL"],
            security_opt=spec.get("security_opt") or ["no-new-privileges:true"],
            pids_limit=int(spec.get("pids_limit") or 512),
            healthcheck=spec.get("healthcheck") or None,
            read_only=bool(spec.get("read_only", False)),
            tmpfs=spec.get("tmpfs") or {},
            ports=spec.get("ports"),
            volumes={
                _resolve_host_path(str(cfg_dir)): {"bind": "/data", "mode": "rw"},
                spec["cache_volume"]: {"bind": "/home/app/.cache", "mode": "rw"},
            },
            restart_policy={"Name": "on-failure", "MaximumRetryCount": 3},
        )
    _safe_report("data_app.container_up", {"slug": slug})
    return {"status": "started"}


_SETTLED_STATES = frozenset({"exited", "created", "dead"})
_CLEAN_EXIT_CODES = frozenset({0, 143})


def _stopped_cleanly(container) -> bool:
    state = (getattr(container, "attrs", None) or {}).get("State") or {}
    return container.status == "exited" and not state.get("OOMKilled") and state.get("ExitCode") in _CLEAN_EXIT_CODES


@app.post("/apps/{slug}/stop")
@_docker_errors
def stop(slug: str, payload: dict = Body(...), x_runner_token: str | None = Header(default=None)):
    _check_token(x_runner_token)
    c = _container(f"agnes-dataapp-{slug}")
    if payload.get("mode") == "purge":
        if c is not None:
            c.remove(force=True)
        volume_removed = _remove_cache_volume(_docker(), slug)
        _safe_report(
            "data_app.container_stop",
            {"slug": slug, "mode": "purged", "cache_volume_removed": volume_removed},
        )
        return {"status": "purged"}
    if c is None:
        return {"status": "absent"}
    if payload.get("mode") == "pause" and not _stopped_cleanly(c):
        c.pause()
        _safe_report("data_app.container_stop", {"slug": slug, "mode": "pause"})
        return {"status": "paused"}
    c.remove(force=True)
    _safe_report("data_app.container_stop", {"slug": slug, "mode": "removed"})
    return {"status": "removed"}


@app.post("/apps/{slug}/resume")
@_docker_errors
def resume(slug: str, x_runner_token: str | None = Header(default=None)):
    _check_token(x_runner_token)
    c = _container(f"agnes-dataapp-{slug}")
    if c is None:
        raise HTTPException(status_code=404, detail="absent")
    if c.status == "running":
        return {"status": "running"}
    if c.status in _SETTLED_STATES:
        raise HTTPException(status_code=409, detail="not_paused")
    c.unpause()
    _safe_report("data_app.container_resume", {"slug": slug})
    return {"status": "running"}


#: The readiness check, as a container healthcheck runs it and as `_ready`
#: re-runs it inside a container that predates the healthcheck.
_READY_PROBE = [
    "python3",
    "-c",
    "import socket,sys;s=socket.create_connection(('127.0.0.1',8888),timeout=3);s.close()",
]


_SERVING_PROBE = [
    "python3",
    "-c",
    (
        "import http.client,sys;c=http.client.HTTPConnection('127.0.0.1',8888,timeout=3);"
        "c.request('HEAD','/');sys.exit(0 if c.getresponse().status<502 else 1)"
    ),
]


#: Ceiling on one readiness exec, comfortably under the 60s the caller
#: (`src.data_apps.runner_client`) waits and far under the Docker client's own.
_READY_PROBE_DEADLINE_S = 10


#: Readiness probes that may be in flight at once. A wedged daemon leaves its
#: thread blocked on a socket read that nothing can cancel, so this caps how
#: many such threads can ever exist.
_PROBE_POOL_WORKERS = 4
_probe_pool: concurrent.futures.ThreadPoolExecutor | None = None
_probe_pool_lock = threading.Lock()
#: Handed out before a submit, returned when the WORK ends -- not when the
#: caller stops waiting. Bounding the pool alone bounded threads and not the
#: queue: `submit` accepts regardless, so every poll during an outage appended
#: another pending exec, and on recovery that backlog ran first while fresh
#: probes waited behind it. With a slot per worker nothing ever queues; a poll
#: that finds none free is answered now, and "not ready" is the honest answer
#: when the daemon cannot be asked.
_probe_slots = threading.Semaphore(_PROBE_POOL_WORKERS)


def _probe_executor() -> concurrent.futures.ThreadPoolExecutor:
    global _probe_pool
    with _probe_pool_lock:
        if _probe_pool is None:
            _probe_pool = concurrent.futures.ThreadPoolExecutor(
                max_workers=_PROBE_POOL_WORKERS, thread_name_prefix="ready-probe"
            )
        return _probe_pool


def _exec_with_deadline(container, cmd, deadline_s: int):
    """``container.exec_run(cmd)`` that cannot outlive ``deadline_s``, and
    never queues behind a call that already gave up.

    docker-py offers no per-call timeout, so the call runs on a worker and the
    caller stops waiting. It must NOT be a `with ThreadPoolExecutor(...)`:
    leaving that block calls `shutdown(wait=True)`, which waits for the very
    call the deadline exists to stop waiting for.
    """
    if not _probe_slots.acquire(blocking=False):
        raise TimeoutError("no readiness probe slot free")

    def _work():
        try:
            return container.exec_run(cmd)
        finally:
            _probe_slots.release()

    try:
        future = _probe_executor().submit(_work)
    except BaseException:
        # `_work` never ran, so nothing will return the slot. Without this a
        # handful of failed submits -- a shut-down executor, a host that
        # cannot spawn the thread -- strand every slot permanently and no
        # container without a health block is ever reported ready again.
        _probe_slots.release()
        raise
    try:
        return future.result(timeout=deadline_s)
    except concurrent.futures.TimeoutError as exc:
        raise TimeoutError(f"readiness probe exceeded {deadline_s}s") from exc


def _ready(container) -> bool:
    """Is the app inside ``container`` actually serving?

    Read from the container's OWN healthcheck, through the Docker socket.
    This used to be a TCP connect to ``agnes-dataapp-<slug>:8888`` from here,
    which needed the runner to share a network with every app it starts --
    and sharing that network is what let a hosted app reach the one process
    holding the Docker socket. The probe moved inside the container so the
    runner could be taken off that network (TEAG-138).

    A container started before this change reports no ``Health`` block at all.
    Probe it by running the same check INSIDE it, over the socket — calling it
    ready just because it is running would flip ``deploying`` to ``running``
    while the app is still booting, and the waking page reloads the moment
    that happens.

    A probe that cannot run at all answers "not ready", not "ready". It is an
    unknown, and the two ways to resolve an unknown are not symmetric: a false
    "ready" sends people to an app that does not answer, while a false "not
    ready" leaves the row in ``deploying`` until ``reap-idle`` marks it
    ``error`` past ``_DEPLOY_STALE_TIMEOUT_S`` — visible, and recoverable by a
    redeploy. Prefer the failure someone can see.
    """
    attrs = getattr(container, "attrs", None) or {}
    health = (attrs.get("State") or {}).get("Health")
    if health:
        return health.get("Status") == "healthy"
    try:
        # The probe itself bounds the wait (`timeout=3` inside `_READY_PROBE`),
        # but `exec_run` has no transport timeout of its own: a wedged daemon
        # would hold this thread for the client's full `_DOCKER_TIMEOUT`
        # (600s by default) while the caller gave up after 60, and readiness
        # is polled per waking app. Bound the call itself.
        rc = _exec_with_deadline(container, _READY_PROBE, _READY_PROBE_DEADLINE_S)
        return int(getattr(rc, "exit_code", rc[0] if isinstance(rc, tuple) else 1)) == 0
    except Exception:  # noqa: BLE001 — status must not 500 because a probe misbehaved
        return False


def _serving(container) -> bool:
    try:
        rc = _exec_with_deadline(container, _SERVING_PROBE, _READY_PROBE_DEADLINE_S)
        return int(getattr(rc, "exit_code", rc[0] if isinstance(rc, tuple) else 1)) == 0
    except Exception:
        return False


@app.get("/apps/{slug}/status")
@_docker_errors
def status(slug: str, serving: bool = False, x_runner_token: str | None = Header(default=None)):
    """Container status contract — exactly one of:

    ``"running" | "paused" | "stopped" | "absent"``

    Any other Docker-reported state (``exited``, ``created``, ``restarting``,
    ``dead``, ...) for a container that still exists is folded into
    ``"stopped"``; ``ready`` is only ever true for ``"running"``. A
    ``"stopped"`` answer also carries ``stopped_cleanly``: Docker reports
    ``exited`` with exit code 0 or 143 (SIGTERM) and no OOM kill, the way a
    host or daemon restart leaves an app it shut down.
    """
    _check_token(x_runner_token)
    c = _container(f"agnes-dataapp-{slug}")
    if c is None:
        return {"container": "absent", "ready": False}
    if c.status == "paused":
        state = "paused"
    elif c.status == "running":
        state = "running"
    else:
        state = "stopped"
    result = {"container": state, "ready": _ready(c) if state == "running" else False}
    if state == "stopped":
        result["stopped_cleanly"] = _stopped_cleanly(c)
    if serving and state == "running":
        result["serving"] = _serving(c)
    return result


@app.get("/apps/{slug}/logs")
@_docker_errors
def logs(slug: str, tail: int = 200, x_runner_token: str | None = Header(default=None)):
    _check_token(x_runner_token)
    c = _container(f"agnes-dataapp-{slug}")
    if c is None:
        raise HTTPException(status_code=404, detail="absent")
    return {"logs": c.logs(tail=tail).decode("utf-8", errors="replace")}


def _cpu_percent(raw: dict, cpus: float) -> float | None:
    try:
        cpu = raw["cpu_stats"]
        previous = raw["precpu_stats"]
        cpu_delta = cpu["cpu_usage"]["total_usage"] - previous["cpu_usage"]["total_usage"]
        system_delta = cpu["system_cpu_usage"] - previous["system_cpu_usage"]
        online = cpu.get("online_cpus") or len(cpu["cpu_usage"].get("percpu_usage") or []) or 1
    except (KeyError, TypeError):
        return None
    if system_delta <= 0 or cpus <= 0:
        return None
    return round(max(0.0, cpu_delta / system_delta * online / cpus * 100.0), 1)


@app.get("/apps/{slug}/stats")
@_docker_errors
def stats(slug: str, x_runner_token: str | None = Header(default=None)):
    _check_token(x_runner_token)
    c = _container(f"agnes-dataapp-{slug}")
    if c is None:
        raise HTTPException(status_code=404, detail="absent")
    state = (c.attrs or {}).get("State") or {}
    host_config = (c.attrs or {}).get("HostConfig") or {}
    out = {
        "running": c.status == "running",
        "oom_killed": bool(state.get("OOMKilled")),
        "restart_count": int((c.attrs or {}).get("RestartCount") or 0),
        "exit_code": state.get("ExitCode"),
        "started_at": state.get("StartedAt"),
        "mem_used_pct": None,
        "cpu_used_pct": None,
        "mem_limit_bytes": int(host_config.get("Memory") or 0) or None,
        "cpus": round((host_config.get("NanoCpus") or 0) / 1e9, 3) or None,
    }
    if c.status != "running":
        return out
    raw = c.stats(stream=False)
    usage = (raw.get("memory_stats") or {}).get("usage")
    limit = (raw.get("memory_stats") or {}).get("limit")
    if usage and limit:
        cache = ((raw.get("memory_stats") or {}).get("stats") or {}).get("inactive_file", 0) or 0
        out["mem_used_pct"] = round(max(0, usage - cache) / limit * 100.0, 1)
    nano = host_config.get("NanoCpus") or 0
    out["cpu_used_pct"] = _cpu_percent(raw, nano / 1e9 if nano else 1.0)
    return out


_JOB_RUN_LABEL = "agnes.data-app-job-run"
_JOB_PARAMS_MAX_BYTES = 64 * 1024
_JOB_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,38}[a-z0-9]")
_JOB_RUN_ID = re.compile(r"[0-9a-f]{32}")
_JOB_MAX_ENTRYPOINT_PARTS = 16
_JOB_MAX_ENTRYPOINT_CHARS = 65536
_JOB_MAX_PIDS = 32768
_JOB_MAX_CPUS = 64.0
_JOB_LOG_DEFAULT_BYTES = 65536
_JOB_LOG_MAX_BYTES = 1048576
_JOB_LOG_TAIL_LINES = 5000
_JOB_STOP_TIMEOUT_S = 10


def _job_fields(container) -> dict:
    labels = getattr(container, "labels", None) or {}
    run_id = labels.get(_JOB_RUN_LABEL)
    if not run_id:
        return {"kind": "web"}
    return {"kind": "job", "slug": labels.get("agnes.data-app-slug"), "run_id": run_id}


@app.get("/apps")
@_docker_errors
def list_apps(x_runner_token: str | None = Header(default=None)):
    _check_token(x_runner_token)
    rows = [
        {"name": c.name, "status": c.status, **_job_fields(c)}
        for c in _docker().containers.list(all=True)
        if c.name.startswith("agnes-dataapp-")
    ]
    return {"apps": rows}


def _job_name(slug: str, run_id: str) -> str:
    if not _JOB_SLUG.fullmatch(slug or "") or not _JOB_RUN_ID.fullmatch(run_id or ""):
        raise HTTPException(status_code=400, detail="bad_job_id")
    return f"agnes-dataapp-{slug}_job-{run_id}"


def _job_config_dir(raw: object, run_id: str) -> Path:
    path = str(raw or "")
    parts = PurePosixPath(path).parts
    if not path.startswith("/") or ".." in parts or len(parts) < 3 or parts[-1] != run_id:
        raise HTTPException(status_code=400, detail="bad_job_config_dir")
    return Path(path)


def _job_entrypoint(raw: object) -> list[str]:
    if (
        not isinstance(raw, list)
        or not 1 <= len(raw) <= _JOB_MAX_ENTRYPOINT_PARTS
        or not all(isinstance(part, str) for part in raw)
        or sum(len(part) for part in raw) > _JOB_MAX_ENTRYPOINT_CHARS
    ):
        raise HTTPException(status_code=400, detail="bad_job_entrypoint")
    return list(raw)


def _job_strings(raw: object, detail: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items()):
        raise HTTPException(status_code=400, detail=detail)
    return dict(raw)


def _job_params_json(raw: object) -> str:
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > _JOB_PARAMS_MAX_BYTES:
        raise HTTPException(status_code=400, detail="bad_job_params")
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="bad_job_params") from None
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="bad_job_params")
    return raw


def _job_resources(spec: dict) -> tuple[str, int, int]:
    try:
        memory_bytes(spec.get("mem_limit"))
        cpus = float(spec.get("cpus") or 1.0)
        pids = int(spec.get("pids_limit") or 512)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="bad_job_resources") from exc
    if not 0 < cpus <= _JOB_MAX_CPUS or not 0 < pids <= _JOB_MAX_PIDS:
        raise HTTPException(status_code=400, detail="bad_job_resources")
    return str(spec["mem_limit"]), int(cpus * 1e9), pids


def _job_network(client) -> str:
    nets = [
        n for n in client.networks.list(names=[_INTERNAL_APP_NETWORK]) if getattr(n, "name", n) == _INTERNAL_APP_NETWORK
    ]
    if not nets:
        client.networks.create(_INTERNAL_APP_NETWORK, driver="bridge", internal=True)
    elif not (getattr(nets[0], "attrs", None) or {}).get("Internal"):
        raise HTTPException(status_code=400, detail="network_not_internal")
    return _INTERNAL_APP_NETWORK


@app.post("/apps/{slug}/jobs/{run_id}/up")
@_docker_errors
def job_up(slug: str, run_id: str, payload: dict = Body(...), x_runner_token: str | None = Header(default=None)):
    _check_token(x_runner_token)
    name = _job_name(slug, run_id)
    spec, config_json = payload["spec"], payload["config_json"]
    params_json = _job_params_json(payload.get("params_json", "{}"))
    prefix = os.environ.get("APPS_RUNNER_IMAGE_PREFIX", "")
    image = str(spec.get("image") or "")
    if not prefix or not image.startswith(prefix + ":"):
        raise HTTPException(status_code=400, detail="image_not_allowed")
    entrypoint = _job_entrypoint(spec.get("entrypoint"))
    environment = _job_strings(spec.get("env"), "bad_job_environment")
    labels = _job_strings(spec.get("labels"), "bad_job_labels")
    tmpfs = _job_strings(spec.get("tmpfs"), "bad_job_tmpfs")
    mem_limit, nano_cpus, pids_limit = _job_resources(spec)
    cfg_dir = _job_config_dir(spec.get("config_dir"), run_id)
    cache_volume = f"agnes-dataapp-cache-{slug}"
    labels.update({"agnes.data-app-slug": slug, _JOB_RUN_LABEL: run_id})
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(json.dumps(config_json, indent=2))
    (cfg_dir / "params.json").write_text(params_json)
    client = _docker()
    network = _job_network(client)
    volume_spec = {"cache_volume": cache_volume, "image": image, "labels": labels}
    volume, reusable = _reusable_cache_volume(client, volume_spec)
    if volume is not None and not reusable:
        raise HTTPException(status_code=409, detail="cache_volume_foreign")
    if volume is None:
        with admission(client, "64m"):
            _create_cache_volume(client, volume_spec)
    with admission(client, mem_limit, replace_name=name) as old:
        if old is not None:
            old.remove(force=True)
        client.containers.run(
            image,
            name=name,
            detach=True,
            init=True,
            entrypoint=entrypoint,
            labels=labels,
            network=network,
            environment=environment,
            mem_limit=mem_limit,
            nano_cpus=nano_cpus,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            pids_limit=pids_limit,
            read_only=bool(spec.get("read_only", False)),
            tmpfs=tmpfs,
            volumes={
                _resolve_host_path(str(cfg_dir)): {"bind": "/data", "mode": "ro"},
                cache_volume: {"bind": "/home/app/.cache", "mode": "rw"},
            },
            restart_policy={"Name": "no"},
            healthcheck={"test": ["NONE"]},
        )
    return {"status": "started", "name": name}


@app.get("/apps/{slug}/jobs/{run_id}/status")
@_docker_errors
def job_status(slug: str, run_id: str, x_runner_token: str | None = Header(default=None)):
    _check_token(x_runner_token)
    c = _container(_job_name(slug, run_id))
    if c is None:
        return {"container": "absent", "exit_code": None, "oom_killed": False}
    state = (getattr(c, "attrs", None) or {}).get("State") or {}
    status = str(state.get("Status") or c.status or "")
    if status in ("running", "paused", "restarting", "removing"):
        return {"container": "running", "exit_code": None, "oom_killed": False}
    code = state.get("ExitCode") if status in ("exited", "dead") else None
    return {
        "container": "exited",
        "exit_code": int(code) if code is not None else None,
        "oom_killed": bool(state.get("OOMKilled")),
    }


@app.get("/apps/{slug}/jobs/{run_id}/logs")
@_docker_errors
def job_logs(
    slug: str,
    run_id: str,
    tail_bytes: int = _JOB_LOG_DEFAULT_BYTES,
    x_runner_token: str | None = Header(default=None),
):
    _check_token(x_runner_token)
    c = _container(_job_name(slug, run_id))
    if c is None:
        raise HTTPException(status_code=404, detail="absent")
    limit = max(1024, min(int(tail_bytes), _JOB_LOG_MAX_BYTES))
    kept = bytearray()
    for chunk in c.logs(stdout=True, stderr=True, stream=True, follow=False, tail=_JOB_LOG_TAIL_LINES):
        kept += chunk
        if len(kept) > 2 * limit:
            del kept[: len(kept) - limit]
    return {"logs": bytes(kept[-limit:]).decode("utf-8", errors="replace")}


@app.post("/apps/{slug}/jobs/{run_id}/stop")
@_docker_errors
def job_stop(slug: str, run_id: str, x_runner_token: str | None = Header(default=None)):
    _check_token(x_runner_token)
    c = _container(_job_name(slug, run_id))
    if c is None:
        return {"status": "absent"}
    c.stop(timeout=_JOB_STOP_TIMEOUT_S)
    return {"status": "stopped"}


@app.post("/apps/{slug}/jobs/{run_id}/rm")
@_docker_errors
def job_rm(
    slug: str,
    run_id: str,
    payload: dict | None = Body(default=None),
    x_runner_token: str | None = Header(default=None),
):
    _check_token(x_runner_token)
    name = _job_name(slug, run_id)
    raw_dir = (payload or {}).get("config_dir")
    cfg_dir = _job_config_dir(raw_dir, run_id) if raw_dir else None
    c = _container(name)
    if c is not None:
        c.remove(force=True)
    if cfg_dir is not None:
        shutil.rmtree(cfg_dir, ignore_errors=True)
    return {"status": "removed" if c is not None else "absent"}


# The chat-sandbox half of the socket API (`/sandboxes/*`, used by the chat
# gateway's DockerSandboxProvider). Imported at the bottom, after the helpers
# above exist: sandbox_api reaches back into this module lazily for
# `_docker`/`_check_token`/`_container`/`_resolve_host_path` so both halves
# share one Docker seam (and one monkeypatch point in tests).
from services.apps_runner.sandbox_api import router as _sandbox_router

app.include_router(_sandbox_router)

from services.apps_runner.render_api import router as _render_router

app.include_router(_render_router)

from services.apps_runner.preview_api import router as _preview_router

app.include_router(_preview_router)

# The E2B-wire-compatible gateway the kai-agent turn engine's `keboola` sandbox
# backend talks to (`/e2b/*`): the engine's e2b SDK creates, connects to and
# drives sandboxes that are plain Docker containers of the sandbox image on
# this host. Mounted as a sub-application because its control plane also lives
# under `/sandboxes` and its data plane is a catch-all; the engine is pointed
# at `http://apps-runner:8600/e2b`. Auth is its own (`X-API-KEY`, the shared
# gateway key), not `X-Runner-Token`. See kai_sandbox_gateway.py.
from services.apps_runner.kai_sandbox_gateway import gateway_app as _kai_gateway_app

app.mount("/e2b", _kai_gateway_app)
