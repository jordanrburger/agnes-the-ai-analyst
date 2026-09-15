"""Sharing API — owner-initiated sharing of Library items.

Endpoints:

  GET  /api/sharing/groups                                auth
  GET  /api/sharing/{resource_type}/{resource_id}         owner or admin
  PUT  /api/sharing/{resource_type}/{resource_id}         owner or admin

RBAC model: this is the **owner-scoped** counterpart to ``app/api/access.py``
(which is entirely ``require_admin``). The creator of a Library item may grant
it to groups they themselves belong to, plus ``Everyone`` (workspace-wide).
The invariants — ownership, and group containment so an owner can neither push
an item into a team they aren't in nor revoke an admin's grant — live in
``app/services/library_sharing.py``.

Fail-closed: a resource the caller doesn't own returns 404 (not 403), matching
the collections contract, so callers cannot probe for the existence of items
they have no rights over.

Shareable types are ``collection`` (artifacts: files, images, documents),
``corpus_file``, ``agent``, ``data_app`` (hosted apps; the resource id is
the app's SLUG — grants on that type are slug-keyed, see
``app.api.data_apps._can_view``), ``publication`` and ``design_system``.
Skills are excluded on purpose — an approved store entity is already visible
to every authenticated user, so a grant row on one would be read by nothing.

``publication`` is the one type with a second, finer-grained axis on top of
the ordinary read grant: ``levels`` (group_id -> ``contribute``|``manage``,
spec §7, ``app/publications/access.py::LEVEL_ORDER``). It rides the same
PUT/GET pair — ``levels`` is accepted and returned only for
``resource_type == "publication"``; every other type ignores it. Applying it
writes ``publication_grants`` (``publications_repo().set_grant`` /
``.remove_grant``), a fully independent table from ``resource_grants``, and
is audited as ``publication.share.update`` instead of the generic
``sharing.state_update`` the fallback middleware would otherwise write.

Track C6 — agent-sharing approval queue: when a non-admin actor shares an
``agent`` with a NEW group, the grant is not written immediately. It is
queued in ``share_requests`` for an admin to approve/reject
(``GET/POST /api/admin/share-requests*``, ``app/services/library_sharing.py
::set_shares``) — a user may build agents freely, but sharing one needs
admin sign-off. The PUT response is ``202`` (not ``200``) exactly when this
call queued at least one new request, and ``pending_group_ids`` always lists
every outstanding request on the resource, decided or not resolved yet, so
a page reload still shows "pending approval". Admin actors (or an
un-sharing-only call) always take the immediate path and answer ``200``,
matching every other resource type.
"""

from __future__ import annotations

import logging

from fastapi import BackgroundTasks, APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.auth.access import is_user_admin
from app.auth.dependencies import get_current_user
from app.services.journey import mark_journey
from app.services.library_sharing import (
    shareable_group_ids,
    SHAREABLE_TYPES,
    current_share_group_ids,
    is_shareable,
    pending_share_group_ids,
    resolve_owner,
    set_shares,
    share_targets,
    visibility_for,
)
from src.audit_helpers import log_safe

logger = logging.getLogger(__name__)

#: publication_grants.level — the only values `set_grant` accepts.
_PUBLICATION_GRANT_LEVELS = ("contribute", "manage")


def _publication_levels(resource_id: str) -> dict[str, str]:
    """Current ``publication_grants`` levels for one publication.

    No defensive try/except here: the caller has already resolved the
    publication's existence through ``_require_owned``/``resolve_owner``
    before reaching this, and a DuckDB-backed instance's
    ``RequiresPostgresBackend`` (this feature is PG-only, A3) propagates to
    the app-wide handler that turns it into a clean ``501`` — swallowing it
    here would instead report an empty level map on a misconfigured
    backend."""
    from src.repositories import publications_repo

    return {g["group_id"]: g["level"] for g in publications_repo().grants_for(resource_id)}


