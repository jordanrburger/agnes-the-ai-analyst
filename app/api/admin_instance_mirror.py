from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth.access import require_admin
from app.auth.super_admin import require_service_transcript_access, require_super_admin
from app.auth.token_scopes import INSTANCE_MIRROR_SCOPE, require_token_scope
from src.audit_helpers import log_safe
from src.instance_mirror import export, settings
from src.instance_mirror.entities import BY_NAME

router = APIRouter(prefix="/api/admin/instance-mirror", tags=["instance-mirror"])

EXPORT_ACTION = "instance_mirror.export"
_THREAD_SOURCES = ("chat", "analyst")
_MAX_SAMPLE = 1000

mirror_reader = require_token_scope(INSTANCE_MIRROR_SCOPE)


def export_access(
    user: dict = Depends(mirror_reader), _transcripts: Any = Depends(require_service_transcript_access)
) -> dict:
    return user


def _entity(name: str) -> str:
    if name not in BY_NAME:
        raise HTTPException(status_code=404, detail={"error": "unknown_entity", "entities": sorted(BY_NAME)})
    return name


def _ids(raw: str | None, field: str) -> list[str]:
    if raw is None:
        return []
    try:
        value = json.loads(raw)
    except ValueError:
        value = None
    if (
        not isinstance(value, list)
        or not all(isinstance(v, (str, int)) for v in value)
        or len(value) > export.MAX_ROOT_IDS
    ):
        raise HTTPException(
            status_code=422,
            detail={
                "error": f"invalid_{field}",
                "message": f"{field} is a JSON list of at most {export.MAX_ROOT_IDS} ids",
            },
        )
    return [str(v) for v in value]


def _audit(user: dict, entity: str, page: str, rows: int, child: str | None = None) -> None:
    log_safe(
        user_id=user.get("id"),
        action=EXPORT_ACTION,
        resource=f"instance_mirror:{entity}",
        params={"page": page, "entity": entity, "child": child, "rows": rows},
    )


@router.get("/manifest")
def mirror_manifest(user: dict = Depends(export_access)) -> dict:
    """The source side of the instance mirror: wire version, this instance's id,
    the facets prompt version, Brain switch states and the number of eligible
    rows per entity. Only a service account token carrying the
    `read:instance-mirror` scope, with transcript access, may call it."""
    body = export.manifest()
    _audit(user, "*", "manifest", len(body["entities"]))
    return body


@router.get("/rows")
def mirror_rows(
    entity: str = Query(..., max_length=64),
    after_at: str | None = Query(default=None, max_length=64),
    after_key: str | None = Query(default=None, max_length=256),
    limit: int = Query(default=200, ge=1, le=export.MAX_ROWS),
    user: dict = Depends(export_access),
) -> dict:
    """One keyset page of settled, eligible root rows of `entity`, ordered by
    their change time and id, with references resolved to instance-neutral
    values (emails, group names, agent owner and slug, domain slugs)."""
    body = export.rows_page(_entity(entity), after_at, after_key, limit)
    _audit(user, entity, "rows", len(body["rows"]))
    return body


