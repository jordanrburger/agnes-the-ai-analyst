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
``app.api.data_apps._can_view``), ``artifact`` and ``design_system``.
Skills are excluded on purpose — an approved store entity is already visible
to every authenticated user, so a grant row on one would be read by nothing.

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
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.engine import Connection
from starlette.concurrency import run_in_threadpool

from app.auth.access import is_user_admin
from app.auth.critical_actions import SHARE_WITH_EVERYONE, require_person_ok
from app.auth.dependencies import get_current_user
from app.auth.super_admin import user_reaches_private_content
from app.services.journey import mark_journey
from app.services.library_sharing import (
    SHAREABLE_TYPES,
    admin_added_group_ids,
    approval_gated,
    artifact_audience,
    collection_levels,
    current_share_group_ids,
    is_shareable,
    mark_declines_seen,
    pending_share_group_ids,
    resolve_owner,
    set_collection_levels,
    set_shares,
    share_targets,
    shareable_group_ids,
    unseen_declines,
    visibility_for,
)
from src.artifacts.access_ends import (
    EVERYONE,
    GROUP,
    USER,
    EndsOutcome,
    Presence,
    apply_ends,
    end_without_access,
    parse_access_end,
    plan_ends,
)
from src.artifacts.data_approvals import DataTables, grant_in
from src.artifacts.errors import ArtifactError
from src.artifacts.events import enqueue_sequencer, record_share_events
from src.artifacts.follows import follow_recipients
from src.artifacts.grants import GrantDiff
from src.artifacts.share_notify import notify_new_grantees
from src.artifacts.share_plan import (
    OWNER,
    UNKNOWN_USER,
    DataOutcome,
    Disposition,
    HeldGrant,
    PeoplePlan,
    changed_people,
    data_outcome,
    plan_people,
    role_widens,
)
from src.audit_helpers import log_safe
from src.grant_scopes import EVERYONE_TARGET_ID
from src.product_events import emit as product_events
from src.request_memo import without_request_memo

logger = logging.getLogger(__name__)

#: artifact_grants.level — the only values `set_grant` accepts.
_ARTIFACT_GRANT_LEVELS = ("contribute", "manage")

#: What a caller may send in `levels` (case-insensitive): the three sharing
#: levels of docs/artifacts.md, or their role names (Reader / Commenter /
#: Editor — `app.artifacts.access.normalize_level`). `read` is the plain
#: sharing grant, not a `artifact_grants` row.
_ARTIFACT_SHARE_LEVELS = ("read", *_ARTIFACT_GRANT_LEVELS)
_ARTIFACT_ROLE_NAMES = ("reader", "commenter", "editor")


def _normalize_artifact_levels(levels: dict[str, str]) -> tuple[dict[str, str], list[str]]:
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
                    "allowed": [*_ARTIFACT_SHARE_LEVELS, *_ARTIFACT_ROLE_NAMES],
                },
            )
        if level == "read":
            read_groups.append(group_id)
        elif group_id == EVERYONE_TARGET_ID:
            # `everyone` is a sharing scope, not a group: a Commenter/Editor
            # role is an `artifact_grants` row keyed by a real group, so the
            # scope can only be a Reader (it used to fail the grant table's
            # foreign key — a 500).
            raise HTTPException(
                status_code=422,
                detail={"error": "invalid_level", "level": raw, "group_id": group_id, "allowed": ["read", "reader"]},
            )
        else:
            finer[group_id] = level
    return finer, read_groups


def _normalize_collection_levels(levels: dict[str, str]) -> dict[str, str]:
    from src.grant_access_levels import EDIT, parse

    parsed: dict[str, str] = {}
    for group_id, raw in levels.items():
        level = parse(raw)
        if level is None:
            raise HTTPException(
                status_code=422,
                detail={"error": "invalid_level", "level": raw, "allowed": ["read", "edit", "reader", "editor"]},
            )
        if level == EDIT and group_id == EVERYONE_TARGET_ID:
            raise HTTPException(
                status_code=422,
                detail={"error": "invalid_level", "level": raw, "group_id": group_id, "allowed": ["read", "reader"]},
            )
        parsed[group_id] = level
    if EDIT in parsed.values():
        from src.repositories import RequiresPostgresBackend, use_pg

        if not use_pg():
            raise RequiresPostgresBackend("resource_grants.access_level")
    return parsed


def _share_levels(resource_type: str, resource_id: str) -> dict[str, str] | None:
    if resource_type == "artifact":
        return _artifact_levels(resource_id)
    if resource_type == "collection":
        return collection_levels(resource_id)
    return None


def _artifact_levels(resource_id: str, *, conn: Any = None) -> dict[str, str]:
    """Current ``artifact_grants`` levels for one artifact.

    No defensive try/except here: the caller has already resolved the
    artifact's existence through ``_require_owned``/``resolve_owner``
    before reaching this, and a DuckDB-backed instance's
    ``RequiresPostgresBackend`` (this feature is PG-only, A3) propagates to
    the app-wide handler that turns it into a clean ``501`` — swallowing it
    here would instead report an empty level map on a misconfigured
    backend."""
    from src.repositories import artifacts_repo

    kwargs = {"conn": conn} if conn is not None else {}
    return {g["group_id"]: g["level"] for g in artifacts_repo().grants_for(resource_id, **kwargs)}


def _apply_artifact_levels(
    resource_id: str,
    levels: dict[str, str],
    *,
    actor_id: str,
    is_admin: bool,
    conn: Any = None,
    also_manage: set[str] | frozenset[str] = frozenset(),
) -> dict[str, str]:
    """Reconcile ``artifact_grants`` to match *levels* (group_id ->
    level). Groups already granted a level that are absent from *levels* are
    cleared — same "desired end state" contract as ``set_shares`` uses for
    ``group_ids``, and with the same scope: only within the caller's
    shareable set. A level on a group the caller may not share into (an
    admin gave it Manage; the owner is not a member) is left exactly as it
    is, just as ``set_shares`` leaves that group's grant — the caller could
    not have sent it, so its absence from *levels* is not a request to
    clear it. ``also_manage`` is the exception: foreign groups this request
    names (the artifact owner keeping, lowering or removing one, PR #2969
    decision 2) are reconciled like shareable ones — the caller has already
    refused raising one. Raises ``ValueError("invalid_level")`` for an
    out-of-vocabulary level.

    ``conn`` writes (and re-reads) in the caller's transaction — the sharing
    PUT commits every grant layer at once (spec §1 Atomicity)."""
    from src.repositories import artifacts_repo

    for level in levels.values():
        if level not in _ARTIFACT_GRANT_LEVELS:
            raise ValueError("invalid_level")
    # Same containment as ``set_shares`` enforces for ``group_ids`` (review
    # NB-1): a level can only be handed to a group the caller may share into.
    shareable = shareable_group_ids(actor_id, is_admin=is_admin) | set(also_manage)
    outside = set(levels) - shareable
    if outside:
        raise ValueError("group_not_shareable")
    repo = artifacts_repo()
    # Only forwarded when set, so a connection-less call is unchanged.
    tx = {"conn": conn} if conn is not None else {}
    existing = _artifact_levels(resource_id, **tx)
    for group_id, level in levels.items():
        repo.set_grant(resource_id, group_id, level, **tx)
    for group_id in existing:
        if group_id not in levels and group_id in shareable:
            repo.remove_grant(resource_id, group_id, **tx)
    return _artifact_levels(resource_id, **tx)


def _end_http(exc: ArtifactError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.as_dict())


def _parse_end(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return parse_access_end(value)
    except ArtifactError as exc:
        raise _end_http(exc) from exc


@dataclass(frozen=True)
class _NamedPerson:
    email: str
    user_id: str | None
    level: str


def _resolve_share_users(
    users: list[ShareUser],
    owner_id: str | None,
    stored: dict[str, str] | None = None,
    ends: dict[str, datetime | None] | None = None,
    named: list[_NamedPerson] | None = None,
    allow_unknown: bool = False,
) -> dict[str, str]:
    """``users`` (email + level) -> ``{user_id: stored level}``.

    Only an active HUMAN account can be GRANTED: an unknown, deactivated or
    service/system account answers ``422 unknown_user`` naming the email
    (spec §1 Validation). The owner is dropped — ownership already grants
    everything, so their row would be a no-op. The same person twice keeps
    the stronger level. Runs only after ownership was authorised, so a
    stranger cannot probe which addresses exist.

    ``stored`` is the artifact's current direct grants (``{user_id: level}``).
    ``users`` is an end state, so removing one person resends everyone else;
    a grantee deactivated since they were shared with must not make that
    removal fail (PR #2961 review). A deactivated account already holding a
    grant at the requested level or higher is therefore RETAINED (or
    narrowed); only a person the request adds or raises must be active.
    """
    from app.artifacts.access import at_least, normalize_level
    from src.repositories import users_repo
    from src.service_accounts import HUMAN_KIND

    stored = stored or {}
    rank = {"read": 1, "contribute": 2, "manage": 3}
    out: dict[str, str] = {}
    for entry in users:
        level = normalize_level(entry.level)
        if level is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "invalid_level",
                    "level": entry.level,
                    "allowed": [*_ARTIFACT_SHARE_LEVELS, *_ARTIFACT_ROLE_NAMES],
                },
            )
        wants_end = "ends_at" in entry.model_fields_set
        end = _parse_end(entry.ends_at) if wants_end else None
        email = (entry.email or "").strip()
        row = users_repo().get_by_email_ci(email) if email else None
        unknown = row is None or (row.get("kind") or HUMAN_KIND) != HUMAN_KIND
        user_id = str(row["id"]) if row is not None and not unknown else ""
        if not unknown and row is not None and row.get("active") is False:
            unknown = not (user_id in stored and at_least(stored[user_id], level))
        if named is not None and not any(n.email.lower() == email.lower() for n in named):
            named.append(_NamedPerson(email, None if unknown else user_id, level))
        if unknown:
            if allow_unknown:
                continue
            raise HTTPException(status_code=422, detail={"error": "unknown_user", "email": email})
        if wants_end and ends is not None:
            if owner_id is not None and user_id == str(owner_id):
                raise _end_http(end_without_access(USER, user_id))
            if user_id in ends and ends[user_id] != end:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": "invalid_access_end",
                        "message": "one person is named twice with different end dates",
                        "email": email,
                    },
                )
            ends[user_id] = end
        if owner_id is not None and user_id == str(owner_id):
            continue
        if rank.get(level, 0) > rank.get(out.get(user_id, ""), 0):
            out[user_id] = level
    return out