def _apply_publication_levels(
    resource_id: str, levels: dict[str, str], *, actor_id: str, is_admin: bool
) -> dict[str, str]:
    """Reconcile ``publication_grants`` to match *levels* (group_id ->
    level). Groups already granted a level that are absent from *levels* are
    cleared — same "desired end state" contract as ``set_shares`` uses for
    ``group_ids``. Raises ``ValueError("invalid_level")`` for an
    out-of-vocabulary level."""
    from src.repositories import publications_repo

    for level in levels.values():
        if level not in _PUBLICATION_GRANT_LEVELS:
            raise ValueError("invalid_level")
    # Same containment as ``set_shares`` enforces for ``group_ids`` (review
    # NB-1): a level can only be handed to a group the caller may share into.
    outside = set(levels) - shareable_group_ids(actor_id, is_admin=is_admin)
    if outside:
        raise ValueError("group_not_shareable")
    repo = publications_repo()
    existing = _publication_levels(resource_id)
    for group_id, level in levels.items():
        repo.set_grant(resource_id, group_id, level)
    for group_id in existing:
        if group_id not in levels:
            repo.remove_grant(resource_id, group_id)
    return _publication_levels(resource_id)


router = APIRouter(prefix="/api/sharing", tags=["sharing"])


class ShareTargetResponse(BaseModel):
    #: A ``user_groups.id`` for an ordinary audience; the literal
    #: ``"everyone"`` sentinel (``src.grant_scopes.EVERYONE_TARGET_ID``) when
    #: ``is_everyone``. Post it back in ``group_ids`` either way — the
    #: service resolves the sentinel to a scoped grant. Before 0098 this was
    #: the seeded Everyone group's uuid, so "share with everyone" reached
    #: whoever that group happened to hold.
    id: str
    name: str
    is_everyone: bool


class ShareStateResponse(BaseModel):
    resource_type: str
    resource_id: str
    visibility: str = Field(description="private | shared | workspace")
    group_ids: list[str] = Field(default_factory=list)
    # Track C6: groups an owner requested but that await admin approval —
    # always empty for resource types outside the approval-gated set
    # (currently only `agent`). A group here is NOT in `group_ids` yet.
    pending_group_ids: list[str] = Field(default_factory=list)
    # Publications only: group_id -> "contribute"|"manage" (spec §7). The
    # sharing grant above controls read; this is the finer-grained level a
    # publication owner may hand a group on top of that.
    levels: dict[str, str] | None = None


class SetSharesRequest(BaseModel):
    group_ids: list[str] = Field(
        default_factory=list,
        description=(
            "Desired end state: the audiences this item should be shared "
            'with. Group ids, plus the literal "everyone" for the whole '
            "workspace. Empty = private."
        ),
    )
    levels: dict[str, str] | None = Field(
        default=None,
        description=('Publications only: group_id -> "contribute"|"manage". Ignored for every other resource type.'),
    )


def _require_owned(resource_type: str, resource_id: str, user: dict) -> None:
    """404 unless the caller owns this resource (admins exempt).

    Also 404s an unshareable resource type, so the endpoint surface never
    reveals which types exist but aren't grant-backed.
    """
    if not is_shareable(resource_type):
        raise HTTPException(status_code=404, detail="resource_not_shareable")
    owner = resolve_owner(resource_type, resource_id)
    if owner is None:
        raise HTTPException(status_code=404, detail="resource_not_found")
    if owner != user["id"] and not is_user_admin(user["id"]):
        raise HTTPException(status_code=404, detail="resource_not_found")


@router.get("/groups", response_model=list[ShareTargetResponse])
async def list_share_targets(user: dict = Depends(get_current_user)):
    """Audiences the caller may share into — their own memberships, plus
    everyone (the ``"everyone"`` sentinel, flagged ``is_everyone``).

    Drives the Library's Share dialog. An admin sees every group.
    """
    admin = is_user_admin(user["id"])
    return [t.as_dict() for t in share_targets(user["id"], is_admin=admin)]