@router.get("/children")
def mirror_children(
    entity: str = Query(..., max_length=64),
    child: str = Query(..., max_length=64),
    roots: str = Query(..., max_length=8192),
    after: str | None = Query(default=None, max_length=2048),
    limit: int = Query(default=1000, ge=1, le=export.MAX_CHILD_ROWS),
    user: dict = Depends(export_access),
) -> dict:
    """The child rows (messages, events, analysis state, revisions, evidence)
    of up to 50 eligible root rows of `entity`, paged by key."""
    root_ids = _ids(roots, "roots")
    cursor = _ids(after, "after") if after else None
    try:
        body = export.child_page(_entity(entity), child, root_ids, cursor, limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": "invalid_child", "message": str(exc)}) from None
    _audit(user, entity, "children", len(body["rows"]), child)
    return body


@router.get("/eligible")
def mirror_eligible(
    entity: str = Query(..., max_length=64),
    after: str | None = Query(default=None, max_length=256),
    limit: int = Query(default=1000, ge=1, le=export.MAX_IDS),
    child: str | None = Query(default=None, max_length=64),
    roots: str | None = Query(default=None, max_length=8192),
    user: dict = Depends(export_access),
) -> dict:
    """The ids of every row of `entity` that may still be copied, for the
    target's daily reconcile; with `child` and `roots`, the ids of the
    eligible child rows of those roots."""
    name = _entity(entity)
    if child:
        try:
            body = export.eligible_children_page(name, child, _ids(roots, "roots"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail={"error": "invalid_child", "message": str(exc)}) from None
    else:
        body = export.eligible_page(name, after, limit)
    _audit(user, entity, "eligible", len(body["ids"]), child)
    return body


class MirrorRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reconcile: bool = False


class MirrorSampleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threads: list[str] = Field(..., min_length=1, max_length=_MAX_SAMPLE)

    @field_validator("threads")
    @classmethod
    def _threads(cls, value: list[str]) -> list[str]:
        for thread in value:
            source, sep, thread_id = thread.partition(":")
            if not sep or source not in _THREAD_SOURCES or not thread_id or len(thread_id) > 128:
                raise ValueError("each thread is <source>:<thread id>, source chat or analyst")
            if any(ord(ch) < 32 or ch.isspace() for ch in thread_id):
                raise ValueError("a thread id has no spaces or control characters")
        return value


class MirrorTokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str = Field(..., min_length=1, max_length=4096)


def _repo() -> Any:
    from src.repositories import instance_mirror_repo

    return instance_mirror_repo()


def _queue(payload: dict[str, Any], key: str) -> str:
    from src.repositories import jobs_repo

    job = jobs_repo().enqueue(settings.JOB_KIND, payload, idempotency_key=key)
    if job is None:
        raise HTTPException(status_code=409, detail={"error": "run_not_queued"})
    return str(job["id"])


def _require_configured() -> None:
    if not settings.configured():
        raise HTTPException(
            status_code=409,
            detail={
                "error": "not_configured",
                "message": "Set instance_mirror.source_url and store the token with `agnes admin mirror token set`.",
            },
        )


@router.get("/status")
def mirror_status(_user: dict = Depends(require_admin)) -> dict:
    """Mirror health on the target: whether it is configured (never the token),
    copies per kind, people mapped and created, cursors, the released sample
    and the last runs with their reports."""
    from src.instance_mirror.sync import status

    _repo()
    return status()


@router.post("/runs", status_code=202)
def run_mirror(body: MirrorRunBody | None = None, user: dict = Depends(require_admin)) -> dict:
    """Queue a sync now, ignoring the schedule. `reconcile: true` also checks
    every copy against the source and deletes the ones it no longer lists."""
    _require_configured()
    reconcile = bool(body and body.reconcile)
    job_id = _queue({"trigger": "manual", "reconcile": reconcile or None}, settings.ENQUEUE_KEY_MANUAL)
    log_safe(
        user_id=user["id"],
        action="instance_mirror.run_requested",
        resource="instance_mirror",
        params={"job_id": job_id, "reconcile": reconcile},
    )
    return {"job_id": job_id}


@router.post("/reset", status_code=202)
def reset_mirror(user: dict = Depends(require_admin)) -> dict:
    """Delete every copied row on this instance, clear the cursors and the
    released sample, and queue a sync that copies everything again. People
    and groups the mirror created stay."""
    _require_configured()
    _repo().clear_sample()
    job_id = _queue({"trigger": "reset", "reset": True}, settings.ENQUEUE_KEY_RESET)
    log_safe(user_id=user["id"], action="instance_mirror.reset", resource="instance_mirror", params={"job_id": job_id})
    return {"job_id": job_id}


@router.post("/sample")
def release_mirror_sample(body: MirrorSampleBody, user: dict = Depends(require_admin)) -> dict:
    """Release copied sessions for a deliberate paid re-run: the Brain's
    workers treat each listed `<source>:<thread id>` as this instance's own
    until the sample is cleared."""
    pairs = sorted({tuple(thread.split(":", 1)) for thread in body.threads})
    released = _repo().release_sample([(source, thread_id) for source, thread_id in pairs], user["id"])
    log_safe(
        user_id=user["id"],
        action="instance_mirror.sample.release",
        resource="instance_mirror",
        params={"threads": released},
    )
    return {"released": released, "sample": _repo().sample_size()}


@router.delete("/sample")
def clear_mirror_sample(user: dict = Depends(require_admin)) -> dict:
    """Put every released copy back behind the cost gate."""
    cleared = _repo().clear_sample()
    log_safe(
        user_id=user["id"],
        action="instance_mirror.sample.clear",
        resource="instance_mirror",
        params={"threads": cleared},
    )
    return {"cleared": cleared}


@router.get("/token")
def get_mirror_token(_user: dict = Depends(require_admin)) -> dict:
    """Presence only, never a value."""
    _repo()
    return {"has_value": settings.has_token()}


@router.put("/token", status_code=204)
def set_mirror_token(body: MirrorTokenBody, user: dict = Depends(require_super_admin)) -> None:
    """Store or rotate the source instance's service account token. Write-only:
    the value is never returned or audited."""
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    token = body.value.strip()
    if not token or any(ord(ch) < 33 for ch in token):
        raise HTTPException(status_code=400, detail={"error": "value_invalid"})
    _repo()
    try:
        system_secrets_repo().upsert(settings.VAULT_TOKEN, token)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(status_code=409, detail={"error": "vault_key_not_configured"}) from exc
    log_safe(user_id=user["id"], action="instance_mirror.token.set", resource=settings.VAULT_TOKEN, params={})


@router.delete("/token", status_code=204)
def clear_mirror_token(user: dict = Depends(require_super_admin)) -> None:
    """Delete the token; the mirror stops until a new one is stored. Copies stay."""
    from src.repositories import system_secrets_repo

    _repo()
    system_secrets_repo().delete(settings.VAULT_TOKEN)
    log_safe(user_id=user["id"], action="instance_mirror.token.clear", resource=settings.VAULT_TOKEN, params={})
