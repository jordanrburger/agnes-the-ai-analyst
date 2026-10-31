from __future__ import annotations

import secrets

from fastapi import Request, Response

WEB_CSRF_COOKIE = "web_csrf"


def get_or_mint_web_csrf(request: Request) -> str:
    return request.cookies.get(WEB_CSRF_COOKIE) or secrets.token_urlsafe(32)


def set_web_csrf_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        WEB_CSRF_COOKIE,
        token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path="/",
    )


def refresh_web_csrf_cookie(response: Response, request: Request, token: str) -> None:
    if request.cookies.get(WEB_CSRF_COOKIE):
        return
    set_web_csrf_cookie(response, request, token)


def web_csrf_ok(request: Request, supplied: str) -> bool:
    cookie_token = request.cookies.get(WEB_CSRF_COOKIE, "")
    return (
        bool(supplied)
        and bool(cookie_token)
        and secrets.compare_digest(supplied.encode("utf-8"), cookie_token.encode("utf-8"))
    )
