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
the ordinary read grant: ``levels`` (group_id -> ``contribute``|``manage``
— the Commenter and Editor roles; the role names are accepted as aliases —
spec §7, ``app/artifacts/access.py::LEVEL_ORDER``). It rides the same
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
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.auth.access import is_user_admin
from app.auth.dependencies import get_current_user
from app.services.journey import mark_journey
from app.services.library_sharing import (
    SHAREABLE_TYPES,
    current_share_group_ids,
    is_shareable,
    pending_share_group_ids,
    resolve_owner,
    set_shares,
    share_targets,
    shareable_group_ids,
    visibility_for,
)
from src.audit_helpers import log_safe

logger = logging.getLogger(__name__)

#: publication_grants.level — the only values `set_grant` accepts.
_PUBLICATION_GRANT_LEVELS = ("contribute", "manage")

#: What a caller may send in `levels` (case-insensitive): the three sharing
#: levels of docs/artifacts.md, or their role names (Reader / Commenter /
#: Editor — `app.artifacts.access.normalize_level`). `read` is the plain
#: sharing grant, not a `publication_grants` row.
_PUBLICATION_SHARE_LEVELS = ("read", *_PUBLICATION_GRANT_LEVELS)
_PUBLICATION_ROLE_NAMES = ("reader", "commenter", "editor")


