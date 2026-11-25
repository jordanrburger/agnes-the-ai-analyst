from __future__ import annotations

from typing import Any

from fastapi import Request

CHECK_RATE_LIMIT = "120/minute"


def _unlock_ttl(request: Request, artifact: dict) -> int:
    import time

    from app.artifacts.reader_auth import cookie_name, unlock_cookie_name
    from src.artifacts.secrets import DEFAULT_COOKIE_TTL_SECONDS, unlock_cookie_expires

    cookie = request.cookies.get(cookie_name(request, unlock_cookie_name(str(artifact["share_id"]))))
    expires = (
        unlock_cookie_expires(cookie, str(artifact["share_id"]), int(artifact.get("password_epoch") or 0))
        if cookie
        else None
    )
    if expires is None:
        return DEFAULT_COOKIE_TTL_SECONDS
    return max(1, min(DEFAULT_COOKIE_TTL_SECONDS, expires - int(time.time())))


def script_tag(ctx: Any, request: Request, *, screen: bool) -> str:
    from app.artifacts import pages
    from app.artifacts.access import at_least
    from app.artifacts.reader_auth import data_token_ttl
    from src.artifacts.secrets import WATCH_TOKEN_TTL_SECONDS, mint_watch_token, password_active

    if ctx.guest is not None:
        return _guest_script_tag(ctx, request)
    user_id: str | None = None
    binding: dict | None = None
    ttl_s = WATCH_TOKEN_TTL_SECONDS
    if ctx.actor is not None:
        user_id = str(ctx.actor.get("id") or "")
        binding = ctx.binding if isinstance(ctx.binding, dict) else None
        if not user_id or binding is None:
            return ""
        ttl_s = data_token_ttl(binding, WATCH_TOKEN_TTL_SECONDS)
    if password_active(ctx.artifact) and not at_least(ctx.level, "manage"):
        ttl_s = min(ttl_s, _unlock_ttl(request, ctx.artifact))
    token = mint_watch_token(ctx.artifact, user_id=user_id, binding=binding, ttl_s=ttl_s)
    return pages.version_watch_script_tag(
        ctx.share_id,
        token=token,
        ttl_s=ttl_s,
        version=ctx.artifact.get("head_version"),
        screen=screen,
    )


def _guest_ttl(principal: Any, now: int) -> int:
    from src.artifacts.secrets import WATCH_TOKEN_TTL_SECONDS

    ends = [int(principal.expires_at.timestamp())]
    if principal.session_expires_s:
        ends.append(int(principal.session_expires_s))
    return min(WATCH_TOKEN_TTL_SECONDS, min(ends) - now)


def _guest_script_tag(ctx: Any, request: Request) -> str:
    import time

    from app.artifacts import pages
    from app.artifacts.asset_delivery import guest_binding
    from src.artifacts.secrets import mint_guest_watch_token, password_active

    if ctx.actor is not None:
        return ""
    ttl_s = _guest_ttl(ctx.guest, int(time.time()))
    if password_active(ctx.artifact):
        ttl_s = min(ttl_s, _unlock_ttl(request, ctx.artifact))
    if ttl_s <= 0:
        return ""
    token = mint_guest_watch_token(ctx.artifact, guest=guest_binding(ctx.guest), ttl_s=ttl_s)
    return pages.version_watch_script_tag(
        ctx.share_id,
        token=token,
        ttl_s=ttl_s,
        version=ctx.artifact.get("head_version"),
        screen=False,
        guest=True,
    )


def _guest_level(artifact: dict, claims: dict) -> str:
    import time

    from app.artifacts.access import at_least
    from app.artifacts.reader_auth import reader_session_ended
    from src.artifacts.errors import ArtifactError
    from src.artifacts.guests import live_principal

    refused = ArtifactError("invalid_watch_token", 403, "this watch token's guest access has ended")
    guest = claims.get("gst")
    if claims.get("sub") or not isinstance(guest, dict):
        raise refused
    guest_id, session_id = guest.get("gid"), guest.get("gsid")
    if not (isinstance(guest_id, str) and guest_id and isinstance(session_id, str) and session_id):
        raise refused
    try:
        generation, epoch = int(guest["gen"]), int(guest["gep"])
        ends = [int(guest.get(key) or 0) for key in ("sexp", "iexp")]
    except (KeyError, TypeError, ValueError):
        raise refused from None
    if any(moment and time.time() >= moment for moment in ends):
        raise refused
    if reader_session_ended(session_id):
        raise refused
    principal = live_principal(
        artifact,
        guest_id=guest_id,
        artifact_id=str(artifact["id"]),
        generation=generation,
        epoch=epoch,
        session_id=session_id,
    )
    if principal is None or not at_least(principal.level, "read"):
        raise refused
    return str(principal.level)


def head_for(request: Request, share_id: str) -> int | None:
    from app.artifacts.access import at_least, public_link_active
    from app.artifacts.reader_auth import binding_holds, reader_level
    from app.instance_config import artifacts_config
    from src.artifacts.code_review import as_seen_at
    from src.artifacts.errors import ArtifactError, NotFound
    from src.artifacts.secrets import GUEST_WATCH_KIND, password_active, read_watch_token
    from src.repositories import artifacts_repo, users_repo

    header = request.headers.get("authorization") or ""
    claims = read_watch_token(header.split(" ", 1)[1].strip()) if header.lower().startswith("bearer ") else None
    if claims is None:
        raise ArtifactError("invalid_watch_token", 403, "this watch token is not valid (or has expired)")
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed" or artifact.get("share_id") != share_id:
        raise NotFound("no such artifact")
    if str(claims.get("art") or "") != str(artifact["id"]) or int(claims.get("gen", -1)) != int(
        artifact.get("share_generation") or 0
    ):
        raise ArtifactError("invalid_watch_token", 403, "this watch token predates a sharing change")
    subject = str(claims.get("sub") or "")
    level: str | None = None
    if "knd" in claims:
        if claims.get("knd") != GUEST_WATCH_KIND:
            raise ArtifactError("invalid_watch_token", 403, "this watch token is not valid (or has expired)")
        level = _guest_level(artifact, claims)
    elif subject:
        user = users_repo().get_by_id(subject)
        if user is None or not bool(user.get("active", True)) or user.get("deactivated_at"):
            raise ArtifactError("invalid_watch_token", 403, "this watch token's reader is no longer active")
        binding = claims.get("bnd")
        if not isinstance(binding, dict) or not binding_holds(binding, subject):
            raise ArtifactError(
                "invalid_watch_token", 403, "the reader session this watch token was issued under has ended"
            )
        level = reader_level(user, artifact)
        if not at_least(level, "read"):
            raise NotFound("no such artifact")
    elif not public_link_active(artifact) or artifacts_config().get("external_access") == "deny":
        raise ArtifactError("invalid_watch_token", 403, "this artifact's link is no longer public")
    if (
        password_active(artifact)
        and not at_least(level, "manage")
        and int(claims.get("pep", -1)) != int(artifact.get("password_epoch") or 0)
    ):
        raise ArtifactError("password_required", 403, "this artifact's link is now protected by a password")
    head = as_seen_at(artifact, level).get("head_version")
    return int(head) if head is not None else None
