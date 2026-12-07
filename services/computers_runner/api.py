from __future__ import annotations

import asyncio
import base64
import binascii
import hmac
import json
import os
import posixpath
import re
import time
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from websockets.exceptions import WebSocketException as GuestSocketError

from services.computers_runner import relay
from services.computers_runner.files import LISTING_SCRIPT, lexical_path, within_roots
from services.computers_runner.incus import Incus, IncusError
from services.computers_runner.sessions import (
    AGENT_ENV,
    DEFAULT_AGENT_PATH,
    SIGNALS,
    ComputerNotReady,
    CwdFailed,
    SessionExists,
    SessionExited,
    SignalTimeout,
    SessionRegistry,
    SessionState,
    as_agent,
    ready,
)
from services.computers_runner.spec import NAME_RE, POOL, PROFILE, ComputerSpec, Share, home_volume, render

RUNNER_TOKEN_MIN_LENGTH = 32
IPV4_WAIT_SECONDS = 90.0
IPV4_POLL_SECONDS = 2.0
NESTED_INTERFACE_PREFIXES = ("lo", "docker", "br-", "veth", "virbr")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MODE_RE = re.compile(r"^0[0-7]{3}$")
RAW_PROXY_PREFIX_RE = re.compile(rb"^/computers/[^/]+/proxy/[^/]+/")
UP_LOCKS: dict[str, asyncio.Lock] = {}


SNAPSHOT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$")


class SnapshotBody(BaseModel):
    name: str


class RmBody(BaseModel):
    keep_home: bool = False


class UpBody(BaseModel):
    cmd: list[str] = Field(min_length=1)
    env: dict[str, str] = {}
    cwd: str | None = None
    user: Literal["agent"] = "agent"


class StdinBody(BaseModel):
    data: str


class SignalBody(BaseModel):
    signal: Literal["STOP", "CONT", "TERM", "KILL"]


class ExecBody(BaseModel):
    cmd: list[str] = Field(min_length=1)
    timeout: int = Field(default=60, ge=1, le=300)


class FileBody(BaseModel):
    path: str
    data: str
    mode: str = "0644"


app = FastAPI(title="agnes-computers-runner", docs_url=None, redoc_url=None)


def _check_token(x_runner_token: str | None = Header(default=None)) -> None:
    expected = os.environ.get("APPS_RUNNER_TOKEN", "").strip()
    if not expected or len(expected) < RUNNER_TOKEN_MIN_LENGTH:
        raise HTTPException(status_code=401, detail="bad_runner_token")
    if not x_runner_token or not hmac.compare_digest(x_runner_token, expected):
        raise HTTPException(status_code=401, detail="bad_runner_token")


def _check_token_ws(x_runner_token: str | None = Header(default=None)) -> None:
    try:
        _check_token(x_runner_token)
    except HTTPException as exc:
        raise WebSocketException(code=1008, reason=str(exc.detail)) from exc


def _sessions() -> SessionRegistry:
    registry = getattr(app.state, "sessions", None)
    if registry is None:
        registry = SessionRegistry()
        app.state.sessions = registry
    return registry


def _incus() -> Incus:
    client = getattr(app.state, "incus", None)
    if client is None:
        client = Incus()
        app.state.incus = client
    return client


def _name(name: str) -> str:
    if not NAME_RE.match(name):
        raise HTTPException(status_code=400, detail="bad_name")
    return name


@app.exception_handler(IncusError)
async def _incus_error(_request: Request, exc: IncusError) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": "incus_error", "code": exc.code, "message": exc.message})


@app.exception_handler(ComputerNotReady)
async def _not_ready(_request: Request, _exc: ComputerNotReady) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "computer_not_ready"})


def _clean_absolute(value: str) -> str:
    normalised = posixpath.normpath(value)
    if not value.startswith("/") or value != normalised or ".." in value.split("/"):
        raise HTTPException(status_code=400, detail="bad_share")
    return normalised


