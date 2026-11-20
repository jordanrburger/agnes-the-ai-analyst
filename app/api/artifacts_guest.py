from __future__ import annotations

import asyncio
import hmac
import html
import logging
import math
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.api.artifacts_reader import _host, _host_origin, _ReaderRoute, _require_host_scope, reader_error_response
from app.artifacts import pages
from app.artifacts.guest_auth import GUEST_COOKIE, guest_claims, member_present, resolve_guest
from app.artifacts.headers import GATE_CSP, apply_chrome_headers
from app.artifacts.host_middleware import INTERNAL_PREFIX
from app.artifacts.reader_auth import (
    CSRF_COOKIE,
    cookie_name,
    csrf_ok,
    delete_reader_cookie,
    mint_csrf,
    origin_allowed,
    set_csrf_cookie,
    set_reader_cookie,
)
from src.artifacts import guests
from src.artifacts.errors import NotFound
from src.artifacts.secrets import mint_guest_cookie
from src.audit_helpers import log_safe

logger = logging.getLogger(__name__)

router = APIRouter(prefix=INTERNAL_PREFIX, include_in_schema=False, route_class=_ReaderRoute)

UNIFORM_RESPONSE_SECONDS = 1.0
REQUEST_LIMIT_PER_IP = "10/hour"
REQUEST_LIMIT_PER_EMAIL = "5/hour"
REQUEST_LIMIT_PER_ARTIFACT = "60/hour"
REQUEST_LIMIT_PER_INSTANCE = "600/hour"
SPEND_LIMIT_PER_IP = "30/hour"
SPEND_LIMIT_PER_ARTIFACT = "300/hour"

_SENT = "If this address was invited, a code is on its way."
_NOT_ACCEPTED = "That code was not accepted. Check it, or send a new code."


def _artifact(share_id: str) -> tuple[dict, int]:
    from src.repositories import artifacts_repo

    epoch = guests.admit()
    if epoch is None:
        raise NotFound("not found")
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed" or artifact.get("share_id") != share_id:
        raise NotFound("no such artifact")
    return artifact, epoch


def _smtp_configured() -> bool:
    from app.auth._common import smtp_configured

    return smtp_configured()


def _held_until(started: float) -> float:
    if UNIFORM_RESPONSE_SECONDS <= 0:
        return 0.0
    elapsed = time.monotonic() - started
    return max(1, math.ceil(elapsed / UNIFORM_RESPONSE_SECONDS)) * UNIFORM_RESPONSE_SECONDS - elapsed


async def _uniform(started: float, work, *args) -> Response:
    response, hold = await run_in_threadpool(work, *args)
    if hold:
        remaining = _held_until(started)
        if remaining > 0:
            await _pad(remaining)
    return response


async def _pad(seconds: float) -> None:
    await asyncio.sleep(seconds)


def _under_limits(scope: str, *limits: tuple[str, str]) -> bool:
    from app.auth.rate_limit import limiter

    if not limiter.enabled:
        return True
    from limits import parse

    allowed = True
    for limit, identifier in limits:
        if not limiter.limiter.hit(parse(limit), scope, identifier):
            allowed = False
    return allowed


def _client_ip(request: Request) -> str:
    from app.auth.rate_limit import _client_ip_key

    return "ip:" + str(_client_ip_key(request))


def _page(
    request: Request, body: str, *, status_code: int = 200, csrf: str | None = None, form: bool = True
) -> Response:
    response = HTMLResponse(body, status_code=status_code)
    if csrf:
        set_csrf_cookie(response, request, csrf)
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    response.headers["cache-control"] = "no-store"
    response.headers["referrer-policy"] = "same-origin" if form else "no-referrer"
    return response


def _refused(request: Request, status_code: int, message: str) -> Response:
    response = reader_error_response(request, status_code, message)
    response.headers["cache-control"] = "no-store"
    response.headers["referrer-policy"] = "no-referrer"
    return response


