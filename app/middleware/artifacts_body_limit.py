"""Cap the request body of Artifacts write routes before it is buffered.

``max_html_bytes`` is otherwise checked only after the whole JSON body was
parsed, so a multi-GB POST would exhaust memory first. The cap is
``6 * max_html_bytes + 1 MiB``: html plus an optional markdown_source, each
up to ``max_html_bytes`` of UTF-8, times 3 because a client that escapes
non-ASCII (``ensure_ascii``) spends six bytes on ``\u00e9`` where UTF-8
spends two, plus JSON overhead. A body a valid publish can produce is never
refused here; the exact limits stay the service's. Read from
``artifacts_limits()`` on every request so an admin change applies without a
restart.

Pure ASGI: rejects on ``Content-Length`` up front, and counts streamed bytes
for a chunked body with no (or a lying) ``Content-Length``.
"""

from __future__ import annotations

import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.artifacts.covers import MAX_BASE64_CHARS

_METHODS = {"POST", "PUT", "PATCH"}
_PREFIXES = ("/api/artifacts", "/api/mcp")
_OVERHEAD = 1024 * 1024
#: Worst common JSON-escaping growth over UTF-8 (a 2-byte char as ``\uXXXX``).
_ESCAPE_FACTOR = 3


_WORKING_COPY_PREFIX = "/api/artifacts/working-copies"
_WORKING_COPY_OVERHEAD = 64 * 1024
_PUBLISH_SUFFIX = "/publish"
_PUBLISH_OVERHEAD = 256 * 1024


def _is_working_copy_publish(path: str) -> bool:
    return path.startswith(_WORKING_COPY_PREFIX + "/") and path.endswith(_PUBLISH_SUFFIX)


_SHEET_APPLY_OVERHEAD = 1024 * 1024
_SHEET_UPLOAD_OVERHEAD = 64 * 1024


def _sheet_route(path: str) -> str | None:
    if path == "/api/artifacts/sheets":
        return "upload"
    parts = path.split("/")
    if len(parts) == 6 and parts[:3] == ["", "api", "artifacts"] and parts[4] == "sheet":
        return {"apply": "apply", "import": "upload"}.get(parts[5])
    return None


def _is_asset_upload(path: str) -> bool:
    parts = path.split("/")
    return len(parts) == 5 and parts[:3] == ["", "api", "artifacts"] and parts[4] == "assets"


def _body_cap(path: str = "") -> int:
    from app.instance_config import artifacts_limits

    limits = artifacts_limits()
    sheet = _sheet_route(path)
    if sheet == "apply":
        return _ESCAPE_FACTOR * int(limits["max_sheet_diff_bytes"]) + _SHEET_APPLY_OVERHEAD
    if sheet == "upload":
        return int(limits["max_sheet_import_bytes"]) + _SHEET_UPLOAD_OVERHEAD
    if _is_asset_upload(path):
        return int(limits["max_asset_bytes"])
    if _is_working_copy_publish(path):
        return MAX_BASE64_CHARS + _PUBLISH_OVERHEAD
    if path == _WORKING_COPY_PREFIX or path.startswith(_WORKING_COPY_PREFIX + "/"):
        text_cap = min(int(limits["max_html_bytes"]), int(limits["max_working_copy_bytes"]))
        return _ESCAPE_FACTOR * text_cap + _WORKING_COPY_OVERHEAD
    return 2 * _ESCAPE_FACTOR * int(limits["max_html_bytes"]) + _OVERHEAD


def _binding_text_setting(path: str) -> str:
    from app.instance_config import artifacts_limits

    if path == _WORKING_COPY_PREFIX or path.startswith(_WORKING_COPY_PREFIX + "/"):
        limits = artifacts_limits()
        if int(limits["max_working_copy_bytes"]) < int(limits["max_html_bytes"]):
            return "max_working_copy_bytes"
    return "max_html_bytes"


class ArtifactsBodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if (
            scope["type"] != "http"
            or scope.get("method") not in _METHODS
            or not any(path == prefix or path.startswith(prefix + "/") for prefix in _PREFIXES)
        ):
            await self.app(scope, receive, send)
            return

        cap = _body_cap(path)
        for k, v in scope.get("headers", []):
            if k == b"content-length":
                try:
                    declared = int(v)
                except ValueError:
                    declared = 0
                if declared > cap:
                    await self._refuse(send, cap, path)
                    return
                break

        seen = 0
        refused = False

        async def counting_receive() -> Message:
            nonlocal seen, refused
            if refused:
                return {"type": "http.disconnect"}
            message = await receive()
            # Only a body message carries ``body``; a disconnect adds 0.
            seen += len(message.get("body", b""))
            if seen > cap:
                # Answer 413 ourselves (a handler that reads the body
                # swallows any exception raised here), then present the
                # app with a disconnect; whatever it sends afterwards is
                # dropped by `guarded_send`.
                refused = True
                await self._refuse(send, cap, path)
                return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            if not refused:
                await send(message)

        await self.app(scope, counting_receive, guarded_send)

    @staticmethod
    async def _refuse(send: Send, cap: int, path: str = "") -> None:
        if _is_asset_upload(path):
            hint = "raise artifacts.limits.max_asset_bytes in /admin/server-config"
        elif _is_working_copy_publish(path):
            hint = "use a smaller cover image"
        elif _sheet_route(path) == "apply":
            hint = "send a smaller change, or ask an admin to raise artifacts.limits.max_sheet_diff_bytes"
        elif _sheet_route(path) == "upload":
            hint = "upload a smaller xlsx file, or ask an admin to raise artifacts.limits.max_sheet_import_bytes"
        else:
            hint = (
                "split the document, or ask an admin to raise "
                f"artifacts.limits.{_binding_text_setting(path)} in /admin/server-config"
            )
        body = json.dumps(
            {
                "detail": {
                    "error": "too_large",
                    "message": f"request body is over the {cap} byte limit",
                    "hint": hint,
                }
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": body})
