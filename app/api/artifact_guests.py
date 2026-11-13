from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.artifacts.access import human_id, require_artifact_level, require_artifacts_enabled
from app.auth.dependencies import require_own_person_credential
from src.artifacts import guests

logger = logging.getLogger(__name__)


def _rolled_out() -> None:
    from app.switches import switch_value

    if not switch_value(guests.ROLLOUT_SWITCH):
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "Not found"})


router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[Depends(require_artifacts_enabled), Depends(_rolled_out)],
)

_require_manage = require_artifact_level("manage")

DEFAULT_INVITATION_DAYS = 30
MAX_INVITATION_DAYS = guests.MAX_INVITATION_DAYS
INVITE_LIMIT_PER_INVITER = "50/day"
INVITE_LIMIT_PER_ARTIFACT = "200/day"
INVITE_LIMIT_PER_RECIPIENT = "5/day"

GuestRole = Literal["read", "contribute"]
GuestStatus = Literal["live", "expired", "removed"]


class ArtifactGuestInviter(BaseModel):
    id: str | None = None
    name: str | None = None


class ArtifactGuest(BaseModel):
    id: str
    name: str
    email: str
    role: GuestRole
    status: GuestStatus
    invited_by: ArtifactGuestInviter
    created_at: datetime | None = None
    expires_at: datetime
    removed_at: datetime | None = None
    last_sign_in_at: datetime | None = None


class ArtifactGuestRefusal(BaseModel):
    code: str
    message: str


class ArtifactGuestsResponse(BaseModel):
    data: list[ArtifactGuest]
    has_more: bool = False
    next_cursor: str | None = None
    invite_unavailable: ArtifactGuestRefusal | None = Field(
        default=None, description="Why no guest can be invited right now; null when inviting is possible."
    )
    update_unavailable: ArtifactGuestRefusal | None = Field(
        default=None,
        description="Why no guest's role or end date can be changed right now; null when it can. Removing a guest "
        "is always possible.",
    )
    comments_visible: bool = Field(
        description="Whether guests see every comment thread (true) or only their own (false), "
        "per the artifact's comment visibility setting."
    )
    default_days: int = DEFAULT_INVITATION_DAYS
    max_days: int = MAX_INVITATION_DAYS


class ArtifactGuestInvite(BaseModel):
    email: str = Field(max_length=guests.EMAIL_MAX_LENGTH * 2)
    name: str = Field(max_length=guests.DISPLAY_NAME_MAX_LENGTH * 4)
    role: GuestRole = "read"
    days: int = Field(
        default=DEFAULT_INVITATION_DAYS,
        ge=1,
        le=MAX_INVITATION_DAYS,
        description="How many days from now the invitation lasts, counted on the server's clock.",
    )


class ArtifactGuestUpdate(BaseModel):
    role: GuestRole | None = None
    days: int | None = Field(
        default=None,
        ge=1,
        le=MAX_INVITATION_DAYS,
        description="A new end: this many days from now, counted on the server's clock.",
    )


