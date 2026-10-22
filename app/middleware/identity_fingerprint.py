from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.auth.identity_fingerprint import COOKIE, HEADER, fingerprint
from app.auth.view_as import VIEW_AS_COOKIE

_IDENTITY_COOKIES = ("access_token", VIEW_AS_COOKIE)


class IdentityFingerprintMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                self._stamp(scope, message)
            await send(message)

        await self.app(scope, receive, send_wrapper)

    @staticmethod
    def _stamp(scope: Scope, message: Message) -> None:
        from app.auth.public_url import cookie_secure

        if message["status"] >= 400:
            return
        headers = MutableHeaders(scope=message)
        request = Request(scope)
        changes_identity = scope.get("path") == "/auth/logout" or any(
            value.split("=", 1)[0].strip() in _IDENTITY_COOKIES for value in headers.getlist("set-cookie")
        )
        if changes_identity:
            headers.append(
                "set-cookie",
                f"{COOKIE}=; Max-Age=0; Path=/; SameSite=Lax" + ("; Secure" if cookie_secure(request) else ""),
            )
            return
        fp = fingerprint((scope.get("state") or {}).get("user"))
        if fp is None:
            return
        headers[HEADER] = fp
        if request.cookies.get(COOKIE) != fp:
            headers.append(
                "set-cookie",
                f"{COOKIE}={fp}; Path=/; SameSite=Lax" + ("; Secure" if cookie_secure(request) else ""),
            )