def _share_users(resource_id: str) -> list[dict[str, Any]]:
    """The direct grants as the Share dialog shows them."""
    from app.artifacts.access import access_end_rows
    from src.repositories import artifacts_repo

    ends = {row["target_id"]: row for row in access_end_rows(resource_id) if row["target_kind"] == "user"}
    approvals = _share_data_approvals(resource_id)
    return [
        {
            "user_id": g["user_id"],
            "email": g["email"],
            "name": g["name"],
            "level": g["level"],
            "ends_at": (ends.get(g["user_id"]) or {}).get("ends_at"),
            "ended": bool((ends.get(g["user_id"]) or {}).get("ended")),
            "data_approval": approvals.get(g["user_id"]),
        }
        for g in artifacts_repo().user_grants_for(resource_id)
    ]


def _share_data_approvals(resource_id: str) -> dict[str, dict[str, Any]]:
    from src.artifacts.audience import data_approvals_enabled
    from src.artifacts.data_approvals import open_approvals
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(resource_id) if data_approvals_enabled() else None
    if artifact is None:
        return {}
    return {
        uid: {
            "id": row["id"],
            "state": "valid" if row["why"] is None else "not_valid",
            "reason": row["why"],
            "decided_by": row["decided_by_name"] or row["decided_by_email"],
            "ends_at": row["ends_at"],
        }
        for uid, row in open_approvals(artifact).items()
    }


def _group_end_instructions(raw: dict[str, str | None] | None) -> dict[tuple[str, str], datetime | None]:
    from src.grant_scopes import carrier_group_id

    carrier = carrier_group_id()
    out: dict[tuple[str, str], datetime | None] = {}
    for group_id, value in (raw or {}).items():
        name = (group_id or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail={"error": "invalid_access_end", "message": "empty group id"})
        key = (EVERYONE, "") if name in (EVERYONE_TARGET_ID, carrier) else (GROUP, name)
        end = _parse_end(value)
        if key in out and out[key] != end:
            raise HTTPException(
                status_code=422,
                detail={"error": "invalid_access_end", "message": "one group is named twice with different ends"},
            )
        out[key] = end
    return out


def _share_group_ends(resource_id: str) -> dict[str, dict[str, Any]]:
    from app.artifacts.access import access_end_rows

    return {
        (EVERYONE_TARGET_ID if row["target_kind"] == "everyone" else row["target_id"]): {
            "ends_at": row["ends_at"],
            "ended": bool(row["ended"]),
        }
        for row in access_end_rows(resource_id)
        if row["target_kind"] in ("everyone", "group")
    }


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
    key: str | None = None


class ShareEndOut(BaseModel):
    ends_at: datetime
    ended: bool = Field(description="The end has passed: this access grants nothing, though the row stays.")


class ShareDataApprovalOut(BaseModel):
    id: str
    state: Literal["valid", "not_valid"]
    reason: str | None = Field(default=None, description="Why it does not hold; null while it does.")
    decided_by: str | None = None
    ends_at: datetime | None = None


class ShareUserOut(BaseModel):
    user_id: str
    email: str | None = None
    name: str | None = None
    level: str
    ends_at: datetime | None = Field(default=None, description="When this person's access ends; null = no end.")
    ended: bool = False
    data_approval: ShareDataApprovalOut | None = Field(
        default=None, description="The admin's approval of the live data for this person, when there is one."
    )


class DeclinedShareOut(BaseModel):
    group_id: str
    group_name: str | None = Field(default=None, description="Display name; `Everyone` for the workspace.")
    decided_by_name: str | None = None
    decided_at: str | None = None
    note: str | None = None


class DeclinesSeenRequest(BaseModel):
    until: datetime | None = Field(
        default=None, description="Newest decline the owner was shown; later ones stay unseen."
    )
    group_id: str | None = Field(
        default=None,
        description="Dismiss only this group's decline (`everyone` for the workspace); omitted dismisses all.",
    )


class DeclinesSeenResponse(BaseModel):
    acknowledged: int


class LockedGroupOut(BaseModel):
    group_id: str
    name: str


class SharePersonOutcome(BaseModel):
    email: str | None = None
    user_id: str | None = Field(default=None, description="Null when the email is not an active person's account.")
    disposition: Disposition = Field(
        description="apply: the change is saved. skip: it is left out and the stored access stays. unchanged: "
        "nothing to change."
    )
    data: DataOutcome = Field(description="What the person gets from the live data once the rest is saved.")
    reason: str | None = Field(
        default=None,
        description="not_covered | artifact_blocked | account_unavailable | access_ended | unknown_user | account_inactive | owner",
    )
    requested_level: str | None = None
    effective_level: str | None = Field(
        default=None, description="The role the person holds after the save; null when they hold none."
    )
    approved_by: str | None = Field(
        default=None, description="Who allowed this person the live data; null when nobody had to."
    )
    approved_until: datetime | None = Field(
        default=None, description="When the admin's approval of the live data ends; null without an end date."
    )


class ShareDataTable(BaseModel):
    id: str
    name: str


class ShareDataTables(BaseModel):
    tables: list[ShareDataTable] = Field(description="Every table and view the live data is read from.")
    fingerprint: str = Field(description="Pass it back as expected_tables when allowing the data.")


class ShareDataBlocker(BaseModel):
    kind: Literal["account", "owner", "group", "everyone", "public_link", "person"] = Field(
        description="What stops the live data for everyone who can open the artifact. person only while the "
        "artifact_data_approvals switch is off; with it on, such a person alone does not see the data."
    )
    id: str | None = None
    name: str | None = None


class ShareOutcomeResponse(BaseModel):
    share_generation: int = Field(description="The share_generation this answer was computed from.")
    shared_data: bool = Field(description="Whether the live data comes from a service account (data mode shared).")
    refused: Literal["audience_exceeded", "unknown_user"] | None = Field(
        default=None,
        description="Why the save would be refused as a whole even with skip_uncovered; null when it would not.",
    )
    people: list[SharePersonOutcome] = Field(default_factory=list)
    blockers: list[ShareDataBlocker] = Field(
        default_factory=list,
        description="What would stop the live data for everyone after the save. Covers this request and the saved "
        "link settings, not link settings still being edited.",
    )
    data_tables: ShareDataTables | None = Field(
        default=None,
        description="Admins only, with artifact_data_approvals on: what the live data is read from, for deciding "
        "whether to allow it. Null when it cannot be worked out.",
    )


class ShareStateResponse(BaseModel):
    resource_type: str
    resource_id: str
    visibility: str = Field(description="private | shared | workspace")
    group_ids: list[str] = Field(default_factory=list)
    audience: str | None = Field(
        default=None,
        description="Artifacts only: everyone (every signed-in account) | public_link | null (grants only)",
    )
    # Track C6: groups an owner requested but that await admin approval —
    # always empty for resource types outside the approval-gated set
    # (currently only `agent`). A group here is NOT in `group_ids` yet.
    pending_group_ids: list[str] = Field(default_factory=list)
    levels: dict[str, str] | None = None
    # Artifacts only: the direct (per-person) grants, spec §1 API. Declared
    # here so the response model does not drop it.
    users: list[ShareUserOut] | None = None
    group_ends: dict[str, ShareEndOut] | None = Field(
        default=None,
        description="Artifacts only: access end dates per group id, and `everyone` for the Everyone audience.",
    )
    share_generation: int | None = Field(
        default=None,
        description="Artifacts only: moves on every sharing change; pass it back as expected_share_generation",
    )
    declined: list[DeclinedShareOut] | None = None
    # Agents only: groups that already hold the agent but that the caller
    # cannot pick (an admin added them and the caller is not a member), with
    # their names, so the Share dialog can show them as locked rows. A save
    # keeps them untouched (see ``set_shares``).
    locked_groups: list[LockedGroupOut] | None = None
    outcomes: list[SharePersonOutcome] | None = Field(
        default=None, description="Artifacts saved with skip_uncovered: what happened to each person named."
    )
    not_added: list[str] | None = Field(
        default=None,
        description="Artifacts saved with skip_uncovered: ids of the people left out, who hold no access here.",
    )
    blockers: list[ShareDataBlocker] | None = Field(
        default=None, description="Artifacts saved with skip_uncovered: what stops the live data for everyone."
    )
    approved_data: list[str] | None = Field(
        default=None, description="Artifacts saved with approve_data: ids of the people now allowed the live data."
    )


class ShareUser(BaseModel):
    email: str
    level: str = Field(description='"read"|"contribute"|"manage", or "reader"|"commenter"|"editor"')
    ends_at: str | None = Field(
        default=None,
        description=(
            "When this person's access ends: an ISO 8601 instant with an offset, in the future. Omitted = leave "
            "the stored end untouched; null = remove it. A date alone or a time without an offset is 422 "
            "invalid_access_end."
        ),
    )


class ShareDataApproval(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    user_id: str | None = Field(default=None, max_length=64)
    ends_at: str | None = Field(
        default=None, max_length=64, description="ISO 8601 instant with an offset; null lasts as long as the share."
    )


class SetSharesRequest(BaseModel):
    group_ids: list[str] | None = Field(
        default=None,
        description=(
            "Desired end state: the audiences this item should be shared "
            'with. Group ids, plus the literal "everyone" for the whole '
            "workspace. Empty = private. Omitted: for an artifact, group "
            "sharing is left untouched (so a people-only request cannot revoke "
            "groups); for every other type, the same as empty."
        ),
    )
    users: list[ShareUser] | None = Field(
        default=None,
        description=(
            "Artifacts only: desired end state of the direct (per-person) grants, "
            "each an email plus a level. Omitted = leave people untouched; [] = remove "
            "every direct grant. A non-empty list is refused with 422 for every other resource type."
        ),
    )
    levels: dict[str, str] | None = Field(
        default=None,
        description=(
            'Artifacts: group_id -> "read"|"contribute"|"manage", or the role names '
            '"reader"|"commenter"|"editor" (case-insensitive; "read" shares the group without a finer '
            'grant). Collections: group_id -> "read"|"edit", or "reader"|"editor"; a named group is '
            "shared with, a granted group left out is set to read, and everyone can only be read. "
            "Ignored for every other resource type."
        ),
    )
    group_ends_at: dict[str, str | None] | None = Field(
        default=None,
        description=(
            'Artifacts only: access end dates per group id, and "everyone" for the Everyone audience. A value is '
            "an ISO 8601 instant with an offset, in the future, and replaces the stored end; null removes it; a "
            "group left out is untouched. 422 invalid_access_end, access_end_in_past or access_end_without_access; "
            "extending or removing an end on a group outside the caller's own groups is 403 group_not_shareable."
        ),
    )
    expected_share_generation: int | None = Field(
        default=None,
        description=(
            "Artifacts only: the share_generation this change was computed from. When it no longer "
            "matches, nothing is written and the request answers 409 share_changed_since. Omitted: "
            "no check. Ignored for every other resource type."
        ),
    )
    remove_group_ids: list[str] | None = Field(
        default=None,
        description=(
            "Artifacts only: groups to stop sharing with, on both grant layers (plain read and "
            "Commenter/Editor). Unlike an omission from group_ids, this also removes a group "
            "outside the caller's own groups that an Admin or a previous owner added — an owner "
            "may always take access away. A group may not be both here and in group_ids/levels "
            "(422 conflicting_group). Ignored for every other resource type."
        ),
    )
    skip_uncovered: bool | None = Field(
        default=None,
        description=(
            "Artifacts only: leave out the changes that would give more access to a person the live-data account "
            "may not serve, save everything else and list them in outcomes and not_added. Such a person keeps the "
            "stored role and end. A group, everyone or an unknown email still refuses the whole request. Omitted: "
            "one such person refuses the whole request with 409 audience_exceeded."
        ),
    )
    approve_data: list[ShareDataApproval] | None = Field(
        default=None,
        max_length=50,
        description=(
            "Artifacts only, admins only, from a browser session, with artifact_data_approvals on: people of this "
            "request (by email or user_id) who may see the service-account live data although the account may not "
            "serve them. Needs expected_tables; 422 approval_without_access for a person without a direct share."
        ),
    )
    expected_tables: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "With approve_data: the data_tables.fingerprint of the sharing check the decision was made from. When "
            "what the artifact reads has changed, nothing is written and the answer is 409 data_tables_changed."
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
            "all). Also required when an admin adds a group to a Service app (an app bound to a "
            "service account): everyone in it then sees what the account may see; anyone else "
            "is refused with 403 service_app_share_admin_only. Ignored for every other resource type."
        ),
    )


