from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.user_identity import normalize_email

logger = logging.getLogger(__name__)

ROLLOUT_SWITCH = "artifact_guests"
KILL_SWITCH = "artifact_guests_enabled"
GUEST_LEVELS: tuple[str, ...] = ("read", "contribute")
CHALLENGE_TTL_SECONDS = 15 * 60
MAX_ATTEMPTS = 5
MAX_CODES_PER_HOUR = 5
SESSION_TTL_SECONDS = 12 * 60 * 60
MAX_INVITATION_DAYS = 365
EMAIL_MAX_LENGTH = 254
DISPLAY_NAME_MAX_LENGTH = 120
VAULT_KEY_NAME = "artifact_guests/challenge_key"

_VERIFIER_DOMAIN = b"agnes-artifact-guest-challenge:v1"
_LINK_CSRF_DOMAIN = b"agnes-artifact-guest-link-csrf:v1"
_EMAIL_RE = re.compile(
    r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
)
_CODE_RE = re.compile(r"[0-9]{6}")
_LINK_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
_CHALLENGE_ID_RE = re.compile(r"agc_[0-9a-f]{32}")


class GuestError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class GuestSignInUnavailable(GuestError):
    pass


@dataclass(frozen=True)
class GuestPrincipal:
    guest_id: str
    artifact_id: str
    email: str
    display_name: str
    level: str
    expires_at: datetime
    session_id: str
    generation: int
    epoch: int = 0
    session_expires_s: int = 0

    @property
    def label(self) -> str:
        return f"{self.display_name} (guest)"

    @property
    def quota_key(self) -> str:
        return f"guest:{self.guest_id}"


@dataclass(frozen=True)
class IssuedChallenge:
    guest_id: str
    challenge_id: str
    code: str
    link_token: str


def guests_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(ROLLOUT_SWITCH)) and bool(switch_value(KILL_SWITCH))


def guests_on_in(config: dict) -> bool:
    from app.instance_config import coerce_flag_value
    from app.switches import get_switch

    def value(name: str) -> bool:
        switch = get_switch(name)
        node: Any = config
        for key in switch.config_keys:
            node = node.get(key) if isinstance(node, dict) else None
        return bool(switch.default if node is None else coerce_flag_value(node, switch.default))

    return value(ROLLOUT_SWITCH) and value(KILL_SWITCH)


def admit() -> int | None:
    if not guests_enabled():
        observe_off()
        return None
    epoch, _changed = _repo().observe(True)
    if not guests_enabled():
        observe_off()
        return None
    return int(epoch)


def observe_off() -> None:
    from src.repositories import RequiresPostgresBackend

    try:
        epoch, changed = _repo().observe(False)
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("artifact guests: could not record that guests are off")
        return
    if changed:
        _audit(
            "artifact.guest.sessions_invalidated",
            actor_user_id=None,
            resource="artifact_guests",
            params={"epoch": int(epoch), "reason": "observed_off"},
        )


def challenge_still_live(challenge_id: str) -> bool:
    if not guests_enabled():
        return False
    try:
        return bool(_repo().challenge_live(challenge_id, MAX_ATTEMPTS))
    except Exception:
        logger.exception("artifact guests: could not re-check a sign-in code before sending it")
        return False


def external_access_denied() -> bool:
    from app.instance_config import artifacts_config

    return artifacts_config().get("external_access") == "deny"


def artifact_accepts_guests(artifact: dict | None) -> bool:
    if not artifact or artifact.get("status") == "trashed":
        return False
    return (artifact.get("data_mode") or "none") == "none" and not external_access_denied()


def canonical_email(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) > EMAIL_MAX_LENGTH * 2:
        return None
    email = normalize_email(value)
    if not email or len(email) > EMAIL_MAX_LENGTH or not email.isascii():
        return None
    if not _EMAIL_RE.fullmatch(email) or len(email.split("@", 1)[0]) > 64:
        return None
    return email


