"""Artifacts admin surface — usage, transfer-ownership, the automatic-summary
switch and the viewer-data security review override (spec §16).

Task 8 adds the garbage-collection trigger in its own file
(``app/api/artifacts_gc.py``) — do not add it here.

**Postgres-only** (A3 PG-first ratchet): ``artifacts_repo()`` resolves
first in both routes, so a DuckDB-backed instance answers the typed ``501``
before ``require_admin`` even finishes (admin membership itself is checked
against tables that exist on both backends, so it never masks the 501).
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.artifacts_models import (
    ArtifactCodeReview,
    ArtifactOut,
    ArtifactStoreStatus,
    ArtifactUsageResponse,
    CodeReviewModelsResponse,
    CodeReviewModelTestResponse,
    SummariesSettingsResponse,
)
from app.artifacts.access import human_id
from app.auth.access import require_admin, require_admin_not_agent_token
from app.auth.super_admin import guard_ownership_transfer, require_super_admin
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/admin/artifacts", tags=["artifacts"])


def _repo() -> Any:
    from src.repositories import artifacts_repo

    return artifacts_repo()


class TransferOwnershipBody(BaseModel):
    new_owner_user_id: str


@router.get("/usage", response_model=ArtifactUsageResponse, response_model_exclude_unset=True)
def artifacts_usage(user: Any = Depends(require_admin), repo: Any = Depends(_repo)) -> dict:
    """Stored bytes and version counts per owner and for the instance (spec
    §16) — the visibility that replaced byte quotas. ``bucket`` is best-effort:
    an unconfigured object store reports ``bucket: null`` rather than failing
    the whole read (the numbers still come from Postgres, independent of the
    bucket connecting)."""
    from src.artifacts.store import ArtifactsStoreUnavailable, artifacts_object_store
    from src.artifacts.store_probe import cached_probe_store

    report = repo.usage()
    try:
        report["bucket"] = getattr(artifacts_object_store(), "bucket", None)
    except ArtifactsStoreUnavailable:
        report["bucket"] = None
    report["store"] = cached_probe_store()
    return report


@router.post("/store-probe", response_model=ArtifactStoreStatus)
def artifacts_store_probe(user: Any = Depends(require_admin)) -> dict:
    """Test the artifact object store now, write access included: list the
    bucket, then put one small object under `_probe/`, read it back and
    delete it. A read-only key passes the cached health check but fails
    here (`error: auth`). Answers `200` whatever the store said; the
    provider's own error text is never returned."""
    from src.artifacts.store_probe import probe_store

    result = probe_store(write=True)
    log_safe(
        user_id=human_id(user),
        action="artifact.store.probe",
        resource="artifacts/object_store",
        params={"ok": result["ok"], "error": result["error"]},
    )
    return result


def transfer_ownership_locked(
    repo: Any,
    artifact_id: str,
    new_owner: str,
    *,
    precheck: Any,
    check: Any,
    expected_workflow_owner: str | None = None,
) -> dict:
    """The locked body of an ownership transfer, shared by the admin route and
    the workflow handover: ``precheck()`` runs first under the reach lock,
    ``check(pub)`` once the artifact row is read under it. Returns what the
    workflow lifecycle did in the same transaction (empty for an artifact
    that is not a workflow). The expiry-reminder agent runs as the owner, so
    the old owner's choice is cleared."""
    from src.artifacts.audience import audience_covers
    from src.repositories import users_repo

    with repo.reach_lock(artifact_id):
        precheck()
        pub = repo.get(artifact_id)
        if pub is None:
            raise HTTPException(status_code=404, detail={"error": "not_found", "message": "no such artifact"})
        check(pub)
        if users_repo().get_by_id(new_owner) is None:
            raise HTTPException(status_code=400, detail={"error": "invalid_content", "message": "no such user"})
        remaining = [uid for uid in repo.share_user_ids(artifact_id) if uid != new_owner]
        if not audience_covers({**pub, "owner_user_id": new_owner}, grant_user_ids=remaining):
            from src.artifacts.audience import audience_exceeded, audience_gap

            gap = audience_gap(pub, grant_user_ids=remaining, owner_user_id=new_owner)
            exc = audience_exceeded(
                "the artifact's backing account does not cover everyone it would reach under the new owner",
                gap,
                first_option="pick a new owner the account covers, or remove the grants named here",
            )
            raise HTTPException(status_code=exc.status, detail=exc.as_dict())
        with repo.engine.begin() as conn:
            repo.update_settings_in(conn, artifact_id, owner_user_id=new_owner, expiry_reminder_agent_id=None)
            repo.remove_user_grant(conn, artifact_id, new_owner)
            repo.bump_share_generation(conn, artifact_id)
            from src.workflows.lifecycle import handover_in

            return handover_in(conn, artifact_id, new_owner, expected_workflow_owner)


