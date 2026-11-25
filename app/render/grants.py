from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from typing import Any

GRANT_PARAM = "g"


@dataclass(frozen=True)
class RedeemedGrant:
    artifact: dict
    user: dict
    level: str
    job_id: str


def grant_key(token: str) -> str:
    return "render-grant:" + hashlib.sha256(token.encode("utf-8")).hexdigest()


def mint(job: dict[str, Any], *, share_id: str, host: str, ttl_s: int) -> str:
    from app.coordination.factory import coordination

    token = secrets.token_urlsafe(32)
    payload = {
        "job_id": str(job["id"]),
        "artifact_id": str(job["artifact_id"]),
        "share_id": share_id,
        "number": int(job["version_number"]),
        "user_id": str(job["user_id"]),
        "host": host,
    }
    coordination().kv_set(grant_key(token), json.dumps(payload), ttl_s=int(ttl_s))
    return token


def job_level(job: dict[str, Any], artifact: dict) -> tuple[dict, str] | None:
    from app.artifacts.access import effective_level
    from app.artifacts.reader_auth import account_usable, reader_level
    from app.render import principal as render_principal
    from src.repositories import users_repo

    if artifact.get("status") == "trashed" or str(artifact.get("id")) != str(job.get("artifact_id")):
        return None
    user = users_repo().get_by_id(str(job.get("user_id") or ""))
    if user is None or not account_usable(user):
        return None
    if job.get("principal") is None:
        level = reader_level(user, artifact)
    else:
        current = render_principal.current(job["principal"])
        level = effective_level(current, artifact) if current is not None else None
    return (user, level) if level else None


def redeem(token: str, *, share_id: str, number: int, host: str) -> RedeemedGrant | str:
    from app.artifacts.access import at_least
    from app.coordination.factory import coordination
    from src.artifacts.secrets import password_active
    from src.repositories import artifacts_repo, render_jobs_repo

    refused = "sign_in"
    if not token:
        return refused
    raw = coordination().kv_delete(grant_key(token))
    if not raw:
        return refused
    try:
        ticket = json.loads(raw)
        bound_number = int(ticket.get("number"))
    except (AttributeError, TypeError, ValueError):
        return refused
    if (
        str(ticket.get("host") or "") != host
        or str(ticket.get("share_id") or "") != share_id
        or bound_number != int(number)
        or not ticket.get("user_id")
        or not ticket.get("job_id")
    ):
        return refused
    jobs = render_jobs_repo()
    job_id = str(ticket["job_id"])
    if not jobs.running_for(job_id, str(ticket["user_id"])):
        return refused
    job = jobs.get(job_id)
    if job is None or str(job.get("artifact_id")) != str(ticket.get("artifact_id")):
        return refused
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None:
        return refused
    version = artifacts_repo().get_version(str(artifact["id"]), bound_number)
    if version is None or version.get("state") != "live":
        return refused
    if job.get("version_sha256") and str(version.get("html_sha256") or "") != str(job["version_sha256"]):
        return refused
    access = job_level(job, artifact)
    if access is None:
        return refused
    user, level = access
    if password_active(artifact) and not at_least(level, "manage"):
        return "password"
    return RedeemedGrant(artifact=artifact, user=user, level=level, job_id=job_id)


def binding_level(job_id: str, subject: str, artifact: dict) -> str | None:
    from src.repositories import render_jobs_repo

    if not job_id or not subject:
        return None
    try:
        jobs = render_jobs_repo()
        if not jobs.running_for(job_id, subject):
            return None
        job = jobs.get(job_id)
        if job is None or str(job.get("user_id")) != subject:
            return None
        access = job_level(job, artifact)
    except Exception:  # noqa: BLE001
        return None
    return access[1] if access else None