def _translate_share(share: Share) -> Share:
    data_dir = os.environ.get("DATA_DIR", "/data").rstrip("/")
    host_dir = os.environ.get("COMPUTERS_HOST_DATA_DIR", "").rstrip("/")
    source = _clean_absolute(share.source)
    path = _clean_absolute(share.path)
    users_dir = data_dir + "/users/"
    if not source.startswith(users_dir) or len(source) <= len(users_dir):
        raise HTTPException(status_code=400, detail="bad_share")
    if host_dir:
        source = host_dir + source[len(data_dir) :]
    return Share(source=source, path=path, readonly=share.readonly)


def _ipv4(meta: dict) -> str | None:
    network = ((meta.get("state") or {}).get("network")) or {}
    for iface_name, iface in network.items():
        if iface_name.startswith(NESTED_INTERFACE_PREFIXES):
            continue
        for address in iface.get("addresses") or []:
            if address.get("family") == "inet" and address.get("scope") == "global":
                return str(address["address"])
    return None


def _state(meta: dict | None) -> str:
    if meta is None:
        return "absent"
    return {"Running": "running", "Stopped": "stopped"}.get(str(meta.get("status")), "error")


async def _row(name: str, meta: dict | None) -> dict:
    if meta is None:
        return {
            "name": name,
            "state": "absent",
            "ipv4": None,
            "ready": False,
            "kind": None,
            "created_at": None,
            "sessions": 0,
        }
    is_ready = _state(meta) == "running" and await ready(_incus(), name, meta)
    return {
        "name": name,
        "state": _state(meta),
        "ipv4": _ipv4(meta),
        "ready": is_ready,
        "kind": "vm" if meta.get("type") == "virtual-machine" else "container",
        "created_at": meta.get("created_at"),
        "sessions": await _session_count(name) if is_ready else 0,
    }


async def _session_count(name: str) -> int:
    try:
        return len(await _sessions().live_ids(_incus(), name))
    except (IncusError, OSError, GuestSocketError, ValueError):
        return 0


async def _up(incus: Incus, name: str, spec: ComputerSpec) -> dict:
    shares = [_translate_share(share) for share in spec.shares]
    rendered = render(spec.model_copy(update={"shares": shares}), name)
    volume = home_volume(name)
    async with UP_LOCKS.setdefault(name, asyncio.Lock()):
        if not await incus.volume_exists(POOL, volume):
            await incus.volume_create(POOL, volume, spec.disk_gb)
        meta = await incus.get(name)
        launched = meta is None
        try:
            if launched:
                await incus.ensure_profile(PROFILE)
                await incus.launch(name, spec.image, rendered["config"], rendered["devices"], spec.kind == "vm")
            elif meta.get("status") != "Running":
                mounted = meta.get("devices") or {}
                wanted = {key: dev for key, dev in rendered["devices"].items() if key.startswith("share")}
                if wanted != {key: dev for key, dev in mounted.items() if key.startswith("share")}:
                    kept = {key: dev for key, dev in mounted.items() if not key.startswith("share")}
                    await incus.set_devices(name, meta, {**kept, **wanted})
                await incus.start(name)
        except IncusError:
            current = await incus.get(name)
            if current is None or current.get("status") != "Running":
                raise
    deadline = time.monotonic() + IPV4_WAIT_SECONDS
    while True:
        meta = await incus.get(name)
        address = _ipv4(meta or {})
        is_ready = address is not None and await ready(incus, name, meta)
        if is_ready or time.monotonic() >= deadline:
            break
        await asyncio.sleep(IPV4_POLL_SECONDS)
    return {"name": name, "state": _state(meta), "ipv4": address, "ready": is_ready, "launched": launched}


async def _rm(incus: Incus, name: str, keep_home: bool) -> dict:
    await _sessions().drop(name)
    await incus.delete(name)
    if not keep_home:
        await incus.volume_delete(POOL, home_volume(name))
    return {"name": name, "state": "absent", "keep_home": keep_home}


@app.get("/probe", dependencies=[Depends(_check_token)])
async def probe() -> dict:
    return await _incus().info()


@app.get("/computers", dependencies=[Depends(_check_token)])
async def list_computers(instance: str = "") -> list[dict]:
    rows = await _incus().list("user.agnes.instance", instance)
    status_rows = await asyncio.gather(*(_row(str(meta.get("name")), meta) for meta in rows))
    out = []
    for meta, row in zip(rows, status_rows, strict=True):
        config = meta.get("config") or {}
        labels = {k[len("user.agnes.") :]: v for k, v in config.items() if k.startswith("user.agnes.")}
        out.append({**row, "labels": labels})
    return out


