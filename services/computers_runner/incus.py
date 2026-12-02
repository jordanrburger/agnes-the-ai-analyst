from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

import httpx
from websockets.asyncio.client import ClientConnection, unix_connect
from websockets.exceptions import ConnectionClosed

DEFAULT_SOCKET = "/var/lib/incus/unix.socket"
GRACEFUL_STOP_SECONDS = 60
START_TIMEOUT_SECONDS = 120
OPERATION_TIMEOUT_SECONDS = 300


class IncusError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"incus error {code}: {message}")
        self.code = code
        self.message = message


def _error_from(response: httpx.Response) -> IncusError:
    try:
        body = response.json()
    except ValueError:
        return IncusError(response.status_code, response.text[:500])
    if isinstance(body, dict):
        return IncusError(int(body.get("error_code") or response.status_code), str(body.get("error") or ""))
    return IncusError(response.status_code, str(body)[:500])


class ExecHandle:
    def __init__(self, client: Incus, operation: str, sockets: dict[str, ClientConnection]) -> None:
        self._client = client
        self.operation = operation
        self._sockets = sockets
        self._queue: asyncio.Queue[tuple[str, bytes] | None] = asyncio.Queue()
        self._readers = [
            asyncio.create_task(self._pump("stdout", sockets["1"])),
            asyncio.create_task(self._pump("stderr", sockets["2"])),
        ]
        self._finisher = asyncio.create_task(self._finish())

    async def _pump(self, stream: str, socket: ClientConnection) -> None:
        try:
            async for frame in socket:
                if isinstance(frame, str):
                    frame = frame.encode()
                if frame:
                    await self._queue.put((stream, frame))
        except ConnectionClosed:
            pass

    async def _finish(self) -> None:
        await asyncio.gather(*self._readers, return_exceptions=True)
        await self._queue.put(None)

    async def write_stdin(self, data: bytes) -> None:
        await self._sockets["0"].send(data)

    async def close_stdin(self) -> None:
        await self._sockets["0"].close()

    async def output(self) -> AsyncIterator[tuple[str, bytes]]:
        while True:
            item = await self._queue.get()
            if item is None:
                self._queue.put_nowait(None)
                return
            yield item

    async def signal(self, signum: int) -> None:
        await self._sockets["control"].send(json.dumps({"command": "signal", "signal": signum}))

    async def wait(self) -> int:
        try:
            await asyncio.gather(self._finisher, return_exceptions=True)
            metadata = await self._client.wait_operation(self.operation, OPERATION_TIMEOUT_SECONDS)
        finally:
            await self.aclose()
        inner = metadata.get("metadata") or {}
        return int(inner.get("return", -1))

    async def aclose(self) -> None:
        for task in (*self._readers, self._finisher):
            task.cancel()
        await asyncio.gather(*self._readers, self._finisher, return_exceptions=True)
        self._queue.put_nowait(None)
        for socket in self._sockets.values():
            await socket.close()


