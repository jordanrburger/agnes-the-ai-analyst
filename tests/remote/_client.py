from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Self

import httpx

from scripts.rc.scan_secrets import redact

_SAFE_DETAIL_KEYS = ("code", "error", "reason", "kind")
_DETAIL_TEXT_LIMIT = 160


class RemoteClient:
    def __init__(self, base_url: str, token: str | None, timeout_s: float, *, label: str = "anonymous") -> None:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.base_url = base_url
        self.label = label
        self._client = httpx.Client(base_url=base_url, headers=headers, timeout=timeout_s, follow_redirects=False)

    def __repr__(self) -> str:
        return f"RemoteClient(base_url={self.base_url!r}, label={self.label!r})"

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        return self._client.request(method, path, **kwargs)

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("PUT", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("DELETE", path, **kwargs)

    @contextmanager
    def stream(self, method: str, path: str, **kwargs: Any) -> Iterator[httpx.Response]:
        with self._client.stream(method, path, **kwargs) as response:
            yield response


def json_or_none(response: httpx.Response) -> Any:
    try:
        return response.json()
    except (json.JSONDecodeError, ValueError):
        return None


def error_code(response: httpx.Response) -> str | None:
    body = json_or_none(response)
    if not isinstance(body, dict):
        return None
    detail = body.get("detail", body)
    if isinstance(detail, dict):
        for key in _SAFE_DETAIL_KEYS:
            if isinstance(detail.get(key), str):
                return redact(detail[key])[:_DETAIL_TEXT_LIMIT]
        return None
    if isinstance(detail, str):
        return redact(detail)[:_DETAIL_TEXT_LIMIT]
    return None


def brief(response: httpx.Response) -> str:
    parts = [f"{response.request.method} {response.request.url.path}", f"status={response.status_code}"]
    if response.status_code >= 400:
        code = error_code(response)
        if code:
            parts.append(f"detail={code!r}")
    if response.is_redirect:
        location = response.headers.get("location", "")
        parts.append(f"location_path={httpx.URL(location).path!r}")
    return " ".join(parts)
