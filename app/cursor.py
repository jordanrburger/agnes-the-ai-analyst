"""Opaque offset cursors for paged reads (Library rows, and any future
offset-paged API in the same family).

Opaque on purpose: the value is ours to change (offset today, a keyset
tomorrow) without a client that stored one breaking, and a client that
builds its own cannot skip the validation the decoder does.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from typing import NoReturn

from fastapi import HTTPException

_PREFIX = "o:"

#: Keyset cursors (`encode_id_cursor`) carry a row id rather than an
#: offset, under their own prefix so the two can never be mistaken for one
#: another: an offset decoded as a row id (or the reverse) would silently
#: page the wrong thing instead of answering `invalid_cursor`.
_ID_PREFIX = "k:"

#: Composite-key cursors (`encode_key_cursor`) carry every component of the
#: ordering, under their own prefix for the same reason.
_KEY_PREFIX = "t:"

#: Field separator inside a cursor payload. ASCII Unit Separator: it cannot
#: occur in an id, an ISO timestamp or any other ordering component we
#: encode, and `encode_*` refuses a part that contains it rather than
#: producing a cursor that decodes into a different shape.
_SEP = "\x1f"

MAX_OFFSET = 2**53 - 1

MAX_INT4 = 2**31 - 1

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


def encode_id_cursor(row_id: str, *, scope: str = "") -> str:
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
    if _SEP in scope or _SEP in row_id:
        raise ValueError("cursor parts must not contain the separator")
    return base64.urlsafe_b64encode(f"{_ID_PREFIX}{scope}{_SEP}{row_id}".encode()).decode().rstrip("=")


def decode_id_cursor(cursor: str | None, *, scope: str = "") -> str | None:
    """Row id for a keyset `cursor`, or `None` when it is absent (start of
    the sequence).

    Raises ValueError on junk — including an OFFSET cursor (a different kind
    of position entirely) and a cursor issued for a DIFFERENT `scope`. The
    scope is what binds a cursor to the collection it names a position in:
    a messages cursor carries its conversation id, so one conversation's
    cursor replayed against another is refused instead of resolving that
    other conversation's row and silently skipping messages (Devin Review on
    #2529, round 5)."""
    if not cursor:
        return None
    raw = _decode_payload(cursor)
    if not raw.startswith(_ID_PREFIX):
        raise ValueError("malformed cursor")
    payload = raw[len(_ID_PREFIX) :]
    cursor_scope, sep, row_id = payload.partition(_SEP)
    if not sep or not row_id or cursor_scope != scope:
        raise ValueError("malformed cursor")
    return row_id


def encode_key_cursor(parts: Sequence[str]) -> str:
    """A keyset cursor over a COMPOSITE ordering key — every component of
    the sort, in the order the list sorts by, ending with a value that makes
    it unique (a row id).

    For a list whose order is rebuilt per request (the conversations list:
    pinned first, then last message, then start), an offset cursor is not a
    position at all — a conversation pinned or answered between two pages
    shifts the whole list under it, and the next page repeats or skips rows
    (Devin Review on #2529, round 5). Comparing sort keys instead means the
    next page is "everything that sorts after this row", which no longer
    depends on how many rows precede it.
    """
    if not parts:
        raise ValueError("a key cursor needs at least one part")
    if any(_SEP in part for part in parts):
        raise ValueError("cursor parts must not contain the separator")
    raw = _KEY_PREFIX + _SEP.join(parts)
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_key_cursor(cursor: str | None, *, parts: int) -> tuple[str, ...] | None:
    """The composite key in `cursor`, or `None` when it is absent. Raises
    ValueError on junk, on an offset/id cursor, and on a key of the wrong
    width (a cursor minted by an older, differently-ordered version of the
    same list must not be applied to the new ordering)."""
    if not cursor:
        return None
    raw = _decode_payload(cursor)
    if not raw.startswith(_KEY_PREFIX):
        raise ValueError("malformed cursor")
    key = tuple(raw[len(_KEY_PREFIX) :].split(_SEP))
    if len(key) != parts:
        raise ValueError("malformed cursor")
    return key


def decode_offset(cursor: str | None) -> int:
    try:
        return decode_cursor(cursor)
    except ValueError:
        raise_invalid_cursor()


def offset_envelope(rows: list, *, total: int, offset: int) -> dict:
    end = offset + len(rows)
    has_more = end < total
    return {
        "data": rows,
        "has_more": has_more,
        "next_cursor": encode_cursor(end) if has_more and rows else None,
        "total": total,
    }
