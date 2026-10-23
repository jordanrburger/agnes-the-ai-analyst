from __future__ import annotations

import time
from urllib.parse import urlparse

import httpx

MAX_RESPONSE_BYTES = 1 << 20
REQUEST_TIMEOUT_S = 60.0


def _open(url: str) -> tuple[httpx.Client, str, dict[str, str], dict[str, str]]:
    from app.chat.webhook_delivery import _host_header, _pinned_url, validate_and_resolve

    pinned_ip = validate_and_resolve(url)
    parsed = urlparse(url)
    client = httpx.Client(timeout=REQUEST_TIMEOUT_S, trust_env=False)
    return client, _pinned_url(url, pinned_ip), {"Host": _host_header(parsed)}, {"sni_hostname": parsed.hostname or ""}


def send(method: str, url: str, headers: dict[str, str], content: bytes | None = None) -> tuple[int, bytes]:
    client, target, base_headers, extensions = _open(url)
    deadline = time.monotonic() + REQUEST_TIMEOUT_S
    with (
        client,
        client.stream(
            method,
            target,
            content=content,
            headers={**headers, **base_headers},
            extensions=extensions,
            follow_redirects=False,
        ) as response,
    ):
        status = response.status_code
        chunks: list[bytes] = []
        read = 0
        for chunk in response.iter_bytes():
            chunks.append(chunk)
            read += len(chunk)
            if read >= MAX_RESPONSE_BYTES:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("response body exceeded the request deadline")
    return status, b"".join(chunks)[:MAX_RESPONSE_BYTES]