class ShareOutcomeUser(ShareUser):
    email: str = Field(max_length=320)


class ShareOutcomeRequest(BaseModel):
    group_ids: list[str] | None = Field(default=None, max_length=500)
    users: list[ShareOutcomeUser] | None = Field(
        default=None,
        max_length=5000,
        description="The people as in the PUT. At most 200 of them may gain access by this request (added, raised, or "
        "with a later or removed end); people who stay as they are do not count.",
    )
    levels: dict[str, str] | None = Field(default=None, max_length=500)
    group_ends_at: dict[str, str | None] | None = Field(default=None, max_length=500)
    remove_group_ids: list[str] | None = Field(default=None, max_length=500)


def _refuse_if_trashed_data_app(resource_type: str, resource_id: str, user: dict) -> None:
    if resource_type != "data_app":
        return
    from app.auth.elevation import admin_reach
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(resource_id, include_trashed=True)
    if (
        row is not None
        and row.get("trashed_at") is not None
        and (user["id"] == row["owner_user_id"] or admin_reach(user))
    ):
        raise HTTPException(
            status_code=409,
            detail={"error": "data_app_trashed", "message": "The app is in trash. Restore it first."},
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
        _refuse_if_trashed_data_app(resource_type, resource_id, user)
        raise HTTPException(status_code=404, detail="resource_not_found")
    if (
        owner != user["id"]
        and not _admin_shares_for_others(user, resource_type, resource_id, owner)
        and not _is_data_app_collaborator(resource_type, resource_id, user)
    ):
        raise HTTPException(status_code=404, detail="resource_not_found")


def _admin_shares_for_others(user: dict, resource_type: str, resource_id: str, owner_id: str | None) -> bool:
    from app.auth.elevation import admin_reach
    from app.auth.super_admin import owned_by_another_person

    from app.auth.super_admin import admin_blocked_from_resource

    if not is_user_admin(user["id"]) or not user_reaches_private_content(user["id"]):
        return False
    if admin_blocked_from_resource(user, resource_type, resource_id):
        return False
    if admin_reach(user):
        return True
    return not owned_by_another_person(owner_id, user["id"]) and _credential_reads(resource_type, resource_id, user)


def _reads_artifact(resource_id: str, user: dict) -> bool:
    from app.artifacts.access import effective_level
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(resource_id)
    return artifact is not None and effective_level(user, artifact) is not None


def _reads_collection(resource_id: str, user: dict) -> bool:
    from app.auth.access import can_user_access_collection

    return can_user_access_collection(user, resource_id)


def _reads_corpus_file(resource_id: str, user: dict) -> bool:
    from app.api.collections import _collection_or_grant_file_or_404, _require_sp_readable_file
    from src.repositories import corpus_files_repo

    row = corpus_files_repo().get(resource_id)
    if row is None:
        return False
    _collection_or_grant_file_or_404(row.get("corpus_id") or "", resource_id, user)
    _require_sp_readable_file(resource_id, user)
    return True


def _reads_agent(resource_id: str, user: dict) -> bool:
    from app.api.agents_admin import _load_agent

    _load_agent(resource_id, user, None, require_owner=False)
    return True


def _reads_data_app(resource_id: str, user: dict) -> bool:
    from app.auth.data_app_viewer import can_view_data_app
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(resource_id)
    return row is not None and can_view_data_app(user["id"], row)


def _reads_store_entity(resource_id: str, user: dict) -> bool:
    from app.api.store import _enforce_visibility
    from src.repositories import store_entities_repo

    entity = store_entities_repo().get(resource_id)
    if entity is None:
        return False
    _enforce_visibility(entity, user, None)
    return True


def _reads_design_system(resource_id: str, user: dict) -> bool:
    from src.repositories import design_systems_repo

    return design_systems_repo().get(resource_id) is not None


_SHARE_READERS: dict[str, Callable[[str, dict], bool]] = {
    "artifact": _reads_artifact,
    "collection": _reads_collection,
    "corpus_file": _reads_corpus_file,
    "agent": _reads_agent,
    "data_app": _reads_data_app,
    "store_entity": _reads_store_entity,
    "design_system": _reads_design_system,
}


def _credential_reads(resource_type: str, resource_id: str, user: dict) -> bool:
    reader = _SHARE_READERS.get(resource_type)
    if reader is None:
        return False
    try:
        return reader(resource_id, user)
    except HTTPException:
        return False


def _is_data_app_collaborator(resource_type: str, resource_id: str, user: dict) -> bool:
    if resource_type != "data_app":
        return False
    from app.auth.data_app_viewer import is_data_app_collaborator
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(resource_id)
    return row is not None and is_data_app_collaborator(user["id"], row)


@router.get("/groups", response_model=list[ShareTargetResponse])
async def list_share_targets(user: dict = Depends(get_current_user)):
    """Audiences the caller may share into — their own memberships, plus
    everyone (the ``"everyone"`` sentinel, flagged ``is_everyone``).

    Drives the Library's Share dialog. An admin sees every group.
    """
    admin = is_user_admin(user["id"])
    return [t.as_dict() for t in share_targets(user["id"], is_admin=admin)]


def _locked_groups(
    resource_type: str, resource_id: str, group_ids: set[str], user: dict
) -> list[dict[str, str]] | None:
    from app.auth.group_sources import group_labels
    from src.repositories import user_groups_repo

    is_admin = is_user_admin(user["id"])
    outside = group_ids - shareable_group_ids(user["id"], is_admin=is_admin)
    if not is_admin:
        outside |= group_ids & admin_added_group_ids(resource_type, resource_id)
    repo = user_groups_repo()
    out: list[dict[str, str]] = []
    for gid in sorted(outside):
        if gid == EVERYONE_TARGET_ID:
            out.append({"group_id": gid, "name": "Everyone"})
            continue
        row = repo.get(gid) or {}
        out.append({"group_id": gid, "name": group_labels.display_name(row) or row.get("name") or gid})
    return out


def _share_generation(resource_id: str) -> int:
    from src.repositories import artifacts_repo

    return int((artifacts_repo().get(resource_id) or {}).get("share_generation") or 0)


@router.get("/{resource_type}/{resource_id}", response_model=ShareStateResponse)
async def get_share_state(
    resource_type: str,
    resource_id: str,
    user: dict = Depends(get_current_user),
):
    """Current sharing state of one Library item."""
    _require_owned(resource_type, resource_id, user)
    generation = _share_generation(resource_id) if resource_type == "artifact" else None
    granted = current_share_group_ids(resource_type, resource_id)
    return {
        "resource_type": resource_type,
        "resource_id": resource_id,
        "visibility": visibility_for(resource_type, resource_id),
        "group_ids": sorted(granted),
        "audience": artifact_audience(resource_id) if resource_type == "artifact" else None,
        "pending_group_ids": sorted(pending_share_group_ids(resource_type, resource_id)),
        "levels": _share_levels(resource_type, resource_id),
        "users": await run_in_threadpool(_share_users, resource_id) if resource_type == "artifact" else None,
        "group_ends": _share_group_ends(resource_id) if resource_type == "artifact" else None,
        "share_generation": generation,
        "declined": unseen_declines(resource_type, resource_id) if approval_gated(resource_type, resource_id) else None,
        "locked_groups": _locked_groups(resource_type, resource_id, granted, user),
    }


@router.post("/{resource_type}/{resource_id}/declines/seen", response_model=DeclinesSeenResponse)
async def mark_share_declines_seen(
    resource_type: str,
    resource_id: str,
    payload: DeclinesSeenRequest | None = None,
    user: dict = Depends(get_current_user),
):
    """The owner dismisses a decline. With ``group_id`` only that group's decline
    is cleared (``everyone`` for the workspace); without it every decline up to
    ``until`` is. Declines otherwise stay until the owner asks again. The
    decision itself stays in the admin's history. ``acknowledged`` counts the declines this call cleared."""
    _require_owned(resource_type, resource_id, user)
    owner_id = resolve_owner(resource_type, resource_id)
    if owner_id != user["id"]:
        return {"acknowledged": 0}
    count = mark_declines_seen(
        resource_type,
        resource_id,
        owner_id=owner_id,
        until=payload.until if payload else None,
        group_id=payload.group_id if payload else None,
    )
    if count and resource_type == "agent":
        from app.services.agent_share_notify import sync_owner_declines

        sync_owner_declines(resource_id)
    elif count and approval_gated(resource_type, resource_id):
        from app.services.agent_share_notify import sync_template_declines

        sync_template_declines(resource_id)
    if count:
        log_safe(
            user_id=user["id"],
            action="share_request.acknowledged",
            resource=f"{resource_type}:{resource_id}",
            params={"count": count, **({"group_id": payload.group_id} if payload and payload.group_id else {})},
        )
    return {"acknowledged": count}


def _guard_data_app_broad_share(resource_id: str, group_ids: list[str], confirmed: bool, actor_id: str) -> dict | None:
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
    from src.data_apps.identity import data_identity_of
    from src.data_apps.packages import (
        broad_share_confirmation_detail,
        broad_share_risk,
        declared_package_ids_of,
        missing_package_grants,
        packages_with_row_policy,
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
    linked = row.get("repo_mode") == "linked"
    owner_risk = bool(newly_added_group_ids) and broad_share_risk(
        package_ids, data_identity_of(row), newly_added_group_ids
    )
    missing = missing_package_grants(package_ids, newly_added_group_ids)
    if confirmed:
        if owner_risk or missing:
            return {
                "group_ids": newly_added_group_ids,
                "data_package_ids": package_ids,
                "rls_package_ids": packages_with_row_policy(package_ids) if owner_risk else [],
                "missing_package_grants": sorted(missing),
            }
        return None
    if owner_risk:
        if linked:
            lead = f"This app declares data package(s) {', '.join(package_ids)} and is being shared broadly."
            tail = " Resend with confirm_broad_share=true to share anyway."
        else:
            lead = (
                "This app is shared broadly while still in 'owner' data identity: every "
                f"viewer will see the OWNER's own row-level slice of {', '.join(package_ids)}, "
                "not their own."
            )
            tail = " Resend with confirm_broad_share=true to share anyway, or switch to data_identity='viewer' first."
        raise HTTPException(
            status_code=409,
            detail=broad_share_confirmation_detail(package_ids, lead, tail, linked=linked),
        )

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


def _guard_service_app_share(resource_id: str, group_ids: list[str], confirmed: bool, user: dict) -> dict | None:
    from app.auth.access import is_admin_session
    from src.data_apps import service_sharing
    from src.data_apps.identity import service_account_of
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(resource_id)
    account_id = service_account_of(row) if row else None
    if row is None or account_id is None:
        return None
    added = service_sharing.newly_added_group_ids(group_ids, current_share_group_ids("data_app", resource_id))
    if not added:
        return None
    if not is_admin_session(user):
        raise HTTPException(status_code=403, detail=service_sharing.admin_only_detail(row))
    if not confirmed:
        raise HTTPException(status_code=409, detail=service_sharing.share_confirmation_detail(row, added))
    return {"group_ids": added, "service_account_id": account_id}


def _merged_share_audit(*pending: dict | None) -> dict | None:
    present = [part for part in pending if part]
    if not present:
        return None
    merged: dict = {}
    for part in present:
        merged.update(part)
    merged["group_ids"] = sorted({group_id for part in present for group_id in part["group_ids"]})
    return merged


def _audit_confirmed_data_app_broad_share(
    pending: dict | None, actor_id: str, resource_id: str, written_group_ids: list[str]
) -> None:
    if pending is None:
        return
    if not (set(pending["group_ids"]) & set(written_group_ids)):
        return
    log_safe(
        user_id=actor_id,
        action="data_app.broad_share_confirmed",
        resource=f"data_app:{resource_id}",
        params=pending,
    )


def _norm_group(group_id: str) -> str:
    from src.artifacts.audience import everyone_group_id

    return everyone_group_id() if group_id == EVERYONE_TARGET_ID else str(group_id)


def _stored_audience_groups(resource_id: str) -> set[str]:
    from src.repositories import artifacts_repo, resource_grants_repo

    stored = {
        _norm_group(row["group_id"])
        for row in resource_grants_repo().list_all(resource_type="artifact")
        if row.get("resource_id") == resource_id and row.get("group_id")
    }
    stored.update(_norm_group(r["group_id"]) for r in artifacts_repo().grants_for(resource_id) if r.get("group_id"))
    return stored


def _prospective_groups(
    stored: set[str], requested: list[str], shareable: set[str] | None, removed: set[str] | None
) -> list[str]:
    prospective = list(requested)
    if shareable is not None:
        kept = {_norm_group(g) for g in shareable} | {_norm_group(g) for g in requested}
        gone = {_norm_group(g) for g in removed or ()}
        prospective += sorted(g for g in stored if g not in kept and g not in gone)
    return prospective


def _approving(payload: SetSharesRequest, artifact: dict, share: _ArtifactShare) -> dict[str, datetime | None]:
    from app.api.admin_artifact_data_approvals import parse_approval_end
    from src.artifacts.data_approvals import require_needed, without_access
    from src.repositories import users_repo

    desired = share.user_grants or {}
    people: dict[str, datetime | None] = {}
    for entry in payload.approve_data or []:
        row = users_repo().get_by_email_ci(entry.email.strip()) if entry.email else None
        user_id = str(row["id"]) if row is not None else entry.user_id
        if not user_id or (entry.user_id and entry.user_id != user_id) or user_id not in desired:
            raise without_access([user_id] if user_id else [])
        if user_id in people:
            raise ArtifactError("duplicate_person", 422, "a person is named more than once in approve_data")
        people[user_id] = parse_approval_end(entry.ends_at)
    require_needed(artifact, list(people))
    return people


def _guard_artifact_audience(
    resource_id: str,
    group_ids: list[str] | None,
    user_grants: dict[str, str] | None = None,
    shareable: set[str] | None = None,
    removed: set[str] | None = None,
    *,
    approving: set[str] | frozenset[str] = frozenset(),
) -> None:
    """Refuse a share that would hand an artifact's ``shared``-mode backing
    account's authority to a group outside its audience (Task 4, spec §2.1).

    Only fires when the artifact's data actually runs under a service
    account — ``app.artifacts.access.audience_ok`` is ``True`` for every
    other ``data_mode`` by design. The requested groups are checked
    together with what the artifact's visibility already opens it to
    (``instance``/``everyone`` or ``public`` counts as the ``Everyone``
    group); the ``everyone`` sentinel is the ``Everyone`` group too, so it
    passes only for an account whose audience names ``Everyone``.

    ``group_ids`` / ``user_grants`` (``{user_id: level}``) follow the
    audience module's convention: ``None`` is the stored state (that side is
    untouched by this request), a value is the prospective end state. The
    refusal names the uncovered people (``uncovered_people``) so the dialog
    can say who.

    The rule (PR #2961 review) — only what a request WIDENS is judged:

    * A request that only NARROWS — removes groups or people, lowers a
      level, adds nothing and raises no person — is never refused. The
      account's audience may have narrowed after the stored sharing was
      written; that must never trap an owner who is trying to take access
      away.
    * A request that ADDS a group (one not among the stored grant groups,
      either layer) validates the full prospective audience, as a new
      group widens who the account's data reaches.
    * Otherwise, a request that adds or raises people validates only those
      people: each must be covered. A stored group or person the request
      leaves in place is pre-existing state it does not widen.

    A group's level (Commenter/Editor) does not change who reaches the
    artifact, so raising it on an already-shared group is not a widening.
    """
    from src.artifacts.audience import artifact_part, audience_covers, data_approvals_enabled, live_reach
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(resource_id)
    if artifact is None:
        return  # 404 already raised by `_require_owned` before this runs

    requested = [g for g in group_ids if g] if group_ids is not None else None
    if requested is not None:
        stored_groups = _stored_audience_groups(resource_id)
        if any(_norm_group(g) not in stored_groups for g in requested):
            user_ids = list(user_grants) if user_grants is not None else None
            prospective = _prospective_groups(stored_groups, requested, shareable, removed)
            reach = live_reach(artifact, prospective, user_ids)
            approvals = data_approvals_enabled()
            if approvals:
                reach = artifact_part(reach)
            if not audience_covers(artifact, **reach):
                from src.artifacts.audience import audience_gap

                _raise_audience_exceeded(audience_gap(artifact, **reach))
            if not approvals:
                return
    if user_grants is None:
        return
    stored = {g["user_id"]: HeldGrant(g["level"]) for g in artifacts_repo().user_grants_for(resource_id)}
    widened = [uid for uid, level in user_grants.items() if role_widens(stored.get(uid), level)]
    uncovered = _uncovered_people(artifact, [uid for uid in widened if uid not in approving]) if widened else []
    if uncovered:
        # Only the people this request adds or raises are judged, so only
        # they are named — a stored group it leaves alone is not the reason.
        _raise_audience_exceeded({"uncovered_groups": [], "uncovered_people": uncovered, "owner_uncovered": False})


def _raise_audience_exceeded(gap: dict[str, Any]) -> None:
    """``409 audience_exceeded`` naming who the account does not cover
    (``uncovered_groups`` / ``uncovered_people`` / ``owner_uncovered``) with
    the three ways out in ``hint`` (PR #2969 decision 1). The sharing PUT is
    owner-or-Admin only, so people are named."""
    from src.artifacts.audience import audience_exceeded

    exc = audience_exceeded("this share would reach people the artifact's live-data account may not serve", gap)
    raise HTTPException(status_code=exc.status, detail=exc.as_dict())


def _uncovered_people(artifact: dict, user_ids: list[str] | None) -> list[dict[str, Any]]:
    """``[{user_id, name}]`` for the direct grantees the backing account's
    audience does not cover — ids and display names only, never an email."""
    from src.artifacts.audience import people_without_data
    from src.repositories import users_repo

    ids = people_without_data(artifact, user_ids or [])
    if not ids:
        return []
    info = users_repo().get_info_by_ids(ids)
    return [{"user_id": uid, "name": (info.get(uid) or {}).get("name")} for uid in ids]


@contextmanager
def _artifact_reach_lock(resource_type: str, resource_id: str) -> Iterator[None]:
    """Hold the artifact's reach lock across an artifact share (tenth review).

    The audience rule couples this route to the data-settings / visibility
    writes in ``src.artifacts.service``: each validates against the other's
    stored state, so run concurrently both could pass and commit a
    combination neither accepts (an account's data reaching a group outside
    its audience). All of them take ``artifacts_repo().reach_lock``, and
    the validation below re-reads the artifact under it. Every other
    resource type is untouched.
    """
    if resource_type != "artifact":
        yield
        return
    from src.repositories import artifacts_repo

    with artifacts_repo().reach_lock(resource_id):
        yield


def _validate_and_write_shares(
    resource_type: str,
    resource_id: str,
    payload: SetSharesRequest,
    artifact_levels: dict[str, str] | None,
    user: dict,
    admin: bool,
    artifact_read_groups: list[str] | None = None,
) -> tuple[dict, GrantDiff | None]:
    """The validation + writes of ``put_share_state`` — for an artifact,
    run under :func:`_artifact_reach_lock`.

    Returns ``(write result, direct-grant diff)``. The diff is ``None``
    unless the request carried ``users``; the endpoint hands it to
    :func:`_after_share_commit` once everything has committed."""
    if resource_type == "artifact":
        return _validate_and_write_artifact_shares(
            resource_id, payload, artifact_levels, artifact_read_groups or [], user, admin
        )
    if resource_type == "agent" and payload.group_ids:
        from src.personal_agent.provisioning import is_personal_agent

        if is_personal_agent(resource_id):
            raise HTTPException(status_code=409, detail="personal_agent_not_shareable")
    try:
        result = set_shares(
            resource_type=resource_type,
            resource_id=resource_id,
            group_ids=payload.group_ids or [],
            actor_id=user["id"],
            is_admin=admin,
        )
    except ValueError as e:
        if str(e) == "agent_not_ready":
            raise HTTPException(status_code=409, detail="agent_not_ready") from e
        # Stable machine token: the caller asked for a group they may not
        # share into. 403 (not 404) — the item itself is theirs.
        raise HTTPException(status_code=403, detail=str(e)) from e
    return result, None


@dataclass
class _ArtifactShare:
    held: dict[str, HeldGrant] = field(default_factory=dict)
    named: list[_NamedPerson] = field(default_factory=list)
    user_grants: dict[str, str] | None = None
    ends: dict[tuple[str, str], datetime | None] = field(default_factory=dict)
    group_ids: list[str] | None = None
    levels: dict[str, str] | None = None
    audience_groups: list[str] | None = None
    shareable: set[str] | None = None
    removes: set[str] = field(default_factory=set)
    also_manage: set[str] = field(default_factory=set)
    plan: PeoplePlan | None = None
    approving: dict[str, datetime | None] = field(default_factory=dict)

    def people_ends(self) -> dict[str, datetime | None]:
        return {tid: end for (kind, tid), end in self.ends.items() if kind == USER}

    def checked_people(self) -> list[str]:
        if self.user_grants is None:
            return []
        return changed_people(self.held, self.user_grants, self.people_ends())

    def unknown_people(self) -> int:
        return sum(1 for n in self.named if n.user_id is None)

    def leave_out_uncovered(self, artifact: dict) -> None:
        from src.artifacts.audience import people_without_data

        if self.user_grants is None:
            return
        uncovered = set(people_without_data(artifact, self.user_grants)) - set(self.approving)
        self.plan = plan_people(self.held, self.user_grants, self.people_ends(), uncovered)
        self.user_grants = self.plan.grants
        self.ends = {
            **{key: end for key, end in self.ends.items() if key[0] != USER},
            **{(USER, uid): end for uid, end in self.plan.ends.items()},
        }


def _locked_artifact(resource_id: str, user: dict, admin: bool) -> tuple[dict, bool]:
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(resource_id)
    if artifact is None:
        raise HTTPException(status_code=404, detail="resource_not_found")
    if admin:
        admin = is_user_admin(user["id"])
    owner_id = artifact.get("owner_user_id")
    if owner_id != user["id"] and not (admin and _admin_shares_for_others(user, "artifact", resource_id, owner_id)):
        raise HTTPException(status_code=404, detail="resource_not_found")
    if artifact.get("status") == "trashed":
        raise HTTPException(status_code=409, detail="artifact_trashed")
    return artifact, admin


def _prepare_artifact_share(
    artifact: dict,
    payload: SetSharesRequest,
    artifact_levels: dict[str, str] | None,
    read_groups: list[str],
    user: dict,
    admin: bool,
    *,
    allow_unknown: bool = False,
) -> _ArtifactShare:
    from app.artifacts.access import at_least
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    resource_id = str(artifact["id"])
    owner_id = artifact.get("owner_user_id")
    held_people = {
        g["user_id"]: HeldGrant(g["level"], g["ends_at"], bool(g["ended"])) for g in repo.user_grants_for(resource_id)
    }
    people_named: list[_NamedPerson] = []
    user_ends: dict[str, datetime | None] = {}
    user_grants = (
        _resolve_share_users(
            payload.users,
            owner_id,
            {uid: grant.level for uid, grant in held_people.items()},
            user_ends,
            people_named,
            allow_unknown,
        )
        if payload.users is not None
        else None
    )
    end_instructions = _group_end_instructions(payload.group_ends_at)
    end_instructions.update({(USER, uid): end for uid, end in user_ends.items()})
    removes = {g for g in payload.remove_group_ids or [] if g}
    if removes & {*(payload.group_ids or []), *(artifact_levels or {}), *read_groups}:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "conflicting_group",
                "message": "a group cannot be both removed and kept in one request",
                "group_ids": sorted(removes & {*(payload.group_ids or []), *(artifact_levels or {}), *read_groups}),
            },
        )
    groups_touched = payload.group_ids is not None or artifact_levels is not None or bool(removes)
    group_ids: list[str] | None = None
    audience_groups: list[str] | None = None
    shareable: set[str] | None = None
    # Foreign groups — outside the caller's shareable set, already granted
    # here (an Admin's or a previous owner's share) — that this request
    # names. The owner may keep, lower or remove those (PR #2969 decision
    # 2: taking access away is never refused); ADDING one or RAISING its
    # role stays refused. A foreign group the request does not name is
    # preserved exactly as before.
    also_manage: set[str] = set()
    if groups_touched:
        shareable = shareable_group_ids(user["id"], is_admin=admin)
        stored_read = current_share_group_ids("artifact", resource_id)
        stored_levels = _artifact_levels(resource_id)
        stored_any = stored_read | set(stored_levels)
        # `group_ids` omitted means "leave read grants as they are" — for
        # EVERY stored group, foreign ones included. Narrowing this to
        # `stored_read & shareable` used to drop a foreign group's read grant
        # on any levels-only update that named it (e.g. lowering its role),
        # since the group was then absent from the new `group_ids` and
        # `set_shares` treats absence as removal — the group kept whatever
        # role it was given but lost read outright (review finding). Only
        # `remove_group_ids` may take a foreign group's read grant away.
        base = payload.group_ids if payload.group_ids is not None else sorted(stored_read - removes)
        group_ids = list(dict.fromkeys([*base, *read_groups]))
        named = {*group_ids, *(artifact_levels or {}), *removes}
        also_manage = (named & stored_any) - shareable
        if artifact_levels is None and (payload.group_ids is not None or removes):
            # `group_ids` alone is the desired end state for groups: a group
            # left out loses its Commenter/Editor level as well, or a
            # "removed" group kept Editor access through `artifact_grants`
            # (PR #2961 review). Kept groups keep their level; a level on a
            # foreign group the request does not name is left untouched by
            # `_apply_artifact_levels`, as before.
            kept = set(group_ids) if payload.group_ids is not None else set(stored_levels) - removes
            artifact_levels = {
                g: level for g, level in stored_levels.items() if g in kept and (g in shareable or g in also_manage)
            }
        # Validate EVERYTHING before the first write (ninth review). A
        # `contribute`/`manage` level alone gives read access
        # (`effective_level`), so the groups it names are part of both the
        # shareable-set check and the audience the backing account must
        # cover — not just `group_ids`.
        audience_groups = list(dict.fromkeys([*group_ids, *(artifact_levels or {})]))
        if {g for g in audience_groups if g} - shareable - stored_any:
            raise HTTPException(status_code=403, detail="group_not_shareable")
        for g in also_manage:
            wanted = (artifact_levels or {}).get(g) or ("read" if g in group_ids else None)
            held = stored_levels.get(g) or ("read" if g in stored_read else None)
            if wanted is not None and not at_least(held, wanted):
                raise HTTPException(status_code=403, detail="group_not_shareable")
    return _ArtifactShare(
        held=held_people,
        named=people_named,
        user_grants=user_grants,
        ends=end_instructions,
        group_ids=group_ids,
        levels=artifact_levels,
        audience_groups=audience_groups,
        shareable=shareable,
        removes=removes,
        also_manage=also_manage,
    )