def _refuse(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": code, "message": message})


def _smtp_configured() -> bool:
    from app.auth._common import smtp_configured

    return smtp_configured()


def update_unavailable(artifact: dict) -> ArtifactGuestRefusal | None:
    from app.switches import switch_value

    if not switch_value(guests.KILL_SWITCH):
        return ArtifactGuestRefusal(
            code="artifact_guests_disabled", message="An admin has turned off artifact guests on this instance."
        )
    if guests.external_access_denied():
        return ArtifactGuestRefusal(
            code="external_access_denied", message="This instance does not let people outside the organization in."
        )
    if artifact.get("status") == "trashed":
        return ArtifactGuestRefusal(code="artifact_trashed", message="Restore this artifact from the bin first.")
    if (artifact.get("data_mode") or "none") != "none":
        return ArtifactGuestRefusal(code="artifact_live_data", message="An artifact with live data cannot have guests.")
    return None


def invite_unavailable(artifact: dict) -> ArtifactGuestRefusal | None:
    refusal = update_unavailable(artifact)
    if refusal is not None:
        return refusal
    if guest_sign_in_url(artifact) is None:
        return ArtifactGuestRefusal(
            code="reader_host_not_configured",
            message="This instance has no address for shared artifacts yet, so an invitation would have no link. "
            "Ask an admin to set it.",
        )
    if not _smtp_configured():
        return ArtifactGuestRefusal(
            code="smtp_not_configured", message="This instance cannot send email, so it cannot invite guests."
        )
    return None


def _person_only(request: Request, user: Any) -> None:
    from app.auth.critical_actions import is_agent_credential

    if is_agent_credential(request, user):
        raise _refuse(
            403,
            "guest_invite_requires_person",
            "Only a person can invite guests or widen their access, not an agent's own credential.",
        )


def _status(row: dict) -> GuestStatus:
    if row.get("revoked_at") is not None:
        return "removed"
    return "live" if row.get("live") else "expired"


def _inviters(rows: list[dict]) -> dict[str, str]:
    from src.repositories import users_repo

    ids = sorted({str(r["invited_by"]) for r in rows if r.get("invited_by")})
    if not ids:
        return {}
    try:
        info = users_repo().get_info_by_ids(ids)
    except Exception:
        logger.warning("artifact guests: could not look up who invited", exc_info=True)
        return {}
    return {uid: str(row.get("name") or row.get("email") or uid) for uid, row in info.items()}


def _item(row: dict, names: dict[str, str]) -> ArtifactGuest:
    inviter = str(row["invited_by"]) if row.get("invited_by") else None
    return ArtifactGuest(
        id=str(row["id"]),
        name=str(row["display_name"]),
        email=str(row["email_canonical"]),
        role=row["level"],
        status=_status(row),
        invited_by=ArtifactGuestInviter(id=inviter, name=names.get(inviter or "")),
        created_at=row.get("created_at"),
        expires_at=row["expires_at"],
        removed_at=row.get("revoked_at"),
        last_sign_in_at=row.get("last_sign_in_at"),
    )


def _repo() -> Any:
    from src.repositories import artifact_guests_repo

    return artifact_guests_repo()


def _guest_of(artifact_id: str, guest_id: str) -> dict:
    row = _repo().get(guest_id)
    if row is None or str(row["artifact_id"]) != artifact_id:
        raise _refuse(404, "guest_not_found", "No such guest on this artifact.")
    return row


def _translate(exc: guests.GuestError) -> HTTPException:
    if exc.code in ("invalid_email", "invalid_name", "invalid_expiry", "invalid_level", "nothing_to_change"):
        return _refuse(422, exc.code, exc.message)
    return _refuse(409, exc.code, exc.message)


def _take_invite_quota(inviter: str, artifact_id: str, email: str) -> list[tuple[Any, str]] | None:
    from app.auth.rate_limit import limiter

    if not limiter.enabled:
        return []
    from limits import parse

    scope = "artifact-guest-invite"
    buckets = [
        (parse(INVITE_LIMIT_PER_INVITER), f"inviter:{inviter}"),
        (parse(INVITE_LIMIT_PER_ARTIFACT), f"artifact:{artifact_id}"),
        (parse(INVITE_LIMIT_PER_RECIPIENT), f"recipient:{artifact_id}:{email}"),
    ]
    taken: list[tuple[Any, str]] = []
    for item, key in buckets:
        granted = limiter.limiter.hit(item, scope, key)
        taken.append((item, key))
        if not granted:
            _release_invite_quota(taken)
            return None
    return taken


def _release_invite_quota(taken: list[tuple[Any, str]]) -> None:
    from app.auth.rate_limit import limiter

    decr = getattr(limiter.limiter.storage, "decr", None)
    if decr is None:
        if taken:
            logger.warning("artifact guests: this rate-limit storage cannot give back an invitation slot")
        return
    for item, key in taken:
        try:
            decr(item.key_for("artifact-guest-invite", key))
        except Exception:
            logger.warning("artifact guests: could not give back an invitation slot", exc_info=True)


def _validated_invite(body: ArtifactGuestInvite) -> tuple[str, str, datetime]:
    email = guests.canonical_email(body.email)
    if email is None:
        raise _refuse(422, "invalid_email", "enter a valid email address")
    name = guests.clean_display_name(body.name)
    if name is None:
        raise _refuse(422, "invalid_name", f"a guest's name is 1 to {guests.DISPLAY_NAME_MAX_LENGTH} characters")
    try:
        moment = guests.validated_expiry(datetime.now(UTC) + timedelta(days=body.days))
    except guests.GuestError as exc:
        raise _translate(exc) from None
    return email, name, moment


def guest_sign_in_url(artifact: dict) -> str | None:
    from app.instance_config import artifacts_origin

    origin = artifacts_origin()
    share = artifact.get("share_id")
    if not origin or not share:
        return None
    return f"{origin}/p/{quote(str(share), safe='')}/guest"


def send_invitation(guest_id: str, generation: int, inviter_name: str) -> None:
    from app.auth._common import send_smtp_email
    from app.auth.email_templates import artifact_guest_invite_email
    from src.repositories import artifacts_repo

    try:
        if not guests.guests_enabled() or not _smtp_configured():
            return
        row = _repo().get(guest_id)
        if row is None or not row.get("live") or int(row["generation"]) != int(generation):
            return
        artifact = artifacts_repo().get(str(row["artifact_id"]))
        if not guests.artifact_accepts_guests(artifact):
            return
        link = guest_sign_in_url(artifact or {})
        if link is None:
            logger.warning("artifact guest invitation not sent: the reader host is not configured")
            return
        subject, text, html = artifact_guest_invite_email(
            inviter=inviter_name,
            title=str((artifact or {}).get("title") or ""),
            link=link,
            expires_at=guests._aware(row["expires_at"]),
            can_comment=row["level"] == "contribute",
        )
        send_smtp_email(str(row["email_canonical"]), subject, text, html)
    except Exception as exc:
        logger.warning("artifact guest invitation not sent: %s", type(exc).__name__)


@router.get("/{artifact_id}/guests", response_model=ArtifactGuestsResponse)
def list_guests(ctx: Any = Depends(_require_manage)) -> ArtifactGuestsResponse:
    """List the guests invited to this artifact, with their role, status and expiry. Editor or above."""
    _user, pub, _level = ctx
    rows = _repo().list_for_artifact(str(pub["id"]))
    names = _inviters(rows)
    return ArtifactGuestsResponse(
        data=[_item(row, names) for row in rows],
        invite_unavailable=invite_unavailable(pub),
        update_unavailable=update_unavailable(pub),
        comments_visible=bool(pub.get("comments_visible", True)),
    )


@router.post(
    "/{artifact_id}/guests",
    response_model=ArtifactGuest,
    status_code=201,
    dependencies=[Depends(require_own_person_credential)],
)
def invite_guest(
    body: ArtifactGuestInvite, request: Request, background: BackgroundTasks, ctx: Any = Depends(_require_manage)
) -> ArtifactGuest:
    """Invite a person outside the organization to this artifact by email. Editor or above; a person, not an agent.

    The guest gets an email naming who invited them, the artifact and until when, with a link to the guest
    sign-in page. Inviting an address again renews its invitation and ends its open sessions."""
    user, pub, _level = ctx
    _person_only(request, user)
    refusal = invite_unavailable(pub)
    if refusal is not None:
        raise _refuse(409, refusal.code, refusal.message)
    email, name, expires_at = _validated_invite(body)
    inviter = human_id(user)
    taken = _take_invite_quota(inviter, str(pub["id"]), email)
    if taken is None:
        raise _refuse(
            429,
            "guest_invite_rate_limited",
            "Too many invitations from you, to this artifact or to this address today.",
        )
    try:
        row = guests.invite_guest(
            pub,
            email=email,
            display_name=name,
            level=body.role,
            expires_at=expires_at,
            actor_user_id=inviter,
        )
    except guests.GuestError as exc:
        _release_invite_quota(taken)
        raise _translate(exc) from None
    except Exception:
        _release_invite_quota(taken)
        raise
    names = _inviters([row])
    background.add_task(send_invitation, str(row["id"]), int(row["generation"]), names.get(inviter) or "Someone")
    return _item(row, names)


@router.patch(
    "/{artifact_id}/guests/{guest_id}",
    response_model=ArtifactGuest,
    dependencies=[Depends(require_own_person_credential)],
)
def update_guest(
    guest_id: str, body: ArtifactGuestUpdate, request: Request, ctx: Any = Depends(_require_manage)
) -> ArtifactGuest:
    """Change a guest's role or extend their invitation. Editor or above; a person, not an agent.

    A role change, or an end date that shortens or revives the invitation, ends the guest's open sessions."""
    user, pub, _level = ctx
    _person_only(request, user)
    if body.role is None and body.days is None:
        raise _refuse(422, "nothing_to_change", "Give a new role, a new end date, or both.")
    current = _guest_of(str(pub["id"]), guest_id)
    if current.get("revoked_at") is not None:
        raise _refuse(409, "guest_removed", "This guest was removed. Invite them again instead.")
    refusal = update_unavailable(pub)
    if refusal is not None:
        raise _refuse(409, refusal.code, refusal.message)
    try:
        expires_at = None if body.days is None else datetime.now(UTC) + timedelta(days=body.days)
        row = guests.update_guest(guest_id, level=body.role, expires_at=expires_at, actor_user_id=human_id(user))
    except guests.GuestError as exc:
        raise _translate(exc) from None
    if row is None:
        raise _refuse(409, "guest_removed", "This guest was removed. Invite them again instead.")
    return _item(row, _inviters([row]))


@router.delete("/{artifact_id}/guests/{guest_id}", status_code=204)
def remove_guest(guest_id: str, ctx: Any = Depends(_require_manage)) -> Response:
    """Remove a guest: their sessions and unused sign-in codes end at once. Their comments stay, labelled as theirs.
    Editor or above."""
    _user, pub, _level = ctx
    current = _guest_of(str(pub["id"]), guest_id)
    if current.get("revoked_at") is None:
        guests.revoke_guest(guest_id, actor_user_id=human_id(_user))
    return Response(status_code=204)