def binding_holds(job_id: str, subject: str) -> bool:
    from src.repositories import artifacts_repo, render_jobs_repo

    if not job_id or not subject:
        return False
    try:
        jobs = render_jobs_repo()
        if not jobs.running_for(job_id, subject):
            return False
        job = jobs.get(job_id)
        artifact = artifacts_repo().get(str(job.get("artifact_id"))) if job else None
        return artifact is not None and job_level(job, artifact) is not None
    except Exception:  # noqa: BLE001
        return False


PREVIEW_TOKEN_PREFIX = "pv."


@dataclass(frozen=True)
class RedeemedPreview:
    artifact: dict
    number: int
    lease_token: str
    authority: dict


def preview_grant_key(token: str) -> str:
    return "preview-grant:" + hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_preview_token(token: str) -> bool:
    return bool(token) and token.startswith(PREVIEW_TOKEN_PREFIX)


def mint_preview(
    *,
    artifact_id: str,
    share_id: str,
    number: int,
    html_sha256: str,
    lease_token: str,
    authority: dict[str, Any],
    host: str,
    ttl_s: int,
) -> str:
    from app.coordination.factory import coordination

    token = PREVIEW_TOKEN_PREFIX + secrets.token_urlsafe(32)
    payload = {
        "artifact_id": str(artifact_id),
        "share_id": share_id,
        "number": int(number),
        "html_sha256": str(html_sha256),
        "lease": str(lease_token),
        "authority": dict(authority),
        "host": host,
    }
    coordination().kv_set(preview_grant_key(token), json.dumps(payload), ttl_s=int(ttl_s))
    return token


def preview_artifact_allowed(artifact: dict) -> bool:
    from src.artifacts.secrets import password_active

    return (
        artifact.get("status") != "trashed"
        and (artifact.get("data_mode") or "none") in ("none", "shared")
        and not password_active(artifact)
    )


def redeem_preview(token: str, *, share_id: str, number: int, host: str) -> RedeemedPreview | str:
    from app.coordination.factory import coordination
    from src.artifacts.previews import authority_matches
    from src.repositories import artifact_previews_repo, artifacts_repo

    refused = "sign_in"
    if not is_preview_token(token):
        return refused
    raw = coordination().kv_delete(preview_grant_key(token))
    if not raw:
        return refused
    try:
        ticket = json.loads(raw)
        bound_number = int(ticket.get("number"))
    except (AttributeError, TypeError, ValueError):
        return refused
    if (
        str(ticket.get("host") or "") != host
        or str(ticket.get("share_id") or "") != share_id
        or bound_number != int(number)
        or not ticket.get("lease")
        or not ticket.get("html_sha256")
    ):
        return refused
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or str(artifact.get("id")) != str(ticket.get("artifact_id") or ""):
        return refused
    if not preview_artifact_allowed(artifact) or artifact.get("head_version") != bound_number:
        return refused
    bound_authority = ticket.get("authority")
    if not isinstance(bound_authority, dict) or not authority_matches(bound_authority, artifact):
        return refused
    version = artifacts_repo().get_version(str(artifact["id"]), bound_number)
    if version is None or version.get("state") != "live":
        return refused
    if str(version.get("html_sha256") or "") != str(ticket["html_sha256"]):
        return refused
    if not artifact_previews_repo().lease_holds(str(artifact["id"]), bound_number, str(ticket["lease"])):
        return refused
    return RedeemedPreview(
        artifact=artifact, number=bound_number, lease_token=str(ticket["lease"]), authority=bound_authority
    )


def preview_binding(redeemed: RedeemedPreview) -> dict[str, Any]:
    return {
        "sb": "preview",
        "art": str(redeemed.artifact["id"]),
        "ver": int(redeemed.number),
        "lease": redeemed.lease_token,
        "auth": dict(redeemed.authority),
    }