def _raised_groups(
    read_after: set[str],
    levels_after: dict[str, str],
    read_before: set[str],
    levels_before: dict[str, str],
    inactive: set[tuple[str, str]],
) -> set[str]:
    rank = {"read": 1, "contribute": 2, "manage": 3}

    def held(read: set[str], levels: dict[str, str], group_id: str) -> int:
        return max(rank.get(levels.get(group_id, ""), 0), 1 if group_id in read else 0)

    return {
        g
        for g in (read_after - {EVERYONE_TARGET_ID}) | set(levels_after)
        if (GROUP, g) not in inactive and held(read_after, levels_after, g) > held(read_before, levels_before, g)
    }


def _share_outcomes(
    artifact: dict, share: _ArtifactShare, user: dict, admin: bool
) -> tuple[list[dict], list[dict], bool]:
    from app.artifacts.access import access_end_rows
    from src.artifacts.audience import (
        artifact_part,
        audience_covers,
        data_approvals_enabled,
        data_blockers,
        everyone_group_id,
        live_reach,
        people_without_data,
    )
    from src.artifacts.data_approvals import approved_people
    from src.repositories import artifact_access_ends_repo, artifacts_repo, users_repo

    resource_id = str(artifact["id"])
    everyone = everyone_group_id()
    stored = _stored_audience_groups(resource_id)
    groups = stored
    if share.audience_groups is not None:
        groups = {
            _norm_group(g)
            for g in _prospective_groups(
                stored, [g for g in share.audience_groups if g], share.shareable, share.removes
            )
        }
    levels = {uid: grant.level for uid, grant in share.held.items()}
    if share.user_grants is not None:
        levels = share.user_grants
    with artifacts_repo().engine.connect() as conn:
        now = artifact_access_ends_repo().db_now(conn)
    rows = {(r["target_kind"], r["target_id"]): r for r in access_end_rows(resource_id)}
    presence = Presence(
        public=artifact.get("visibility") == "public",
        everyone=everyone in groups or artifact.get("instance_audience") == "everyone",
        groups=groups - {everyone},
        users=set(levels),
    )
    try:
        ends = plan_ends(rows, share.ends, presence, now)
    except ArtifactError as exc:
        raise _end_http(exc) from exc
    reach = live_reach(artifact, sorted(groups), sorted(levels), inactive=ends.inactive)
    blockers = data_blockers(artifact, reach)

    widened = {g for g in groups if g not in stored}
    extended = {EVERYONE_TARGET_ID if kind == EVERYONE else tid for kind, tid in ends.widened if kind != USER}
    if share.ends or rows:
        read_before = current_share_group_ids("artifact", resource_id)
        levels_before = _artifact_levels(resource_id)
        extended |= _raised_groups(
            set(share.group_ids or ()), share.levels or {}, read_before, levels_before, ends.inactive
        )
    if extended and extended - shareable_group_ids(user["id"], is_admin=admin):
        raise HTTPException(status_code=403, detail="group_not_shareable")
    judged = artifact_part(reach) if data_approvals_enabled() else reach
    refused = bool(widened or extended) and not audience_covers(artifact, **judged)

    uncovered = set(people_without_data(artifact, levels)) - set(share.approving)
    allowed: dict[str, tuple[str | None, datetime | None]] = {}
    if data_approvals_enabled():
        for uid, row in approved_people(artifact).items():
            allowed[uid] = (row["decided_by_name"] or row["decided_by_email"] or "a former admin", row["ends_at"])
    for uid, until in share.approving.items():
        allowed[uid] = (user.get("name") or user.get("email"), until)
    plans = {p.user_id: p for p in share.plan.people} if share.plan is not None else {}
    uncovered |= {p.user_id for p in plans.values() if p.disposition == "skip"}
    people: list[dict] = []
    if share.plan is None:
        emails = {g["user_id"]: g["email"] for g in artifacts_repo().user_grants_for(resource_id)}
        entries = [_NamedPerson(emails.get(uid) or "", uid, level) for uid, level in levels.items()]
    else:
        entries = share.named
    owner_id = str(artifact.get("owner_user_id") or "")
    accounts = users_repo().get_info_by_ids([e.user_id for e in entries if e.user_id])
    for entry in entries:
        out: dict[str, Any] = {
            "email": entry.email or None,
            "user_id": entry.user_id,
            "requested_level": entry.level,
            "disposition": "unchanged",
        }
        if entry.user_id is None:
            out.update(disposition="skip", data="not_possible", reason=UNKNOWN_USER)
        elif entry.user_id == owner_id:
            covered = not any(b["kind"] == "owner" for b in blockers)
            data, reason = data_outcome(artifact, covered=covered, blockers=blockers)
            out.update(data=data, reason=reason or OWNER)
        else:
            person = plans.get(entry.user_id)
            data, reason = data_outcome(
                artifact,
                covered=entry.user_id not in uncovered,
                blockers=blockers,
                ended=(USER, entry.user_id) in ends.inactive,
                active=bool(accounts.get(entry.user_id, {}).get("active")),
            )
            out.update(data=data, reason=reason, effective_level=levels.get(entry.user_id))
            out["approved_by"], out["approved_until"] = allowed.get(entry.user_id, (None, None))
            if person is not None:
                out.update(disposition=person.disposition, requested_level=person.requested_level)
        people.append(out)
    return people, blockers, refused