def _link_form_ok(request: Request, csrf_token: str, challenge_id: str, key: bytes) -> Response | None:
    origin = (request.headers.get("origin") or "").strip()
    if origin and origin.lower() != "null" and not origin_allowed(request):
        return _refused(request, 403, "This form did not come from this site.")
    cookie = request.cookies.get(cookie_name(request, CSRF_COOKIE), "")
    if not cookie or not csrf_token or not isinstance(challenge_id, str) or not challenge_id:
        return _refused(request, 403, "This form expired. Open the link again.")
    if not hmac.compare_digest(csrf_token.encode(), guests.link_csrf(key, cookie, challenge_id).encode()):
        return _refused(request, 403, "This form expired. Open the link again.")
    return None


def _form_ok(request: Request, csrf_token: str) -> Response | None:
    if not origin_allowed(request):
        return _refused(request, 403, "This form did not come from this site.")
    if not csrf_ok(request, csrf_token):
        return _refused(request, 403, "This form expired. Open the page again.")
    return None


def _audit(action: str, artifact: dict, params: dict) -> None:
    log_safe(
        user_id=None, action=action, resource=f"artifact:{artifact['id']}", params={"surface": "reader_host", **params}
    )


def _sign_in_link(share_id: str, challenge_id: str, token: str) -> str:
    query = urlencode({"c": challenge_id, "t": token})
    return f"{_host_origin()}/p/{quote(share_id, safe='')}/guest/link?{query}"


def _send_code(to_email: str, title: str, code: str, link: str, challenge_id: str) -> None:
    from app.auth._common import send_smtp_email

    if not guests.challenge_still_live(challenge_id):
        return

    from app.auth.email_templates import Code, Text, compose_email, human_ttl

    document = " ".join(str(title or "").split())[:120]
    quoted = f"“{document}”" if document else "the shared page"
    ttl = human_ttl(timedelta(seconds=guests.CHALLENGE_TTL_SECONDS))
    hint = f"Enter it on the page you have open to read {quoted}."
    text, html_body = compose_email(
        kind="Sign-in code",
        preheader=f"Enter it on the page you have open. It expires in {ttl}.",
        heading="Your sign-in code",
        blocks=[Code(code), Text(hint, html.escape(hint))],
        cta=("Sign in with a link instead", link),
        expiry_note=f"The code and the link work once and expire in {ttl}.",
        why="Someone asked to sign in with this address. If it wasn't you, ignore this email.",
    )
    try:
        send_smtp_email(to_email, f"{code} is your code for {quoted}", text, html_body)
    except Exception as exc:
        logger.warning("artifact guest sign-in email not sent: %s", type(exc).__name__)


def _signed_in(request: Request, artifact: dict, guest: dict) -> Response:
    expires_at = guests.session_expiry(guest)
    ttl = int((expires_at - datetime.now(UTC)).total_seconds())
    if ttl <= 0:
        return _refused(request, 403, "This invitation has ended.")
    token = mint_guest_cookie(
        guest_id=str(guest["id"]),
        artifact_id=str(artifact["id"]),
        generation=int(guest["generation"]),
        epoch=int(guest["epoch"]),
        host=_host(),
        expires_at=expires_at,
    )
    response = RedirectResponse("/p/" + quote(str(artifact["share_id"]), safe=""), status_code=303)
    set_reader_cookie(response, request, GUEST_COOKIE, token, max_age=ttl, httponly=True, samesite="lax")
    apply_chrome_headers(response)
    response.headers["cache-control"] = "no-store"
    response.headers["referrer-policy"] = "no-referrer"
    return response


@router.get("/p/{share_id}/guest", dependencies=[Depends(_require_host_scope)])
def guest_sign_in_page(request: Request, share_id: str) -> Response:
    artifact, _epoch = _artifact(share_id)
    csrf = mint_csrf(request)
    if member_present(request):
        return _page(request, pages.guest_email_page(share_id, csrf_token=csrf, member=True), csrf=csrf)
    principal = resolve_guest(request, artifact)
    if principal is not None:
        body = pages.guest_email_page(
            share_id, csrf_token=csrf, signed_in_as=f"{principal.display_name} · {principal.email}"
        )
        return _page(request, body, csrf=csrf)
    if not _smtp_configured():
        return _page(request, pages.guest_email_page(share_id, csrf_token=csrf, unavailable=True), csrf=csrf)
    return _page(request, pages.guest_email_page(share_id, csrf_token=csrf), csrf=csrf)


