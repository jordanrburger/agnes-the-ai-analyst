"""Authoring Suggestions API (v77) — generic non-admin suggestion queue for
the authoring studio + admin moderation.

Two routers split by audience:

  - ``POST /api/studio/suggestions``                       — any auth user submits
  - ``GET  /api/studio/suggestions/mine``                  — caller sees their own
  - ``GET  /api/admin/authoring-suggestions``              — admin queue
  - ``POST /api/admin/authoring-suggestions/{id}/approve`` — admin resolves
  - ``POST /api/admin/authoring-suggestions/{id}/reject``  — admin resolves

A non-admin who lacks the admin mutation right submits a proposed create
``payload`` here; an admin reviews and approves or rejects it. Approve/reject
are guarded state transitions (only flip a ``pending`` row) and write an
``audit_log`` row so the Activity Center surfaces them.

Approval auto-creates the real resource for all four domains by REPLAYING the
payload through each domain's own validation + repo create path (the pydantic
request models are the re-validation, design spec §5 — the stored payload is
never trusted blindly). The confused-deputy risk for ``mcp``/``marketplace``
(a stdio ``command`` / git ``url`` in the payload) is mitigated because the
moderation UI renders the COMPLETE payload before the admin clicks approve:
approval is informed consent. See ``_SAFE_REPLAY``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from functools import partial
from typing import Any, Dict, Literal, Optional

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import exc as sa_exc

from app.auth.access import require_admin
from app.auth.dependencies import get_current_user
from app.instance_config import get_studio_enabled
from app.services.admin_queue_notify import refreshes_admin_queue
from app.web.studio import STUDIO_DOMAINS, get_domain


def _require_studio_enabled() -> None:
    """403 when the instance-level Studio toggle is off.

    Applied to the WHOLE suggestion surface — public submit/read-own AND the
    admin moderation endpoints — mirroring the web routes (owner decision on
    PR #973: the toggle closes the entire Studio, moderation included).
    Pending rows are untouched; they reappear in the queue when the instance
    re-enables Studio. The store submission endpoints
    (``/api/store/entities/from-markdown``) are deliberately NOT gated here —
    that is the Flea store's own surface (also used by the CLI and the MCP
    foundation tool) with its own guardrail/review pipeline.
    """
    if not get_studio_enabled():
        raise HTTPException(status_code=403, detail={"kind": "studio_disabled"})


from src.repositories import (
    audit_repo,
    authoring_suggestions_repo,
    data_packages_repo,
    memory_domains_repo,
)
from src.semantic.document_validation import validate_document
from src.semantic_autodraft import clear_pending_for_document

logger = logging.getLogger(__name__)


# Approval auto-creates the real resource by REPLAYING the payload through the
# same validation + repo create path the domain's own endpoint uses. The
# pydantic models below ARE the re-validation (design spec §5) — the stored
# payload is never trusted blindly. The confused-deputy risk (a proposer slipping
# a stdio ``command`` / git ``url`` past the admin) is mitigated because the
# moderation UI renders the COMPLETE payload before the admin clicks approve:
# approval is informed consent, not a silent replay.
def _replay_data_package(payload: dict, by: str, submitted_by: Optional[str] = None) -> str:
    name = (payload["name"] or "").strip()
    slug = (payload["slug"] or "").strip()
    if not name or not slug:
        raise KeyError("name" if not name else "slug")
    return data_packages_repo().create(
        name=name,
        slug=slug,
        description=payload.get("description"),
        icon=None,
        color=None,
        created_by=by,
    )


def _replay_corporate_memory(payload: dict, by: str, submitted_by: Optional[str] = None) -> str:
    name = (payload["name"] or "").strip()
    slug = (payload["slug"] or "").strip()
    if not name or not slug:
        raise KeyError("name" if not name else "slug")
    return memory_domains_repo().create(
        name=name,
        slug=slug,
        description=payload.get("description"),
        icon=None,
        color=None,
        created_by=by,
    )


def _replay_mcp(payload: dict, by: str, submitted_by: Optional[str] = None) -> str:
    # Re-validate transport/shape via the endpoint's own request model.
    from app.api.admin_mcp import CreateMCPSourceRequest, _require_safe_source_name
    from src.repositories import mcp_sources_repo

    req = CreateMCPSourceRequest(**payload)
    name = (req.name or "").strip()
    _require_safe_source_name(name)
    repo = mcp_sources_repo()
    if repo.get_by_name(name) is not None:
        raise ValueError("name_exists")
    source_id = str(uuid.uuid4())
    repo.upsert(
        id=source_id,
        name=name,
        transport=req.transport,
        command=req.command,
        args=req.args,
        env=req.env,
        url=req.url,
        auth_method=req.auth_method,
        auth_secret_env=req.auth_secret_env,
        enabled=req.enabled,
        scope=req.scope or "shared",
    )
    return source_id


def _replay_marketplace(payload: dict, by: str, submitted_by: Optional[str] = None) -> str:
    from app.api.marketplaces import CreateMarketplaceRequest
    from src.repositories import marketplace_registry_repo

    req = CreateMarketplaceRequest(**payload)
    repo = marketplace_registry_repo()
    if repo.get(req.slug) is not None:
        raise ValueError("slug_exists")
    repo.register(
        id=req.slug,
        name=req.name,
        url=req.url,
        branch=req.branch,
        description=req.description,
        registered_by=by,
        curator_name=req.curator_name,
        curator_email=req.curator_email,
    )
    return req.slug


def _replay_semantic_model(payload: dict, by: str, submitted_by: Optional[str] = None) -> str:
    """Apply a proposed Ossie document through the SAME pipeline the admin
    ``/api/semantic-models/apply`` branch uses — full document re-validation
    plus the source-ownership guard run again here, so a payload that rotted
    while pending (or a slug an imported model claimed meanwhile) fails the
    approve with 409 ``create_failed`` and the suggestion reopens, rather
    than shadowing an imported model or storing a half-valid document.
    ``SemanticApplyError`` is a ``ValueError``, so the caller's generic
    exception mapping needs nothing special."""
    from app.api.semantic_models import apply_manual_model

    row = apply_manual_model(
        document=payload["document"],
        description=payload.get("description"),
        expected_content_hash=payload.get("expected_content_hash"),
    )
    # Auto-draft dedup (semantic-phase5 wave 2): a table's
    # `semantic_draft_pending_at` flag is set the moment its sweep-triggered
    # session was invoked, regardless of who ultimately proposed the model
    # that resolves it (the auto-draft session itself, or an unrelated human
    # submission for the same table). Clearing it here — using the just-
    # validated `document_json`, not a re-parse of the raw payload — covers
    # both. Best-effort: a clearing failure must not turn a successful
    # approve into a 500; the flag simply stays set until an admin clears it
    # by hand or a later resolution clears it instead.
    try:
        clear_pending_for_document(row.get("document_json") or {})
    except Exception:
        logger.exception("authoring: failed to clear semantic_draft_pending_at after approving model %s", row.get("id"))
    return row["id"]


def _clear_semantic_draft_pending_side_effect(payload: dict, resource_id: Optional[str]) -> None:
    """Reject-path counterpart to the clearing ``_replay_semantic_model``
    does on approve — a REJECTED draft must be just as eligible for a fresh
    sweep as an approved one. Parses the raw ``document`` text (a rejected
    suggestion was never validated by ``apply_manual_model``, so there is no
    already-parsed ``document_json`` to reuse) and swallows a parse/resolve
    failure rather than raise: this is dedup housekeeping, not the reject
    itself, and must never turn a successful reject into a 500."""
    del resource_id  # unused — a reject never creates a resource
    document = payload.get("document")
    if not document:
        return
    try:
        result = validate_document(document)
        if result.ok and result.parsed:
            clear_pending_for_document(result.parsed)
    except Exception:
        logger.exception("authoring: failed to clear semantic_draft_pending_at on reject")


_SAFE_REPLAY = {
    "data-package": _replay_data_package,
    "corporate-memory": _replay_corporate_memory,
    "mcp": _replay_mcp,
    "marketplace": _replay_marketplace,
    "semantic-layer": _replay_semantic_model,
}

_THREADPOOL_REPLAY_DOMAINS = frozenset({"semantic-layer"})

# Generic per-domain side effect run from `_resolve()` after ANY successful
# state write (approve or reject alike) — unlike `_SAFE_REPLAY`, which only
# ever runs on approve. Currently only `_resolve()` itself calls this (i.e.
# only the reject path today, since `approve_suggestion` below has its own
# inline flow and handles its domain's side effect directly via
# `_replay_semantic_model`), but the dict is domain-keyed and reads the
# resolved row's own payload, so it generalizes to any future call site.
_SIDE_EFFECTS = {
    "semantic-layer": _clear_semantic_draft_pending_side_effect,
}

public_router = APIRouter(prefix="/api/studio", tags=["authoring-suggestions"])
admin_router = APIRouter(prefix="/api/admin", tags=["authoring-suggestions"])


class CreateSuggestionBody(BaseModel):
    domain: str
    payload: Dict[str, Any]


class ResolveBody(BaseModel):
    note: Optional[str] = None


class AuthoringSuggestion(BaseModel):
    """``AuthoringSuggestionsRepository._row_to_dict``'s shape, exactly — the
    ``response_model`` for the admin moderation queue's list endpoint, which
    is what the React pilot (``/admin/studio/suggestions``) renders rows
    from. ``payload`` stays ``Dict[str, Any]`` because it is a domain-defined
    create body (data-package / mcp / marketplace / corporate-memory), never
    a fixed shape — the moderation UI renders it as opaque JSON either way."""

    id: str
    domain: str
    payload: Dict[str, Any]
    status: str
    created_by: Optional[str] = None
    created_at: Optional[datetime] = None
    resolved_at: Optional[datetime] = None
    resolved_by: Optional[str] = None
    resolution_note: Optional[str] = None
    created_resource_id: Optional[str] = None


class ResolveResult(BaseModel):
    """``approve_suggestion``/``_resolve``'s shared return shape."""

    id: str
    status: str
    created_resource_id: Optional[str] = None


