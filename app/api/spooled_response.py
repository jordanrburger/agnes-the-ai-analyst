from __future__ import annotations

import tempfile
from typing import IO

from fastapi.responses import StreamingResponse

from connectors.keboola.storage_api import get_temp_root

SPOOL_CHUNK_BYTES = 64 * 1024


def new_spool() -> IO[bytes]:
    return tempfile.TemporaryFile(dir=get_temp_root(strict=True))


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
            self._spool.close()
