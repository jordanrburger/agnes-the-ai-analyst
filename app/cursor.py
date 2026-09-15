"""Opaque offset cursors for paged reads (Library rows, and any future
offset-paged API in the same family).

Opaque on purpose: the value is ours to change (offset today, a keyset
tomorrow) without a client that stored one breaking, and a client that
builds its own cannot skip the validation the decoder does.
"""

from __future__ import annotations

import base64

_PREFIX = "o:"


def encode_cursor(offset: int) -> str:
    if offset < 0:
        raise ValueError("offset must not be negative")
    return base64.urlsafe_b64encode(f"{_PREFIX}{offset}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> int:
    """Offset for `cursor`, or 0 when it is absent. Raises ValueError on junk."""
    if not cursor:
        return 0
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
    except Exception as exc:
        raise ValueError("malformed cursor") from exc
    if not raw.startswith(_PREFIX):
        raise ValueError("malformed cursor")
    offset_str = raw[len(_PREFIX) :]
    try:
        offset = int(offset_str)
    except ValueError as exc:
        raise ValueError("malformed cursor") from exc
    if offset < 0:
        raise ValueError("malformed cursor")
    return offset