def _prepare_data_approvals(
    payload: SetSharesRequest, artifact: dict, share: _ArtifactShare, user: dict, admin: bool
) -> DataTables:
    from app.auth.elevation import elevation_paused
    from src.artifacts.data_approvals import expected_tables
    from src.repositories import artifact_data_approvals_repo

    if not admin or elevation_paused(user["id"]):
        raise HTTPException(status_code=403, detail="Admin access required")
    artifact_data_approvals_repo()
    try:
        with without_request_memo():
            if not payload.expected_tables:
                raise ArtifactError("expected_tables_required", 422, "approve_data needs expected_tables")
            found = expected_tables(artifact, payload.expected_tables)
            share.approving = _approving(payload, artifact, share)
    except ArtifactError as exc:
        raise _end_http(exc) from exc
    return found


def _validate_and_write_artifact_shares(
    resource_id: str,
    payload: SetSharesRequest,
    artifact_levels: dict[str, str] | None,
    read_groups: list[str],
    user: dict,
    admin: bool,
) -> tuple[dict, GrantDiff | None]:
    """The artifact branch: authorise, validate everything, then write every
    grant layer in ONE transaction (spec §1 API).

    Runs under the reach lock, so ownership is authorised here against the
    row as it is now — a transfer that committed while this request waited
    for the lock is seen, and a former owner cannot write grants (the
    pre-lock ``_require_owned`` is only an early answer).

    ``group_ids`` omitted (``None``) with no ``levels`` leaves group sharing
    untouched; omitted WITH ``levels`` keeps the current groups the caller
    may share into and applies the levels on top. ``users`` omitted leaves
    the direct grants untouched. ``remove_group_ids`` removes the named
    groups on both layers, a foreign group (outside the caller's
    shareable set) included.
    """
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    artifact, admin = _locked_artifact(resource_id, user, admin)
    expected = payload.expected_share_generation
    if expected is not None and int(artifact.get("share_generation") or 0) != expected:
        raise HTTPException(status_code=409, detail="share_changed_since")

    share = _prepare_artifact_share(artifact, payload, artifact_levels, read_groups, user, admin)
    outcomes: tuple[list[dict], list[dict], bool] | None = None
    found = None
    if payload.approve_data:
        found = _prepare_data_approvals(payload, artifact, share, user, admin)
    if payload.skip_uncovered:
        with without_request_memo():
            share.leave_out_uncovered(artifact)
    user_grants, end_instructions = share.user_grants, share.ends
    group_ids, artifact_levels = share.group_ids, share.levels
    shareable, also_manage = share.shareable, share.also_manage
    _guard_artifact_audience(
        resource_id, share.audience_groups, user_grants, shareable, share.removes, approving=set(share.approving)
    )
    if payload.skip_uncovered:
        with without_request_memo():
            outcomes = _share_outcomes(artifact, share, user, admin)

    result: dict | None = None
    diff: GrantDiff | None = None
    # Read under the reach lock, so the before/after comparison below sees
    # only this request's write: whether the PUT changed a group's level.
    levels_before = _artifact_levels(resource_id) if artifact_levels is not None else None
    from app.artifacts.access import access_end_rows

    manages_ends = bool(end_instructions) or bool(access_end_rows(resource_id))
    read_after: set[str] = set()
    levels_after: dict[str, str] = {}
    users_after: set[str] = set()
    end_outcome = EndsOutcome()
    approved: list[dict[str, Any]] = []
    read_before: set[str] = set()
    levels_before_ends: dict[str, str] = {}
    if manages_ends:
        read_after = set(current_share_group_ids("artifact", resource_id))
        levels_after = dict(_artifact_levels(resource_id))
        users_after = {g["user_id"] for g in repo.user_grants_for(resource_id)}
        read_before, levels_before_ends = set(read_after), dict(levels_after)
    try:
        # One transaction: the group read grants, the group levels, the
        # direct grants and the share-generation bump commit or roll back
        # together, so a failure part-way can never leave half a share.
        with repo.engine.begin() as conn:
            if group_ids is not None:
                result = set_shares(
                    resource_type="artifact",
                    resource_id=resource_id,
                    group_ids=group_ids,
                    actor_id=user["id"],
                    is_admin=admin,
                    conn=conn,
                    also_manage=also_manage,
                )
                read_after = set(result["group_ids"])
            if artifact_levels is not None:
                levels_after = _apply_artifact_levels(
                    resource_id,
                    artifact_levels,
                    actor_id=user["id"],
                    is_admin=admin,
                    conn=conn,
                    also_manage=also_manage,
                )
            if user_grants is not None:
                diff = repo.replace_user_grants(conn, resource_id, user_grants, actor_id=user["id"])
                share_events, agent_notices = record_share_events(conn, resource_id, diff, user)
                diff = replace(diff, share_events=share_events, agent_notices=agent_notices)
                follow_recipients(conn, resource_id, diff, user)
                users_after = set(user_grants)
            if manages_ends:
                end_outcome = _write_access_ends(
                    conn,
                    artifact,
                    end_instructions,
                    actor_id=user["id"],
                    is_admin=admin,
                    shareable=shareable,
                    read_after=read_after,
                    levels_after=levels_after,
                    users_after=users_after,
                    read_before=read_before,
                    levels_before=levels_before_ends,
                    approving=set(share.approving),
                )
            if found is not None:
                approved = grant_in(conn, artifact, share.approving, found, decided_by=str(user["id"]))
            unchanged = (
                payload.skip_uncovered
                and not (result and (result["added"] or result["removed"]))
                and (levels_before is None or levels_after == levels_before)
                and not end_outcome.changes
                and not (diff and (diff.added or diff.raised or diff.lowered or diff.removed))
            )
            generation = int(artifact.get("share_generation") or 0)
            if not unchanged:
                generation = repo.bump_share_generation(conn, resource_id)
    except ValueError as e:
        # Stable machine token: a group the caller may not share into, or an
        # out-of-vocabulary level. 403 (not 404) — the item itself is theirs.
        raise HTTPException(status_code=403, detail=str(e)) from e
    except ArtifactError as e:
        raise _end_http(e) from e
    enqueue_sequencer()
    # Re-read after commit: `set_shares` could only report what it computed
    # inside the transaction.
    committed = {
        "visibility": visibility_for("artifact", resource_id),
        "group_ids": sorted(current_share_group_ids("artifact", resource_id)),
    }
    if result is None:
        result = {"added": [], "removed": [], "pending_group_ids": [], "queued_group_ids": []}
    committed["levels_changed"] = levels_before is not None and _artifact_levels(resource_id) != levels_before
    saved = {**result, **committed, "end_changes": end_outcome.audit(), "approved": approved}
    if outcomes is not None:
        people, blockers, _refused = outcomes
        skipped = [p for p in people if p["disposition"] == "skip"]
        saved["partial"] = {
            "outcomes": people,
            "blockers": blockers,
            "not_added": [p["user_id"] for p in skipped if not p.get("effective_level")],
            "share_generation": generation,
        }
        saved["checked"] = sorted(p["user_id"] for p in people if p["user_id"] and p["disposition"] != "unchanged")
        saved["skipped"] = [{"user_id": p["user_id"], "reason": p["reason"]} for p in skipped]
    return saved, diff