def clean_display_name(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) > DISPLAY_NAME_MAX_LENGTH * 4:
        return None
    name = " ".join(value.split())
    if not name or len(name) > DISPLAY_NAME_MAX_LENGTH:
        return None
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn") for ch in name):
        return None
    return name


def clean_code(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) > 16:
        return None
    code = "".join(value.split())
    return code if _CODE_RE.fullmatch(code) else None


def valid_link_secret(challenge_id: Any, token: Any) -> bool:
    return (
        isinstance(challenge_id, str)
        and isinstance(token, str)
        and bool(_CHALLENGE_ID_RE.fullmatch(challenge_id))
        and bool(_LINK_TOKEN_RE.fullmatch(token))
    )


def challenge_key() -> bytes:
    from src.repositories import system_secrets_repo

    try:
        vault = system_secrets_repo()
        value = vault.get(VAULT_KEY_NAME)
        if not value:
            vault.insert_if_absent(VAULT_KEY_NAME, secrets.token_urlsafe(48))
            value = vault.get(VAULT_KEY_NAME)
    except Exception as exc:
        logger.error("artifact guest sign-in key unavailable: %s", type(exc).__name__)
        raise GuestSignInUnavailable("guest_sign_in_unavailable", "guest sign-in is unavailable") from exc
    if not value or len(value) < 32:
        raise GuestSignInUnavailable("guest_sign_in_unavailable", "guest sign-in is unavailable")
    return value.encode("utf-8")


def verifier(key: bytes, challenge_id: str, kind: str, secret: str) -> str:
    message = b"\x00".join([_VERIFIER_DOMAIN, challenge_id.encode(), kind.encode(), secret.encode()])
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def link_csrf(key: bytes, csrf_cookie: str, challenge_id: str) -> str:
    message = b"\x00".join([_LINK_CSRF_DOMAIN, challenge_id.encode(), csrf_cookie.encode()])
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _matches(key: bytes, kind: str, supplied: str):
    def check(challenge_id: str, stored: str) -> bool:
        return hmac.compare_digest(verifier(key, challenge_id, kind, supplied), stored)

    return check


def _repo() -> Any:
    from src.repositories import artifact_guests_repo

    return artifact_guests_repo()


def issue_challenge(artifact: dict, email: str, key: bytes, admission_epoch: int) -> IssuedChallenge | None:
    from src.repositories.artifact_guests_pg import StaleGuestEpoch

    challenge_id = "agc_" + secrets.token_hex(16)
    code = f"{secrets.randbelow(1_000_000):06d}"
    link_token = secrets.token_urlsafe(32)
    try:
        guest = _repo().create_challenge(
            artifact_id=str(artifact["id"]),
            email=email,
            challenge_id=challenge_id,
            link_verifier=verifier(key, challenge_id, "link", link_token),
            code_verifier=verifier(key, challenge_id, "code", code),
            ttl_seconds=CHALLENGE_TTL_SECONDS,
            admission_epoch=int(admission_epoch),
            max_per_hour=MAX_CODES_PER_HOUR,
        )
    except StaleGuestEpoch:
        return None
    if guest is None:
        return None
    return IssuedChallenge(str(guest["id"]), challenge_id, code, link_token)


def spend_code(artifact: dict, email: str, code: str, key: bytes, admission_epoch: int) -> dict | None:
    return _repo().spend_code(
        artifact_id=str(artifact["id"]),
        email=email,
        check=_matches(key, "code", code),
        max_attempts=MAX_ATTEMPTS,
        admission_epoch=int(admission_epoch),
    )


def spend_link(artifact: dict, challenge_id: str, token: str, key: bytes, admission_epoch: int) -> dict | None:
    return _repo().spend_link(
        artifact_id=str(artifact["id"]),
        challenge_id=challenge_id,
        check=_matches(key, "link", token),
        max_attempts=MAX_ATTEMPTS,
        admission_epoch=int(admission_epoch),
    )


def link_email(artifact: dict, challenge_id: str, token: str, key: bytes) -> str | None:
    row = _repo().link_challenge(artifact_id=str(artifact["id"]), challenge_id=challenge_id, max_attempts=MAX_ATTEMPTS)
    if row is None or not _matches(key, "link", token)(challenge_id, str(row["link_verifier"])):
        return None
    return str(row["email_canonical"])


