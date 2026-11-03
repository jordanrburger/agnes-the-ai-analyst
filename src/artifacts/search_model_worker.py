from __future__ import annotations

import json
import math
import os
import signal
import struct
import sys
import time
from typing import Any, BinaryIO

import httpx

FRAME = struct.Struct(">Q")
MAX_REQUEST_BYTES = 64 * 1024 * 1024
OK, ERROR, SKIPPED = b"o", b"e", b"s"


def _read_exact(stream: BinaryIO, size: int) -> bytes | None:
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            return None
        data.extend(chunk)
    return bytes(data)


def _request(stream: BinaryIO) -> dict[str, Any] | None:
    header = _read_exact(stream, FRAME.size)
    if header is None:
        return None
    (size,) = FRAME.unpack(header)
    if size > MAX_REQUEST_BYTES:
        return None
    raw = _read_exact(stream, size)
    return json.loads(raw) if raw is not None else None


def _answer(stream: BinaryIO, kind: bytes, payload: bytes) -> None:
    stream.write(FRAME.pack(len(payload) + 1) + kind + payload)
    stream.flush()


_CLIENTS: dict[str, httpx.Client] = {}
MAX_CLIENTS = 4
KEEPALIVE_EXPIRY = 30.0


def _origin(url: str) -> str:
    parts = httpx.URL(url)
    return f"{parts.scheme}://{parts.host}:{parts.port}"


def _client(url: str) -> httpx.Client:
    origin = _origin(url)
    client = _CLIENTS.get(origin)
    if client is None:
        client = httpx.Client(
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=2, keepalive_expiry=KEEPALIVE_EXPIRY),
            follow_redirects=False,
        )
        while len(_CLIENTS) >= MAX_CLIENTS:
            _CLIENTS.pop(next(iter(_CLIENTS))).close()
        _CLIENTS[origin] = client
    return client


def _drop(url: str) -> None:
    client = _CLIENTS.pop(_origin(url), None)
    if client is not None:
        client.close()


def _once(request: dict[str, Any], deadline: float) -> tuple[bytes, bytes]:
    limit = int(request["max_bytes"])
    received = bytearray()
    remaining = max(deadline - time.monotonic(), 0.001)
    client = _client(request["url"])
    with client.stream(
        "POST",
        request["url"],
        json=request["body"],
        headers=request["headers"],
        timeout=httpx.Timeout(remaining),
    ) as response:
        client.cookies.clear()
        if response.status_code != 200:
            return ERROR, f"search model answered {response.status_code}".encode()
        encoding = str(response.headers.get("content-encoding") or "identity").strip().lower()
        if encoding != "identity":
            return ERROR, b"search model answered with an encoded body"
        for chunk in response.iter_raw():
            received.extend(chunk)
            if len(received) > limit:
                return ERROR, b"search model answer is too large"
            if time.monotonic() > deadline:
                return SKIPPED, b"search deadline exhausted"
    return OK, bytes(received)


def _call(request: dict[str, Any]) -> tuple[bytes, bytes]:
    deadline = time.monotonic() + float(request["timeout"])
    try:
        try:
            return _once(request, deadline)
        except (httpx.ConnectError, httpx.PoolTimeout):
            _drop(request["url"])
            if time.monotonic() >= deadline:
                raise
            return _once(request, deadline)
    except httpx.HTTPError as exc:
        _drop(request["url"])
        return ERROR, f"search model call failed: {type(exc).__name__}".encode()


def main() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    answers = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    requests = sys.stdin.buffer
    while True:
        request = _request(requests)
        if request is None:
            return
        signal.alarm(math.ceil(float(request["timeout"])) + 2)
        try:
            kind, payload = _call(request)
        except Exception as exc:  # noqa: BLE001
            kind, payload = ERROR, f"search model call failed: {type(exc).__name__}".encode()
        finally:
            signal.alarm(0)
        request.clear()
        _answer(answers, kind, payload)


if __name__ == "__main__":
    main()
