from __future__ import annotations

import hashlib
import hmac

from app.auth.jwt import get_signing_secret

COOKIE = "agnes_ident"
HEADER = "X-Agnes-Ident"
_LABEL = b"agnes-identity-fingerprint-v1"


def identity_parts(user: object) -> tuple[str, str, bool] | None:
    if not isinstance(user, dict) or not user.get("id"):
        return None
    from src.source_access.principal import is_view_as, read_actor

    actor = read_actor(user)
    viewer = str((actor.actor_user_id if actor and actor.actor_user_id else user["id"]) or "")
    return viewer, str(user["id"]), bool(is_view_as(user))


def fingerprint_of(viewer: str, reader: str, view_as: bool) -> str:
    key = hmac.new(get_signing_secret().encode(), _LABEL, hashlib.sha256).digest()
    message = f"{viewer}|{reader}|{1 if view_as else 0}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()[:32]


def fingerprint(user: object) -> str | None:
    parts = identity_parts(user)
    return fingerprint_of(*parts) if parts else None
