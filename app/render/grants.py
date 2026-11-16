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


def redeem(token: str, *, share_id: str, number: int, host: str) -> RedeemedGrant | str:
    from app.artifacts.access import at_least, effective_level
    from app.artifacts.reader_auth import account_usable, reader_level
    from app.coordination.factory import coordination
    from app.render import principal as render_principal
    from app.render.settings import enabled
    from src.artifacts.secrets import password_active
    from src.repositories import artifacts_repo, render_jobs_repo, users_repo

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
    if not enabled():
        return refused
    jobs = render_jobs_repo()
    job_id = str(ticket["job_id"])
    user_id = str(ticket["user_id"])
    if not jobs.running_for(job_id, user_id):
        return refused
    job = jobs.get(job_id)
    if job is None or str(job.get("artifact_id")) != str(ticket.get("artifact_id")):
        return refused
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed" or str(artifact.get("id")) != str(job["artifact_id"]):
        return refused
    version = artifacts_repo().get_version(str(artifact["id"]), bound_number)
    if version is None or version.get("state") != "live":
        return refused
    if job.get("version_sha256") and str(version.get("html_sha256") or "") != str(job["version_sha256"]):
        return refused
    user = users_repo().get_by_id(user_id)
    if user is None or not account_usable(user):
        return refused
    level = reader_level(user, artifact)
    if level is None:
        return refused
    if job.get("principal") is not None:
        restricted = render_principal.restore(job["principal"])
        if restricted is None or effective_level(restricted, artifact) is None:
            return refused
    if password_active(artifact) and not at_least(level, "manage"):
        return "password"
    return RedeemedGrant(artifact=artifact, user=user, level=level, job_id=job_id)


def binding_holds(job_id: str, subject: str) -> bool:
    from app.render.settings import enabled
    from src.repositories import render_jobs_repo

    if not job_id or not subject or not enabled():
        return False
    try:
        return bool(render_jobs_repo().running_for(job_id, subject))
    except Exception:  # noqa: BLE001
        return False
