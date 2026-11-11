"""Live cursors on the reader host: credentials, access checks and tickets.

The fan-out lives in :mod:`app.artifacts.presence_hub`; this module answers
who may join which room. Everything here is re-taken from the database on
every call, so a revoked grant, a trashed artifact, the per-artifact setting
or the rollout switch ends presence on the next ticket and the next re-check.
"""

from __future__ import annotations

import colorsys
import hashlib
import hmac
import json
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

log = logging.getLogger(__name__)

SWITCH = "artifact_live_cursors"
TICKET_TTL_SECONDS = 30
TICKET_KEY_PREFIX = "artifact-presence-ticket-used:"
TICKET_RATE_LIMIT = "60/minute"
VISIBILITIES = ("unset", "visible", "hidden")
SETTABLE_VISIBILITIES = ("visible", "hidden")
TOKEN_VISIBILITIES = ("hidden",)
MAX_NAME_CHARS = 80

LIMIT_DEFAULTS: dict[str, int] = {
    "max_sockets_per_user": 5,
    "max_sockets_per_room": 300,
    "max_sockets_per_process": 3000,
    "max_unauthenticated_sockets": 200,
}

_USER_KEY_DOMAIN = b"agnes-artifacts:presence-user:v1"


class PresenceRefused(Exception):
    def __init__(self, status: int, error: str) -> None:
        super().__init__(error)
        self.status = status
        self.error = error


@dataclass
class PresenceReader:
    artifact: dict
    user: dict
    claims: dict
    level: str

    @property
    def user_id(self) -> str:
        return str(self.claims["usr"])

    @property
    def version(self) -> int:
        return int(self.claims["ver"])

    @property
    def page_id(self) -> str:
        return str(self.claims.get("pag") or "")


def limits() -> dict[str, int]:
    from app.instance_config import get_value

    configured = {
        "max_sockets_per_user": get_value("artifacts", "live_cursors", "max_sockets_per_user", default=None),
        "max_sockets_per_room": get_value("artifacts", "live_cursors", "max_sockets_per_room", default=None),
        "max_sockets_per_process": get_value("artifacts", "live_cursors", "max_sockets_per_process", default=None),
        "max_unauthenticated_sockets": get_value(
            "artifacts", "live_cursors", "max_unauthenticated_sockets", default=None
        ),
    }
    return {
        key: raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else LIMIT_DEFAULTS[key]
        for key, raw in configured.items()
    }


def switch_on() -> bool:
    from app.artifacts.access import artifacts_enabled
    from app.switches import switch_value

    return artifacts_enabled() and bool(switch_value(SWITCH))


def artifact_open(artifact: dict | None) -> bool:
    return (
        artifact is not None
        and artifact.get("status") != "trashed"
        and bool(artifact.get("live_cursors", True))
        and bool(artifact.get("reader_menu"))
    )


def room_key(artifact_id: str, version: int, page_id: str | None) -> str:
    return f"{artifact_id}:{int(version)}:{page_id or ''}"


def user_key(room: str, user_id: str) -> str:
    from app.auth.jwt import get_signing_secret

    message = b"\x00".join([_USER_KEY_DOMAIN, room.encode(), str(user_id).encode()])
    return hmac.new(get_signing_secret().encode(), message, hashlib.sha256).hexdigest()[:16]


def colour(user_id: str) -> str:
    digest = hashlib.sha256(str(user_id).encode()).digest()
    hue = int.from_bytes(digest[:2], "big") / 65536
    red, green, blue = colorsys.hls_to_rgb(hue, 0.42, 0.72)
    return "#{:02x}{:02x}{:02x}".format(round(red * 255), round(green * 255), round(blue * 255))


def display_name(user: dict) -> str:
    name = " ".join(str(user.get("name") or "").split())
    if not name:
        name = str(user.get("email") or "").split("@", 1)[0].strip()
    return (name or "Reader")[:MAX_NAME_CHARS]


