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
