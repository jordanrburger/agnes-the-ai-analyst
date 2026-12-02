from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Header, HTTPException

from services.apps_runner.render_api import (
    _HOST_RE,
    DRIVER,
    _bounded,
    _client,
    _own_image,
    _parse_output,
)
from services.apps_runner.preview_cookies import BadCookies, validate_cookies
from services.apps_runner.sandbox_api import _docker_errors

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/previews", tags=["previews"])

PREVIEW_LABEL = "agnes.preview"
GENERATION_LABEL = "agnes.preview-generation"
PROXY_ALIAS = "preview-proxy"
_PROXY_MEM = "128m"
_EXEC_SLACK_SECONDS = 10
_RECONCILE_EVERY_SECONDS = 60
_MAX_OUTPUT_BYTES = 48 * 1024 * 1024
_VIEWPORT = {"label": "desktop", "width": 1024, "height": 768}
_EXIT_TIMEOUT = 137

_shot_lock = threading.Lock()
_state_lock = threading.Lock()
_session: dict[str, Any] | None = None
_used = threading.Event()
_generation = 0


def _validate(payload: dict) -> dict[str, Any]:
    url = str(payload.get("url") or "")
    if not url.startswith(("http://", "https://")) or len(url) > 4096:
        raise HTTPException(status_code=400, detail="bad_preview_target")
    hosts = payload.get("allow_hosts")
    if not isinstance(hosts, list) or not hosts or len(hosts) > 20:
        raise HTTPException(status_code=400, detail="bad_preview_allowlist")
    clean_hosts = sorted({str(h).strip().lower() for h in hosts})
    if any(not _HOST_RE.match(h) or h == "*" for h in clean_hosts):
        raise HTTPException(status_code=400, detail="bad_preview_allowlist")
    ports = payload.get("allow_ports")
    if ports is not None and (
        not isinstance(ports, list) or not ports or any(not isinstance(p, int) or not 0 < p < 65536 for p in ports)
    ):
        raise HTTPException(status_code=400, detail="bad_preview_allowlist")
    timeout_s = int(_bounded(payload, "timeout_s", 10, 120, 45))
    try:
        target = urlsplit(url)
        cookies = validate_cookies(
            payload.get("cookies"), scheme=target.scheme, host=(target.hostname or "").rstrip(".").lower()
        )
    except (BadCookies, ValueError):
        raise HTTPException(status_code=400, detail="bad_preview_cookies") from None
    ready_marker = payload.get("ready_marker", False)
    if not isinstance(ready_marker, bool):
        raise HTTPException(status_code=400, detail="bad_preview_marker")
    raw_limits = payload.get("limits")
    limits: dict[str, Any] = raw_limits if isinstance(raw_limits, dict) else {}
    return {
        "url": url,
        "hosts": clean_hosts,
        "ports": sorted(ports) if ports is not None else None,
        "block_private": bool(payload.get("block_private", True)),
        "timeout_s": timeout_s,
        "cookies": cookies,
        "ready_marker": ready_marker,
        "wait_ms": int(_bounded(payload, "wait_ms", 0, 30_000, 15_000)),
        "recycle_after_renders": int(_bounded(payload, "recycle_after_renders", 1, 10_000, 200)),
        "recycle_after_s": int(_bounded(payload, "recycle_after_minutes", 1, 24 * 60, 60)) * 60,
        "memory_mb": int(_bounded(limits, "memory_mb", 256, 8192, 1024)),
        "cpus": _bounded(limits, "cpus", 0.25, 8, 1.0),
        "pids": int(_bounded(limits, "pids", 64, 4096, 512)),
        "tmp_mb": int(_bounded(limits, "tmp_mb", 64, 4096, 256)),
    }


def _shape(job: dict[str, Any]) -> tuple:
    return (
        tuple(job["hosts"]),
        tuple(job["ports"] or ()),
        job["block_private"],
        job["memory_mb"],
        job["cpus"],
        job["pids"],
        job["tmp_mb"],
    )