def script_tag(ctx: Any, version_number: int | None, page_id: str | None = None) -> str:
    from app.artifacts import pages
    from src.artifacts.secrets import mint_presence_token

    if version_number is None or ctx.actor is None or ctx.read_only:
        return ""
    binding = ctx.binding
    if not isinstance(binding, dict) or binding.get("sb") != "cookie":
        return ""
    user_id = str(ctx.actor.get("id") or "")
    if not user_id or not artifact_open(ctx.artifact) or not switch_on():
        return ""
    token = mint_presence_token(
        ctx.artifact, user_id=user_id, version_number=int(version_number), page_id=page_id, binding=binding
    )
    return pages.presence_script_tag(ctx.share_id, token=token)


def access_holds(artifact: dict, grant: dict) -> dict | None:
    from app.artifacts.access import at_least
    from app.artifacts.reader_auth import binding_holds, reader_level
    from src.artifacts.audience import audience_covers
    from src.artifacts.secrets import password_active
    from src.repositories import users_repo

    if int(grant.get("gen", -1)) != int(artifact.get("share_generation") or 0):
        return None
    user_id = str(grant.get("usr") or "")
    if not user_id:
        return None
    user = users_repo().get_by_id(user_id)
    if user is None or not bool(user.get("active", True)) or user.get("deactivated_at"):
        return None
    binding = grant.get("bnd")
    if not isinstance(binding, dict) or not binding_holds(binding, user_id):
        return None
    level = reader_level(user, artifact)
    if not at_least(level, "read"):
        return None
    if (
        password_active(artifact)
        and not at_least(level, "manage")
        and int(grant.get("pep", -1)) != int(artifact.get("password_epoch") or 0)
    ):
        return None
    if not audience_covers(artifact):
        return None
    return {"user": dict(user), "level": str(level)}


def version_live(artifact: dict, version: int, page_id: str | None) -> bool:
    if page_id:
        from app.artifacts.reader_auth import space_reader_enabled
        from src.repositories import artifact_pages_repo

        if not space_reader_enabled():
            return False
        repo = artifact_pages_repo()
        page = repo.get(str(artifact["id"]), page_id)
        if page is None or page.get("trashed_at") is not None:
            return False
        row = repo.version(page_id, int(version))
        return row is not None and row.get("state") == "live"
    from src.repositories import artifacts_repo

    row = artifacts_repo().get_version(str(artifact["id"]), int(version))
    return row is not None and row.get("state") == "live"


def open_artifact(artifact_id: str, version: int, page_id: str | None) -> dict | None:
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(artifact_id)
    if not artifact_open(artifact) or not version_live(artifact, version, page_id):  # type: ignore[arg-type]
        return None
    return artifact


def verify(authorization: str, share_id: str) -> PresenceReader:
    from src.artifacts.secrets import read_presence_token
    from src.repositories import artifacts_repo

    if not switch_on():
        raise PresenceRefused(404, "not_found")
    if not authorization.lower().startswith("bearer "):
        raise PresenceRefused(403, "sign_in_required")
    claims = read_presence_token(authorization.split(" ", 1)[1].strip())
    if claims is None or not claims.get("usr") or not isinstance(claims.get("ver"), int):
        raise PresenceRefused(403, "invalid_presence_token")
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed":
        raise PresenceRefused(404, "not_found")
    if str(claims.get("art") or "") != str(artifact["id"]) or str(claims.get("shr") or "") != share_id:
        raise PresenceRefused(403, "invalid_presence_token")
    held = access_holds(artifact, claims)
    if held is None:
        raise PresenceRefused(403, "access_ended")
    if not artifact_open(artifact):
        raise PresenceRefused(403, "live_cursors_off")
    page_id = str(claims.get("pag") or "") or None
    if not version_live(artifact, int(claims["ver"]), page_id):
        raise PresenceRefused(403, "version_gone")
    return PresenceReader(artifact=artifact, user=held["user"], claims=claims, level=held["level"])


def visibility_of(user_id: str) -> str:
    from src.repositories import user_preferences_repo

    return str(user_preferences_repo().get_artifact_live_cursors(user_id))


