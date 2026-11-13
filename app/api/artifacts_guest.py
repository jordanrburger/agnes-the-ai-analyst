from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.api.artifacts_reader import _host, _host_origin, _ReaderRoute, _require_host_scope, reader_error_response
from app.artifacts import pages
from app.artifacts.guest_auth import GUEST_COOKIE, guest_claims, member_present, resolve_guest
from app.artifacts.headers import GATE_CSP, apply_chrome_headers
from app.artifacts.host_middleware import INTERNAL_PREFIX
from app.artifacts.reader_auth import (
    csrf_ok,
    delete_reader_cookie,
    end_reader_session,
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

UNIFORM_RESPONSE_SECONDS = 0.6
REQUEST_LIMIT_PER_IP = "10/hour"
REQUEST_LIMIT_PER_EMAIL = "5/hour"
REQUEST_LIMIT_PER_ARTIFACT = "60/hour"
REQUEST_LIMIT_PER_INSTANCE = "600/hour"
SPEND_LIMIT_PER_IP = "30/hour"
SPEND_LIMIT_PER_ARTIFACT = "300/hour"

_SENT = "If this address was invited, a code is on its way."
_NOT_ACCEPTED = "That code was not accepted. Check it, or send a new code."


def _artifact(share_id: str) -> dict:
    from src.repositories import artifacts_repo

    if not guests.guests_enabled():
        raise NotFound("not found")
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed" or artifact.get("share_id") != share_id:
        raise NotFound("no such artifact")
    return artifact


def _smtp_configured() -> bool:
    from app.auth._common import smtp_configured

    return smtp_configured()


def _hold(started: float) -> None:
    remaining = UNIFORM_RESPONSE_SECONDS - (time.monotonic() - started)
    if remaining > 0:
        time.sleep(remaining)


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


def _send_code(to_email: str, title: str, code: str, link: str) -> None:
    from app.auth._common import send_smtp_email

    subject_title = " ".join(str(title or "").split())[:120] or "an artifact"
    body = (
        f"Your sign-in code for {subject_title} is {code}\n\n"
        f"Or open this link to sign in:\n{link}\n\n"
        "The code and the link work once and for 15 minutes. If you did not ask to sign in, ignore this email.\n"
    )
    try:
        send_smtp_email(to_email, f"Your sign-in code for {subject_title}", body)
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
    artifact = _artifact(share_id)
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


@router.post("/p/{share_id}/guest/code", dependencies=[Depends(_require_host_scope)])
def guest_request_code(
    request: Request,
    share_id: str,
    background: BackgroundTasks,
    email: str = Form(""),
    csrf_token: str = Form(""),
) -> Response:
    started = time.monotonic()
    artifact = _artifact(share_id)
    refused = _form_ok(request, csrf_token)
    if refused is not None:
        return refused
    if not _smtp_configured():
        return _refused(request, 503, "This site cannot send sign-in codes by email right now.")
    canonical = guests.canonical_email(email)
    csrf = mint_csrf(request)
    if canonical is None:
        body = pages.guest_email_page(share_id, csrf_token=csrf, error="Enter a valid email address.")
        return _page(request, body, status_code=400, csrf=csrf)
    if not _under_limits(
        "artifact-guest-request",
        (REQUEST_LIMIT_PER_IP, _client_ip(request)),
        (REQUEST_LIMIT_PER_EMAIL, "email:" + canonical),
        (REQUEST_LIMIT_PER_ARTIFACT, "artifact:" + str(artifact["id"])),
        (REQUEST_LIMIT_PER_INSTANCE, "instance"),
    ):
        _hold(started)
        return _refused(request, 429, "Too many sign-in requests. Wait a while and try again.")
    try:
        key = guests.challenge_key()
        issued = guests.issue_challenge(artifact, canonical, key) if guests.artifact_accepts_guests(artifact) else None
    except guests.GuestSignInUnavailable:
        _hold(started)
        return _refused(request, 503, "Guest sign-in is unavailable right now.")
    if issued is not None:
        link = _sign_in_link(share_id, issued.challenge_id, issued.link_token)
        background.add_task(_send_code, canonical, str(artifact.get("title") or ""), issued.code, link)
    _audit(
        "artifact.guest.sign_in_requested",
        artifact,
        {"guest_id": issued.guest_id if issued else None, "challenge_id": issued.challenge_id if issued else None},
    )
    _hold(started)
    return _page(request, pages.guest_code_page(share_id, csrf_token=csrf, email=canonical), csrf=csrf)


@router.post("/p/{share_id}/guest/verify", dependencies=[Depends(_require_host_scope)])
def guest_verify_code(
    request: Request,
    share_id: str,
    email: str = Form(""),
    code: str = Form(""),
    csrf_token: str = Form(""),
) -> Response:
    started = time.monotonic()
    artifact = _artifact(share_id)
    refused = _form_ok(request, csrf_token)
    if refused is not None:
        return refused
    if not _under_limits(
        "artifact-guest-spend",
        (SPEND_LIMIT_PER_IP, _client_ip(request)),
        (SPEND_LIMIT_PER_ARTIFACT, "artifact:" + str(artifact["id"])),
    ):
        _hold(started)
        return _refused(request, 429, "Too many sign-in attempts. Wait a while and try again.")
    canonical = guests.canonical_email(email)
    supplied = guests.clean_code(code)
    guest = None
    try:
        if canonical is not None and supplied is not None and guests.artifact_accepts_guests(artifact):
            guest = guests.spend_code(artifact, canonical, supplied, guests.challenge_key())
    except guests.GuestSignInUnavailable:
        _hold(started)
        return _refused(request, 503, "Guest sign-in is unavailable right now.")
    _hold(started)
    if guest is None:
        _audit("artifact.guest.sign_in_failed", artifact, {"method": "code"})
        csrf = mint_csrf(request)
        body = pages.guest_code_page(share_id, csrf_token=csrf, email=canonical or "", error=_NOT_ACCEPTED)
        return _page(request, body, status_code=400, csrf=csrf)
    _audit("artifact.guest.sign_in", artifact, {"guest_id": str(guest["id"]), "method": "code"})
    return _signed_in(request, artifact, guest)


@router.get("/p/{share_id}/guest/link", dependencies=[Depends(_require_host_scope)])
def guest_link_page(request: Request, share_id: str, c: str = "", t: str = "") -> Response:
    artifact = _artifact(share_id)
    csrf = mint_csrf(request)
    email = None
    if guests.valid_link_secret(c, t) and guests.artifact_accepts_guests(artifact):
        try:
            email = guests.link_email(artifact, c, t, guests.challenge_key())
        except guests.GuestSignInUnavailable:
            email = None
    if email is None:
        body = pages.guest_link_page(share_id, csrf_token=csrf, email=None, challenge_id="", token="")
        return _page(request, body, csrf=csrf)
    body = pages.guest_link_page(share_id, csrf_token=csrf, email=email, challenge_id=c, token=t)
    return _page(request, body, csrf=csrf)


@router.post("/p/{share_id}/guest/link", dependencies=[Depends(_require_host_scope)])
def guest_spend_link(
    request: Request,
    share_id: str,
    c: str = Form(""),
    t: str = Form(""),
    csrf_token: str = Form(""),
) -> Response:
    started = time.monotonic()
    artifact = _artifact(share_id)
    refused = _form_ok(request, csrf_token)
    if refused is not None:
        return refused
    if not _under_limits(
        "artifact-guest-spend",
        (SPEND_LIMIT_PER_IP, _client_ip(request)),
        (SPEND_LIMIT_PER_ARTIFACT, "artifact:" + str(artifact["id"])),
    ):
        _hold(started)
        return _refused(request, 429, "Too many sign-in attempts. Wait a while and try again.")
    guest = None
    try:
        if guests.valid_link_secret(c, t) and guests.artifact_accepts_guests(artifact):
            guest = guests.spend_link(artifact, c, t, guests.challenge_key())
    except guests.GuestSignInUnavailable:
        _hold(started)
        return _refused(request, 503, "Guest sign-in is unavailable right now.")
    _hold(started)
    if guest is None:
        _audit("artifact.guest.sign_in_failed", artifact, {"method": "link"})
        csrf = mint_csrf(request)
        body = pages.guest_link_page(share_id, csrf_token=csrf, email=None, challenge_id="", token="")
        return _page(request, body, status_code=400, csrf=csrf)
    _audit("artifact.guest.sign_in", artifact, {"guest_id": str(guest["id"]), "method": "link"})
    return _signed_in(request, artifact, guest)


@router.post("/p/{share_id}/guest/signout", dependencies=[Depends(_require_host_scope)])
def guest_sign_out(request: Request, share_id: str, csrf_token: str = Form("")) -> Response:
    artifact = _artifact(share_id)
    refused = _form_ok(request, csrf_token)
    if refused is not None:
        return refused
    claims = guest_claims(request)
    if claims is not None:
        end_reader_session(claims.session_id, claims.expires_s)
        _audit("artifact.guest.sign_out", artifact, {"guest_id": claims.guest_id})
    response = _page(request, pages.guest_signed_out_page(share_id), form=False)
    delete_reader_cookie(response, request, GUEST_COOKIE)
    return response


__all__ = ["router"]