def _normalize_publication_levels(levels: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """Split a `levels` payload into ``(finer grants, read-only groups)``.

    Names are matched case-insensitively, and the role names ``Reader`` /
    ``Commenter`` / ``Editor`` stand for ``read`` / ``contribute`` /
    ``manage``. ``read`` needs no finer grant: the
    group is simply shared with (merged into ``group_ids`` by the caller). An
    out-of-vocabulary level is a malformed request, so ``422``, never the
    ``403`` a permission refusal would read as.
    """
    finer: dict[str, str] = {}
    read_groups: list[str] = []
    from app.artifacts.access import normalize_level

    for group_id, raw in levels.items():
        level = normalize_level(raw)
        if level is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "invalid_level",
                    "level": raw,
                    "allowed": [*_PUBLICATION_SHARE_LEVELS, *_PUBLICATION_ROLE_NAMES],
                },
            )
        if level == "read":
            read_groups.append(group_id)
        else:
            finer[group_id] = level
    return finer, read_groups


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
    ``group_ids``, and with the same scope: only within the caller's
    shareable set. A level on a group the caller may not share into (an
    admin gave it Manage; the owner is not a member) is left exactly as it
    is, just as ``set_shares`` leaves that group's grant — the caller could
    not have sent it, so its absence from *levels* is not a request to
    clear it. Raises ``ValueError("invalid_level")`` for an
    out-of-vocabulary level."""
    from src.repositories import publications_repo

    for level in levels.values():
        if level not in _PUBLICATION_GRANT_LEVELS:
            raise ValueError("invalid_level")
    # Same containment as ``set_shares`` enforces for ``group_ids`` (review
    # NB-1): a level can only be handed to a group the caller may share into.
    shareable = shareable_group_ids(actor_id, is_admin=is_admin)
    outside = set(levels) - shareable
    if outside:
        raise ValueError("group_not_shareable")
    repo = publications_repo()
    existing = _publication_levels(resource_id)
    for group_id, level in levels.items():
        repo.set_grant(resource_id, group_id, level)
    for group_id in existing:
        if group_id not in levels and group_id in shareable:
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
    # Publications only: group_id -> "contribute"|"manage" (Commenter /
    # Editor, spec §7). The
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
        description=(
            'Publications only: group_id -> "read"|"contribute"|"manage", or the role names '
            '"reader"|"commenter"|"editor" (case-insensitive; "read" shares the group without a finer '
            "grant). Ignored for every other resource type."
        ),
    )
    # Data-app sharing guardrail (issue #2554) — see `_guard_data_app_broad_
    # share` below. Ignored for every other resource type.
    confirm_broad_share: bool = Field(
        default=False,
        description=(
            "Required to share a data_app broadly (a group, or everyone) while it has "
            "data_package_ids declared, in either of two cases: it is still in 'owner' data "
            "identity (every viewer would otherwise see the owner's own row-level slice), or "
            "the sharing target does not yet hold a grant on one of the declared packages "
            "(the recipient would have no standing to reach that data through the app at "
            "all). Ignored for every other resource type."
        ),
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


def _guard_data_app_broad_share(resource_id: str, group_ids: list[str], confirmed: bool) -> None:
    """Refuse an unconfirmed BROAD share on a data app in either of two
    independent risky states (issue #2554):

    1. **Owner-mode masking risk** (``broad_share_risk``): the app declares
       data package(s) while still in ``owner`` data identity. In ``owner``
       mode every viewer sees the OWNER's own row-level slice
       (``docs/superpowers/specs/2026-09-09-data-app-viewer-identity-and-
       sharing-design.md``) — "sharing is publication", by design. But once
       an app declares ``data_package_ids``, a viewer told "this is built on
       packages X, Y" may reasonably assume they're seeing THEIR OWN slice
       of those packages, and they are not.
    2. **Missing recipient grant** (``missing_package_grants``, phase 4):
       regardless of ``data_identity``, does the sharing audience hold ANY
       grant at all on each package the app declares? An app queries real
       package tables either way (``owner`` mode via the owner's grants,
       ``viewer`` mode via the viewer's own), and a recipient with no grant
       on a declared package has no standing to reach that data through this
       app either — a different question from (1)'s masking concern, so it
       can fire on its own, or alongside (1).

    Both checks are skipped entirely for a non-broad share: sharing to
    nobody but the owner (an empty ``group_ids``, i.e. keeping the app
    private) is never the risky direction and is never blocked here.

    Confirmation only, never a hard block — matches the existing "ask before
    sharing" skill convention (`agnes-data-apps-extras`) rather than adding a
    new one, and the same ``confirm_*``-flag shape ``_guard_connection_
    repoint`` in ``app/api/admin.py`` already uses for a different risky
    mutation. One flag guards both checks — a caller who has already
    confirmed a broad share does not need a second confirmation prompt for a
    second reason.
    """
    if confirmed:
        return
    from src.data_apps.identity import data_identity_of
    from src.data_apps.packages import (
        broad_share_risk,
        declared_package_ids_of,
        missing_package_grants,
    )
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(resource_id)
    if row is None:
        return  # 404 already raised by `_require_owned` before this runs
    package_ids = declared_package_ids_of(row)
    # BOTH checks only care about groups being ADDED by this mutation, not
    # the full requested set (Devin Review on #2599, round 5): a PUT that
    # only removes/narrows groups, or resends the exact current audience
    # unchanged, introduces no NEW exposure — the owner-mode masking risk to
    # an already-shared group was already present (and already allowed or
    # confirmed) before this call, so re-evaluating the full resulting
    # audience on every no-op/narrowing PUT demanded confirmation for
    # nothing new.
    #
    # The `everyone` sentinel is not just another id in that set difference:
    # it semantically covers every named group already, so replacing it with
    # a named group (or a subset of named groups) is a NARROWING move even
    # though that group's literal id was absent from the old set — computing
    # a raw identifier difference flagged it as "newly added" and demanded
    # confirmation for a share that only shrank the audience (Devin Review on
    # #2599). Once the current audience already reaches everyone, nothing a
    # replacement audience names can expose anyone who didn't already have
    # access — except `everyone` itself, which is already a member of the
    # current set and so never appears as "newly added" either way.
    current_group_ids = current_share_group_ids("data_app", resource_id)
    if EVERYONE_TARGET_ID in current_group_ids:
        newly_added_group_ids: list[str] = []
    else:
        newly_added_group_ids = [g for g in group_ids if g not in current_group_ids]
    if newly_added_group_ids and broad_share_risk(package_ids, data_identity_of(row), newly_added_group_ids):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "broad_share_needs_confirmation",
                "data_package_ids": package_ids,
                "hint": (
                    "This app is shared broadly while still in 'owner' data identity: every "
                    f"viewer will see the OWNER's own row-level slice of {', '.join(package_ids)}, "
                    "not their own. Resend with confirm_broad_share=true to share anyway, or "
                    "switch to data_identity='viewer' first."
                ),
            },
        )

    missing = missing_package_grants(package_ids, newly_added_group_ids)
    if missing:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "recipient_missing_package_grant",
                "missing_package_grants": missing,
                "hint": (
                    "This app declares data package(s) that one or more of the groups in "
                    "this share do not hold a grant on, so they would have no standing to "
                    "reach that data through this app: "
                    + "; ".join(
                        f"{package_id} (missing for {', '.join(sorted(groups))})"
                        for package_id, groups in sorted(missing.items())
                    )
                    + ". Resend with confirm_broad_share=true to share anyway, or grant "
                    "those groups access to the missing package(s) first."
                ),
            },
        )


def _guard_publication_audience(resource_id: str, group_ids: list[str]) -> None:
    """Refuse a share that would hand an artifact's ``shared``-mode backing
    account's authority to a group outside its audience (Task 4, spec §2.1).

    Only fires when the artifact's data actually runs under a service
    account — ``app.artifacts.access.audience_ok`` is ``True`` for every
    other ``data_mode`` by design. The requested groups are checked
    together with what the artifact's visibility already opens it to
    (``instance``/``everyone`` or ``public`` counts as the ``Everyone``
    group); the ``everyone`` sentinel is the ``Everyone`` group too, so it
    passes only for an account whose audience names ``Everyone``.
    """
    from app.artifacts.access import audience_ok
    from src.repositories import publications_repo

    publication = publications_repo().get(resource_id)
    if publication is None:
        return  # 404 already raised by `_require_owned` before this runs
    requested = [g for g in group_ids if g]
    if not audience_ok(publication, requested):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "audience_exceeded",
                "hint": (
                    "this artifact runs its data under a service account whose artifact "
                    "audience does not cover one or more of these groups — narrow the "
                    "sharing, or ask an admin to widen the account's artifact audience"
                ),
            },
        )


@contextmanager
def _publication_reach_lock(resource_type: str, resource_id: str) -> Iterator[None]:
    """Hold the artifact's reach lock across a publication share (tenth review).

    The audience rule couples this route to the data-settings / visibility
    writes in ``src.artifacts.service``: each validates against the other's
    stored state, so run concurrently both could pass and commit a
    combination neither accepts (an account's data reaching a group outside
    its audience). All of them take ``publications_repo().reach_lock``, and
    the validation below re-reads the publication under it. Every other
    resource type is untouched.
    """
    if resource_type != "publication":
        yield
        return
    from src.repositories import publications_repo

    with publications_repo().reach_lock(resource_id):
        yield


def _validate_and_write_shares(
    resource_type: str,
    resource_id: str,
    payload: SetSharesRequest,
    publication_levels: dict[str, str] | None,
    user: dict,
    admin: bool,
) -> dict:
    """The validation + writes of ``put_share_state`` — for a publication,
    run under :func:`_publication_reach_lock`."""
    if resource_type == "publication":
        # Validate EVERYTHING before the first write (ninth review):
        # `set_shares` and `_apply_publication_levels` commit separately, so
        # a refusal discovered by the second used to leave the first's grants
        # in place behind a 403. A `contribute`/`manage` level alone gives
        # read access (`effective_level`), so the groups it names are part of
        # both the shareable-set check and the audience the backing account
        # must cover — not just `group_ids`.
        from app.services.library_sharing import shareable_group_ids as _shareable

        level_groups = list(publication_levels or {})
        audience = list(dict.fromkeys([*payload.group_ids, *level_groups]))
        if {g for g in audience if g} - _shareable(user["id"], is_admin=admin):
            raise HTTPException(status_code=403, detail="group_not_shareable")
        _guard_publication_audience(resource_id, audience)
    try:
        result = set_shares(
            resource_type=resource_type,
            resource_id=resource_id,
            group_ids=payload.group_ids,
            actor_id=user["id"],
            is_admin=admin,
        )
        if publication_levels is not None:
            _apply_publication_levels(resource_id, publication_levels, actor_id=user["id"], is_admin=admin)
        if resource_type == "publication":
            from src.repositories import publications_repo

            repo = publications_repo()
            with repo.engine.begin() as conn:
                repo.bump_share_generation(conn, resource_id)
    except ValueError as e:
        # Stable machine token: the caller asked for a group they may not
        # share into (or, for publications, an out-of-vocabulary level).
        # 403 (not 404) — the item itself is theirs.
        raise HTTPException(status_code=403, detail=str(e)) from e
    return result


def _locked_validate_and_write_shares(
    resource_type: str,
    resource_id: str,
    payload: SetSharesRequest,
    publication_levels: dict[str, str] | None,
    user: dict,
    admin: bool,
) -> dict:
    with _publication_reach_lock(resource_type, resource_id):
        return _validate_and_write_shares(resource_type, resource_id, payload, publication_levels, user, admin)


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

    For ``data_app``, a BROAD share (any group, or ``everyone``) on an app
    with declared data packages still in ``owner`` data identity needs
    ``confirm_broad_share: true`` first — see ``_guard_data_app_broad_share``.
    """
    _require_owned(resource_type, resource_id, user)
    admin = is_user_admin(user["id"])
    if resource_type == "data_app":
        # Authorization before the broad-share guards (Devin Review on
        # #2599, round 5): the guards treat every submitted string as a
        # legitimate audience, so a group the caller may not even share
        # into could trip `recipient_missing_package_grant` and come back
        # as a confirmable 409 instead of the `group_not_shareable` 403
        # `set_shares` would otherwise raise below. Same
        # `shareable_group_ids` rule, checked first, so a forbidden group
        # always surfaces as 403 regardless of package/identity state.
        from app.services.library_sharing import shareable_group_ids

        forbidden = {g for g in payload.group_ids if g} - shareable_group_ids(user["id"], is_admin=admin)
        if forbidden:
            raise HTTPException(status_code=403, detail="group_not_shareable")
        _guard_data_app_broad_share(resource_id, payload.group_ids, payload.confirm_broad_share)
    publication_levels: dict[str, str] | None = None
    if resource_type == "publication" and payload.levels is not None:
        publication_levels, read_groups = _normalize_publication_levels(payload.levels)
        payload.group_ids = list(dict.fromkeys([*payload.group_ids, *read_groups]))
    # Off the event loop: for a publication this may wait on another
    # process's reach lock, and a lock wait must not stall every request.
    result = await run_in_threadpool(
        _locked_validate_and_write_shares, resource_type, resource_id, payload, publication_levels, user, admin
    )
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
