from __future__ import annotations

import io
import logging
import tempfile
from typing import IO

import anyio
from fastapi.responses import StreamingResponse

from connectors.keboola.storage_api import get_temp_root

logger = logging.getLogger(__name__)

SPOOL_CHUNK_BYTES = 64 * 1024


class SpoolStorageError(RuntimeError):
    pass


def new_spool() -> IO[bytes]:
    try:
        return tempfile.TemporaryFile(dir=get_temp_root(strict=True))
    except OSError as exc:
        raise SpoolStorageError(f"cannot create a response spool file: {exc}") from exc


class SpoolSink(io.RawIOBase):
    def __init__(self, spool: IO[bytes]) -> None:
        super().__init__()
        self._spool = spool

    @property
    def closed(self) -> bool:
        return self._spool.closed

    def writable(self) -> bool:
        return True

    def close(self) -> None:
        return None

    def write(self, data) -> int:
        try:
            return self._spool.write(data)
        except OSError as exc:
            raise SpoolStorageError(f"cannot write the response spool file: {exc}") from exc

    def tell(self) -> int:
        try:
            return self._spool.tell()
        except OSError as exc:
            raise SpoolStorageError(f"cannot read the response spool position: {exc}") from exc

    def flush(self) -> None:
        try:
            self._spool.flush()
        except OSError as exc:
            raise SpoolStorageError(f"cannot flush the response spool file: {exc}") from exc


def rewind_spool(spool: IO[bytes]) -> int:
    try:
        size = spool.seek(0, 2)
        spool.seek(0)
    except OSError as exc:
        raise SpoolStorageError(f"cannot rewind the response spool file: {exc}") from exc
    return size


def read_spool(spool: IO[bytes], start: int, length: int) -> bytes:
    try:
        spool.seek(start)
        return spool.read(length)
    except OSError as exc:
        raise SpoolStorageError(f"cannot read the response spool file: {exc}") from exc


def discard_spool(spool: IO[bytes]) -> None:
    try:
        spool.close()
    except OSError:
        logger.warning("closing a discarded response spool file failed", exc_info=True)


class SpooledResponse(StreamingResponse):
    def __init__(self, spool: IO[bytes], *, headers: dict[str, str] | None = None, **kwargs) -> None:
        self._spool = spool
        size = rewind_spool(spool)

        def chunks():
            while chunk := spool.read(SPOOL_CHUNK_BYTES):
                yield chunk

        super().__init__(chunks(), headers={**(headers or {}), "Content-Length": str(size)}, **kwargs)

    def discard(self) -> None:
        discard_spool(self._spool)

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(discard_spool, self._spool)