def _write_access_ends(
    conn: Connection,
    artifact: dict,
    instructions: dict[tuple[str, str], datetime | None],
    *,
    actor_id: str,
    is_admin: bool,
    shareable: set[str] | None,
    read_after: set[str],
    levels_after: dict[str, str],
    users_after: set[str],
    read_before: set[str],
    levels_before: dict[str, str],
    approving: set[str],
) -> EndsOutcome:
    from src.artifacts.audience import (
        artifact_part,
        audience_covers,
        audience_gap,
        data_approvals_enabled,
        everyone_group_id,
        live_reach,
    )

    artifact_id = str(artifact["id"])
    presence = Presence(
        public=artifact.get("visibility") == "public",
        everyone=EVERYONE_TARGET_ID in read_after or artifact.get("instance_audience") == "everyone",
        groups=(read_after - {EVERYONE_TARGET_ID}) | set(levels_after),
        users=set(users_after),
    )
    try:
        outcome = apply_ends(conn, artifact_id, instructions, presence, actor_id=actor_id)
    except ArtifactError as exc:
        raise _end_http(exc) from exc
    widened_groups = {EVERYONE_TARGET_ID if kind == EVERYONE else tid for kind, tid in outcome.widened if kind != USER}
    widened_users = sorted(tid for kind, tid in outcome.widened if kind == USER)
    widened_groups |= _raised_groups(read_after, levels_after, read_before, levels_before, outcome.inactive)
    if not (widened_groups or widened_users):
        return outcome
    if widened_groups - (shareable if shareable is not None else shareable_group_ids(actor_id, is_admin=is_admin)):
        raise HTTPException(status_code=403, detail="group_not_shareable")
    inactive_groups = {
        EVERYONE_TARGET_ID if kind == EVERYONE else tid for kind, tid in outcome.inactive if kind != USER
    }
    inactive_users = {tid for kind, tid in outcome.inactive if kind == USER}
    if widened_groups:
        prospective = [
            everyone_group_id() if g == EVERYONE_TARGET_ID else g
            for g in sorted((read_after | set(levels_after)) - inactive_groups)
        ]
        user_ids = sorted(users_after - inactive_users)
        reach = live_reach(artifact, prospective, user_ids, inactive=outcome.inactive)
        approvals = data_approvals_enabled()
        if approvals:
            reach = artifact_part(reach)
        if not audience_covers(artifact, **reach):
            _raise_audience_exceeded(audience_gap(artifact, **reach))
        if not approvals:
            return outcome
    uncovered = _uncovered_people(artifact, [uid for uid in widened_users if uid not in approving])
    if uncovered:
        _raise_audience_exceeded({"uncovered_groups": [], "uncovered_people": uncovered, "owner_uncovered": False})
    return outcome


