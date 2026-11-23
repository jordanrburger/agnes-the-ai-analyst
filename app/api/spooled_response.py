from __future__ import annotations

import tempfile
from typing import IO

import anyio
from fastapi.responses import StreamingResponse

from connectors.keboola.storage_api import get_temp_root

SPOOL_CHUNK_BYTES = 64 * 1024


class SpoolStorageError(RuntimeError):
    pass


def new_spool() -> IO[bytes]:
    try:
        return tempfile.TemporaryFile(dir=get_temp_root(strict=True))
    except OSError as exc:
        raise SpoolStorageError(f"cannot create a response spool file: {exc}") from exc


class SpooledResponse(StreamingResponse):
    def __init__(self, spool: IO[bytes], *, headers: dict[str, str] | None = None, **kwargs) -> None:
        self._spool = spool
        size = spool.seek(0, 2)
        spool.seek(0)

        def chunks():
            while chunk := spool.read(SPOOL_CHUNK_BYTES):
                yield chunk

        super().__init__(chunks(), headers={**(headers or {}), "Content-Length": str(size)}, **kwargs)

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(self._spool.close)