def owner_is_leaver(pub: dict) -> bool:
    from app.auth.super_admin import is_protected_account, owner_is_deactivated

    owner = str(pub.get("owner_user_id") or "")
    return owner_is_deactivated(owner) and not is_protected_account(owner)


def handover_details_visible(actor: Any, pub: dict) -> bool:
    from app.artifacts.access import effective_level

    return effective_level(actor, pub) is not None or owner_is_leaver(pub)


def hide_private_error(error: dict | None) -> dict | None:
    if isinstance(error, dict) and error.get("error") == "audience_exceeded":
        return {
            "error": "audience_exceeded",
            "message": "the artifact's backing account does not cover the new owner",
            "details_hidden": True,
        }
    return error


@router.post("/{artifact_id}/transfer-ownership", response_model=ArtifactOut, response_model_exclude_unset=True)
def transfer_ownership(
    artifact_id: str,
    body: TransferOwnershipBody,
    user: Any = Depends(require_admin_not_agent_token),
    repo: Any = Depends(_repo),
) -> dict:
    """Hand an artifact to another user (spec §1 API, Ownership transfer).

    Serialised with sharing on the artifact's reach lock, and the row is
    re-read under it — so a share that was authorised against the old owner
    and a transfer can never interleave. Grants survive; the new owner's own
    direct grant is dropped (ownership supersedes it), the live-data audience
    is re-validated for the new owner, and ``share_generation`` moves in the
    same transaction so no data token minted under the old owner outlives it.
    """
    new_owner = body.new_owner_user_id

    def precheck() -> None:
        from app.auth.access import is_user_admin

        if not is_user_admin(human_id(user)):
            raise HTTPException(status_code=403, detail={"error": "forbidden", "message": "admin access required"})

    from app.artifacts.access import at_least, effective_level

    locked: dict[str, Any] = {}

    def check(pub: dict) -> None:
        guard_ownership_transfer(user, str(pub.get("owner_user_id") or ""))
        locked["unreadable"] = not handover_details_visible(user, pub)
        locked["leaver"] = owner_is_leaver(pub)
        locked["row"] = dict(pub)

    try:
        transfer_ownership_locked(repo, artifact_id, new_owner, precheck=precheck, check=check)
    except HTTPException as exc:
        if locked.get("unreadable", True) and isinstance(exc.detail, dict):
            raise HTTPException(status_code=exc.status_code, detail=hide_private_error(exc.detail)) from exc
        raise
    log_safe(
        user_id=human_id(user),
        action="artifact.ownership.transfer",
        resource=artifact_id,
        params={"new_owner_user_id": new_owner, "actor_is_admin": True},
    )
    if locked.get("leaver"):
        row = locked["row"]
        return {
            **row,
            "owner_user_id": new_owner,
            "expiry_reminder_agent_id": None,
            "share_generation": int(row.get("share_generation") or 0) + 1,
        }
    updated = repo.get(artifact_id)
    if not at_least(effective_level(user, updated), "manage"):
        return JSONResponse({"id": artifact_id, "owner_user_id": new_owner, "title": None, "title_hidden": True})
    return updated


# ---------------------------------------------------------------------------
# the viewer-data security review: "approve anyway" / revoke
# ---------------------------------------------------------------------------


class CodeReviewDecisionBody(BaseModel):
    decision: Literal["approve", "revoke"]
    reason: str = Field(min_length=1, max_length=1000)
    version: int | None = Field(default=None, ge=1)


@router.post("/{artifact_id}/code-review", response_model=ArtifactCodeReview, response_model_exclude_unset=True)
def decide_code_review(
    artifact_id: str, body: CodeReviewDecisionBody, user: Any = Depends(require_admin), repo: Any = Depends(_repo)
) -> dict:
    """An admin's decision on ONE version's viewer data (the head by
    default): ``approve`` releases it despite the security review ("approve
    anyway" — also the only way to release a version when no model is
    configured or the check is off), ``revoke`` holds it again. Bound to the
    version's content; a reason is required and stored on the version. The
    version's publisher must still be an approved live-data author for data
    to flow — that rule is not overridden here."""
    from src.artifacts import code_review
    from src.artifacts.errors import ArtifactError

    pub = repo.get(artifact_id)
    if pub is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "no such artifact"})
    try:
        out = code_review.admin_decide(
            pub, number=body.version, decision=body.decision, reason=body.reason, admin_id=human_id(user), repo=repo
        )
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    # The reason is stored on the version (shown on the detail page); the
    # audit row carries its length, never its text (content stays out of
    # `params`).
    log_safe(
        user_id=human_id(user),
        action="artifact.code_review.override",
        resource=artifact_id,
        params={
            "version": out["version"],
            "decision": body.decision,
            "previous_state": out["previous_state"],
            "reason_chars": len(body.reason.strip()),
            "actor_is_admin": True,
        },
    )
    return out