class Incus:
    def __init__(self, socket_path: str = DEFAULT_SOCKET) -> None:
        self._socket = socket_path
        self._http = httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(uds=socket_path),
            base_url="http://incus",
            timeout=httpx.Timeout(60.0),
        )

    async def _call(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        params: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> dict:
        kwargs: dict[str, Any] = {"params": params}
        if body is not None:
            kwargs["json"] = body
        if timeout is not None:
            kwargs["timeout"] = timeout
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise IncusError(0, f"{type(exc).__name__}: {exc}") from exc
        if response.status_code >= 400:
            raise _error_from(response)
        payload = response.json()
        if payload.get("type") == "error":
            raise IncusError(int(payload.get("error_code") or 500), str(payload.get("error") or ""))
        return payload

    async def wait_operation(self, operation: str, timeout: float) -> dict:
        payload = await self._call(
            "GET", f"{operation}/wait", params={"timeout": str(int(timeout))}, timeout=timeout + 15
        )
        metadata = payload.get("metadata") or {}
        status_code = int(metadata.get("status_code") or 0)
        if metadata.get("err") or status_code >= 400:
            raise IncusError(status_code or 500, str(metadata.get("err") or "operation failed"))
        if status_code and status_code < 200 and metadata.get("status") not in ("Success",):
            raise IncusError(408, f"operation did not finish within {int(timeout)}s")
        return metadata

    async def _async(self, method: str, path: str, body: Any, timeout: float) -> dict:
        payload = await self._call(method, path, body=body)
        if payload.get("type") == "async":
            return await self.wait_operation(payload["operation"], timeout)
        return payload.get("metadata") or {}

    async def info(self) -> dict:
        payload = await self._call("GET", "/1.0")
        environment = (payload.get("metadata") or {}).get("environment") or {}
        drivers = str(environment.get("driver") or "")
        images = await self._call("GET", "/1.0/images", params={"recursion": "1"})
        aliases = sorted(
            alias["name"]
            for image in images.get("metadata") or []
            for alias in image.get("aliases") or []
            if str(alias.get("name", "")).startswith("agnes-computer/")
        )
        try:
            await self._call("GET", "/1.0/storage-pools/agnes")
            pool: str | None = "agnes"
        except IncusError as exc:
            if exc.code != 404:
                raise
            pool = None
        return {
            "incus": str(environment.get("server_version") or ""),
            "kvm": any(part.strip() == "qemu" for part in drivers.split("|")),
            "images": aliases,
            "pool": pool,
            "pool_free_gb": await self._pool_free_gb() if pool else None,
        }

    async def _pool_free_gb(self) -> float | None:
        try:
            payload = await self._call("GET", "/1.0/storage-pools/agnes/resources")
        except IncusError as exc:
            if exc.code != 404:
                raise
            return None
        space = (payload.get("metadata") or {}).get("space") or {}
        if space.get("total") is None:
            return None
        return round((int(space["total"]) - int(space.get("used") or 0)) / 2**30, 1)

    async def list(self, label: str, value: str) -> list[dict]:
        payload = await self._call("GET", "/1.0/instances", params={"recursion": "2"})
        rows = payload.get("metadata") or []
        if value == "":
            return [row for row in rows if label in (row.get("config") or {})]
        return [row for row in rows if (row.get("config") or {}).get(label) == value]

    async def get(self, name: str) -> dict | None:
        try:
            payload = await self._call("GET", f"/1.0/instances/{quote(name)}", params={"recursion": "1"})
        except IncusError as exc:
            if exc.code == 404:
                return None
            raise
        return payload.get("metadata") or {}

    async def ensure_profile(self, name: str) -> None:
        try:
            await self._call("GET", f"/1.0/profiles/{quote(name)}")
            return
        except IncusError as exc:
            if exc.code != 404:
                raise
        default = await self._call("GET", "/1.0/profiles/default")
        devices = (default.get("metadata") or {}).get("devices") or {}
        isolated = {
            key: {**device, "security.port_isolation": "true"} if device.get("type") == "nic" else device
            for key, device in devices.items()
        }
        await self._call("POST", "/1.0/profiles", body={"name": name, "devices": isolated, "config": {}})

    async def launch(self, name: str, image: str, config: dict, devices: dict, vm: bool) -> None:
        body = {
            "name": name,
            "type": "virtual-machine" if vm else "container",
            "source": {"type": "image", "alias": image},
            "profiles": ["agnes-computer"],
            "config": config,
            "devices": devices,
        }
        await self._async("POST", "/1.0/instances", body, OPERATION_TIMEOUT_SECONDS)
        await self.start(name)

    async def set_devices(self, name: str, current: dict, devices: dict) -> None:
        body = {
            "architecture": current.get("architecture"),
            "config": current.get("config") or {},
            "description": current.get("description") or "",
            "ephemeral": bool(current.get("ephemeral")),
            "profiles": current.get("profiles") or [],
            "stateful": bool(current.get("stateful")),
            "devices": devices,
        }
        await self._async("PUT", f"/1.0/instances/{quote(name)}", body, OPERATION_TIMEOUT_SECONDS)

    async def _state(self, name: str, action: str, force: bool, timeout: int) -> None:
        body = {"action": action, "timeout": timeout, "force": force}
        await self._async("PUT", f"/1.0/instances/{quote(name)}/state", body, timeout + 30)

    async def start(self, name: str) -> None:
        await self._state(name, "start", False, 60)

    async def stop(self, name: str, force: bool = False) -> None:
        if force:
            await self._state(name, "stop", True, 30)
            return
        try:
            await self._state(name, "stop", False, GRACEFUL_STOP_SECONDS)
        except IncusError as exc:
            if exc.code in (0, 404):
                raise
            await self._state(name, "stop", True, 30)

    async def delete(self, name: str) -> None:
        current = await self.get(name)
        if current is None:
            return
        if current.get("status") != "Stopped":
            await self.stop(name, force=True)
        await self._async("DELETE", f"/1.0/instances/{quote(name)}", None, OPERATION_TIMEOUT_SECONDS)

    async def snapshots(self, name: str) -> list[dict]:
        payload = await self._call("GET", f"/1.0/instances/{quote(name)}/snapshots", params={"recursion": "1"})
        return [
            {"name": str(row.get("name") or "").rsplit("/", 1)[-1], "created_at": str(row.get("created_at") or "")}
            for row in payload.get("metadata") or []
        ]

    async def snapshot_create(self, name: str, snapshot: str) -> None:
        await self._async(
            "POST", f"/1.0/instances/{quote(name)}/snapshots", {"name": snapshot}, OPERATION_TIMEOUT_SECONDS
        )

    async def snapshot_delete(self, name: str, snapshot: str) -> None:
        await self._async(
            "DELETE", f"/1.0/instances/{quote(name)}/snapshots/{quote(snapshot)}", None, OPERATION_TIMEOUT_SECONDS
        )

    async def snapshot_restore(self, name: str, snapshot: str) -> None:
        await self._async("PUT", f"/1.0/instances/{quote(name)}", {"restore": snapshot}, OPERATION_TIMEOUT_SECONDS)

    def _volume_path(self, pool: str, volume: str) -> str:
        return f"/1.0/storage-pools/{quote(pool)}/volumes/custom/{quote(volume)}"

    async def volume_snapshot_create(self, pool: str, volume: str, snapshot: str) -> None:
        await self._async(
            "POST", f"{self._volume_path(pool, volume)}/snapshots", {"name": snapshot}, OPERATION_TIMEOUT_SECONDS
        )

    async def volume_snapshot_delete(self, pool: str, volume: str, snapshot: str) -> None:
        try:
            await self._async(
                "DELETE",
                f"{self._volume_path(pool, volume)}/snapshots/{quote(snapshot)}",
                None,
                OPERATION_TIMEOUT_SECONDS,
            )
        except IncusError as exc:
            if exc.code != 404:
                raise

    async def volume_snapshot_restore(self, pool: str, volume: str, snapshot: str) -> bool:
        try:
            await self._call("GET", f"{self._volume_path(pool, volume)}/snapshots/{quote(snapshot)}")
        except IncusError as exc:
            if exc.code == 404:
                return False
            raise
        await self._async("PUT", self._volume_path(pool, volume), {"restore": snapshot}, OPERATION_TIMEOUT_SECONDS)
        return True

    async def volume_exists(self, pool: str, name: str) -> bool:
        try:
            await self._call("GET", f"/1.0/storage-pools/{quote(pool)}/volumes/custom/{quote(name)}")
        except IncusError as exc:
            if exc.code == 404:
                return False
            raise
        return True

    async def volume_create(self, pool: str, name: str, size_gb: int) -> None:
        body = {
            "name": name,
            "type": "custom",
            "content_type": "filesystem",
            "config": {"size": f"{size_gb}GiB"},
        }
        await self._async("POST", f"/1.0/storage-pools/{quote(pool)}/volumes", body, 120)

    async def volume_delete(self, pool: str, name: str) -> None:
        try:
            await self._async("DELETE", f"/1.0/storage-pools/{quote(pool)}/volumes/custom/{quote(name)}", None, 120)
        except IncusError as exc:
            if exc.code != 404:
                raise

    async def file_push(self, name: str, path: str, data: bytes, uid: int, gid: int, mode: str) -> None:
        headers = {
            "X-Incus-Uid": str(uid),
            "X-Incus-Gid": str(gid),
            "X-Incus-Mode": mode,
            "X-Incus-Type": "file",
            "X-Incus-Write": "overwrite",
            "Content-Type": "application/octet-stream",
        }
        try:
            response = await self._http.post(
                f"/1.0/instances/{quote(name)}/files", params={"path": path}, content=data, headers=headers
            )
        except httpx.HTTPError as exc:
            raise IncusError(0, f"{type(exc).__name__}: {exc}") from exc
        if response.status_code >= 400:
            raise _error_from(response)

    async def file_pull(self, name: str, path: str) -> tuple[bytes, dict]:
        try:
            response = await self._http.get(f"/1.0/instances/{quote(name)}/files", params={"path": path})
        except httpx.HTTPError as exc:
            raise IncusError(0, f"{type(exc).__name__}: {exc}") from exc
        if response.status_code >= 400:
            raise _error_from(response)
        meta = {
            "uid": int(response.headers.get("X-Incus-Uid", "0")),
            "gid": int(response.headers.get("X-Incus-Gid", "0")),
            "mode": response.headers.get("X-Incus-Mode", ""),
            "type": response.headers.get("X-Incus-Type", "file"),
        }
        return response.content, meta

    async def exec(
        self,
        name: str,
        cmd: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        uid: int = 0,
        gid: int = 0,
    ) -> ExecHandle:
        body: dict[str, Any] = {
            "command": cmd,
            "environment": env or {},
            "user": uid,
            "group": gid,
            "wait-for-websocket": True,
            "interactive": False,
            "record-output": False,
        }
        if cwd:
            body["cwd"] = cwd
        payload = await self._call("POST", f"/1.0/instances/{quote(name)}/exec", body=body)
        operation = payload["operation"]
        fds = ((payload.get("metadata") or {}).get("metadata") or {}).get("fds") or {}
        sockets: dict[str, ClientConnection] = {}
        try:
            for fd in ("0", "1", "2", "control"):
                secret = fds[fd]
                sockets[fd] = await unix_connect(
                    path=self._socket,
                    uri=f"ws://incus{operation}/websocket?secret={secret}",
                )
        except Exception:
            for socket in sockets.values():
                await socket.close()
            raise
        return ExecHandle(self, operation, sockets)

    async def run(
        self, name: str, cmd: list[str], *, timeout: float = 60.0, stdin: bytes = b"", **kw: Any
    ) -> tuple[int, bytes, bytes]:
        handle = await self.exec(name, cmd, **kw)
        out = bytearray()
        err = bytearray()

        async def collect() -> int:
            if stdin:
                await handle.write_stdin(stdin)
            await handle.close_stdin()
            async for stream, chunk in handle.output():
                (out if stream == "stdout" else err).extend(chunk)
            return await handle.wait()

        try:
            try:
                code = await asyncio.wait_for(collect(), timeout)
            except TimeoutError:
                with contextlib.suppress(Exception):
                    await handle.signal(9)
                    await asyncio.wait_for(handle.wait(), 10)
                raise IncusError(408, f"command timed out after {timeout}s") from None
        finally:
            await handle.aclose()
        return code, bytes(out), bytes(err)
