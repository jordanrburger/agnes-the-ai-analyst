from __future__ import annotations

import base64
import json
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl

Response = tuple[int, dict[str, str], bytes]

VENDORS = ("entra", "okta", "google", "workday", "personio")
DEFAULT_PAGE_SIZE = 100


def json_response(
    status: int, body: Any, headers: dict[str, str] | None = None, content_type: str = "application/json"
) -> Response:
    out = {"Content-Type": content_type}
    out.update(headers or {})
    return status, out, json.dumps(body).encode()


def form(body: bytes) -> dict[str, str]:
    return dict(parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True))


def bearer(headers: dict[str, str]) -> str | None:
    value = headers.get("authorization", "")
    scheme, _, token = value.partition(" ")
    if scheme.lower() in ("bearer", "dpop") and token:
        return token.strip()
    return None


def request_id() -> str:
    return str(uuid.uuid4())


def now_http() -> str:
    return datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")


def encode_token(payload: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_token(token: str) -> dict | None:
    try:
        padded = token + "=" * (-len(token) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def jwt_claims(token: str) -> tuple[dict, dict] | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        out = []
        for part in parts[:2]:
            padded = part + "=" * (-len(part) % 4)
            value = json.loads(base64.urlsafe_b64decode(padded.encode()))
            if not isinstance(value, dict):
                return None
            out.append(value)
    except (ValueError, TypeError):
        return None
    return out[0], out[1]


def page_size(requested: str | None, flags: dict, maximum: int, default: int = DEFAULT_PAGE_SIZE) -> int:
    forced = flags.get("page_size")
    if forced:
        return int(forced)
    try:
        value = int(requested) if requested else default
    except ValueError:
        value = default
    return max(1, min(value, maximum))


def take_counter(flags: dict, name: str) -> bool:
    remaining = flags.get(name, 0)
    if remaining and remaining > 0:
        flags[name] = remaining - 1
        return True
    return False


def parse_select(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def apply_fields_mask(data: Any, mask: str | None) -> Any:
    if not mask:
        return data
    tree = _parse_mask(mask)
    return _project(data, tree)


def _parse_mask(mask: str) -> dict:
    root: dict = {}
    stack = [root]
    token = ""
    last_key = None

    def flush() -> None:
        nonlocal token, last_key
        name = token.strip()
        if name:
            stack[-1].setdefault(name, {})
            last_key = name
        token = ""

    for char in mask:
        if char == ",":
            flush()
        elif char == "(":
            flush()
            child = stack[-1].setdefault(last_key, {})
            stack.append(child)
        elif char == ")":
            flush()
            stack.pop()
            last_key = None
        else:
            token += char
    flush()
    return root


def _project(data: Any, tree: dict) -> Any:
    if isinstance(data, list):
        return [_project(item, tree) for item in data]
    if not isinstance(data, dict) or not tree:
        return data
    return {key: _project(data[key], sub) for key, sub in tree.items() if key in data}