def _request_code(
    request: Request, share_id: str, background: BackgroundTasks, email: str, csrf_token: str
) -> tuple[Response, bool]:
    artifact, epoch = _artifact(share_id)
    refused = _form_ok(request, csrf_token)
    if refused is not None:
        return refused, False
    if not _smtp_configured():
        return _refused(request, 503, "This site cannot send sign-in codes by email right now."), False
    canonical = guests.canonical_email(email)
    csrf = mint_csrf(request)
    if canonical is None:
        body = pages.guest_email_page(share_id, csrf_token=csrf, error="Enter a valid email address.")
        return _page(request, body, status_code=400, csrf=csrf), False
    if not _under_limits(
        "artifact-guest-request",
        (REQUEST_LIMIT_PER_IP, _client_ip(request)),
        (REQUEST_LIMIT_PER_EMAIL, f"email:{artifact['id']}:{canonical}"),
        (REQUEST_LIMIT_PER_ARTIFACT, "artifact:" + str(artifact["id"])),
        (REQUEST_LIMIT_PER_INSTANCE, "instance"),
    ):
        return _refused(request, 429, "Too many sign-in requests. Wait a while and try again."), False
    try:
        key = guests.challenge_key()
        accepts = guests.artifact_accepts_guests(artifact)
        issued = guests.issue_challenge(artifact, canonical, key, epoch) if accepts else None
    except guests.GuestSignInUnavailable:
        return _refused(request, 503, "Guest sign-in is unavailable right now."), True
    if issued is not None:
        link = _sign_in_link(share_id, issued.challenge_id, issued.link_token)
        title = str(artifact.get("title") or "")
        background.add_task(_send_code, canonical, title, issued.code, link, issued.challenge_id)
    _audit(
        "artifact.guest.sign_in_requested",
        artifact,
        {"guest_id": issued.guest_id if issued else None, "challenge_id": issued.challenge_id if issued else None},
    )
    return _page(request, pages.guest_code_page(share_id, csrf_token=csrf, email=canonical), csrf=csrf), True


@router.post("/p/{share_id}/guest/code", dependencies=[Depends(_require_host_scope)])
async def guest_request_code(
    request: Request,
    share_id: str,
    background: BackgroundTasks,
    email: str = Form(""),
    csrf_token: str = Form(""),
) -> Response:
    return await _uniform(time.monotonic(), _request_code, request, share_id, background, email, csrf_token)


def _verify_code(request: Request, share_id: str, email: str, code: str, csrf_token: str) -> tuple[Response, bool]:
    artifact, epoch = _artifact(share_id)
    refused = _form_ok(request, csrf_token)
    if refused is not None:
        return refused, False
    if not _under_limits(
        "artifact-guest-spend",
        (SPEND_LIMIT_PER_IP, _client_ip(request)),
        (SPEND_LIMIT_PER_ARTIFACT, "artifact:" + str(artifact["id"])),
    ):
        return _refused(request, 429, "Too many sign-in attempts. Wait a while and try again."), False
    canonical = guests.canonical_email(email)
    supplied = guests.clean_code(code)
    guest = None
    try:
        if canonical is not None and supplied is not None and guests.artifact_accepts_guests(artifact):
            guest = guests.spend_code(artifact, canonical, supplied, guests.challenge_key(), epoch)
    except guests.GuestSignInUnavailable:
        return _refused(request, 503, "Guest sign-in is unavailable right now."), True
    if guest is None:
        _audit("artifact.guest.sign_in_failed", artifact, {"method": "code"})
        csrf = mint_csrf(request)
        body = pages.guest_code_page(share_id, csrf_token=csrf, email=canonical or "", error=_NOT_ACCEPTED)
        return _page(request, body, status_code=400, csrf=csrf), True
    _audit("artifact.guest.sign_in", artifact, {"guest_id": str(guest["id"]), "method": "code"})
    return _signed_in(request, artifact, guest), True


