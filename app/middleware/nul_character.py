from __future__ import annotations

import json

from starlette.types import ASGIApp, Receive, Scope, Send

from app.middleware.csrf_origin import _DATA_APP_PROXY_PATH_RE

NUL_REFUSAL = {"detail": "Text cannot contain the NUL character (U+0000).", "error": "nul_character"}


def url_has_nul(scope: Scope) -> bool:
    if scope.get("agnes_artifacts_host"):
        return False
    path = scope.get("path", "")
    proxied = _DATA_APP_PROXY_PATH_RE.match(path)
    if proxied:
        from src.data_apps.spec import RESERVED_SLUGS

        slug = proxied.group(0).split("/")[2]
        if slug not in RESERVED_SLUGS:
            return "\x00" in slug
    query = scope.get("query_string") or b""
    return "\x00" in path or b"\x00" in query or b"%00" in query


def is_nul_rejection(exc: BaseException) -> bool:
    import psycopg

    orig = getattr(exc, "orig", exc)
    if isinstance(orig, psycopg.errors.UntranslatableCharacter):
        return "\\u0000" in str(orig)
    return type(orig) is psycopg.DataError and "NUL (0x00)" in str(orig)


class NulCharacterMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not url_has_nul(scope):
            await self.app(scope, receive, send)
            return
        body = json.dumps(NUL_REFUSAL).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 422,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": body})
