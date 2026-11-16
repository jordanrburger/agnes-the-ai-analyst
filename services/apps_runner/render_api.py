"""apps-runner: the render (`/renders/*`) half of the Docker socket API.

Runs one headless-browser render per call in disposable containers and builds
the browser image from the context this sidecar's own image carries
(``services/render/image``). Same posture as `/sandboxes/*`: token-gated with
``X-Runner-Token``, no policy beyond the confinement below; the Agnes app
decides what to render and with which egress allowlist.

Per job: an ``internal: true`` network that only this job uses, an egress
proxy container (this sidecar's own image, ``services.egress_proxy``) attached
to that network and to Docker's default ``bridge``, and the browser container
on the job network alone. The browser has no route out except the proxy, which
applies the job's allowlist with metadata endpoints always denied. All three
are removed when the call returns.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
import re
import socket
import tarfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Header, HTTPException

router = APIRouter(prefix="/renders", tags=["renders"])

RENDER_LABEL = "agnes.render"
IMAGE_REPO = "agnes-render"
CONTEXT_DIR = Path(__file__).resolve().parents[1] / "render" / "image"
_JOB_RE = re.compile(r"^[a-f0-9]{32}$")
_HOST_RE = re.compile(r"^(\*|\*\.[a-z0-9.-]{1,253}|[a-z0-9.:\[\]-]{1,253})$")
_BASE_RE = re.compile(r"^[^\s]+@sha256:[a-f0-9]{64}$")
_MAX_TARGETS = 3
_MAX_OUTPUT_BYTES = 48 * 1024 * 1024
_MAX_PARALLEL = 4
_STALE_SECONDS = 600
_PROXY_MEM = "128m"
_BROWSER_MEM = "1g"
_slots = threading.BoundedSemaphore(_MAX_PARALLEL)
_build_lock = threading.Lock()
_builds: dict[str, dict[str, Any]] = {}


def _api():
    from services.apps_runner import api as _mod

    return _mod


def _client(x_runner_token: str | None):
    api = _api()
    api._check_token(x_runner_token)
    return api._docker()


def _default_base() -> str:
    text = (CONTEXT_DIR / "Dockerfile").read_text()
    for line in text.splitlines():
        if line.startswith("ARG AGNES_RENDER_BASE_IMAGE="):
            return line.split("=", 1)[1].strip()
    return ""


def _valid_base(base: str) -> bool:
    if not _BASE_RE.match(base) or "://" in base:
        return False
    registry = base.split("/", 1)[0]
    if registry in ("docker.io", "index.docker.io", "registry-1.docker.io"):
        return False
    return "." in registry or ":" in registry or registry == "localhost"


def _context_bytes() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for path in sorted(p for p in CONTEXT_DIR.rglob("*") if p.is_file()):
            info = tar.gettarinfo(str(path), arcname=str(path.relative_to(CONTEXT_DIR)))
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mtime = 0
            with path.open("rb") as handle:
                tar.addfile(info, handle)
    return buf.getvalue()


def image_tag(base: str) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in CONTEXT_DIR.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(CONTEXT_DIR)).encode())
        digest.update(path.read_bytes())
    digest.update(base.encode())
    return f"{IMAGE_REPO}:{digest.hexdigest()[:16]}"


def _resolve_base(requested: str) -> str:
    base = (requested or "").strip() or _default_base()
    if not _valid_base(base):
        raise HTTPException(status_code=400, detail="render_base_not_private")
    return base


def _image_state(client, tag: str) -> dict[str, Any]:
    import docker.errors

    with _build_lock:
        build = dict(_builds.get(tag) or {})
    if build.get("state") == "building":
        return {"tag": tag, "state": "building"}
    try:
        client.images.get(tag)
        return {"tag": tag, "state": "ready"}
    except docker.errors.ImageNotFound:
        pass
    if build.get("state") == "failed":
        return {"tag": tag, "state": "failed", "error": build.get("error") or "build_failed"}
    return {"tag": tag, "state": "missing"}


def _build(tag: str, base: str) -> None:
    try:
        client = _api()._docker()
        client.images.build(
            fileobj=io.BytesIO(_context_bytes()),
            custom_context=True,
            tag=tag,
            buildargs={"AGNES_RENDER_BASE_IMAGE": base},
            labels={RENDER_LABEL: "1"},
            rm=True,
            forcerm=True,
        )
        state: dict[str, Any] = {"state": "ready"}
    except Exception as exc:  # noqa: BLE001
        state = {"state": "failed", "error": type(exc).__name__}
    with _build_lock:
        _builds[tag] = state


@router.get("/image")
def render_image(base_image: str = "", x_runner_token: str | None = Header(default=None)):
    client = _client(x_runner_token)
    return _image_state(client, image_tag(_resolve_base(base_image)))


@router.post("/image")
def render_image_build(payload: dict = Body(default={}), x_runner_token: str | None = Header(default=None)):
    client = _client(x_runner_token)
    base = _resolve_base(str((payload or {}).get("base_image") or ""))
    tag = image_tag(base)
    current = _image_state(client, tag)
    if current["state"] in ("ready", "building"):
        return current
    with _build_lock:
        if (_builds.get(tag) or {}).get("state") == "building":
            return {"tag": tag, "state": "building"}
        _builds[tag] = {"state": "building"}
    threading.Thread(target=_build, args=(tag, base), name=f"render-build-{tag}", daemon=True).start()
    return {"tag": tag, "state": "building"}


def _own_image(client) -> str:
    import docker.errors

    hostname = os.environ.get("HOSTNAME") or socket.gethostname()
    try:
        return str(client.containers.get(hostname).image.id)
    except (docker.errors.NotFound, docker.errors.APIError) as exc:
        raise HTTPException(status_code=503, detail="render_proxy_image_unknown") from exc


def _remove_stale(client) -> None:
    now = time.time()
    for container in client.containers.list(all=True, filters={"label": f"{RENDER_LABEL}=1"}, ignore_removed=True):
        with contextlib.suppress(Exception):
            created = str((container.attrs or {}).get("Created") or "")
            started = datetime.fromisoformat(created[:26].rstrip("Z") + "+00:00").timestamp() if created else now
            if now - started > _STALE_SECONDS:
                container.remove(force=True)
    for network in client.networks.list(filters={"label": f"{RENDER_LABEL}=1"}):
        with contextlib.suppress(Exception):
            network.reload()
            if not (network.attrs or {}).get("Containers"):
                network.remove()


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
    timeout_s = int(payload.get("timeout_s") or 0)
    if not 5 <= timeout_s <= 150:
        raise HTTPException(status_code=400, detail="bad_render_timeout")
    wait_ms = max(0, min(30_000, int(payload.get("wait_ms") or 0)))
    scheme = str(payload.get("color_scheme") or "light")
    return {
        "job": job,
        "targets": clean_targets,
        "hosts": clean_hosts,
        "block_private": bool(payload.get("block_private", True)),
        "timeout_s": timeout_s,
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


@router.post("/run")
def render_run(payload: dict = Body(...), x_runner_token: str | None = Header(default=None)):
    import docker.errors

    client = _client(x_runner_token)
    job = _validate(payload or {})
    tag = image_tag(_resolve_base(str((payload or {}).get("base_image") or "")))
    if _image_state(client, tag)["state"] != "ready":
        raise HTTPException(status_code=503, detail="render_image_missing")
    if not _slots.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="render_runner_busy")
    labels = {RENDER_LABEL: "1", "agnes.render-job": job["job"]}
    network = proxy = browser = None
    try:
        _remove_stale(client)
        own_image = _own_image(client)
        network = client.networks.create(
            f"agnes-render-{job['job']}", driver="bridge", internal=True, labels=labels, check_duplicate=True
        )
        proxy = client.containers.create(
            own_image,
            entrypoint=["python", "-m", "services.egress_proxy"],
            command=[],
            name=f"agnes-render-{job['job']}-proxy",
            environment={
                "EGRESS_ALLOW_HOSTS": ",".join(job["hosts"]),
                "EGRESS_LISTEN": "0.0.0.0:3128",
                "EGRESS_BLOCK_PRIVATE": "1" if job["block_private"] else "0",
            },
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
            tag,
            command=[spec],
            name=f"agnes-render-{job['job']}",
            network=network.name,
            labels=labels,
            healthcheck={"test": ["NONE"]},
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            read_only=True,
            tmpfs={"/tmp": "rw,size=256m", "/home/render": "rw,size=128m"},
            shm_size="256m",
            mem_limit=_BROWSER_MEM,
            nano_cpus=int(1e9),
            pids_limit=512,
            environment={},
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
    except docker.errors.ImageNotFound as exc:
        raise HTTPException(status_code=503, detail="render_image_missing") from exc
    finally:
        for container in (browser, proxy):
            if container is not None:
                with contextlib.suppress(Exception):
                    container.remove(force=True)
        if network is not None:
            with contextlib.suppress(Exception):
                network.remove()
        _slots.release()
