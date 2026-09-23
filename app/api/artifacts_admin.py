"""Publications admin surface — usage + transfer-ownership ONLY (spec §16).

Task 8 adds the garbage-collection trigger in its own file
(``app/api/publications_gc.py``) — do not add it here.

**Postgres-only** (A3 PG-first ratchet): ``publications_repo()`` resolves
first in both routes, so a DuckDB-backed instance answers the typed ``501``
before ``require_admin`` even finishes (admin membership itself is checked
against tables that exist on both backends, so it never masks the 501).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.artifacts.access import human_id
from app.auth.access import require_admin
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/admin/artifacts", tags=["artifacts"])


def _repo() -> Any:
    from src.repositories import publications_repo

    return publications_repo()


class TransferOwnershipBody(BaseModel):
    new_owner_user_id: str


@router.get("/usage")
async def publications_usage(user: Any = Depends(require_admin), repo: Any = Depends(_repo)) -> dict:
    """Stored bytes and version counts per owner and for the instance (spec
    §16) — the visibility that replaced byte quotas. ``bucket`` is best-effort:
    an unconfigured object store reports ``bucket: null`` rather than failing
    the whole read (the numbers still come from Postgres, independent of the
    bucket connecting)."""
    from src.artifacts.store import PublicationsStoreUnavailable, publications_object_store

    report = repo.usage()
    try:
        report["bucket"] = getattr(publications_object_store(), "bucket", None)
    except PublicationsStoreUnavailable:
        report["bucket"] = None
    return report


@router.post("/{publication_id}/transfer-ownership")
async def transfer_ownership(
    publication_id: str, body: TransferOwnershipBody, user: Any = Depends(require_admin), repo: Any = Depends(_repo)
) -> dict:
    if repo.get(publication_id) is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "no such publication"})
    from src.repositories import users_repo

    if users_repo().get_by_id(body.new_owner_user_id) is None:
        raise HTTPException(status_code=400, detail={"error": "invalid_content", "message": "no such user"})
    updated = repo.update_settings(publication_id, owner_user_id=body.new_owner_user_id)
    # `log()` has no dedicated "acting as admin" column, so the spec's
    # `actor_is_admin=true` lands in `params` instead — a kwarg `log()`
    # doesn't accept would silently vanish behind `log_safe`'s blanket
    # try/except rather than raise.
    log_safe(
        user_id=human_id(user),
        action="publication.ownership.transfer",
        resource=publication_id,
        params={"new_owner_user_id": body.new_owner_user_id, "actor_is_admin": True},
    )
    return updated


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
# (`instance_config.update`) the section editor uses. No publications repo is
# resolved here: the switch is instance config, readable on either backend.

_SUMMARIES_ENV = ("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", "AGNES_PUBLICATIONS_SUMMARIES_LLM_ENABLED")


class SummariesSettingsBody(BaseModel):
    llm_enabled: bool


def _summaries_settings() -> dict:
    import os

    from app.instance_config import publications_config
    from src.artifacts.summaries import model_info

    locked_by = next((name for name in _SUMMARIES_ENV if os.environ.get(name) is not None), None)
    return {
        "llm_enabled": bool(publications_config().get("summaries_llm_enabled")),
        # A deploy-time env var wins over the overlay; the panel shows it
        # read-only rather than accept a save that would change nothing.
        "locked_by_env": locked_by,
        "model": model_info(),
    }


@router.get("/summaries")
def get_summaries_settings(user: Any = Depends(require_admin)) -> dict:
    """The automatic-summary switch and the model it would use — provider,
    model name and (for an OpenAI-compatible server) its host; never a key."""
    return _summaries_settings()


@router.put("/summaries")
def put_summaries_settings(body: SummariesSettingsBody, user: Any = Depends(require_admin)) -> dict:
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
        # An instance still configured under the deprecated `publications:`
        # block keeps it: `publications_config` reads `artifacts:` INSTEAD of
        # `publications:` once one exists, so writing a lone
        # `artifacts.summaries` leaf there would hide the reader host and
        # bucket that block holds.
        section = "publications" if "artifacts" not in before and "publications" in before else "artifacts"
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