def add_artifact_user_grant(
    artifact_id: str,
    user_id: str,
    level: str,
    *,
    actor: dict,
    in_transaction: Callable[[Connection], None] | None = None,
    should_grant: Callable[[dict], bool] | None = None,
    on_skip: Callable[[Connection], None] | None = None,
    reopen_ended: bool = False,
) -> GrantDiff:
    from app.artifacts.access import at_least
    from src.artifacts.audience import people_not_covered
    from src.repositories import artifact_access_ends_repo, artifacts_repo

    repo = artifacts_repo()
    with repo.reach_lock(artifact_id):
        artifact = repo.get(artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="resource_not_found")
        if str(artifact.get("owner_user_id")) != str(actor["id"]) and not _admin_shares_for_others(
            actor, "artifact", artifact_id, artifact.get("owner_user_id")
        ):
            raise HTTPException(status_code=404, detail="resource_not_found")
        if artifact.get("status") == "trashed":
            raise HTTPException(status_code=409, detail="artifact_trashed")
        if should_grant is not None and not should_grant(artifact):
            with repo.engine.begin() as conn:
                if on_skip is not None:
                    on_skip(conn)
            return GrantDiff()
        rows = repo.user_grants_for(artifact_id)
        stored = {g["user_id"]: g["level"] for g in rows}
        ended = reopen_ended and any(g["user_id"] == user_id and g["ended"] for g in rows)
        grants = dict(stored)
        if ended or user_id not in stored or not at_least(stored[user_id], level):
            grants[user_id] = level
        with without_request_memo():
            if ended and people_not_covered(artifact, [user_id]):
                _raise_audience_exceeded(
                    {
                        "uncovered_groups": [],
                        "uncovered_people": _uncovered_people(artifact, [user_id]),
                        "owner_uncovered": False,
                    }
                )
            _guard_artifact_audience(artifact_id, None, grants)
        with repo.engine.begin() as conn:
            if ended:
                kept = {uid: held for uid, held in stored.items() if uid != user_id}
                repo.replace_user_grants(conn, artifact_id, kept, actor_id=actor["id"])
                artifact_access_ends_repo().record_ended_in(conn, artifact_id, USER, user_id)
                artifact_access_ends_repo().delete_in(conn, artifact_id, USER, user_id)
            diff = repo.replace_user_grants(conn, artifact_id, grants, actor_id=actor["id"])
            share_events, agent_notices = record_share_events(conn, artifact_id, diff, actor)
            diff = replace(diff, share_events=share_events, agent_notices=agent_notices)
            follow_recipients(conn, artifact_id, diff, actor)
            repo.bump_share_generation(conn, artifact_id)
            if in_transaction is not None:
                in_transaction(conn)
    enqueue_sequencer()
    return diff


def _share_changed(result: dict, diff: GrantDiff | None) -> bool:
    """Did a committed artifact PUT change anything: a group granted or
    revoked, a group level changed, or a direct grant added, removed,
    raised or lowered. A re-sent identical PUT changes nothing."""
    if result.get("added") or result.get("removed") or result.get("levels_changed") or result.get("end_changes"):
        return True
    return diff is not None and bool(diff.added or diff.raised or diff.lowered or diff.removed)


def _emit_share_telemetry(
    resource_id: str, result: dict, users: list[dict] | None, diff: GrantDiff | None, sharer: dict
) -> None:
    """One ``agnes.artifact.sharing`` usage event for a committed artifact
    share (spec 2026-09-26 §2): counts only, plus — with identity on — the
    emails of the people this request added. Only when the PUT actually
    changed the sharing (:func:`_share_changed`); an idempotent re-send is
    not sharing activity. Never raises."""
    try:
        if not _share_changed(result, diff):
            return
        from src.artifacts import usage_telemetry

        attributes: dict = {
            "agnes.sharing.groups_count": len(result.get("group_ids") or []),
            "agnes.sharing.people_count": len(users or []),
        }
        # Emails only for a person sharing as themself — an agent or
        # shared-session credential never carries identity.
        if diff is not None and diff.added and usage_telemetry.identity_enabled() and usage_telemetry.is_human(sharer):
            attributes["agnes.sharing.added_user_emails"] = usage_telemetry.added_user_emails(
                [uid for uid, _level in diff.added]
            )
        usage_telemetry.emit(usage_telemetry.EVENT_SHARING, resource_id, actor=sharer, attributes=attributes)
    except Exception:
        logger.warning("sharing: usage telemetry failed for %s", resource_id, exc_info=True)


def _record_share_event(
    resource_id: str,
    payload: SetSharesRequest,
    result: dict,
    users: list[dict] | None,
    diff: GrantDiff | None,
    sharer: dict,
) -> None:
    groups_count = len(result.get("group_ids") or [])
    people_count = len(users or [])
    if not (groups_count or people_count) or not _share_changed(result, diff) or not product_events.enabled():
        return
    from src.repositories import artifacts_repo

    generation = (artifacts_repo().get(resource_id) or {}).get("share_generation")
    product_events.record(
        "artifact.shared",
        actor=sharer,
        object_id=resource_id,
        source_ref=("artifact_share", f"{resource_id}:{generation}"),
        attrs={
            "share_kind": "groups" if payload.group_ids or payload.levels else "people",
            "groups_count": groups_count,
            "people_count": people_count,
        },
    )


def _reconcile_access_request_notices(artifact_id: str) -> None:
    from src.artifacts.access_requests import reconcile_open_notices

    reconcile_open_notices(artifact_id=artifact_id)


def _notify_data_approved(resource_id: str, user_ids: list[str], decider: dict) -> None:
    from src.artifacts.data_approvals import notify_granted
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(resource_id)
    if artifact is not None:
        notify_granted(artifact, user_ids, decider)


def _after_share_commit(resource_id: str, diff: GrantDiff | None, sharer: dict, background: BackgroundTasks) -> None:
    """Post-commit hook for an artifact share: the ONE place that acts on
    the committed direct-grant diff (telling a person they were given access,
    spec §1 "Telling the person"). Called only after the transaction
    committed, never for a refused or rolled-back request.

    A no-op unless the diff actually added or raised someone — a removal or
    a lowered level sends nothing (spec §1). The send itself runs off the
    request path via FastAPI's ``BackgroundTasks``, after the response is
    on its way, so an SMTP relay or a bot outage can never add latency to
    the PUT. ``notify_new_grantees`` already never raises on its own, but
    the scheduled call is wrapped in its own try/except too — Starlette
    re-raises an unhandled background-task exception into the same ASGI
    call the test client awaits, so without this a send failure (or any
    other bug in the notifier) would surface as a failed PUT even though
    the share itself already committed.
    """
    try:
        if diff is None or not (diff.added or diff.raised):
            return
        from src.repositories import artifacts_repo

        artifact = artifacts_repo().get(resource_id)
        if artifact is None:
            return

        def _notify() -> None:
            try:
                notify_new_grantees(artifact, diff, sharer=sharer)
            except Exception:
                logger.warning("sharing: new-grantee notification failed for %s", resource_id, exc_info=True)

        background.add_task(_notify)
    except Exception:
        logger.warning("sharing: could not schedule the new-grantee notification for %s", resource_id, exc_info=True)


@contextmanager
def _data_app_audience_lock(
    resource_type: str, resource_id: str, payload: SetSharesRequest, user: dict
) -> Iterator[None]:
    if resource_type != "data_app":
        yield
        return
    from app.api.data_apps import audience_lease

    with audience_lease(resource_id):
        _guard_service_app_share(resource_id, payload.group_ids or [], payload.confirm_broad_share, user)
        yield


def _locked_validate_and_write_shares(
    resource_type: str,
    resource_id: str,
    payload: SetSharesRequest,
    artifact_levels: dict[str, str] | None,
    user: dict,
    admin: bool,
    artifact_read_groups: list[str] | None = None,
) -> tuple[dict, GrantDiff | None]:
    with (
        _artifact_reach_lock(resource_type, resource_id),
        _data_app_audience_lock(resource_type, resource_id, payload, user),
    ):
        return _validate_and_write_shares(
            resource_type, resource_id, payload, artifact_levels, user, admin, artifact_read_groups
        )


def _require_data_approver(request: Request, user: dict) -> None:
    from app.api.admin_artifact_data_approvals import require_data_approver
    from app.auth.access import require_admin

    require_data_approver(request, require_admin(user, None))


def _widens_to_everyone(resource_type: str, resource_id: str, payload: SetSharesRequest) -> bool:
    from src.grant_scopes import carrier_group_id

    wanted = {*(payload.group_ids or []), *(payload.levels or {})}
    if wanted & ({EVERYONE_TARGET_ID, carrier_group_id()} - {None}) and EVERYONE_TARGET_ID not in (
        current_share_group_ids(resource_type, resource_id)
    ):
        return True
    return _names_everyone_end(resource_type, payload)


def _names_everyone_end(resource_type: str, payload: SetSharesRequest) -> bool:
    if resource_type != "artifact" or not payload.group_ends_at:
        return False
    from src.grant_scopes import carrier_group_id

    names = {EVERYONE_TARGET_ID, carrier_group_id()} - {None}
    return any((k or "").strip() in names for k in payload.group_ends_at)


