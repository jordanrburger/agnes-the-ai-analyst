"""Arrow IPC serialization helpers for /api/v2/scan responses.

Server side serializes a pyarrow.Table to IPC stream bytes; client side
deserializes back. Content-Type is `application/vnd.apache.arrow.stream`.
"""

from __future__ import annotations

import io
import logging
from contextlib import contextmanager
from typing import IO, Protocol

import pyarrow as pa

logger = logging.getLogger(__name__)

CONTENT_TYPE = "application/vnd.apache.arrow.stream"


class IpcSink(Protocol):
    @property
    def closed(self) -> bool: ...

    def write(self, data, /) -> int: ...

    def tell(self) -> int: ...


def arrow_table_to_ipc_bytes(source: pa.Table | pa.RecordBatchReader) -> bytes:
    """Serialize a pyarrow.Table or RecordBatchReader to Arrow IPC stream bytes."""
    sink = io.BytesIO()
    if isinstance(source, pa.RecordBatchReader):
        with pa.ipc.new_stream(sink, source.schema) as writer:
            for batch in source:
                writer.write_batch(batch)
    else:
        with pa.ipc.new_stream(sink, source.schema) as writer:
            for batch in source.to_batches():
                writer.write_batch(batch)
    return sink.getvalue()


def write_ipc_capped(
    source: pa.Table | pa.RecordBatchReader,
    max_bytes: int,
    sink: IpcSink,
) -> tuple[bool, int]:
    """Serialize to Arrow IPC stream bytes, truncating near `max_bytes`.

    Streams batch-by-batch, so a RecordBatchReader (what duckdb>=1.5
    `.arrow()` returns) is consumed only up to the cap — an over-cap result
    is never fully materialized in memory. A batch that would cross the cap
    is sliced proportionally (avg-bytes-per-row heuristic, same approximation
    the old Table-only truncation used), so the cap is approximate: rows of
    very uneven width can carry the result well past it.

    Returns ``(truncated, rows_written)`` (Devin review, PR #2618, round 6):
    previously this returned only the bytes, with no signal that the
    result was cut short at all — a caller (like `agnes pull`'s
    auto-snapshot, which can permit a fetch several times larger than this
    cap) had no way to tell a complete Arrow stream from a silently
    truncated prefix, and so could store an incomplete table as if it were
    whole. `truncated` records that the loop stopped at the budget or sliced
    a batch: every dropped row sets it, and because a slice is sized by
    average row width it can also mark a last batch that fit whole. Telling
    them apart can pull one batch past the cap. A last batch that fits by
    `nbytes` but whose IPC framing crosses the cap leaves it `False`.
    `rows_written` is the row count of the stream, so a caller never has to
    decode the stream again just to count them. The cap counts the bytes
    written to `sink` from its position at the call.

    Reading stops at the cap: at most one batch past it is requested from the
    reader, though a BigQuery Storage download behind `/api/v2/scan` may
    already have more pages prefetched. `close()` does not stop
    that download by itself — pyarrow keeps the Python iterator until the
    reader is released — so a caller must not hold the reader afterwards.
    """
    is_reader = isinstance(source, pa.RecordBatchReader)
    batches = source if is_reader else source.to_batches()
    truncated = False
    rows = 0
    try:
        start = sink.tell()
        with finalized(pa.ipc.new_stream(sink, source.schema)) as writer:
            for batch in batches:
                budget = max_bytes - (sink.tell() - start)
                if budget <= 0:
                    truncated = True
                    break
                if batch.num_rows and batch.nbytes > budget:
                    truncated = True
                    avg = max(1, batch.nbytes // batch.num_rows)
                    keep = budget // avg
                    if keep > 0:
                        # slice() clamps to the batch; count what was written.
                        sliced = batch.slice(0, keep)
                        writer.write_batch(sliced)
                        rows += sliced.num_rows
                    break
                writer.write_batch(batch)
                rows += batch.num_rows
    except BaseException:
        if is_reader:
            try:
                source.close()
            except Exception:
                logger.warning("closing a failed Arrow reader raised", exc_info=True)
        raise
    if is_reader:
        source.close()
    return truncated, rows


@contextmanager
def finalized(writer):
    try:
        yield writer
    except BaseException:
        try:
            writer.close()
        except Exception:
            logger.warning("closing a failed Arrow writer raised", exc_info=True)
        raise
    writer.close()


def parse_ipc_bytes(data: bytes | IO[bytes]) -> pa.Table:
    """Deserialize an Arrow IPC stream, as bytes or a readable binary file, to a pyarrow.Table."""
    reader = pa.ipc.open_stream(io.BytesIO(data) if isinstance(data, bytes) else data)
    return reader.read_all()