@router.get("/{resource_type}/{resource_id}", response_model=ShareStateResponse)
async def get_share_state(
    resource_type: str,
    resource_id: str,
    user: dict = Depends(get_current_user),
):
    """Current sharing state of one Library item."""
    _require_owned(resource_type, resource_id, user)
    return {
        "resource_type": resource_type,
        "resource_id": resource_id,
        "visibility": visibility_for(resource_type, resource_id),
        "group_ids": sorted(current_share_group_ids(resource_type, resource_id)),
        "pending_group_ids": sorted(pending_share_group_ids(resource_type, resource_id)),
        "levels": _publication_levels(resource_id) if resource_type == "publication" else None,
    }


@router.put("/{resource_type}/{resource_id}", response_model=ShareStateResponse)
async def put_share_state(
    resource_type: str,
    resource_id: str,
    payload: SetSharesRequest,
    response: Response,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
):
    """Set which groups a Library item is shared with (idempotent).

    ``group_ids: []`` makes the item private again. Grants to groups outside
    the caller's shareable set are preserved — see ``set_shares``.

    Track C6: for an approval-gated type (``agent``) shared by a non-admin
    actor, a newly-requested group is queued instead of granted — this is
    NOT an error, so the status is ``202`` (queued) rather than ``200``,
    and ``pending_group_ids`` names what's awaiting an admin decision.
    """
    _require_owned(resource_type, resource_id, user)
    admin = is_user_admin(user["id"])
    try:
        result = set_shares(
            resource_type=resource_type,
            resource_id=resource_id,
            group_ids=payload.group_ids,
            actor_id=user["id"],
            is_admin=admin,
        )
        if resource_type == "publication" and payload.levels is not None:
            _apply_publication_levels(resource_id, payload.levels, actor_id=user["id"], is_admin=admin)
    except ValueError as e:
        # Stable machine token: the caller asked for a group they may not
        # share into (or, for publications, an out-of-vocabulary level).
        # 403 (not 404) — the item itself is theirs.
        raise HTTPException(status_code=403, detail=str(e)) from e
    logger.info(
        "sharing: %s %s/%s -> %s (added=%s removed=%s queued=%s) by %s",
        SHAREABLE_TYPES.get(resource_type, resource_type),
        resource_type,
        resource_id,
        result["visibility"],
        result["added"],
        result["removed"],
        result["queued_group_ids"],
        user["id"],
    )
    # Onboarding step "Add or share something" — the SHARE half. Only when the
    # item actually ends up shared: turning sharing back off (group_ids: []) puts
    # it at "private", which is the opposite of the milestone. A queued-only
    # request also leaves visibility at "private" (nothing is granted yet),
    # so it correctly does NOT trip this milestone until an admin approves.
    if result["visibility"] != "private":
        mark_journey(user.get("id"), catalog_discovered=True)
        # A store entity uploaded as Private defers its guardrail review,
        # because review decides who OTHER than the owner may reach a bundle.
        # "These groups" reaches this route as exactly that: a private row
        # plus grants. This is the instant it stops being owner-only, and the
        # only place in the app where that transition happens — so the
        # deferred review is released here, before anybody in those groups can
        # install it. No-op for every other resource type and for an entity
        # that was never deferred (Devin Review on #2434).
        if resource_type == "store_entity":
            from app.api.store import release_deferred_review

            try:
                release_deferred_review(resource_id, background)
            except Exception:
                # Sharing succeeded; a review that could not be queued is an
                # operational problem, not the author's, and the entity stays
                # behind the same gate it was already behind.
                logger.exception("sharing: could not release deferred review for %s", resource_id)
    if result["queued_group_ids"]:
        response.status_code = 202
    levels = _publication_levels(resource_id) if resource_type == "publication" else None
    if resource_type == "publication":
        # Says more than the fallback middleware's generic
        # "sharing.state_update" can (the level map, not just group ids), so
        # this handler writes its own row and the middleware stays silent
        # for this request (per-request write counter, see audit.md).
        log_safe(
            user_id=user.get("id"),
            action="publication.share.update",
            resource=f"publication:{resource_id}",
            params={"group_ids": result["group_ids"], "removed": result["removed"], "levels": levels},
        )
    return {
        "resource_type": resource_type,
        "resource_id": resource_id,
        "visibility": result["visibility"],
        "group_ids": result["group_ids"],
        "pending_group_ids": result["pending_group_ids"],
        "levels": levels,
    }