class StudioDomainSummary(BaseModel):
    slug: str
    title: str
    subtitle: str


@public_router.get("/domains", response_model=list[StudioDomainSummary])
async def list_studio_domains(
    user: dict = Depends(get_current_user),
):
    _require_studio_enabled()
    return [
        StudioDomainSummary(slug=d.slug, title=d.title, subtitle=d.subtitle) for d in STUDIO_DOMAINS.values()
    ]


class StudioFieldSpec(BaseModel):
    key: str
    label: str
    type: Literal["text", "textarea", "select"]
    placeholder: str
    required: bool
    options: list[str]


class StudioDomainDetail(StudioDomainSummary):
    profile: str
    endpoint: str
    submit_directly: bool
    fields: list[StudioFieldSpec]


@public_router.get("/domains/{slug}", response_model=StudioDomainDetail)
async def get_studio_domain(
    slug: str,
    user: dict = Depends(get_current_user),
):
    _require_studio_enabled()
    spec = get_domain(slug)
    if spec is None:
        raise HTTPException(status_code=404, detail="unknown studio domain")
    return StudioDomainDetail(
        slug=spec.slug,
        title=spec.title,
        subtitle=spec.subtitle,
        profile=spec.profile,
        endpoint=spec.endpoint,
        submit_directly=spec.submit_directly,
        fields=[
            StudioFieldSpec(
                key=f.key,
                label=f.label,
                type=f.type,
                placeholder=f.placeholder,
                required=f.required,
                options=list(f.options),
            )
            for f in spec.fields
        ],
    )


