from __future__ import annotations

import secrets

from fastapi import Request, Response

WEB_CSRF_COOKIE = "web_csrf"


def get_or_mint_web_csrf(request: Request) -> str:
    """Double-submit CSRF token for state-changing web form POSTs (F2).

    Reuses the caller's existing ``web_csrf`` cookie value when present so
    several open tabs keep working; otherwise mints a fresh random token. The
    issuing page must set the cookie via :func:`set_web_csrf_cookie` on the
    same response that embeds the token in the form / page JS.
    """
    return request.cookies.get(WEB_CSRF_COOKIE) or secrets.token_urlsafe(32)


def set_web_csrf_cookie(response: Response, request: Request, token: str) -> None:
    """Set the ``web_csrf`` double-submit cookie (HttpOnly, SameSite=Strict)."""
    response.set_cookie(
        WEB_CSRF_COOKIE,
        token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path="/",
    )


def refresh_web_csrf_cookie(response: Response, request: Request, token: str) -> None:
    """Set the cookie only when the caller did not already have one.

    Used on REJECTION paths. Because the cookie is ``SameSite=Strict`` a
    cross-site POST arrives without it, so unconditionally setting it there
    would let any site rotate a signed-in admin's token and break the tabs
    they already have open — a nuisance the CSRF check itself is supposed to
    prevent, not create (review finding on #1142).
    """
    if request.cookies.get(WEB_CSRF_COOKIE):
        return
    set_web_csrf_cookie(response, request, token)


def web_csrf_ok(request: Request, supplied: str) -> bool:
    """True when the supplied token matches the ``web_csrf`` cookie (F2).

    A cross-site attacker cannot read the cookie, so cannot forge a matching
    hidden form field / ``X-CSRF-Token`` header; ``compare_digest`` keeps the
    comparison timing-safe. Compared as UTF-8 bytes: the str overload raises
    TypeError on non-ASCII input, and both values are caller-controlled.
    """
    cookie_token = request.cookies.get(WEB_CSRF_COOKIE, "")
    return (
        bool(supplied)
        and bool(cookie_token)
        and secrets.compare_digest(supplied.encode("utf-8"), cookie_token.encode("utf-8"))
    )
