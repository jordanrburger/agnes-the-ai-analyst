from __future__ import annotations

import threading
import time
import zlib
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy.exc import NoResultFound, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from src.db_pg import bounded_statements
from src.db_transient import is_transient_db_error
from src.repositories import otlp_inbox_repo, users_repo
from src.repositories.otlp_inbox_pg import InboxRow
from src.session_telemetry.ingest import GroupResult, IngestResult, PreparedBatch, ingest, ingest_group, prepare_batch
from src.session_telemetry.otlp import UndecodableBatch

MAX_BODY_BYTES = 8 * 1024 * 1024
MIB = 1024 * 1024
DEFAULT_INBOX_LIMIT_MIB = 512
MIN_INBOX_LIMIT_MIB = 64
MAX_INBOX_LIMIT_MIB = 32768
FAILED_RETENTION = timedelta(days=7)
GZIP = "gzip"
TRANSIENT_ERRORS = (OSError, OperationalError, PoolTimeoutError, NoResultFound)

_FULL_CHECK_SECONDS = 2.0
_NEAR_CAP_CHECK_SECONDS = 0.25
_PENDING_READ_TIMEOUT_MS = 2000
_NEAR_CAP_BYTES = 64 * MIB
_limit_bytes = DEFAULT_INBOX_LIMIT_MIB * MIB
_pending_checked_at = float("-inf")
_pending = 0
_pending_read = threading.Lock()


class InboxFull(Exception):
    pass


class PendingReadTimeout(OSError):
    pass


class BatchTooLarge(UndecodableBatch):
    pass


class ClaimLost(Exception):
    pass


class UnknownOwner(Exception):
    pass


def store_first_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("otlp_store_first"))


def grouped_drain_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("otlp_grouped_drain"))


def inbox_limit_bytes() -> int:
    """The configured telemetry inbox limit in bytes (`session_telemetry.inbox_limit_mib`).

    An unset, non-integer or out-of-range value means the default.
    """
    from app.instance_config import get_value

    raw = get_value("session_telemetry", "inbox_limit_mib", default=DEFAULT_INBOX_LIMIT_MIB)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return DEFAULT_INBOX_LIMIT_MIB * MIB
    if not MIN_INBOX_LIMIT_MIB <= raw <= MAX_INBOX_LIMIT_MIB:
        return DEFAULT_INBOX_LIMIT_MIB * MIB
    return raw * MIB


def is_transient(exc: BaseException) -> bool:
    return isinstance(exc, TRANSIENT_ERRORS) or is_transient_db_error(exc)


def inflate_gzip(data: bytes, limit: int = MAX_BODY_BYTES) -> bytes:
    out = bytearray()
    while True:
        try:
            inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
            out += inflater.decompress(data, limit + 1 - len(out))
        except zlib.error as exc:
            raise UndecodableBatch(f"gzip: {exc}") from exc
        if len(out) > limit or inflater.unconsumed_tail:
            raise BatchTooLarge("inflated batch is larger than the receiver accepts")
        if not inflater.eof:
            raise UndecodableBatch("gzip: truncated stream")
        data = inflater.unused_data
        if not data:
            return bytes(out)


def _read_pending(check_every: float) -> None:
    global _pending, _pending_checked_at, _limit_bytes
    if not _pending_read.acquire(timeout=_PENDING_READ_TIMEOUT_MS / 1000):
        raise PendingReadTimeout("another thread is still reading the pending total")
    try:
        if time.monotonic() - _pending_checked_at < check_every:
            return
        with bounded_statements(_PENDING_READ_TIMEOUT_MS):
            _pending = otlp_inbox_repo().pending_bytes()
        _limit_bytes = inbox_limit_bytes()
        _pending_checked_at = time.monotonic()
    finally:
        _pending_read.release()


def inbox_is_full(incoming: int = 0) -> bool:
    near_cap = _pending + incoming > _limit_bytes - _NEAR_CAP_BYTES
    check_every = min(_FULL_CHECK_SECONDS, _NEAR_CAP_CHECK_SECONDS) if near_cap else _FULL_CHECK_SECONDS
    if time.monotonic() - _pending_checked_at >= check_every:
        _read_pending(check_every)
    return _pending + incoming > _limit_bytes


def accept(signal: str, body: bytes, *, user_id: str, token_id: str | None, folder: str | None, gzipped: bool) -> int:
    global _pending
    if inbox_is_full(len(body)):
        raise InboxFull
    row_id = otlp_inbox_repo().add(
        signal=signal,
        token_id=token_id,
        user_id=user_id,
        folder=folder,
        encoding=GZIP if gzipped else None,
        body=body,
    )
    _pending += len(body)
    return row_id


def process(row: InboxRow) -> IngestResult:
    body = inflate_gzip(row.body) if row.encoding == GZIP else row.body
    user: dict[str, Any] | None = users_repo().get_by_id(row.user_id)
    if user is None:
        raise UnknownOwner(row.user_id)
    inbox = otlp_inbox_repo()
    settled = False

    def settle(conn) -> None:
        nonlocal settled
        if not inbox.delete_claimed_in(conn, row):
            raise ClaimLost(row.id)
        settled = True

    result = ingest(
        row.signal,
        body,
        token_user=user,
        token_id=row.token_id,
        received_at=row.received_at,
        folder=row.folder,
        settle=settle,
    )
    if not settled:
        with inbox.engine.begin() as conn:
            settle(conn)
    return result


def prepare(row: InboxRow, owners: dict[str, dict[str, Any] | None]) -> PreparedBatch:
    body = inflate_gzip(row.body) if row.encoding == GZIP else row.body
    if row.user_id not in owners:
        owners[row.user_id] = users_repo().get_by_id(row.user_id)
    user = owners[row.user_id]
    if user is None:
        raise UnknownOwner(row.user_id)
    return prepare_batch(
        row.signal, body, token_user=user, token_id=row.token_id, received_at=row.received_at, folder=row.folder
    )


def process_group(rows: Sequence[InboxRow], batches: Sequence[PreparedBatch]) -> GroupResult:
    inbox = otlp_inbox_repo()

    def settle(conn) -> None:
        if inbox.delete_claimed_many_in(conn, rows) != len(rows):
            raise ClaimLost([row.id for row in rows])

    return ingest_group(batches, settle)
