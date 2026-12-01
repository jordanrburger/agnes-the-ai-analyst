from __future__ import annotations

import os
from typing import Any

import httpx


class RenderRunnerError(RuntimeError):
    def __init__(self, code: str, *, sent: bool = True) -> None:
        super().__init__(code)
        self.code = code
        self.sent = sent


def _base() -> tuple[str, dict[str, str]]:
    url = os.environ.get("APPS_RUNNER_URL", "http://apps-runner:8600").rstrip("/")
    return url, {"X-Runner-Token": os.environ.get("APPS_RUNNER_TOKEN", "")}


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return f"runner_http_{response.status_code}"
    detail = body.get("detail") if isinstance(body, dict) else None
    return str(detail) if isinstance(detail, str) else f"runner_http_{response.status_code}"


def _call(method: str, path: str, *, json: dict | None = None, params: dict | None = None, timeout: float) -> Any:
    url, headers = _base()
    try:
        response = httpx.request(method, f"{url}{path}", json=json, params=params, headers=headers, timeout=timeout)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise RenderRunnerError("runner_unavailable", sent=False) from exc
    except httpx.HTTPError as exc:
        raise RenderRunnerError("runner_unavailable") from exc
    if response.status_code >= 400:
        raise RenderRunnerError(_detail(response))
    return response.json()


def run(spec: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    return _call("POST", "/renders/run", json=spec, timeout=timeout)


def preview_shot(spec: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    return _call("POST", "/previews/shot", json=spec, timeout=timeout)


def preview_recycle(reason: str) -> dict[str, Any]:
    return _call("POST", "/previews/recycle", json={"reason": reason}, timeout=60)


def preview_status() -> dict[str, Any]:
    return _call("GET", "/previews/status", timeout=5)