def issue_ticket(reader: PresenceReader) -> dict[str, str]:
    from src.artifacts.secrets import mint_presence_ticket, mint_presence_token

    visibility = visibility_of(reader.user_id)
    binding = dict(reader.claims.get("bnd") or {})
    ticket = mint_presence_ticket(
        {
            "art": str(reader.artifact["id"]),
            "shr": str(reader.artifact["share_id"]),
            "ver": reader.version,
            "pag": reader.page_id,
            "usr": reader.user_id,
            "bnd": binding,
            "gen": int(reader.artifact.get("share_generation") or 0),
            "pep": int(reader.artifact.get("password_epoch") or 0),
        }
    )
    token = mint_presence_token(
        reader.artifact,
        user_id=reader.user_id,
        version_number=reader.version,
        page_id=reader.page_id or None,
        binding=binding,
    )
    share_id = str(reader.artifact["share_id"])
    return {
        "ticket": ticket,
        "token": token,
        "visibility": visibility,
        "ws": "/p/" + quote(share_id, safe="") + "/presence/ws",
        "choice": choice_path(share_id),
    }


def choice_path(share_id: str) -> str:
    return "/p/" + quote(share_id, safe="") + "/presence/choice"


def may_choose(ctx: Any) -> bool:
    binding = ctx.binding
    return (
        ctx.actor is not None
        and not ctx.read_only
        and isinstance(binding, dict)
        and binding.get("sb") == "cookie"
        and bool(ctx.actor.get("id"))
        and artifact_open(ctx.artifact)
        and switch_on()
    )


def consume_ticket(ticket: Any) -> dict | None:
    from app.coordination.factory import coordination
    from src.artifacts.secrets import read_presence_ticket

    if not isinstance(ticket, str) or len(ticket) > 4096:
        return None
    claims = read_presence_ticket(ticket)
    if claims is None or not claims.get("jti") or not claims.get("usr") or not claims.get("art"):
        return None
    if not isinstance(claims.get("ver"), int):
        return None
    used = coordination().incr(TICKET_KEY_PREFIX + str(claims["jti"]), ttl_s=TICKET_TTL_SECONDS * 2)
    if used != 1:
        return None
    return claims


def ticket_claims(ticket: Any, share_id: str) -> dict | None:
    claims = consume_ticket(ticket)
    if claims is None or str(claims.get("shr") or "") != share_id:
        return None
    return claims


def join_grant(claims: dict, share_id: str) -> dict | None:
    if not switch_on():
        return None
    artifact = open_artifact(str(claims["art"]), int(claims["ver"]), str(claims.get("pag") or "") or None)
    if artifact is None or str(artifact.get("share_id") or "") != share_id:
        return None
    held = access_holds(artifact, claims)
    if held is None:
        return None
    user_id = str(claims["usr"])
    return {
        "art": str(claims["art"]),
        "shr": share_id,
        "ver": int(claims["ver"]),
        "pag": str(claims.get("pag") or ""),
        "usr": user_id,
        "bnd": claims.get("bnd"),
        "gen": claims.get("gen"),
        "pep": claims.get("pep"),
        "name": display_name(held["user"]),
        "colour": colour(user_id),
        "vis": visibility_of(user_id),
    }


def set_visibility(user_id: str, value: str) -> str:
    from app.artifacts import presence_hub
    from src.repositories import user_preferences_repo

    stored = str(user_preferences_repo().set_artifact_live_cursors(user_id, value))
    presence_hub.refresh_visibility(user_id)
    return stored


def recheck(rooms: list[dict]) -> dict[str, str]:
    verdicts: dict[str, str] = {}
    on = switch_on()
    for room in rooms:
        artifact = open_artifact(room["art"], room["ver"], room["pag"] or None) if on else None
        held: dict[tuple[str, str], bool] = {}
        for peer_id, grant in room["peers"]:
            key = (str(grant.get("usr")), json.dumps(grant.get("bnd"), sort_keys=True))
            if artifact is not None and key not in held:
                held[key] = access_holds(artifact, grant) is not None
            verdicts[peer_id] = "keep" if artifact is not None and held[key] else "close"
    return verdicts
