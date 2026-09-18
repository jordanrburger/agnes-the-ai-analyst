"""Opaque offset cursors for paged reads (Library rows, and any future
offset-paged API in the same family).

Opaque on purpose: the value is ours to change (offset today, a keyset
tomorrow) without a client that stored one breaking, and a client that
builds its own cannot skip the validation the decoder does.
"""

from __future__ import annotations

import base64
from typing import NoReturn

from fastapi import HTTPException

_PREFIX = "o:"

#: Keyset cursors (`encode_id_cursor`) carry a row id rather than an
#: offset, under their own prefix so the two can never be mistaken for one
#: another: an offset decoded as a row id (or the reverse) would silently
#: page the wrong thing instead of answering `invalid_cursor`.
_ID_PREFIX = "k:"

#: The one `400 invalid_cursor` body every paged route in this family
#: answers with (task-13 final-review I-3) — `agnes library list` and
#: `agnes chat sessions`/`transcript` both parse THIS shape
#: (`cli.commands.library._render_typed_error`,
#: `cli.commands.chat._unwrap_chat_error`); a bare FastAPI `422` has no
#: `{"error", "message"}` for either to read, and degrades to a generic
#: `request_failed` with the real reason gone.
_INVALID_CURSOR_DETAIL = {"error": "invalid_cursor", "message": "Cursor not recognized. Re-run without --cursor."}


def raise_invalid_cursor() -> NoReturn:
    """Raise the one typed `400 invalid_cursor` every paged route in this
    family answers with. Callers still call `decode_cursor` themselves
    (`try: decode_cursor(cursor) except ValueError: raise_invalid_cursor()`)
    rather than folding decode + raise into one function, so a caller that
    needs the offset value keeps a single call site for it."""
    raise HTTPException(status_code=400, detail=dict(_INVALID_CURSOR_DETAIL)) from None


def check_limit(limit: int | None, max_page_size: int) -> None:
    """Raise the shared typed `400 invalid_query` when `limit` is over
    `max_page_size` (task-13 final-review I-3).

    Deliberately NOT expressed as FastAPI `Query(..., le=max_page_size)` —
    that answers a bare `422` with no `{"error", "message"}` body
    (`app/api/library.py`'s original Finding 9, task-2-review), which every
    CLI error renderer in this codebase parses for `detail["error"]`/
    `detail["message"]` and, finding neither, degrades to a generic
    `request_failed` with the real reason (the ceiling itself) gone. Every
    route in the paged-reads family (`GET /api/library`, `GET /api/chat/
    sessions`, `GET /api/chat/sessions/{id}/messages`) validates the range
    itself instead and calls this, so they all answer identically."""
    if limit is not None and limit > max_page_size:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_query",
                "message": f"limit must be between 1 and {max_page_size}",
            },
        )


def encode_cursor(offset: int) -> str:
    if offset < 0:
        raise ValueError("offset must not be negative")
    return base64.urlsafe_b64encode(f"{_PREFIX}{offset}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> int:
    """Offset for `cursor`, or 0 when it is absent. Raises ValueError on junk."""
    if not cursor:
        return 0
    # `_decode_payload` is strict base64 (`validate=True`): the permissive
    # decoder DISCARDS characters outside the alphabet, so a corrupted
    # cursor like `bzox!!` decoded cleanly to `o:1` and was accepted as page
    # two instead of answering `invalid_cursor` (Devin Review on #2529). A
    # cursor is opaque server-issued state — anything that is not exactly
    # what this module emitted is junk.
    raw = _decode_payload(cursor)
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


def _decode_payload(cursor: str) -> str:
    """The decoded text of one cursor — shared by both decoders, including
    the strict base64 validation (see `decode_cursor`)."""
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        return base64.b64decode(padded.encode(), altchars=b"-_", validate=True).decode()
    except Exception as exc:
        raise ValueError("malformed cursor") from exc


def encode_id_cursor(row_id: str) -> str:
    """A KEYSET cursor naming the last row of a page.

    The offset pair above is right for a list the server rebuilds per
    request; it is wrong for a long, append-only sequence read page by page
    (a conversation's messages), where an offset makes every page re-read
    everything before it. A cursor carrying the last row's id lets the
    repository resume on its own `(created_at, id)` keyset — one page of
    work per page of output.
    """
    if not row_id:
        raise ValueError("row id must not be empty")
    return base64.urlsafe_b64encode(f"{_ID_PREFIX}{row_id}".encode()).decode().rstrip("=")


def decode_id_cursor(cursor: str | None) -> str | None:
    """Row id for a keyset `cursor`, or `None` when it is absent (start of
    the sequence). Raises ValueError on junk — including an OFFSET cursor,
    which names a different kind of position entirely."""
    if not cursor:
        return None
    raw = _decode_payload(cursor)
    if not raw.startswith(_ID_PREFIX):
        raise ValueError("malformed cursor")
    row_id = raw[len(_ID_PREFIX) :]
    if not row_id:
        raise ValueError("malformed cursor")
    return row_id