@router.put("/{resource_type}/{resource_id}", response_model=ShareStateResponse)
async def put_share_state(
    resource_type: str,
    resource_id: str,
    payload: SetSharesRequest,
    response: Response,
    background: BackgroundTasks,
    request: Request,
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
    Adding a group to a Service app is for an admin only, and needs the same
    confirmation — see ``_guard_service_app_share``.
    """
    _require_owned(resource_type, resource_id, user)
    if resource_type != "artifact" and payload.users:
        raise HTTPException(status_code=422, detail="users_not_supported_for_resource_type")
    if resource_type != "artifact" and payload.group_ends_at:
        raise HTTPException(status_code=422, detail="access_ends_not_supported_for_resource_type")
    if payload.approve_data:
        if resource_type != "artifact":
            raise HTTPException(status_code=422, detail="approve_data_not_supported_for_resource_type")
        await run_in_threadpool(_require_data_approver, request, user)
    admin = is_user_admin(user["id"])
    if resource_type != "artifact" and payload.group_ids is None:
        # Only an artifact reads an omitted `group_ids` as "untouched";
        # every other type keeps its old meaning — empty, i.e. private.
        payload.group_ids = []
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
        service_app_pending = _guard_service_app_share(
            resource_id, payload.group_ids, payload.confirm_broad_share, user
        )
        pending_broad_share_audit = _merged_share_audit(
            _guard_data_app_broad_share(resource_id, payload.group_ids, payload.confirm_broad_share, user["id"]),
            service_app_pending,
        )
    else:
        pending_broad_share_audit = None
    artifact_levels: dict[str, str] | None = None
    read_groups: list[str] = []
    if resource_type == "artifact" and payload.levels is not None:
        artifact_levels, read_groups = _normalize_artifact_levels(payload.levels)
    collection_levels_wanted: dict[str, str] | None = None
    if resource_type == "collection" and payload.levels is not None:
        collection_levels_wanted = _normalize_collection_levels(payload.levels)
        payload.group_ids = list(dict.fromkeys([*(payload.group_ids or []), *collection_levels_wanted]))
    # Off the event loop: for an artifact this may wait on another
    # process's reach lock, and a lock wait must not stall every request.
    if await run_in_threadpool(_widens_to_everyone, resource_type, resource_id, payload):
        await run_in_threadpool(
            require_person_ok, request, user, what=SHARE_WITH_EVERYONE, resource=f"{resource_type}:{resource_id}"
        )
    result, diff = await run_in_threadpool(
        _locked_validate_and_write_shares,
        resource_type,
        resource_id,
        payload,
        artifact_levels,
        user,
        admin,
        read_groups,
    )
    if collection_levels_wanted is not None:
        try:
            await run_in_threadpool(
                lambda: set_collection_levels(
                    resource_id=resource_id, levels=collection_levels_wanted, actor_id=user["id"], is_admin=admin
                )
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail={"error": str(e)}) from e
    _audit_confirmed_data_app_broad_share(
        pending_broad_share_audit, user["id"], resource_id, result.get("group_ids") or []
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
    partial = result.get("partial")
    committed = partial is None or _share_changed(result, diff)
    if committed and result["visibility"] != "private":
        mark_journey(user.get("id"), catalog_discovered=True)
        # A store entity uploaded as Private defers its guardrail review,
        # because review decides who OTHER than the owner may reach a bundle.
        # "These groups" reaches this route as exactly that: a private row
        # plus grants. This is the instant it stops being owner-only, and the
        # only place in the app where that transition happens — so the
        # deferred review is released here, before anybody in those groups can
        # install it. No-op for every other resource type and for an entity
        # that was never deferred (Devin Review on #2434).
        if resource_type == "store_entity" and (not approval_gated(resource_type, resource_id) or result["added"]):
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
    if resource_type == "agent":
        from app.services.agent_share_notify import sync_owner_declines

        sync_owner_declines(resource_id)
    elif approval_gated(resource_type, resource_id):
        from app.services.agent_share_notify import sync_template_declines

        sync_template_declines(resource_id)
    levels = _share_levels(resource_type, resource_id)
    users = await run_in_threadpool(_share_users, resource_id) if resource_type == "artifact" else None
    if collection_levels_wanted is not None:
        log_safe(
            user_id=user.get("id"),
            action="sharing.state_update",
            resource=f"collection:{resource_id}",
            params={"group_ids": result["group_ids"], "removed": result["removed"], "levels": levels},
        )
    if resource_type == "artifact":
        # Says more than the fallback middleware's generic
        # "sharing.state_update" can (the level map and the people, not just
        # group ids), so this handler writes its own row and the middleware
        # stays silent for this request (per-request write counter, see
        # audit.md). People are recorded by id only — never an email.
        log_safe(
            user_id=user.get("id"),
            action="artifact.share.left_out" if result.get("skipped") and not committed else "artifact.share.update",
            resource=f"artifact:{resource_id}",
            params={
                "group_ids": result["group_ids"],
                "removed": result["removed"],
                "levels": levels,
                "user_ids": sorted(u["user_id"] for u in users or []),
                "removed_user_ids": sorted(uid for uid, _level in (diff.removed if diff else [])),
                **({"end_changes": result["end_changes"]} if result.get("end_changes") else {}),
                **(
                    {"skipped": result["skipped"], "checked_user_ids": result["checked"]}
                    if result.get("skipped")
                    else {}
                ),
            },
        )
        _record_share_event(resource_id, payload, result, users, diff, user)
        if committed:
            _reconcile_access_request_notices(resource_id)
        _after_share_commit(resource_id, diff, user, background)
        _emit_share_telemetry(resource_id, result, users, diff, user)
        created = [a["user_id"] for a in result.get("approved") or [] if a["created"]]
        if created:
            background.add_task(_notify_data_approved, resource_id, created, user)
    return {
        "resource_type": resource_type,
        "resource_id": resource_id,
        "visibility": result["visibility"],
        "group_ids": result["group_ids"],
        "audience": artifact_audience(resource_id) if resource_type == "artifact" else None,
        "pending_group_ids": result["pending_group_ids"],
        "levels": levels,
        "users": users,
        "group_ends": _share_group_ends(resource_id) if resource_type == "artifact" else None,
        "approved_data": sorted(a["user_id"] for a in result.get("approved") or []) or None,
        **(partial or {}),
    }


OUTCOME_CHECKS_PER_MINUTE = 30
OUTCOME_PEOPLE_PER_MINUTE = 500
OUTCOME_PEOPLE_PER_CHECK = 200


def _outcome_window() -> int:
    return int(datetime.now(UTC).timestamp() // 60)


def _spend_outcome_budget(bucket: str, user_id: str, amount: int, limit: int, message: str) -> None:
    from app.coordination.factory import coordination

    try:
        used = coordination().incr(f"{bucket}:{user_id}:{_outcome_window()}", amount=amount, ttl_s=120)
    except Exception as exc:
        logger.warning("sharing: the outcome check budget could not be read", exc_info=True)
        raise HTTPException(
            status_code=503,
            detail={
                "error": "sharing_check_unavailable",
                "message": "Who would get the live data cannot be checked right now. Try again shortly.",
            },
        ) from exc
    if used > limit:
        raise HTTPException(status_code=429, detail={"error": "rate_limited", "message": message})


def _charge_outcome_call(user_id: str) -> None:
    _spend_outcome_budget(
        "artifact_share_outcome",
        user_id,
        1,
        OUTCOME_CHECKS_PER_MINUTE,
        f"At most {OUTCOME_CHECKS_PER_MINUTE} sharing checks a minute. Try again shortly.",
    )


def _charge_outcome_people(user_id: str, people: int) -> None:
    _spend_outcome_budget(
        "artifact_share_outcome_people",
        user_id,
        people,
        OUTCOME_PEOPLE_PER_MINUTE,
        f"At most {OUTCOME_PEOPLE_PER_MINUTE} people can be checked a minute. Try again shortly.",
    )


def _outcome_error(exc: HTTPException) -> str:
    detail = exc.detail
    return str(detail.get("error")) if isinstance(detail, dict) else str(detail)


@router.post("/artifact/{artifact_id}/outcome", response_model=ShareOutcomeResponse)
def check_artifact_share_outcome(
    artifact_id: str,
    payload: ShareOutcomeRequest,
    user: dict = Depends(get_current_user),
):
    """Who would get the artifact's live data if this sharing were saved; nothing is written.

    Owner or admin, like the save itself (`404` for anyone else, before any
    email is looked up). The body is the same desired state as `PUT
    /api/sharing/artifact/{id}`; at most 200 people in it may gain access
    (`422 too_many_people`; people who stay as they are do not count). The
    answer is for `skip_uncovered` and is advisory: the save checks everything
    again. It covers the saved link settings and the artifact's saved
    live-data account, and never names a person's groups or the groups the
    account may serve. `429` past 30 checks or 500 checked people a minute per
    person, across artifacts; `503 sharing_check_unavailable` when that limit
    cannot be read.
    """
    return share_outcome(artifact_id, payload, user)


def share_outcome(
    artifact_id: str, payload: ShareOutcomeRequest, user: dict, *, metered: bool = True
) -> dict[str, Any]:
    _require_owned("artifact", artifact_id, user)
    checked: list[str] = []

    def record(params: dict[str, Any], result: str) -> None:
        log_safe(
            user_id=user.get("id"),
            action="artifact.share.outcome_check",
            resource=f"artifact:{artifact_id}",
            params={"user_ids": sorted(checked), **params},
            result=result,
        )

    try:
        if metered:
            _charge_outcome_call(str(user["id"]))
        answer = _share_outcome(artifact_id, payload, user, checked, metered)
    except HTTPException as exc:
        record({"error": _outcome_error(exc), "status": exc.status_code}, "denied")
        raise
    record(
        {
            "people": len(answer["people"]),
            "skipped": sum(1 for p in answer["people"] if p["disposition"] == "skip"),
            "blockers": len(answer["blockers"]),
        },
        "success",
    )
    return answer


def _share_outcome(
    artifact_id: str, payload: ShareOutcomeRequest, user: dict, checked: list[str], metered: bool
) -> dict[str, Any]:
    request = SetSharesRequest(**{name: getattr(payload, name) for name in payload.model_fields_set})
    levels: dict[str, str] | None = None
    read_groups: list[str] = []
    if request.levels is not None:
        levels, read_groups = _normalize_artifact_levels(request.levels)
    with without_request_memo():
        artifact, admin = _locked_artifact(artifact_id, user, True)
        share = _prepare_artifact_share(artifact, request, levels, read_groups, user, admin, allow_unknown=True)
        checked += share.checked_people()
        people = len(checked) + share.unknown_people()
        most = min(OUTCOME_PEOPLE_PER_CHECK, OUTCOME_PEOPLE_PER_MINUTE)
        if people > most:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "too_many_people",
                    "message": f"At most {most} people who gain access can be checked at once.",
                },
            )
        if metered:
            _charge_outcome_people(str(user["id"]), people)
        share.leave_out_uncovered(artifact)
        outcomes, blockers, over = _share_outcomes(artifact, share, user, admin)
    unknown = any(p["user_id"] is None for p in outcomes)
    return {
        "share_generation": int(artifact.get("share_generation") or 0),
        "shared_data": artifact.get("data_mode") == "shared",
        "refused": "audience_exceeded" if over else "unknown_user" if unknown else None,
        "people": outcomes,
        "blockers": blockers,
        "data_tables": _outcome_data_tables(artifact, user, admin),
    }


def _outcome_data_tables(artifact: dict, user: dict, admin: bool) -> dict[str, Any] | None:
    from app.auth.elevation import elevation_paused
    from src.artifacts.audience import data_approvals_enabled
    from src.artifacts.data_approvals import data_tables, table_labels

    if not data_approvals_enabled() or not admin or elevation_paused(user["id"]):
        return None
    found = data_tables(artifact)
    if found is None:
        return None
    return {"tables": table_labels(found.tables), "fingerprint": found.fingerprint}
