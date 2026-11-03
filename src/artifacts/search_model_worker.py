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


def _call(request: dict[str, Any]) -> tuple[bytes, bytes]:
    timeout = float(request["timeout"])
    deadline = time.monotonic() + timeout
    limit = int(request["max_bytes"])
    received = bytearray()
    try:
        with (
            httpx.Client(
                headers=request["headers"],
                timeout=httpx.Timeout(timeout),
                limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
                follow_redirects=False,
            ) as client,
            client.stream("POST", request["url"], json=request["body"]) as response,
        ):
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
    except httpx.HTTPError as exc:
        return ERROR, f"search model call failed: {type(exc).__name__}".encode()
    return OK, bytes(received)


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