def session_expiry(guest: dict, now: datetime | None = None) -> datetime:
    moment = now or datetime.now(UTC)
    return min(moment + timedelta(seconds=SESSION_TTL_SECONDS), _aware(guest["expires_at"]))


def principal_for(row: dict, *, session_id: str, epoch: int = 0) -> GuestPrincipal:
    return GuestPrincipal(
        guest_id=str(row["id"]),
        artifact_id=str(row["artifact_id"]),
        email=str(row["email_canonical"]),
        display_name=str(row["display_name"]),
        level=str(row["level"]),
        expires_at=_aware(row["expires_at"]),
        session_id=session_id,
        generation=int(row["generation"]),
        epoch=int(epoch),
    )


def live_principal(
    artifact: dict, *, guest_id: str, artifact_id: str, generation: int, epoch: int, session_id: str
) -> GuestPrincipal | None:
    if str(artifact.get("id")) != artifact_id:
        return None
    admitted = admit()
    if admitted is None or not artifact_accepts_guests(artifact):
        return None
    row = _repo().resolve_session(guest_id)
    if row is None or not row.get("live"):
        return None
    if str(row["artifact_id"]) != artifact_id or str(row.get("share_id")) != str(artifact.get("share_id")):
        return None
    if row.get("artifact_status") == "trashed" or row.get("data_mode") != "none":
        return None
    if int(row["generation"]) != int(generation) or not row.get("observed_on"):
        return None
    if int(row.get("epoch") or 0) != int(epoch) or int(epoch) != admitted:
        return None
    if row["level"] not in GUEST_LEVELS:
        return None
    return principal_for(row, session_id=session_id, epoch=int(epoch))


def guest_actor(principal: GuestPrincipal) -> dict:
    return {"guest": principal, "level": principal.level}


def guest_of(actor: Any) -> GuestPrincipal | None:
    if isinstance(actor, dict):
        candidate = actor.get("guest")
        if isinstance(candidate, GuestPrincipal):
            return candidate
    return None


def guest_may_comment(principal: GuestPrincipal, artifact: dict) -> bool:
    return (
        principal.level == "contribute"
        and str(artifact.get("id")) == principal.artifact_id
        and artifact.get("status") != "trashed"
    )


def require_live_in(conn: Any, principal: GuestPrincipal, *, need_comment: bool) -> None:
    from src.artifacts.errors import InsufficientLevel

    if not guests_enabled() or external_access_denied():
        raise InsufficientLevel("guest access to this artifact has ended", hint="ask the person who invited you")
    level = _repo().lock_live(
        conn,
        guest_id=principal.guest_id,
        artifact_id=principal.artifact_id,
        generation=principal.generation,
        epoch=principal.epoch,
    )
    if level is None:
        raise InsufficientLevel("guest access to this artifact has ended", hint="ask the person who invited you")
    if need_comment and level != "contribute":
        raise InsufficientLevel("a guest Reader can read this artifact but not comment on it")
    if external_access_denied():
        raise InsufficientLevel("guest access to this artifact has ended", hint="ask the person who invited you")


def guest_labels(guest_ids: Any) -> dict[str, str]:
    wanted = sorted({str(g) for g in guest_ids if g})
    if not wanted:
        return {}
    try:
        rows = _repo().display_names(wanted)
    except Exception:
        logger.warning("artifact guests: could not look up guest names", exc_info=True)
        return {}
    return {guest_id: f"{name} (guest)" for guest_id, name in rows.items()}


def _aware(value: Any) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _audit(action: str, *, actor_user_id: str | None, resource: str, params: dict) -> None:
    from src.audit_helpers import log_safe

    log_safe(user_id=actor_user_id, action=action, resource=resource, params=params)