@app.post("/computers/{name}/up", dependencies=[Depends(_check_token)])
async def up(spec: ComputerSpec, name: str = Depends(_name)) -> dict:
    return await _up(_incus(), name, spec)


@app.get("/computers/{name}/status", dependencies=[Depends(_check_token)])
async def status(name: str = Depends(_name)) -> dict:
    return await _row(name, await _incus().get(name))


@app.post("/computers/{name}/stop", dependencies=[Depends(_check_token)])
async def stop(name: str = Depends(_name)) -> dict:
    incus = _incus()
    meta = await incus.get(name)
    if meta is None:
        raise HTTPException(status_code=404, detail="absent")
    await _sessions().drop(name)
    if meta.get("status") != "Stopped":
        await incus.stop(name)
        meta = await incus.get(name)
    return await _row(name, meta)


@app.post("/computers/{name}/start", dependencies=[Depends(_check_token)])
async def start(name: str = Depends(_name)) -> dict:
    incus = _incus()
    if await incus.get(name) is None:
        raise HTTPException(status_code=404, detail="absent")
    await incus.start(name)
    return await _row(name, await incus.get(name))


def _snapshot(snap: str) -> str:
    if not SNAPSHOT_RE.match(snap):
        raise HTTPException(status_code=400, detail="bad_snapshot")
    return snap


async def _present(incus: Incus, name: str) -> dict:
    meta = await incus.get(name)
    if meta is None:
        raise HTTPException(status_code=404, detail="absent")
    return meta


@app.get("/computers/{name}/snapshots", dependencies=[Depends(_check_token)])
async def list_snapshots(name: str = Depends(_name)) -> list[dict]:
    incus = _incus()
    await _present(incus, name)
    return await incus.snapshots(name)


@app.post("/computers/{name}/snapshots", dependencies=[Depends(_check_token)])
async def create_snapshot(body: SnapshotBody, name: str = Depends(_name)) -> dict:
    snap = _snapshot(body.name)
    incus = _incus()
    await _present(incus, name)
    await incus.snapshot_create(name, snap)
    if await incus.volume_exists(POOL, home_volume(name)):
        try:
            await incus.volume_snapshot_create(POOL, home_volume(name), snap)
        except Exception:
            await incus.snapshot_delete(name, snap)
            raise
    for row in await incus.snapshots(name):
        if row["name"] == snap:
            return row
    raise HTTPException(status_code=404, detail="absent")


@app.delete("/computers/{name}/snapshots/{snap}", dependencies=[Depends(_check_token)])
async def delete_snapshot(snap: str, name: str = Depends(_name)) -> dict:
    incus = _incus()
    await _present(incus, name)
    await incus.snapshot_delete(name, _snapshot(snap))
    await incus.volume_snapshot_delete(POOL, home_volume(name), snap)
    return {"name": snap}


@app.post("/computers/{name}/snapshots/{snap}/restore", dependencies=[Depends(_check_token)])
async def restore_snapshot(snap: str, name: str = Depends(_name)) -> dict:
    incus = _incus()
    meta = await _present(incus, name)
    snap = _snapshot(snap)
    if all(row["name"] != snap for row in await incus.snapshots(name)):
        raise HTTPException(status_code=404, detail="absent")
    await _sessions().drop(name)
    if meta.get("status") != "Stopped":
        await incus.stop(name)
    if await incus.volume_exists(POOL, home_volume(name)):
        await incus.volume_snapshot_restore(POOL, home_volume(name), snap)
    await incus.snapshot_restore(name, snap)
    return await _row(name, await incus.get(name))


@app.post("/computers/{name}/rm", dependencies=[Depends(_check_token)])
async def rm(body: RmBody | None = None, name: str = Depends(_name)) -> dict:
    return await _rm(_incus(), name, (body or RmBody()).keep_home)


@app.post("/computers/{name}/reset", dependencies=[Depends(_check_token)])
async def reset(spec: ComputerSpec, name: str = Depends(_name)) -> dict:
    incus = _incus()
    await _rm(incus, name, True)
    return await _up(incus, name, spec)


