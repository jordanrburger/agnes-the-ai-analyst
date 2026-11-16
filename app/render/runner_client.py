from __future__ import annotations

import os
from typing import Any

import httpx


class RenderRunnerError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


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
    except httpx.HTTPError as exc:
        raise RenderRunnerError("runner_unavailable") from exc
    if response.status_code >= 400:
        raise RenderRunnerError(_detail(response))
    return response.json()


def image_state(base_image: str) -> dict[str, Any]:
    return _call("GET", "/renders/image", params={"base_image": base_image}, timeout=15)


def ensure_image(base_image: str) -> dict[str, Any]:
    state = image_state(base_image)
    if state.get("state") in ("missing", "failed"):
        state = _call("POST", "/renders/image", json={"base_image": base_image}, timeout=15)
    return state


def run(spec: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    return _call("POST", "/renders/run", json=spec, timeout=timeout)