@public_router.post("/suggestions", status_code=201)
async def submit_suggestion(
    body: CreateSuggestionBody,
    user: dict = Depends(get_current_user),
):
    _require_studio_enabled()
    spec = get_domain(body.domain)
    if spec is None:
        raise HTTPException(status_code=400, detail={"kind": "unknown_domain", "hint": body.domain})
    if spec.submit_directly:
        raise HTTPException(
            status_code=400,
            detail={"kind": "domain_submits_directly", "hint": spec.endpoint},
        )
    if not body.payload:
        raise HTTPException(status_code=400, detail={"kind": "empty_payload"})
    sid = authoring_suggestions_repo().create(domain=body.domain, payload=body.payload, created_by=user["email"])
    audit_repo().log(
        user_id=user["id"],
        action="authoring_suggestion.submit",
        resource=sid,
        params={"domain": body.domain},
    )
    return {"id": sid, "status": "pending"}


@public_router.get("/suggestions/mine")
async def my_suggestions(
    user: dict = Depends(get_current_user),
):
    _require_studio_enabled()
    return authoring_suggestions_repo().list(created_by=user["email"])


@admin_router.get("/authoring-suggestions", response_model=list[AuthoringSuggestion])
async def list_suggestions(
    status: Optional[str] = None,
    domain: Optional[str] = None,
    _admin: dict = Depends(require_admin),
):
    _require_studio_enabled()
    return authoring_suggestions_repo().list(status=status, domain=domain)