def _remove_labelled(client, keep_generation: str | None) -> int:
    removed = 0
    for container in client.containers.list(all=True, filters={"label": f"{PREVIEW_LABEL}=1"}, ignore_removed=True):
        with contextlib.suppress(Exception):
            if keep_generation is not None and (container.labels or {}).get(GENERATION_LABEL) == keep_generation:
                continue
            container.remove(force=True)
            removed += 1
    for network in client.networks.list(filters={"label": f"{PREVIEW_LABEL}=1"}):
        with contextlib.suppress(Exception):
            network.reload()
            attrs = network.attrs or {}
            if keep_generation is not None and (attrs.get("Labels") or {}).get(GENERATION_LABEL) == keep_generation:
                continue
            for attached in list((attrs.get("Containers") or {}).keys()):
                with contextlib.suppress(Exception):
                    network.disconnect(attached, force=True)
            network.remove()
            removed += 1
    return removed


def _drop_session(client, reason: str) -> dict[str, Any] | None:
    global _session
    with _state_lock:
        session, _session = _session, None
    if session is None:
        return None
    for container in (session.get("browser"), session.get("proxy")):
        if container is not None:
            with contextlib.suppress(Exception):
                container.remove(force=True)
    network = session.get("network")
    if network is not None:
        with contextlib.suppress(Exception):
            network.remove()
    logger.info(
        "preview container recycled",
        extra={"generation": session["generation"], "renders": session["renders"], "reason": reason},
    )
    return session