def _validated_expiry(expires_at: Any) -> datetime:
    if not isinstance(expires_at, datetime):
        raise GuestError("invalid_expiry", "an invitation needs an explicit expiry date")
    moment = _aware(expires_at)
    now = datetime.now(UTC)
    if moment <= now or moment > now + timedelta(days=MAX_INVITATION_DAYS):
        raise GuestError(
            "invalid_expiry", f"an invitation expires in the future, at most {MAX_INVITATION_DAYS} days ahead"
        )
    return moment


def _validated_level(level: Any) -> str:
    if level not in GUEST_LEVELS:
        raise GuestError("invalid_level", "a guest is a Reader or a Commenter")
    return str(level)


def invite_guest(
    artifact: dict,
    *,
    email: Any,
    display_name: Any,
    level: Any,
    expires_at: Any,
    actor_user_id: str,
    daily_limits: tuple[int, int, int] | None = None,
) -> dict:
    if not guests_enabled():
        raise GuestError("artifact_guests_disabled", "artifact guests are turned off")
    canonical = canonical_email(email)
    if canonical is None:
        raise GuestError("invalid_email", "enter a valid email address")
    name = clean_display_name(display_name)
    if name is None:
        raise GuestError("invalid_name", f"a guest's name is 1 to {DISPLAY_NAME_MAX_LENGTH} characters")
    moment = _validated_expiry(expires_at)
    chosen = _validated_level(level)
    if not artifact_accepts_guests(artifact):
        raise GuestError("guests_not_allowed", "this artifact cannot have guests")
    from src.repositories.artifact_guests_pg import GuestInviteLimitReached

    try:
        row = _repo().invite(
            guest_id="agu_" + secrets.token_hex(16),
            artifact_id=str(artifact["id"]),
            email=canonical,
            display_name=name,
            level=chosen,
            expires_at=moment,
            invited_by=actor_user_id,
            daily_limits=daily_limits,
        )
    except GuestInviteLimitReached:
        raise GuestError(
            "guest_invite_rate_limited", "too many invitations from you, to this artifact or to this address today"
        ) from None
    if row is None:
        raise GuestError("guests_not_allowed", "this artifact cannot have guests")
    _audit(
        "artifact.guest.invite",
        actor_user_id=actor_user_id,
        resource=f"artifact:{artifact['id']}",
        params={"guest_id": str(row["id"]), "level": chosen, "generation": int(row["generation"])},
    )
    return row


def set_guest_level(guest_id: str, level: Any, *, actor_user_id: str) -> dict | None:
    chosen = _validated_level(level)
    row = _repo().set_level(guest_id, chosen)
    if row is not None:
        _audit(
            "artifact.guest.update",
            actor_user_id=actor_user_id,
            resource=f"artifact:{row['artifact_id']}",
            params={"guest_id": guest_id, "level": chosen, "generation": int(row["generation"])},
        )
    return row


def extend_guest(guest_id: str, expires_at: Any, *, actor_user_id: str) -> dict | None:
    moment = _validated_expiry(expires_at)
    from src.repositories.artifact_guests_pg import ArtifactRefusesGuests

    if external_access_denied():
        raise GuestError("guests_not_allowed", "this artifact cannot have guests")
    try:
        row = _repo().extend(guest_id, moment)
    except ArtifactRefusesGuests:
        raise GuestError("guests_not_allowed", "this artifact cannot have guests") from None
    if row is not None:
        _audit(
            "artifact.guest.update",
            actor_user_id=actor_user_id,
            resource=f"artifact:{row['artifact_id']}",
            params={"guest_id": guest_id, "expires_at": moment.isoformat()},
        )
    return row


def validated_expiry(expires_at: Any) -> datetime:
    return _validated_expiry(expires_at)