async def _running(incus: Incus, name: str) -> bool:
    meta = await incus.get(name)
    return meta is not None and meta.get("status") == "Running"


async def _session(name: str, session_id: str) -> SessionState:
    incus = _incus()
    item = None
    if SESSION_ID_RE.match(session_id) and await _running(incus, name):
        item = await _sessions().state(incus, name, session_id)
    if item is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    return item


def _refused() -> HTTPException:
    return HTTPException(status_code=400, detail="path_refused")


async def _resolve(incus: Incus, name: str, value: str) -> str:
    lexical = lexical_path(value)
    if lexical is None:
        raise _refused()
    await _sessions().agent_ids(incus, name)
    code, out, _ = await incus.run(name, ["realpath", "-m", lexical])
    resolved = out.decode().strip()
    if code != 0 or not within_roots(resolved):
        raise _refused()
    return resolved


@app.post("/computers/{name}/sessions/{session_id}/up", dependencies=[Depends(_check_token)])
async def session_up(body: UpBody, session_id: str, name: str = Depends(_name)) -> dict:
    if not SESSION_ID_RE.match(session_id):
        raise HTTPException(status_code=400, detail="bad_session_id")
    incus = _incus()
    cwd = await _resolve(incus, name, body.cwd or f"/work/{session_id}")
    try:
        item = await _sessions().start(incus, name, session_id, body.cmd, body.env, cwd)
    except SessionExists:
        raise HTTPException(status_code=409, detail="session_exists") from None
    except CwdFailed:
        raise HTTPException(status_code=500, detail="cwd_failed") from None
    return {"pid": item.pid, "state": item.state}


@app.get(
    "/computers/{name}/sessions/{session_id}/stream",
    dependencies=[Depends(_check_token)],
)
async def session_stream(
    session_id: str,
    replay: bool = False,
    out: int | None = Query(default=None, ge=0),
    err: int | None = Query(default=None, ge=0),
    name: str = Depends(_name),
) -> StreamingResponse:
    item = await _session(name, session_id)
    start_out = out if out is not None else 0 if replay else item.out_size
    start_err = err if err is not None else 0 if replay else item.err_size
    frames = _sessions().frames(_incus(), name, session_id, start_out, start_err)
    return StreamingResponse(frames, media_type="application/x-ndjson")


@app.post(
    "/computers/{name}/sessions/{session_id}/stdin",
    dependencies=[Depends(_check_token)],
)
async def session_stdin(body: StdinBody, session_id: str, name: str = Depends(_name)) -> dict:
    item = await _session(name, session_id)
    if not item.running:
        raise HTTPException(status_code=409, detail="session_exited")
    try:
        data = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="bad_data") from None
    try:
        await _sessions().write(_incus(), name, session_id, data)
    except (SessionExited, GuestSocketError, OSError):
        raise HTTPException(status_code=409, detail="session_exited") from None
    return {"status": "ok", "bytes": len(data)}


@app.post(
    "/computers/{name}/sessions/{session_id}/signal",
    dependencies=[Depends(_check_token)],
)
async def session_signal(body: SignalBody, session_id: str, name: str = Depends(_name)) -> dict:
    item = await _session(name, session_id)
    if not item.running:
        raise HTTPException(status_code=409, detail="session_exited")
    try:
        await _sessions().signal(_incus(), name, item, SIGNALS[body.signal])
    except SessionExited:
        raise HTTPException(status_code=409, detail="session_exited") from None
    except SignalTimeout:
        raise HTTPException(status_code=504, detail="signal_timeout") from None
    return {"status": "ok", "signal": body.signal}


@app.get(
    "/computers/{name}/sessions/{session_id}/status",
    dependencies=[Depends(_check_token)],
)
async def session_status(session_id: str, name: str = Depends(_name)) -> dict:
    item = await _session(name, session_id)
    return {"state": item.state, "exit_code": item.reported_exit_code, "pid": item.pid}


