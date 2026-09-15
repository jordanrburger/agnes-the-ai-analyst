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

from app.auth.access import require_admin
from app.publications.access import human_id
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/admin/publications", tags=["publications"])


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
    from src.publications.store import PublicationsStoreUnavailable, publications_object_store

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


__all__ = ["router"]