def preview_binding_holds(binding: Any, artifact: dict) -> bool:
    from src.artifacts.previews import authority_matches
    from src.repositories import artifact_previews_repo

    if not isinstance(binding, dict) or binding.get("sb") != "preview":
        return False
    try:
        number = int(binding.get("ver") or 0)
    except (TypeError, ValueError):
        return False
    if str(binding.get("art") or "") != str(artifact.get("id")) or not preview_artifact_allowed(artifact):
        return False
    if not isinstance(binding.get("auth"), dict) or not authority_matches(binding["auth"], artifact):
        return False
    try:
        return bool(artifact_previews_repo().lease_holds(str(artifact["id"]), number, str(binding.get("lease") or "")))
    except Exception:  # noqa: BLE001
        return False


READ_ALOUD_TOKEN_PREFIX = "ra."


@dataclass(frozen=True)
class RedeemedReadAloud:
    artifact: dict
    number: int
    expires_at: int


def read_aloud_grant_key(token: str) -> str:
    return "read-aloud-grant:" + hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_read_aloud_token(token: str) -> bool:
    return bool(token) and token.startswith(READ_ALOUD_TOKEN_PREFIX)


def mint_read_aloud(*, artifact_id: str, share_id: str, number: int, html_sha256: str, host: str, ttl_s: int) -> str:
    import time

    from app.coordination.factory import coordination

    token = READ_ALOUD_TOKEN_PREFIX + secrets.token_urlsafe(32)
    payload = {
        "artifact_id": str(artifact_id),
        "share_id": share_id,
        "number": int(number),
        "html_sha256": str(html_sha256),
        "host": host,
        "exp": int(time.time()) + int(ttl_s),
    }
    coordination().kv_set(read_aloud_grant_key(token), json.dumps(payload), ttl_s=int(ttl_s))
    return token


def _read_aloud_version_live(artifact: dict, number: int) -> dict | None:
    from src.repositories import artifacts_repo

    if artifact.get("status") == "trashed":
        return None
    version = artifacts_repo().get_version(str(artifact["id"]), int(number))
    return version if version is not None and version.get("state") == "live" else None


def redeem_read_aloud(token: str, *, share_id: str, number: int, host: str) -> RedeemedReadAloud | str:
    import time

    from app.coordination.factory import coordination
    from src.repositories import artifacts_repo

    refused = "sign_in"
    if not is_read_aloud_token(token):
        return refused
    raw = coordination().kv_delete(read_aloud_grant_key(token))
    if not raw:
        return refused
    try:
        ticket = json.loads(raw)
        bound_number = int(ticket.get("number"))
        expires_at = int(ticket.get("exp"))
    except (AttributeError, TypeError, ValueError):
        return refused
    if (
        str(ticket.get("host") or "") != host
        or str(ticket.get("share_id") or "") != share_id
        or bound_number != int(number)
        or not ticket.get("html_sha256")
        or expires_at <= int(time.time())
    ):
        return refused
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or str(artifact.get("id")) != str(ticket.get("artifact_id") or ""):
        return refused
    version = _read_aloud_version_live(artifact, bound_number)
    if version is None or str(version.get("html_sha256") or "") != str(ticket["html_sha256"]):
        return refused
    return RedeemedReadAloud(artifact=artifact, number=bound_number, expires_at=expires_at)


def read_aloud_binding(redeemed: RedeemedReadAloud) -> dict[str, Any]:
    return {
        "sb": "read_aloud",
        "art": str(redeemed.artifact["id"]),
        "ver": int(redeemed.number),
        "sexp": int(redeemed.expires_at),
    }


def read_aloud_binding_holds(binding: Any, artifact: dict) -> bool:
    import time

    if not isinstance(binding, dict) or binding.get("sb") != "read_aloud":
        return False
    try:
        number = int(binding.get("ver") or 0)
        expires_at = int(binding.get("sexp") or 0)
    except (TypeError, ValueError):
        return False
    if str(binding.get("art") or "") != str(artifact.get("id")) or expires_at <= int(time.time()):
        return False
    try:
        return _read_aloud_version_live(artifact, number) is not None
    except Exception:  # noqa: BLE001
        return False