def update_guest(
    guest_id: str, *, level: Any, expires_at: Any, actor_user_id: str, extend_days: Any = None
) -> dict | None:
    from src.repositories.artifact_guests_pg import ArtifactRefusesGuests

    chosen = None if level is None else _validated_level(level)
    moment = None if expires_at is None else _validated_expiry(expires_at)
    if extend_days is not None and (
        moment is not None
        or not isinstance(extend_days, int)
        or isinstance(extend_days, bool)
        or not 1 <= extend_days <= MAX_INVITATION_DAYS
    ):
        raise GuestError("invalid_expiry", f"extend by 1 to {MAX_INVITATION_DAYS} days, without a new end date")
    if chosen is None and moment is None and extend_days is None:
        raise GuestError("nothing_to_change", "give a new role, a new end date, or both")
    if external_access_denied():
        raise GuestError("guests_not_allowed", "this artifact cannot have guests")
    try:
        row = _repo().update(
            guest_id, level=chosen, expires_at=moment, extend_days=extend_days, max_days=MAX_INVITATION_DAYS
        )
    except ArtifactRefusesGuests:
        raise GuestError("guests_not_allowed", "this artifact cannot have guests") from None
    if row is not None:
        params: dict[str, Any] = {"guest_id": guest_id, "generation": int(row["generation"])}
        if chosen is not None:
            params["level"] = chosen
        if moment is not None or extend_days is not None:
            params["expires_at"] = _aware(row["expires_at"]).isoformat()
        if extend_days is not None:
            params["extend_days"] = int(extend_days)
        _audit(
            "artifact.guest.update",
            actor_user_id=actor_user_id,
            resource=f"artifact:{row['artifact_id']}",
            params=params,
        )
    return row


def guest_discussion_note(visibility: str | None) -> str | None:
    if visibility == "all":
        return "Invited guests can read this discussion, not only members."
    if visibility == "own":
        return "Invited guests can read the threads they start, including the replies in them."
    return None


def member_guest_visibility(artifact: dict, *, member: bool) -> str | None:
    return guest_visibility(artifact) if member else None


def guest_visibility(artifact: dict) -> str | None:
    from src.repositories import RequiresPostgresBackend

    if not guests_enabled():
        return None
    try:
        rows = _repo().list_for_artifact(str(artifact["id"]))
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.warning("artifact guests: could not count live guests", exc_info=True)
        return None
    if not any(row.get("live") for row in rows):
        return None
    return "all" if artifact.get("comments_visible", True) else "own"


def revoke_guest(guest_id: str, *, actor_user_id: str) -> dict | None:
    row = _repo().revoke(guest_id)
    if row is not None:
        _audit(
            "artifact.guest.revoke",
            actor_user_id=actor_user_id,
            resource=f"artifact:{row['artifact_id']}",
            params={"guest_id": guest_id, "generation": int(row["generation"])},
        )
    return row


def end_guest_session(guest_id: str, generation: int) -> None:
    _repo().end_session(guest_id, int(generation))


class GuestSessionsNotEnded(GuestError):
    pass


def rotate_challenge_key(*, actor_user_id: str | None) -> None:
    from src.repositories import system_secrets_repo

    _repo()
    system_secrets_repo().upsert(VAULT_KEY_NAME, secrets.token_urlsafe(48))
    _audit(
        "artifact.guest.challenge_key_rotate",
        actor_user_id=actor_user_id,
        resource=f"system_secret:{VAULT_KEY_NAME}",
        params={},
    )
    try:
        invalidate_all_guest_sessions(actor_user_id=actor_user_id, reason="key_rotate")
    except Exception as exc:
        raise GuestSessionsNotEnded(
            "artifact_guest_sessions_not_ended", "the key was replaced but guest sessions could not be ended"
        ) from exc


def invalidate_all_guest_sessions(*, actor_user_id: str | None, reason: str) -> int:
    epoch = int(_repo().bump_epoch())
    _audit(
        "artifact.guest.sessions_invalidated",
        actor_user_id=actor_user_id,
        resource="artifact_guests",
        params={"epoch": epoch, "reason": reason},
    )
    return epoch


def record_switch_save(before: dict, after: dict, *, actor_user_id: str | None) -> None:
    if not guests_on_in(before) or guests_on_in(after):
        return
    from src.repositories import RequiresPostgresBackend

    try:
        invalidate_all_guest_sessions(actor_user_id=actor_user_id, reason="switch_off")
    except RequiresPostgresBackend:
        return
