"""apps-runner: the render (`/renders/*`) half of the Docker socket API.

Runs one headless-browser render per call in disposable containers of this
sidecar's own image, the Agnes image, which carries Chromium and Playwright.
Same posture as `/sandboxes/*`: token-gated with ``X-Runner-Token``, no policy
beyond the confinement below; the Agnes app decides what to render, with which
egress allowlist and limits.

Per job: an ``internal: true`` network that only this job uses, an egress
proxy container (``services.egress_proxy``) attached to that network and to
Docker's default ``bridge``, and the browser container on the job network
alone. The browser has no route out except the proxy, which applies the job's
host and port allowlist with metadata endpoints always denied. All three are
removed when the call returns; each carries a hard lifetime of its own, and a
reconciliation loop removes what a crashed sidecar left behind.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import re
import socket
import threading
import time
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, Header, HTTPException

from services.apps_runner.sandbox_api import _docker_errors

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/renders", tags=["renders"])

RENDER_LABEL = "agnes.render"
JOB_LABEL = "agnes.render-job"
DRIVER = "/app/services/render/render_driver.py"
_JOB_RE = re.compile(r"^[a-f0-9]{32}$")
_HOST_RE = re.compile(r"^(\*|\*\.[a-z0-9.-]{1,253}|[a-z0-9.:\[\]-]{1,253})$")
_MAX_TARGETS = 3
_MAX_OUTPUT_BYTES = 48 * 1024 * 1024
_MAX_CAPACITY = 16
_GRACE_SECONDS = 60
_HARD_LIFETIME_SECONDS = 300
_PROXY_SLACK_SECONDS = 60
_BROWSER_SLACK_SECONDS = 15
_RECONCILE_EVERY_SECONDS = 60
_PROXY_MEM = "128m"
_active: set[str] = set()
_active_lock = threading.Lock()


def _client(x_runner_token: str | None):
    from services.apps_runner import api

    api._check_token(x_runner_token)
    return api._docker()


def _own_image(client) -> str:
    import docker.errors

    hostname = os.environ.get("HOSTNAME") or socket.gethostname()
    try:
        return str(client.containers.get(hostname).image.id)
    except (docker.errors.NotFound, docker.errors.APIError) as exc:
        raise HTTPException(status_code=503, detail="render_image_unknown") from exc


def _age_seconds(attrs: dict[str, Any], now: float) -> float:
    created = str((attrs or {}).get("Created") or "")
    if not created:
        return 0.0
    try:
        stamp = datetime.fromisoformat(created[:26].rstrip("Z") + "+00:00").timestamp()
    except ValueError:
        return 0.0
    return now - stamp


def reconcile(client) -> int:
    """Remove render containers and networks no live job of this process owns.

    A job of this process is never touched; anything else goes once it is past
    the grace period (so a job another request is starting right now keeps its
    network), and everything goes past the hard lifetime."""
    now = time.time()
    with _active_lock:
        active = set(_active)
    removed = 0
    for container in client.containers.list(all=True, filters={"label": f"{RENDER_LABEL}=1"}, ignore_removed=True):
        with contextlib.suppress(Exception):
            job = str((container.labels or {}).get(JOB_LABEL) or "")
            age = _age_seconds(container.attrs, now)
            if (job not in active and age > _GRACE_SECONDS) or age > _HARD_LIFETIME_SECONDS:
                container.remove(force=True)
                removed += 1
    for network in client.networks.list(filters={"label": f"{RENDER_LABEL}=1"}):
        with contextlib.suppress(Exception):
            network.reload()
            attrs = network.attrs or {}
            job = str((attrs.get("Labels") or {}).get(JOB_LABEL) or "")
            age = _age_seconds(attrs, now)
            if (job not in active and age > _GRACE_SECONDS) or age > _HARD_LIFETIME_SECONDS:
                for attached in list((attrs.get("Containers") or {}).keys()):
                    with contextlib.suppress(Exception):
                        network.disconnect(attached, force=True)
                network.remove()
                removed += 1
    return removed


async def reconcile_loop() -> None:
    from services.apps_runner import api

    while True:
        try:
            await asyncio.to_thread(reconcile, api._docker())
        except Exception:  # noqa: BLE001
            logger.debug("render reconcile pass failed", exc_info=True)
        await asyncio.sleep(_RECONCILE_EVERY_SECONDS)


def _bounded(payload: dict, key: str, low: float, high: float, default: float) -> float:
    try:
        value = float(payload.get(key, default))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="bad_render_limits") from None
    if not low <= value <= high:
        raise HTTPException(status_code=400, detail="bad_render_limits")
    return value


def _validate(payload: dict) -> dict[str, Any]:
    job = str(payload.get("job_id") or "")
    if not _JOB_RE.match(job):
        raise HTTPException(status_code=400, detail="bad_render_job")
    targets = payload.get("targets")
    if not isinstance(targets, list) or not 1 <= len(targets) <= _MAX_TARGETS:
        raise HTTPException(status_code=400, detail="bad_render_targets")
    clean_targets = []
    for target in targets:
        if not isinstance(target, dict):
            raise HTTPException(status_code=400, detail="bad_render_targets")
        url = str(target.get("url") or "")
        if not url.startswith(("http://", "https://")) or len(url) > 4096:
            raise HTTPException(status_code=400, detail="bad_render_targets")
        width, height = int(target.get("width") or 0), int(target.get("height") or 0)
        if not (240 <= width <= 3840 and 240 <= height <= 2400):
            raise HTTPException(status_code=400, detail="bad_render_targets")
        clean_targets.append(
            {"label": str(target.get("label") or "")[:32], "width": width, "height": height, "url": url}
        )
    hosts = payload.get("allow_hosts")
    if not isinstance(hosts, list) or not hosts or len(hosts) > 200:
        raise HTTPException(status_code=400, detail="bad_render_allowlist")
    clean_hosts = [str(h).strip().lower() for h in hosts]
    if any(not _HOST_RE.match(h) for h in clean_hosts):
        raise HTTPException(status_code=400, detail="bad_render_allowlist")
    ports = payload.get("allow_ports")
    if ports is not None and (
        not isinstance(ports, list) or not ports or any(not isinstance(p, int) or not 0 < p < 65536 for p in ports)
    ):
        raise HTTPException(status_code=400, detail="bad_render_allowlist")
    timeout_s = int(payload.get("timeout_s") or 0)
    if not 5 <= timeout_s <= 150:
        raise HTTPException(status_code=400, detail="bad_render_timeout")
    capacity = int(payload.get("capacity") or 0)
    if not 1 <= capacity <= _MAX_CAPACITY:
        raise HTTPException(status_code=400, detail="bad_render_capacity")
    raw_limits = payload.get("limits")
    limits: dict[str, Any] = raw_limits if isinstance(raw_limits, dict) else {}
    wait_ms = max(0, min(30_000, int(payload.get("wait_ms") or 0)))
    scheme = str(payload.get("color_scheme") or "light")
    return {
        "job": job,
        "hosts": clean_hosts,
        "ports": ports,
        "block_private": bool(payload.get("block_private", True)),
        "timeout_s": timeout_s,
        "capacity": capacity,
        "memory_mb": int(_bounded(limits, "memory_mb", 256, 8192, 1024)),
        "cpus": _bounded(limits, "cpus", 0.25, 8, 1.0),
        "pids": int(_bounded(limits, "pids", 64, 4096, 512)),
        "tmp_mb": int(_bounded(limits, "tmp_mb", 64, 4096, 256)),
        "spec": {
            "proxy": "http://render-proxy:3128",
            "targets": clean_targets,
            "wait_ms": wait_ms,
            "color_scheme": scheme if scheme in ("light", "dark") else "light",
            "full_page": bool(payload.get("full_page")),
            "deadline_s": max(1, timeout_s - 5),
        },
    }


def _parse_output(raw: bytes) -> dict[str, Any]:
    for line in reversed(raw.decode("utf-8", errors="replace").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            with contextlib.suppress(ValueError):
                parsed = json.loads(line)
                if isinstance(parsed, dict):
                    return parsed
    return {"ok": False, "error": "browser_no_output"}


def _claim(job: str, capacity: int) -> None:
    with _active_lock:
        if job in _active:
            raise HTTPException(status_code=409, detail="render_job_running")
        if len(_active) >= capacity:
            raise HTTPException(status_code=503, detail="render_runner_busy")
        _active.add(job)


def _release(job: str) -> None:
    with _active_lock:
        _active.discard(job)


@router.post("/run")
@_docker_errors
def render_run(payload: dict = Body(...), x_runner_token: str | None = Header(default=None)):
    client = _client(x_runner_token)
    job = _validate(payload or {})
    _claim(job["job"], job["capacity"])
    labels = {RENDER_LABEL: "1", JOB_LABEL: job["job"]}
    network = proxy = browser = None
    try:
        image = _own_image(client)
        network = client.networks.create(
            f"agnes-render-{job['job']}", driver="bridge", internal=True, labels=labels, check_duplicate=True
        )
        proxy_env = {
            "EGRESS_ALLOW_HOSTS": ",".join(job["hosts"]),
            "EGRESS_LISTEN": "0.0.0.0:3128",
            "EGRESS_BLOCK_PRIVATE": "1" if job["block_private"] else "0",
        }
        if job["ports"] is not None:
            proxy_env["EGRESS_ALLOW_PORTS"] = ",".join(str(p) for p in job["ports"])
        proxy = client.containers.create(
            image,
            entrypoint=[
                "timeout",
                "-s",
                "KILL",
                str(job["timeout_s"] + _PROXY_SLACK_SECONDS),
                "python",
                "-m",
                "services.egress_proxy",
            ],
            command=[],
            name=f"agnes-render-{job['job']}-proxy",
            environment=proxy_env,
            network="bridge",
            labels=labels,
            healthcheck={"test": ["NONE"]},
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            read_only=True,
            mem_limit=_PROXY_MEM,
            nano_cpus=int(0.25 * 1e9),
            pids_limit=64,
            log_config={"type": "none"},
        )
        network.connect(proxy, aliases=["render-proxy"])
        proxy.start()
        spec = base64.urlsafe_b64encode(json.dumps(job["spec"]).encode()).decode()
        browser = client.containers.create(
            image,
            entrypoint=[
                "timeout",
                "-s",
                "KILL",
                str(job["timeout_s"] + _BROWSER_SLACK_SECONDS),
                "python3",
                "-I",
                DRIVER,
            ],
            command=[spec],
            name=f"agnes-render-{job['job']}",
            network=network.name,
            labels=labels,
            healthcheck={"test": ["NONE"]},
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            read_only=True,
            tmpfs={"/tmp": f"rw,size={job['tmp_mb']}m"},
            shm_size="256m",
            mem_limit=f"{job['memory_mb']}m",
            nano_cpus=int(job["cpus"] * 1e9),
            pids_limit=job["pids"],
            environment={"HOME": "/tmp"},
        )
        started = time.monotonic()
        browser.start()
        try:
            browser.wait(timeout=job["timeout_s"])
        except Exception:  # noqa: BLE001
            with contextlib.suppress(Exception):
                browser.kill()
            return {"ok": False, "error": "timeout", "elapsed_s": round(time.monotonic() - started, 1)}
        raw = browser.logs(stdout=True, stderr=False)
        if len(raw) > _MAX_OUTPUT_BYTES:
            return {"ok": False, "error": "browser_output_too_large"}
        result = _parse_output(raw)
        result["elapsed_s"] = round(time.monotonic() - started, 1)
        return result
    finally:
        for container in (browser, proxy):
            if container is not None:
                with contextlib.suppress(Exception):
                    container.remove(force=True)
        if network is not None:
            with contextlib.suppress(Exception):
                network.remove()
        _release(job["job"])