@router.post("/p/{share_id}/guest/verify", dependencies=[Depends(_require_host_scope)])
async def guest_verify_code(
    request: Request,
    share_id: str,
    email: str = Form(""),
    code: str = Form(""),
    csrf_token: str = Form(""),
) -> Response:
    return await _uniform(time.monotonic(), _verify_code, request, share_id, email, code, csrf_token)


def _dead_link_page(request: Request, share_id: str, csrf: str, status_code: int = 200) -> Response:
    body = pages.guest_link_page(share_id, csrf_token="", email=None, challenge_id="", token="")
    return _page(request, body, status_code=status_code, csrf=csrf, form=False)


@router.get("/p/{share_id}/guest/link", dependencies=[Depends(_require_host_scope)])
def guest_link_page(request: Request, share_id: str, c: str = "", t: str = "") -> Response:
    artifact, _epoch = _artifact(share_id)
    csrf = mint_csrf(request)
    if not (guests.valid_link_secret(c, t) and guests.artifact_accepts_guests(artifact)):
        return _dead_link_page(request, share_id, csrf)
    try:
        key = guests.challenge_key()
        email = guests.link_email(artifact, c, t, key)
    except guests.GuestSignInUnavailable:
        return _dead_link_page(request, share_id, csrf)
    if email is None:
        return _dead_link_page(request, share_id, csrf)
    bound = guests.link_csrf(key, csrf, c)
    body = pages.guest_link_page(share_id, csrf_token=bound, email=email, challenge_id=c, token=t)
    return _page(request, body, csrf=csrf, form=False)


def _spend_link(request: Request, share_id: str, c: str, t: str, csrf_token: str) -> tuple[Response, bool]:
    artifact, epoch = _artifact(share_id)
    try:
        key = guests.challenge_key()
    except guests.GuestSignInUnavailable:
        return _refused(request, 503, "Guest sign-in is unavailable right now."), True
    refused = _link_form_ok(request, csrf_token, c, key)
    if refused is not None:
        return refused, False
    if not _under_limits(
        "artifact-guest-spend",
        (SPEND_LIMIT_PER_IP, _client_ip(request)),
        (SPEND_LIMIT_PER_ARTIFACT, "artifact:" + str(artifact["id"])),
    ):
        return _refused(request, 429, "Too many sign-in attempts. Wait a while and try again."), False
    guest = None
    if guests.valid_link_secret(c, t) and guests.artifact_accepts_guests(artifact):
        guest = guests.spend_link(artifact, c, t, key, epoch)
    if guest is None:
        _audit("artifact.guest.sign_in_failed", artifact, {"method": "link"})
        return _dead_link_page(request, share_id, mint_csrf(request), status_code=400), True
    _audit("artifact.guest.sign_in", artifact, {"guest_id": str(guest["id"]), "method": "link"})
    return _signed_in(request, artifact, guest), True


@router.post("/p/{share_id}/guest/link", dependencies=[Depends(_require_host_scope)])
async def guest_spend_link(
    request: Request,
    share_id: str,
    c: str = Form(""),
    t: str = Form(""),
    csrf_token: str = Form(""),
) -> Response:
    return await _uniform(time.monotonic(), _spend_link, request, share_id, c, t, csrf_token)


@router.post("/p/{share_id}/guest/signout", dependencies=[Depends(_require_host_scope)])
def guest_sign_out(request: Request, share_id: str, csrf_token: str = Form("")) -> Response:
    artifact, _epoch = _artifact(share_id)
    refused = _form_ok(request, csrf_token)
    if refused is not None:
        return refused
    claims = guest_claims(request)
    if claims is not None and claims.artifact_id != str(artifact["id"]):
        return _page(request, pages.guest_signed_out_page(share_id), form=False)
    if claims is not None:
        try:
            guests.end_guest_session(claims.guest_id, claims.generation)
        except Exception:
            logger.exception("artifact guest sign-out could not end the session")
            return _refused(request, 503, "You are not signed out yet. Try again in a moment.")
        _audit("artifact.guest.sign_out", artifact, {"guest_id": claims.guest_id})
    response = _page(request, pages.guest_signed_out_page(share_id), form=False)
    delete_reader_cookie(response, request, GUEST_COOKIE)
    return response


__all__ = ["router"]
