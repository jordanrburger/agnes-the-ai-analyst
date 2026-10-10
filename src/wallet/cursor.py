import base64
import binascii
import hashlib
import json
import re
from datetime import date, datetime
from typing import Any

CURSOR_VERSION = 1
MAX_TOKEN_LENGTH = 1024
MAX_ID_LENGTH = 200
_TOKEN = re.compile(r"[A-Za-z0-9_-]+")
_SORT_VALUE_TAG = {"reserved_at": "dt", "occurred_at": "dt", "created_at": "dt", "amount": "int"}


class InvalidCursor(ValueError):
    code = "invalid_cursor"


def _encode_value(value: Any) -> list[Any]:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise TypeError("cursor datetimes must be timezone-aware")
        return ["dt", value.isoformat()]
    if isinstance(value, int) and not isinstance(value, bool):
        return ["int", value]
    raise TypeError(f"unsupported cursor value {type(value).__name__}")


def _decode_value(raw: Any) -> datetime | int:
    if not isinstance(raw, list) or len(raw) != 2:
        raise InvalidCursor("malformed cursor value")
    tag, value = raw
    if tag == "int" and isinstance(value, int) and not isinstance(value, bool):
        return value
    if tag == "dt" and isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            raise InvalidCursor("malformed cursor time") from None
        if parsed.tzinfo is None:
            raise InvalidCursor("cursor time has no timezone")
        return parsed
    raise InvalidCursor("malformed cursor value")


def encode_cursor(sort: str, order: str, filters_hash: str, value: Any, id: str) -> str:
    encoded = _encode_value(value)
    if encoded[0] != _SORT_VALUE_TAG.get(sort):
        raise TypeError(f"cursor value does not match sort {sort!r}")
    payload = [CURSOR_VERSION, sort, order, filters_hash, encoded, id]
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(token: str, *, sort: str, order: str, filters_hash: str) -> tuple[datetime | int, str]:
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LENGTH or not _TOKEN.fullmatch(token):
        raise InvalidCursor("malformed cursor")
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        payload = json.loads(raw.decode())
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise InvalidCursor("malformed cursor") from None
    if not isinstance(payload, list) or len(payload) != 6:
        raise InvalidCursor("malformed cursor")
    version, c_sort, c_order, c_hash, c_value, c_id = payload
    if version != CURSOR_VERSION:
        raise InvalidCursor("unsupported cursor version")
    if not isinstance(c_id, str) or not c_id or len(c_id) > MAX_ID_LENGTH:
        raise InvalidCursor("malformed cursor id")
    value = _decode_value(c_value)
    if c_value[0] != _SORT_VALUE_TAG.get(sort):
        raise InvalidCursor("cursor value does not match its sort")
    if c_sort != sort or c_order != order or c_hash != filters_hash:
        raise InvalidCursor("cursor belongs to another sort, order or filter")
    return value, c_id


def _canonical(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, list | tuple | set | frozenset):
        return sorted((_canonical(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(value, dict):
        return {str(k): _canonical(v) for k, v in value.items()}
    return value


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, list | tuple | set | frozenset | dict | str) and not value)


def filters_hash(filters: dict[str, Any]) -> str:
    kept = {str(k): _canonical(v) for k, v in filters.items() if not _is_empty(v)}
    digest = hashlib.sha256(json.dumps(kept, sort_keys=True, separators=(",", ":")).encode())
    return digest.hexdigest()[:32]