@admin_router.post("/authoring-suggestions/{sid}/approve", response_model=ResolveResult)
@refreshes_admin_queue
async def approve_suggestion(
    sid: str,
    body: ResolveBody,
    admin: dict = Depends(require_admin),
):
    _require_studio_enabled()
    repo = authoring_suggestions_repo()
    sug = repo.get(sid)
    if sug is None:
        raise HTTPException(status_code=404, detail={"kind": "not_found"})
    if sug["domain"] == "mcp":
        from app.api.admin_mcp import require_new_source_authority

        proposed = sug.get("payload") or {}
        await run_in_threadpool(
            partial(
                require_new_source_authority,
                admin,
                None,
                transport=proposed.get("transport"),
                auth_secret_env=proposed.get("auth_secret_env"),
            )
        )
    # Atomically CLAIM the suggestion (pending -> approved) BEFORE the
    # side-effecting replay. On a concurrent approve (e.g. PG multi-worker) only
    # the admin who wins the flip runs replay(); the loser gets 409 and never
    # creates a duplicate/orphan resource. If replay then fails, reopen() rolls
    # the claim back to pending so the admin can retry.
    if not repo.resolve(sid, status="approved", resolved_by=admin["email"], resolution_note=body.note):
        raise HTTPException(status_code=409, detail={"kind": "already_resolved"})
    created_resource_id = None
    replay = _SAFE_REPLAY.get(sug["domain"])
    if replay is not None:
        try:
            replay_args = (sug.get("payload") or {}, admin["email"], sug.get("created_by"))
            if sug["domain"] in _THREADPOOL_REPLAY_DOMAINS:
                created_resource_id = await run_in_threadpool(replay, *replay_args)
            else:
                created_resource_id = replay(*replay_args)
        except KeyError as exc:
            repo.reopen(sid)
            raise HTTPException(status_code=400, detail={"kind": "invalid_payload", "hint": str(exc)}) from exc
        except (duckdb.ConstraintException, sa_exc.IntegrityError):
            repo.reopen(sid)
            raise HTTPException(status_code=409, detail={"kind": "create_failed", "hint": "already_exists"}) from None
        except (duckdb.Error, sa_exc.SQLAlchemyError):
            logger.exception("authoring: replay of suggestion %s failed in the database", sid)
            repo.reopen(sid)
            raise HTTPException(status_code=409, detail={"kind": "create_failed", "hint": "database_error"}) from None
        except Exception as exc:  # validation / UNIQUE collision — roll the claim back
            repo.reopen(sid)
            raise HTTPException(status_code=409, detail={"kind": "create_failed", "hint": str(exc)}) from exc
        repo.set_created_resource_id(sid, created_resource_id)
    audit_repo().log(
        user_id=admin["id"],
        action="authoring_suggestion.approved",
        resource=sid,
        params={"note": body.note, "created_resource_id": created_resource_id},
    )
    return {"id": sid, "status": "approved", "created_resource_id": created_resource_id}


@admin_router.post("/authoring-suggestions/{sid}/reject", response_model=ResolveResult)
@refreshes_admin_queue
async def reject_suggestion(
    sid: str,
    body: ResolveBody,
    admin: dict = Depends(require_admin),
):
    _require_studio_enabled()
    return _resolve(sid, "rejected", body.note, admin)


def _resolve(
    sid: str,
    status: str,
    note: Optional[str],
    admin: dict,
    created_resource_id: Optional[str] = None,
) -> dict:
    repo = authoring_suggestions_repo()
    sug = repo.get(sid)
    if sug is None:
        raise HTTPException(status_code=404, detail={"kind": "not_found"})
    flipped = repo.resolve(
        sid,
        status=status,
        resolved_by=admin["email"],
        resolution_note=note,
        created_resource_id=created_resource_id,
    )
    if not flipped:
        raise HTTPException(status_code=409, detail={"kind": "already_resolved"})
    side_effect = _SIDE_EFFECTS.get(sug["domain"])
    if side_effect is not None:
        try:
            side_effect(sug.get("payload") or {}, created_resource_id)
        except Exception:
            logger.exception("authoring: domain side effect failed for suggestion %s (domain=%s)", sid, sug["domain"])
    audit_repo().log(
        user_id=admin["id"],
        action=f"authoring_suggestion.{status}",
        resource=sid,
        params={"note": note, "created_resource_id": created_resource_id},
    )
    return {"id": sid, "status": status, "created_resource_id": created_resource_id}