def _start_session(client, job: dict[str, Any]) -> dict[str, Any]:
    global _session, _generation
    with _state_lock:
        _generation += 1
        generation = _generation
    labels = {PREVIEW_LABEL: "1", GENERATION_LABEL: str(generation)}
    name = f"agnes-preview-{generation}-{int(time.time())}"
    session: dict[str, Any] = {
        "generation": generation,
        "started": time.monotonic(),
        "renders": 0,
        "shape": _shape(job),
        "max_renders": job["recycle_after_renders"],
        "max_age_s": job["recycle_after_s"],
        "network": None,
        "proxy": None,
        "browser": None,
    }
    with _state_lock:
        _session = session
    try:
        image = _own_image(client)
        session["network"] = client.networks.create(
            name, driver="bridge", internal=True, labels=labels, check_duplicate=True
        )
        proxy_env = {
            "EGRESS_ALLOW_HOSTS": ",".join(job["hosts"]),
            "EGRESS_LISTEN": "0.0.0.0:3128",
            "EGRESS_BLOCK_PRIVATE": "1" if job["block_private"] else "0",
        }
        if job["ports"] is not None:
            proxy_env["EGRESS_ALLOW_PORTS"] = ",".join(str(p) for p in job["ports"])
        session["proxy"] = client.containers.create(
            image,
            entrypoint=["python", "-m", "services.egress_proxy"],
            command=[],
            name=f"{name}-proxy",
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
        session["network"].connect(session["proxy"], aliases=[PROXY_ALIAS])
        session["proxy"].start()
        session["browser"] = client.containers.create(
            image,
            entrypoint=["sleep", "infinity"],
            command=[],
            name=name,
            network=session["network"].name,
            labels=labels,
            init=True,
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
            log_config={"type": "none"},
        )
        session["browser"].start()
    except Exception:
        _drop_session(client, "start_failed")
        raise
    return session


def _recycle_reason(session: dict[str, Any], job: dict[str, Any]) -> str | None:
    if session["shape"] != _shape(job):
        return "config"
    if session["renders"] >= job["recycle_after_renders"]:
        return "renders"
    if time.monotonic() - session["started"] >= job["recycle_after_s"]:
        return "age"
    return None


def _problem(result: dict[str, Any]) -> str | None:
    if not result.get("ok"):
        return str(result.get("error") or "browser_failed")
    items = result.get("results")
    item = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else None
    if item is None:
        return "browser_no_output"
    status = item.get("http_status")
    if item.get("timed_out") or item.get("skipped"):
        return "timeout"
    if not item.get("ready"):
        return "not_ready"
    if isinstance(status, int) and status >= 400:
        return "http_status"
    if not item.get("png_b64"):
        return "no_screenshot"
    return None


def _exec_shot(session: dict[str, Any], job: dict[str, Any]) -> dict[str, Any]:
    spec = {
        "proxy": f"http://{PROXY_ALIAS}:3128",
        "targets": [{**_VIEWPORT, "url": job["url"]}],
        "wait_ms": job["wait_ms"],
        "color_scheme": "light",
        "full_page": False,
        "deadline_s": max(5, job["timeout_s"] - 5),
        "cookies": job["cookies"],
        "ready_marker": job["ready_marker"],
    }
    encoded = base64.urlsafe_b64encode(json.dumps(spec).encode()).decode()
    command = ["timeout", "-s", "KILL", str(job["timeout_s"]), "python3", "-I", DRIVER, encoded]
    started = time.monotonic()
    exit_code, output = session["browser"].exec_run(command, stdout=True, stderr=False, demux=True)
    elapsed = round(time.monotonic() - started, 1)
    stdout = (output[0] if isinstance(output, tuple) else output) or b""
    if exit_code == _EXIT_TIMEOUT:
        return {"ok": False, "error": "timeout", "elapsed_s": elapsed}
    if len(stdout) > _MAX_OUTPUT_BYTES:
        return {"ok": False, "error": "browser_output_too_large", "elapsed_s": elapsed}
    result = _parse_output(stdout)
    result["elapsed_s"] = elapsed
    return result


def _reconcile_once(client) -> int | None:
    if not _shot_lock.acquire(blocking=False):
        return None
    try:
        with _state_lock:
            session = _session
        if session is not None and time.monotonic() - session["started"] >= session["max_age_s"]:
            _drop_session(client, "age")
            session = None
        keep = str(session["generation"]) if session is not None else None
        return _remove_labelled(client, keep)
    finally:
        _shot_lock.release()


async def reconcile_loop() -> None:
    from services.apps_runner import api

    while True:
        if _used.is_set():
            try:
                await asyncio.to_thread(_reconcile_once, api._docker())
            except Exception:  # noqa: BLE001
                logger.debug("preview reconcile pass failed", exc_info=True)
        await asyncio.sleep(_RECONCILE_EVERY_SECONDS)


def _first_use(client) -> None:
    if _used.is_set():
        return
    _used.set()
    with _state_lock:
        session = _session
    try:
        _remove_labelled(client, str(session["generation"]) if session is not None else None)
    except Exception:  # noqa: BLE001
        logger.debug("preview reconcile on first use failed", exc_info=True)


@router.post("/shot")
@_docker_errors
def preview_shot(payload: dict = Body(...), x_runner_token: str | None = Header(default=None)):
    client = _client(x_runner_token)
    job = _validate(payload or {})
    if not _shot_lock.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="preview_busy")
    try:
        _first_use(client)
        with _state_lock:
            session = _session
        recycled: list[str] = []
        if session is not None:
            reason = _recycle_reason(session, job)
            if reason is not None:
                _drop_session(client, reason)
                recycled.append(reason)
                session = None
        if session is None:
            session = _start_session(client, job)
        session["renders"] += 1
        try:
            result = _exec_shot(session, job)
        except Exception:  # noqa: BLE001
            logger.warning("preview render failed to run", exc_info=True)
            result = {"ok": False, "error": "browser_crashed"}
        problem = _problem(result)
        result["generation"] = session["generation"]
        result["accepted"] = {"cookies": len(job["cookies"]), "ready_marker": job["ready_marker"]}
        if problem is not None:
            _drop_session(client, problem)
            recycled.append(problem)
        result["recycled"] = recycled
        return result
    finally:
        _shot_lock.release()


@router.post("/recycle")
@_docker_errors
def preview_recycle(payload: dict = Body(default={}), x_runner_token: str | None = Header(default=None)):
    client = _client(x_runner_token)
    reason = str((payload or {}).get("reason") or "requested")[:32]
    with _shot_lock:
        _first_use(client)
        dropped = _drop_session(client, reason)
    return {"recycled": dropped is not None, "generation": dropped["generation"] if dropped else None}


@router.get("/status")
def preview_status(x_runner_token: str | None = Header(default=None)):
    from services.apps_runner import api

    api._check_token(x_runner_token)
    with _state_lock:
        session = _session
    if session is None:
        return {"running": False, "generation": None, "renders": 0}
    return {"running": True, "generation": session["generation"], "renders": session["renders"]}
