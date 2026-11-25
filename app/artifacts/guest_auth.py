from __future__ import annotations

from dataclasses import replace

from fastapi import Request

from app.artifacts.reader_auth import (
    _artifacts_host,
    _pat_user,
    _viewer_user,
    cookie_name,
    reader_session_ended,
)
from src.artifacts.guests import GuestPrincipal, guests_enabled, live_principal, observe_off
from src.artifacts.secrets import GuestSession, read_guest_claims

GUEST_COOKIE = "pub_guest"


def guest_claims(request: Request) -> GuestSession | None:
    token = request.cookies.get(cookie_name(request, GUEST_COOKIE))
    return read_guest_claims(token, _artifacts_host()) if token else None


def member_present(request: Request) -> bool:
    if _viewer_user(request, _artifacts_host()) is not None:
        return True
    user, _binding = _pat_user(request)
    return user is not None


def resolve_guest(request: Request, artifact: dict) -> GuestPrincipal | None:
    claims = guest_claims(request)
    if claims is None:
        return None
    if not guests_enabled():
        observe_off()
        return None
    if reader_session_ended(claims.session_id):
        return None
    if member_present(request):
        return None
    principal = live_principal(
        artifact,
        guest_id=claims.guest_id,
        artifact_id=claims.artifact_id,
        generation=claims.generation,
        epoch=claims.epoch,
        session_id=claims.session_id,
    )
    return None if principal is None else replace(principal, session_expires_s=claims.expires_s)


__all__ = ["GUEST_COOKIE", "guest_claims", "member_present", "resolve_guest"]