@app.get("/computers/{name}/sessions", dependencies=[Depends(_check_token)])
async def list_sessions(name: str = Depends(_name), include_stopped: bool = False) -> list[str]:
    incus = _incus()
    if not await _running(incus, name):
        return []
    if include_stopped:
        return await _sessions().held_ids(incus, name)
    return await _sessions().live_ids(incus, name)


@app.post("/computers/{name}/exec", dependencies=[Depends(_check_token)])
async def exec_command(body: ExecBody, name: str = Depends(_name)) -> dict:
    incus = _incus()
    uid, gid = await _sessions().agent_ids(incus, name)
    try:
        code, out, err = await incus.run(
            name, as_agent(uid, gid, body.cmd), timeout=body.timeout, env={**AGENT_ENV, "PATH": DEFAULT_AGENT_PATH}
        )
    except IncusError as exc:
        if exc.code == 408:
            raise HTTPException(status_code=504, detail="exec_timeout") from None
        raise
    return {
        "exit_code": code,
        "stdout": base64.b64encode(out).decode(),
        "stderr": base64.b64encode(err).decode(),
    }


@app.post("/computers/{name}/files", dependencies=[Depends(_check_token)])
async def write_file(body: FileBody, name: str = Depends(_name)) -> dict:
    if not MODE_RE.fullmatch(body.mode):
        raise HTTPException(status_code=400, detail="bad_mode")
    try:
        data = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="bad_data") from None
    incus = _incus()
    resolved = await _resolve(incus, name, body.path)
    uid, gid = await _sessions().agent_ids(incus, name)
    code, _, _ = await incus.run(
        name,
        as_agent(uid, gid, ["mkdir", "-p", posixpath.dirname(resolved)]),
        env=AGENT_ENV,
    )
    if code != 0:
        raise HTTPException(status_code=500, detail="path_failed")
    await incus.file_push(name, resolved, data, uid, gid, body.mode)
    return {"path": resolved, "bytes": len(data)}


@app.get("/computers/{name}/files", dependencies=[Depends(_check_token)])
async def read_file(path: str, name: str = Depends(_name)) -> Response:
    incus = _incus()
    resolved = await _resolve(incus, name, path)
    try:
        content, meta = await incus.file_pull(name, resolved)
    except IncusError as exc:
        if exc.code == 404:
            raise HTTPException(status_code=404, detail="not_found") from None
        raise
    if meta.get("type") != "directory":
        return Response(content, media_type="application/octet-stream")
    code, out, _ = await incus.run(name, ["python3", "-c", LISTING_SCRIPT, resolved])
    if code != 0:
        raise HTTPException(status_code=502, detail="listing_failed")
    return Response(json.dumps(json.loads(out)), media_type="application/json")


async def _proxy_target(name: str, port: int, path: str, query: str, scheme: str) -> str:
    if port not in relay.ALLOWED_PORTS:
        raise HTTPException(status_code=403, detail="port_not_allowed")
    address = _ipv4((await _incus().get(name)) or {})
    if address is None:
        raise HTTPException(status_code=503, detail="computer_not_running")
    target = f"{scheme}://{address}:{port}/{path}"
    return f"{target}?{query}" if query else target


@app.api_route(
    "/computers/{name}/proxy/{port}/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
    dependencies=[Depends(_check_token)],
)
async def proxy_http(request: Request, port: int, path: str, name: str = Depends(_name)) -> StreamingResponse:
    raw_path = request.scope.get("raw_path")
    if raw_path is not None:
        path = RAW_PROXY_PREFIX_RE.sub(b"", raw_path, count=1).decode("latin-1")
    query = request.scope.get("query_string", b"").decode("latin-1")
    target = await _proxy_target(name, port, path, query, "http")
    try:
        return await relay.proxy_http(request, target)
    except httpx.ConnectError:
        raise HTTPException(status_code=503, detail="computer_not_ready") from None
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="upstream_unreachable") from None


@app.websocket("/computers/{name}/proxy/{port}/{path:path}", dependencies=[Depends(_check_token_ws)])
async def proxy_ws(websocket: WebSocket, port: int, path: str, name: str = Depends(_name)) -> None:
    try:
        target = await _proxy_target(name, port, path, websocket.url.query, "ws")
    except HTTPException:
        await websocket.close(code=1008)
        return
    await relay.proxy_ws(websocket, target)