# ---------------------------------------------------------------------------
# choosing the security check's model (`artifacts.code_review.model`)
# ---------------------------------------------------------------------------
#
# The picker on /admin/server-config. The value itself is saved through
# `POST /api/admin/server-config`, whose guard runs the same probe and refuses
# a model that fails it. Instance config only — no artifacts repo, so both
# routes answer on either app-state backend.


class CodeReviewModelTestBody(BaseModel):
    model: str = Field(default="", max_length=200)


@router.get("/code-review/models", response_model=CodeReviewModelsResponse)
def code_review_models(via: Literal["ai", "chat"] = "ai", user: Any = Depends(require_admin)) -> dict:
    """``{provider, default_model, current_model, models: [{id, label}],
    source}`` — live from the provider where it can list its models,
    otherwise (Vertex, or a failed listing) ``source: "curated"``.
    ``via=chat`` lists what the chat model access (``chat.llm``) can call
    instead of the ``ai:`` block."""
    from src.artifacts import code_review

    if via == "chat":
        return code_review.available_chat_models()
    return code_review.available_models()


@router.post("/code-review/test", response_model=CodeReviewModelTestResponse)
def test_code_review_model(body: CodeReviewModelTestBody, user: Any = Depends(require_admin)) -> dict:
    """One tiny real call with ``model`` (empty = the AI settings' model)
    through the review's own client path. Always ``200``; ``ok`` and a
    plain-language ``detail`` say how it went."""
    from src.artifacts import code_review

    result = code_review.probe_model(body.model)
    log_safe(
        user_id=human_id(user),
        action="artifact.code_review.model_probe",
        resource="artifacts.code_review.model",
        params={
            "trigger": "test",
            "model": result.get("model"),
            "provider": result.get("provider"),
            "ok": bool(result.get("ok")),
            "reason": result.get("reason"),
            "latency_ms": result.get("latency_ms"),
        },
    )
    return result


# ---------------------------------------------------------------------------
# automatic summaries switch (`artifacts.summaries.llm_enabled`)
# ---------------------------------------------------------------------------
#
# The `artifacts` section is NOT an editable /admin/server-config section and
# must not become one: `POST /server-config` validates only the section name
# and deep-merges the rest, so an editable `artifacts` would hand the reader
# host and the bucket credentials to the same form (see `app/switches.py`'s
# `Switch.editable` note). This one leaf gets its own pair of routes instead,
# written through the very same overlay writer, lock and audit action
# (`instance_config.update`) the section editor uses. No artifacts repo is
# resolved here: the switch is instance config, readable on either backend.

_SUMMARIES_ENV = ("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", "AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED")


class SummariesSettingsBody(BaseModel):
    llm_enabled: bool


def _summaries_settings() -> dict:
    import os

    from app.instance_config import artifacts_config
    from src.artifacts.summaries import model_info

    locked_by = next((name for name in _SUMMARIES_ENV if os.environ.get(name) is not None), None)
    return {
        "llm_enabled": bool(artifacts_config().get("summaries_llm_enabled")),
        # A deploy-time env var wins over the overlay; the panel shows it
        # read-only rather than accept a save that would change nothing.
        "locked_by_env": locked_by,
        "model": model_info(),
    }


@router.get("/summaries", response_model=SummariesSettingsResponse, response_model_exclude_unset=True)
def get_summaries_settings(user: Any = Depends(require_admin)) -> dict:
    """The automatic-summary switch and the model it would use — provider,
    model name and (for an OpenAI-compatible server) its host; never a key."""
    return _summaries_settings()


@router.put("/summaries", response_model=SummariesSettingsResponse, response_model_exclude_unset=True)
def put_summaries_settings(body: SummariesSettingsBody, user: Any = Depends(require_super_admin)) -> dict:
    """Turn automatic summaries on or off (`artifacts.summaries.llm_enabled`
    in the writable overlay). Live: the publish path and the job read the
    switch per call. ``409 field_locked_by_deployment`` when an env var pins it."""
    from app.api.admin import _diff_dicts, _load_current_instance_yaml, _overlay_write_lock, _write_overlay_sections
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    current = _summaries_settings()
    if current["locked_by_env"]:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "field_locked_by_deployment",
                "message": f"{current['locked_by_env']} sets this on the deployment; change it there.",
            },
        )
    config_path = _state_dir() / "instance.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with _overlay_write_lock:
        reset_cache()
        before = _load_current_instance_yaml()
        section = "artifacts"
        _write_overlay_sections(config_path, {section: {"summaries": {"llm_enabled": body.llm_enabled}}})
        reset_cache()
        after = _load_current_instance_yaml()
    diff = [row for row in _diff_dicts(before, after) if str(row.get("path", "")).startswith(f"{section}.summaries")]
    log_safe(
        user_id=human_id(user),
        action="instance_config.update",
        resource="instance.yaml",
        params={"sections": [section], "keys": [f"{section}.summaries.llm_enabled"], "diff": diff},
    )
    return _summaries_settings()


__all__ = ["router"]
