from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from starlette.responses import StreamingResponse

from src.artifacts.transfer_export import remove_export

CHUNK = 1 << 20


class TempFileResponse(StreamingResponse):
    """Streams a finished temp file and deletes it however the response ends.

    Cleanup sits in a ``finally`` around the whole ASGI call, so a client
    that disconnects, a failed send or a cancelled request still removes the
    file; Range requests are not supported and get the whole file.
    """

    def __init__(self, path: str, *, filename: str, size: int, media_type: str = "application/zip") -> None:
        self._path = path
        super().__init__(
            self._chunks(),
            media_type=media_type,
            headers={"Content-Length": str(size), "Content-Disposition": f'attachment; filename="{filename}"'},
        )

    def _chunks(self) -> Iterator[bytes]:
        with open(self._path, "rb") as handle:
            while chunk := handle.read(CHUNK):
                yield chunk

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            remove_export(self._path)
