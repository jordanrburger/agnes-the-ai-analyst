from __future__ import annotations

import base64
import json
import logging
import os
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.instance_config import get_instance_id

logger = logging.getLogger(__name__)

PROBE_TIMEOUT = 10.0
STATUS_TIMEOUT = 15.0
SESSION_TIMEOUT = 30.0
FILES_TIMEOUT = 60.0
POWER_TIMEOUT = 90.0
UP_TIMEOUT = 120.0
RESET_TIMEOUT = 300.0
SNAPSHOT_TIMEOUT = 300.0
STREAM_CONNECT_TIMEOUT = 15.0
EXEC_MARGIN = 30.0


class ComputersRunnerUnavailable(RuntimeError):
    pass


class ComputersRunnerError(RuntimeError):
    def __init__(self, status_code: int, detail: str, message: str = "") -> None:
        text = f"computers runner {status_code}: {detail}"
        if message:
            text = f"{text}: {message}"
        super().__init__(text)
        self.status_code = status_code
        self.detail = detail
        self.message = message


def _error(response: httpx.Response) -> ComputersRunnerError:
    try:
        body = response.json()
    except ValueError:
        return ComputersRunnerError(response.status_code, response.text)
    if not isinstance(body, dict):
        return ComputersRunnerError(response.status_code, response.text)
    detail = str(body.get("detail", response.text))
    if detail == "incus_error":
        return ComputersRunnerError(response.status_code, detail, f"{body.get('code')} {body.get('message')}")
    return ComputersRunnerError(response.status_code, detail)


class ComputersRunnerClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
        async_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._transport = transport
        self._async_transport = async_transport

    def _headers(self) -> dict[str, str]:
        return {"X-Runner-Token": self.token}

    def _send(self, method: str, path: str, timeout: float, **kw: Any) -> httpx.Response:
        try:
            with httpx.Client(transport=self._transport, timeout=timeout) as client:
                response = client.request(method, f"{self.base_url}{path}", headers=self._headers(), **kw)
        except httpx.TransportError as exc:
            raise ComputersRunnerUnavailable(str(exc)) from exc
        if response.status_code >= 400:
            raise _error(response)
        return response

    def _json(self, method: str, path: str, timeout: float, **kw: Any) -> Any:
        return self._send(method, path, timeout, **kw).json()

    def probe(self) -> dict:
        return self._json("GET", "/probe", PROBE_TIMEOUT)

    def up(self, name: str, spec: dict) -> dict:
        return self._json("POST", f"/computers/{name}/up", UP_TIMEOUT, json=spec)

    def status(self, name: str) -> dict:
        return self._json("GET", f"/computers/{name}/status", STATUS_TIMEOUT)

    def stop(self, name: str) -> dict:
        return self._json("POST", f"/computers/{name}/stop", POWER_TIMEOUT)

    def start(self, name: str) -> dict:
        return self._json("POST", f"/computers/{name}/start", POWER_TIMEOUT)

    def rm(self, name: str, keep_home: bool) -> dict:
        return self._json("POST", f"/computers/{name}/rm", POWER_TIMEOUT, json={"keep_home": keep_home})

    def reset(self, name: str, spec: dict) -> dict:
        return self._json("POST", f"/computers/{name}/reset", RESET_TIMEOUT, json=spec)

    def list_computers(self) -> list[dict]:
        return self._json("GET", "/computers", STATUS_TIMEOUT, params={"instance": get_instance_id()})

    def list_snapshots(self, name: str) -> list[dict]:
        return self._json("GET", f"/computers/{name}/snapshots", STATUS_TIMEOUT)

    def create_snapshot(self, name: str, snapshot: str) -> dict:
        return self._json("POST", f"/computers/{name}/snapshots", SNAPSHOT_TIMEOUT, json={"name": snapshot})

    def delete_snapshot(self, name: str, snapshot: str) -> dict:
        return self._json("DELETE", f"/computers/{name}/snapshots/{snapshot}", SNAPSHOT_TIMEOUT)

    def restore_snapshot(self, name: str, snapshot: str) -> dict:
        return self._json("POST", f"/computers/{name}/snapshots/{snapshot}/restore", RESET_TIMEOUT)

    def list_sessions(self, name: str, *, include_stopped: bool = False) -> list[str]:
        path = f"/computers/{name}/sessions" + ("?include_stopped=true" if include_stopped else "")
        return self._json("GET", path, STATUS_TIMEOUT)

    def session_up(
        self, name: str, session_id: str, cmd: list[str], env: dict[str, str] | None = None, cwd: str | None = None
    ) -> dict:
        body = {"cmd": cmd, "env": env or {}, "cwd": cwd, "user": "agent"}
        return self._json("POST", f"/computers/{name}/sessions/{session_id}/up", SESSION_TIMEOUT, json=body)

    def session_stdin(self, name: str, session_id: str, data: bytes) -> dict:
        body = {"data": base64.b64encode(bytes(data)).decode()}
        return self._json("POST", f"/computers/{name}/sessions/{session_id}/stdin", SESSION_TIMEOUT, json=body)

    def session_signal(self, name: str, session_id: str, signal: str) -> dict:
        return self._json(
            "POST", f"/computers/{name}/sessions/{session_id}/signal", SESSION_TIMEOUT, json={"signal": signal}
        )

    def session_status(self, name: str, session_id: str) -> dict:
        return self._json("GET", f"/computers/{name}/sessions/{session_id}/status", STATUS_TIMEOUT)

    def exec(self, name: str, cmd: list[str], timeout: int = 60) -> tuple[int, bytes, bytes]:
        body = self._json(
            "POST", f"/computers/{name}/exec", timeout + EXEC_MARGIN, json={"cmd": cmd, "timeout": timeout}
        )
        return int(body["exit_code"]), base64.b64decode(body["stdout"]), base64.b64decode(body["stderr"])

    def write_file(self, name: str, path: str, data: bytes, mode: str = "0644") -> dict:
        body = {"path": path, "data": base64.b64encode(bytes(data)).decode(), "mode": mode}
        return self._json("POST", f"/computers/{name}/files", FILES_TIMEOUT, json=body)

    def read_file(self, name: str, path: str) -> bytes:
        return self._send("GET", f"/computers/{name}/files", FILES_TIMEOUT, params={"path": path}).content

    def list_files(self, name: str, path: str) -> list[dict]:
        return self._json("GET", f"/computers/{name}/files", FILES_TIMEOUT, params={"path": path})

    def proxy_url(self, name: str, port: int, path: str = "") -> str:
        return f"{self.base_url}/computers/{name}/proxy/{port}/{path.lstrip('/')}"

    async def session_stream(
        self, name: str, session_id: str, replay: bool = False, out: int | None = None, err: int | None = None
    ) -> AsyncIterator[tuple[str, bytes, int | None]]:
        timeout = httpx.Timeout(
            connect=STREAM_CONNECT_TIMEOUT, read=None, write=SESSION_TIMEOUT, pool=STREAM_CONNECT_TIMEOUT
        )
        url = f"{self.base_url}/computers/{name}/sessions/{session_id}/stream"
        params: dict[str, str] = {"replay": "true" if replay else "false"}
        if out is not None:
            params["out"] = str(out)
        if err is not None:
            params["err"] = str(err)
        try:
            async with (
                httpx.AsyncClient(transport=self._async_transport, timeout=timeout) as client,
                client.stream("GET", url, headers=self._headers(), params=params) as response,
            ):
                if response.status_code >= 400:
                    await response.aread()
                    raise _error(response)
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        frame = json.loads(line)
                        payload = base64.b64decode(frame.get("data") or "")
                    except (ValueError, TypeError, AttributeError):
                        continue
                    offset = frame.get("offset")
                    yield str(frame.get("stream") or "stdout"), payload, offset if isinstance(offset, int) else None
        except httpx.TransportError as exc:
            raise ComputersRunnerUnavailable(str(exc)) from exc

    async def session_stdin_async(self, name: str, session_id: str, data: bytes) -> dict:
        body = {"data": base64.b64encode(bytes(data)).decode()}
        try:
            async with httpx.AsyncClient(transport=self._async_transport, timeout=SESSION_TIMEOUT) as client:
                response = await client.post(
                    f"{self.base_url}/computers/{name}/sessions/{session_id}/stdin",
                    headers=self._headers(),
                    json=body,
                )
        except httpx.TransportError as exc:
            raise ComputersRunnerUnavailable(str(exc)) from exc
        if response.status_code >= 400:
            raise _error(response)
        return response.json()


def runner_client() -> ComputersRunnerClient:
    from src.computers.config import settings

    return ComputersRunnerClient(settings().runner_url, os.environ.get("APPS_RUNNER_TOKEN", ""))
