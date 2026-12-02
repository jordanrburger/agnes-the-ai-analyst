"""Owner-initiated sharing for Library items.

Every endpoint in ``app/api/access.py`` is gated by ``require_admin`` — that
layer models *admin-curated* RBAC (which groups get which governed data). It
deliberately does not let a normal user share something they created, so
before this module a user had no way to share their own uploads or agents.

This module is the owner-scoped counterpart: the person who CREATED a Library
item may grant it to groups **they themselves belong to**, plus the
``Everyone`` system group (workspace-wide). It writes the same
``resource_grants`` rows the admin layer does, so one access model stays in
force — the difference is only who may write which rows.

Two invariants make that safe:

  - **Ownership.** Only ``created_by == caller`` (or an admin) may change an
    item's sharing. Ownership is resolved per resource type by
    :data:`_OWNER_RESOLVERS`.
  - **Group containment.** A non-admin may only add or remove grants for
    groups in their own shareable set. Grants an admin made to some other
    group are preserved untouched across an owner's ``set_shares`` call, so an
    owner can never revoke access an admin deliberately granted, nor push an
    item into a team they aren't part of.

Store entities (skills, plugins, agent templates) were deliberately absent
here, on the grounds that a grant row on one would be dead mechanics: an
approved entity is visible to every authenticated user, so nothing read the
row. That premise no longer holds — a ``store_entity`` grant is now read by
``_enforce_visibility``, the browse listing, the install gate and the serve
chokepoint, so a PRIVATE entity reaches exactly the groups it was shared with
and no one else. Sharing one is therefore an ordinary owner-scoped grant, with
the same containment rules as every other type.

The remaining gap this section used to describe — an owner had no path to
change their own store entity's ACCESS tier after creation — is closed:
``PUT /api/store/entities/{id}`` now accepts ``access`` (``agnes store update
--access``, the MCP ``store_update`` tool). private→everyone re-enters the
same guardrail/LLM review pipeline a fresh ``access=everyone`` upload does
and lands on ``pending`` — never straight to ``approved``; everyone→private
is a plain, review-free visibility flip. See
``app.api.store._apply_access_tier_change``.

``agent`` IS shareable here even though agents are not listed in the Library
(they live on ``/agents``): the grants are real because ``GET /api/v1/agents``
honours them, so a shared agent shows up in the grantee's own agent list.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.resource_types import ResourceType
from src.grant_scopes import EVERYONE as SCOPE_EVERYONE
from src.grant_scopes import EVERYONE_TARGET_ID, EVERYONE_TARGET_LABEL, carrier_group_id

logger = logging.getLogger(__name__)

#: What this module is, to `resource_grants.source` (src/grant_sources.py).
GRANT_SOURCE = "library_share"

#: Resource types an owner may share through this module. Each maps to a
#: callable returning the owning user id for a resource id (or ``None`` when
#: the resource doesn't exist).
_OWNER_RESOLVERS: dict[str, Callable[[str], str | None]] = {}


def _collection_owner(resource_id: str) -> str | None:
    from src.repositories import file_corpora_repo

    row = file_corpora_repo().get(resource_id)
    return row.get("created_by") if row else None


def _corpus_file_owner(resource_id: str) -> str | None:
    """A file's owner is its parent collection's creator — a file has no
    independent ``created_by``, and whoever owns the folder owns what's in it."""
    from src.ingest.document_source_access import reserved_connection_id
    from src.repositories import corpus_files_repo, file_corpora_repo

    row = corpus_files_repo().get(resource_id)
    if not row:
        return None
    corpus_id = row.get("corpus_id") or ""
    if reserved_connection_id(corpus_id) is not None:
        return None
    parent = file_corpora_repo().get(corpus_id)
    return parent.get("created_by") if parent else None


def _agent_owner(resource_id: str) -> str | None:
    from src.repositories import agents_repo

    # main's agents table is canonical after the combine: owner is
    # ``owner_user_id`` (the builder's ``created_by`` maps to it), and the
    # lookup is ``get_by_id`` (includes soft-deleted, fine for owner checks).
    row = agents_repo().get_by_id(resource_id)
    return row.get("owner_user_id") if row else None


def _store_entity_owner(resource_id: str) -> str | None:
    """A skill / plugin / agent template's owner is its author.

    Store entities were excluded from this module on the grounds that a grant
    row on one would be dead mechanics — an approved entity is visible to
    every authenticated user, so nothing read the row. That was true, and it
    is what made "share my private skill with my team" impossible: the only
    choices were you-only and the entire instance.

    The grant is now read — ``_enforce_visibility``, the browse listing, the
    install gate and the serve chokepoint all honour it — so a private entity
    reaches exactly the groups it was shared with. The exclusion went with the
    premise.
    """
    from src.repositories import store_entities_repo

    row = store_entities_repo().get(resource_id)
    return row.get("owner_user_id") if row else None


def _data_app_owner(resource_id: str) -> str | None:
    """``resource_id`` is the app's SLUG, not its row id — grants on this
    type are slug-keyed everywhere (``app.api.data_apps._can_view`` checks
    ``can_access(uid, 'data_app', row['slug'])``, and the admin layer writes
    the same rows), so the owner-sharing surface must key the same way or the
    grants it writes would be read by nothing.

    LINKED rows (``repo_mode='linked'``, synthetic ``system`` owner) are
    deliberately NOT carved out here, unlike the ``_reject_linked`` set on
    the data-apps control plane (deploy/secrets/logs/preview). Those refuse
    because they mutate or expose an upstream-managed runtime; sharing is
    visibility policy, which admins already control for linked apps via
    ``/admin/access`` writing the very same ``(data_app, <slug>)`` grant
    rows. No real user matches the ``system`` owner, so only an admin passes
    ``_require_owned`` — same authority, friendlier surface — and grants
    keyed on the reconciler's deterministic slug surviving a re-sync is the
    point, not a leak (Devin Review on #1321)."""
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(resource_id)
    return row.get("owner_user_id") if row else None


def _artifact_owner(resource_id: str) -> str | None:
    from src.repositories import artifacts_repo

    row = artifacts_repo().get(resource_id)
    return row.get("owner_user_id") if row else None


def _design_system_owner(resource_id: str) -> str | None:
    from src.repositories import design_systems_repo

    row = design_systems_repo().get(resource_id)
    return row.get("owner_user_id") if row else None


_OWNER_RESOLVERS[ResourceType.COLLECTION.value] = _collection_owner
_OWNER_RESOLVERS[ResourceType.AGENT.value] = _agent_owner
_OWNER_RESOLVERS[ResourceType.CORPUS_FILE.value] = _corpus_file_owner
_OWNER_RESOLVERS[ResourceType.DATA_APP.value] = _data_app_owner
_OWNER_RESOLVERS[ResourceType.STORE_ENTITY.value] = _store_entity_owner
_OWNER_RESOLVERS[ResourceType.ARTIFACT.value] = _artifact_owner
_OWNER_RESOLVERS[ResourceType.DESIGN_SYSTEM.value] = _design_system_owner

#: Human labels for the shareable types, used in error messages.
SHAREABLE_TYPES: dict[str, str] = {
    ResourceType.COLLECTION.value: "artifact",
    ResourceType.AGENT.value: "agent",
    ResourceType.CORPUS_FILE.value: "file",
    ResourceType.DATA_APP.value: "app",
    ResourceType.STORE_ENTITY.value: "item",
    ResourceType.ARTIFACT.value: "artifact",
    ResourceType.DESIGN_SYSTEM.value: "design system",
}


@dataclass(frozen=True)
class ShareTarget:
    """An audience the caller may share into.

    Not always a group. ``id`` is a real ``user_groups.id`` for every
    ordinary audience and the sentinel ``grant_scopes.EVERYONE_TARGET_ID``
    for the whole workspace — which is what ``is_everyone`` has always
    flagged. Before 0098 the sentinel was the seeded ``Everyone`` group's
    uuid, and the boolean existed to tell the reader that this one entry in
    a list of groups was not really one of them.
    """

    id: str
    name: str
    is_everyone: bool
    key: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "is_everyone": self.is_everyone, "key": self.key or self.name}


def is_shareable(resource_type: str) -> bool:
    """Whether owner-initiated sharing is defined for this resource type."""
    return resource_type in _OWNER_RESOLVERS


def resolve_owner(resource_type: str, resource_id: str) -> str | None:
    """Owning user id for a resource, or ``None`` if it doesn't exist."""
    resolver = _OWNER_RESOLVERS.get(resource_type)
    return resolver(resource_id) if resolver else None


def share_targets(user_id: str, *, is_admin: bool = False) -> list[ShareTarget]:
    """Audiences ``user_id`` may share into.

    The caller's own group memberships plus everyone (workspace-wide).
    Everyone is listed first — it is the "publish to the whole workspace"
    choice, and it is always offerable because it is a scope rather than a
    group anyone has to be a member of. An admin may share into any group,
    matching their god-mode elsewhere.

    The everyone entry no longer depends on the seeded ``Everyone`` group
    existing, or on that group actually holding every account — which it did
    not, on an instance where ``AGNES_GROUP_EVERYONE_EMAIL`` narrowed it.
    Its carrier is resolved only at WRITE time (:func:`set_shares`).

    The seeded group is still filtered out of the ordinary list: it survives
    0098 as the carrier, so an admin listing every group would otherwise be
    offered "everyone" twice — once as the scope and once as a group that
    grants the same thing.
    """
    from app.auth.group_sources import group_labels
    from app.auth.super_admin import is_super_admin_group
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    targets: list[ShareTarget] = [ShareTarget(id=EVERYONE_TARGET_ID, name=EVERYONE_TARGET_LABEL, is_everyone=True)]

    try:
        if is_admin:
            groups = [dict(g) for g in user_groups_repo().list_all()]
        else:
            groups = [dict(g) for g in user_group_members_repo().list_groups_with_meta_for_user(user_id)]
    except Exception:
        groups = []

    for g in groups:
        gid = g.get("id") or g.get("group_id")
        if not gid or g.get("name") == SYSTEM_EVERYONE_GROUP or is_super_admin_group(g):
            continue
        targets.append(
            ShareTarget(
                id=gid, name=group_labels.group_label(g) or gid, is_everyone=False, key=str(g.get("name") or gid)
            )
        )
    return targets


def shareable_group_ids(user_id: str, *, is_admin: bool = False) -> set[str]:
    """Id set of :func:`share_targets` — the containment check for writes.

    Contains the everyone SENTINEL, not a group id, when the caller may
    publish workspace-wide.
    """
    return {t.id for t in share_targets(user_id, is_admin=is_admin)}


def share_group_ids_by_resource(resource_type: str) -> dict[str, set[str]]:
    """Every granted resource of *resource_type*, mapped to its audience ids.

    The BATCHED sibling of :func:`current_share_group_ids`, which is what a
    list page wants: the underlying read lists every grant of the type
    anyway, so asking it once per row turned a page of 100 artifacts into
    100 identical full reads. Same sentinel collapse, same failure posture
    (an unreadable grants table means "nothing is shared", never a 500).
    """
    return _grant_audiences(resource_type)


def _grant_audiences(resource_type: str, resource_id: str | None = None) -> dict[str, set[str]]:
    from src.grant_scopes import carrier_group_id, reaches_everyone
    from src.repositories import resource_grants_repo

    try:
        carrier = carrier_group_id()
        out: dict[str, set[str]] = {}
        narrowed = {} if resource_id is None else {"resource_id": resource_id}
        for g in resource_grants_repo().list_all(resource_type=resource_type, **narrowed):
            out.setdefault(g["resource_id"], set()).add(
                EVERYONE_TARGET_ID if reaches_everyone(g, carrier) else g["group_id"]
            )
        return out
    except Exception:
        return {}


def current_share_group_ids(resource_type: str, resource_id: str) -> set[str]:
    """Audience ids currently granted this resource (any writer).

    An everyone-scoped grant reports the SENTINEL rather than the carrier
    group it is stored against — so it round-trips through
    :func:`set_shares` as the same choice the caller made, and the carrier
    never shows up in the dialog as a group that happens to grant
    everything.
    """
    granted = set(_grant_audiences(resource_type, resource_id).get(resource_id, set()))
    if store_template_is_public(resource_type, resource_id):
        granted.add(EVERYONE_TARGET_ID)
    return granted


def agent_template(resource_id: str) -> dict[str, Any] | None:
    from src.repositories import store_entities_repo

    try:
        row = store_entities_repo().get(resource_id)
    except Exception:
        return None
    if not row or row.get("type") != "agent" or row.get("visibility_status") == "archived":
        return None
    return row


def store_template_is_public(resource_type: str, resource_id: str) -> bool:
    if resource_type != ResourceType.STORE_ENTITY.value:
        return False
    row = agent_template(resource_id)
    return bool(row) and row.get("visibility_status") == "approved"


def approval_gated(resource_type: str, resource_id: str) -> bool:
    if resource_type == ResourceType.AGENT.value:
        return True
    if resource_type == ResourceType.STORE_ENTITY.value:
        return agent_template(resource_id) is not None
    return False


def visible_share_group_names(granted: set[str], user_id: str, *, can_share: bool) -> list[str]:
    from app.auth.group_sources import group_labels
    from src.repositories import user_group_members_repo, user_groups_repo

    if not can_share and EVERYONE_TARGET_ID in granted:
        return []
    named = set(granted) - {EVERYONE_TARGET_ID}
    try:
        if not can_share:
            named &= set(user_group_members_repo().list_groups_for_user(user_id))
        names = user_groups_repo().list_names_by_ids(named)
        labels = group_labels.labels_for(names)
        return sorted((labels[n] for n in names), key=str.casefold)
    except Exception:
        logger.warning("visible_share_group_names failed", exc_info=True)
        return []


def visibility_from_group_ids(granted: set[str] | frozenset[str]) -> str:
    """``private`` | ``shared`` | ``workspace`` from an already-read audience
    set — so a caller that batched the read through
    :func:`share_group_ids_by_resource` does not have to re-derive the rule.
    """
    if not granted:
        return "private"
    if EVERYONE_TARGET_ID in granted:
        return "workspace"
    return "shared"


def artifact_audience(resource_id: str) -> str | None:
    try:
        from src.repositories import artifacts_repo

        row = artifacts_repo().get(resource_id) or {}
    except Exception:
        return None
    if row.get("status") == "trashed":
        return None
    from app.artifacts.access import everyone_column_active, public_link_active

    if everyone_column_active(row):
        return "everyone"
    if public_link_active(row):
        return "public_link"
    return None


def _ended_artifact_targets(artifact_id: str) -> set[tuple[str, str]]:
    from src.repositories import artifact_access_ends_repo
    from src.repository_errors import RequiresPostgresBackend

    try:
        rows = artifact_access_ends_repo().list_for(artifact_id)
    except RequiresPostgresBackend:
        return set()
    return {(str(r["target_kind"]), str(r["target_id"])) for r in rows if r.get("ended")}


def visibility_for(resource_type: str, resource_id: str) -> str:
    """``private`` | ``shared`` | ``workspace`` for one resource.

    Mirrors ``app/services/artefact_access.py::collection_visibility`` — an
    everyone-scoped grant means workspace-wide, any other grant means shared
    with a specific group, no grant at all means private. One set membership
    test now, because :func:`current_share_group_ids` has already collapsed
    the two spellings of "everyone" into the sentinel.

    Artifact-aware (spec §1 Access): an artifact with no group grant at all
    but at least one direct (per-user) grant is "shared", never "private" —
    a person shared with directly, and nobody else, still means it IS
    shared. Direct grants are group-less by construction, so they can never
    make an artifact "workspace"; only an everyone-scoped group grant does.
    The same holds for a group whose only access is a Commenter/Editor
    role in ``artifact_grants`` with no plain read row in
    ``resource_grants``: its members can open the artifact, so it is
    "shared". A role is keyed by a real group, never the everyone scope,
    so it can never make an artifact "workspace" either.
    Degrades to the group-only answer on a backend without the direct-grant
    table (DuckDB app-state) rather than raising through a caller that has
    nothing to do with the A3 ratchet.
    """
    if resource_type == "artifact" and artifact_audience(resource_id) == "everyone":
        return "workspace"
    ended = _ended_artifact_targets(resource_id) if resource_type == "artifact" else set()
    group_ids = current_share_group_ids(resource_type, resource_id)
    if ended:
        group_ids = {
            g for g in group_ids if (("everyone", "") if g == EVERYONE_TARGET_ID else ("group", g)) not in ended
        }
    visibility = visibility_from_group_ids(group_ids)
    if visibility == "private" and resource_type == "artifact":
        try:
            from src.repositories import artifacts_repo
            from src.repository_errors import RequiresPostgresBackend

            repo = artifacts_repo()
            users = [u for u in repo.share_user_ids(resource_id) if ("user", str(u)) not in ended]
            roles = [r for r in repo.grants_for(resource_id) if ("group", str(r.get("group_id"))) not in ended]
            if users or roles:
                return "shared"
        except RequiresPostgresBackend:
            # Direct grants are a PG-only surface (A3 ratchet) — a
            # DuckDB-backed instance has none to check; the group-only
            # answer above is already correct for it. Expected, not logged.
            pass
        except Exception:
            logger.warning(
                "visibility_for: could not check direct grants for %s/%s", resource_type, resource_id, exc_info=True
            )
    return visibility


#: Resource types whose sharing widens through an admin approval queue
#: instead of an immediate grant, when the ACTOR (not the resource owner) is
#: not an admin (Track C6 — "a user can build their own agents freely, but
#: SHARING an agent needs ADMIN APPROVAL"). Un-sharing (revoking a group) is
#: never gated — it only narrows reach, so it stays instant regardless of
#: actor. Admin actors always take the immediate `ensure_grant` path below,
#: matching the rest of this module's "admins pass for everything" posture.
_APPROVAL_GATED_TYPES: frozenset[str] = frozenset({ResourceType.AGENT.value, ResourceType.STORE_ENTITY.value})


def admin_added_group_ids(resource_type: str, resource_id: str) -> set[str]:
    """Audience ids an admin granted this agent directly, which its owner may not remove.

    Direct means the Access page, or the Share dialog used by an admin on an
    agent someone else owns. A grant that answered the owner's own request
    (``share_request``) stays the owner's to remove, and a grant whose writer
    cannot be told apart stays removable rather than locking the owner out.
    DuckDB stores no ``source``; it has no request queue either, so there the
    writer alone decides.
    """
    if resource_type != ResourceType.AGENT.value:
        return set()
    from app.auth.access import is_user_admin
    from src.grant_scopes import reaches_everyone
    from src.grant_sources import ACCESS_PAGE
    from src.repositories import resource_grants_repo

    owner = resolve_owner(resource_type, resource_id)
    try:
        carrier = carrier_group_id()
        grants = [
            g for g in resource_grants_repo().list_all(resource_type=resource_type) if g["resource_id"] == resource_id
        ]
    except Exception:
        return set()
    out: set[str] = set()
    for g in grants:
        source = g.get("source")
        writer = g.get("assigned_by")
        if source == ACCESS_PAGE:
            locked = True
        elif source in (GRANT_SOURCE, None) and writer and writer != owner:
            locked = is_user_admin(writer)
        else:
            locked = False
        if locked:
            out.add(EVERYONE_TARGET_ID if reaches_everyone(g, carrier) else g["group_id"])
    return out


def pending_share_group_ids(resource_type: str, resource_id: str) -> set[str]:
    """Group ids with an outstanding (undecided) share request on this
    resource — the queued counterpart to :func:`current_share_group_ids`.

    Best-effort: on a DuckDB-backed instance the PG-only ``share_requests``
    table doesn't exist (the whole approval queue is a PG-only feature, see
    ``src/repositories/share_requests_pg.py``), so this degrades to "no
    pending state visible" rather than surfacing a 501 on what is otherwise
    a plain read of sharing state.
    """
    if not approval_gated(resource_type, resource_id):
        return set()
    try:
        from src.repositories import share_requests_repo

        rows = share_requests_repo().list_pending_for_resource(resource_type, resource_id)
    except Exception:
        return set()
    carrier = carrier_group_id()
    return {EVERYONE_TARGET_ID if r["requested_group_id"] == carrier else r["requested_group_id"] for r in rows}


def pending_share_group_ids_by_resource(resource_type: str, resource_ids: Collection[str]) -> dict[str, set[str]]:
    if resource_type not in _APPROVAL_GATED_TYPES or not resource_ids:
        return {}
    try:
        from src.repositories import share_requests_repo

        rows = share_requests_repo().list_pending_for_resources(resource_type, sorted(set(resource_ids)))
    except Exception:
        return {}
    carrier = carrier_group_id()
    out: dict[str, set[str]] = {}
    for r in rows:
        gid = EVERYONE_TARGET_ID if r["requested_group_id"] == carrier else r["requested_group_id"]
        out.setdefault(r["resource_id"], set()).add(gid)
    return out


def _latest_unseen_declines(resource_type: str, resource_ids: Collection[str]) -> dict[str, dict[str, dict[str, Any]]]:
    """Declines the owner still has to act on, ``{resource_id: {group_id: row}}``.

    A decline stays visible until the owner asks again for that group or
    dismisses it: the NEWEST request per (resource, group) is ``rejected`` and
    ``owner_seen_at`` is unset. There is no time window, and a newer request of
    any status (pending, withdrawn, approved) supersedes it."""
    if resource_type not in _APPROVAL_GATED_TYPES or not resource_ids:
        return {}
    try:
        from src.repositories import share_requests_repo
        from src.request_memo import memoized

        ids = sorted(set(resource_ids))
        rows = memoized(
            ("share_requests_latest_per_group", resource_type, tuple(ids)),
            lambda: share_requests_repo().list_latest_per_group(resource_type, ids),
        )
    except Exception:
        return {}
    carrier = carrier_group_id()
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        if row["status"] != "rejected" or row.get("owner_seen_at") is not None:
            continue
        gid = EVERYONE_TARGET_ID if row["requested_group_id"] == carrier else row["requested_group_id"]
        out.setdefault(row["resource_id"], {})[gid] = row
    return out


def recently_rejected_group_ids_by_resource(
    resource_type: str, resource_ids: Collection[str], *, requested_by: str | None = None
) -> dict[str, set[str]]:
    return {
        rid: {gid for gid, row in by_group.items() if requested_by is None or row.get("requested_by") == requested_by}
        for rid, by_group in _latest_unseen_declines(resource_type, resource_ids).items()
    }


def recent_decline_notes_by_resource(
    resource_type: str, resource_ids: Collection[str], *, requested_by: str | None = None
) -> dict[str, dict[str, str]]:
    return {
        rid: {
            gid: str(row["note"]).strip()
            for gid, row in by_group.items()
            if (requested_by is None or row.get("requested_by") == requested_by) and str(row.get("note") or "").strip()
        }
        for rid, by_group in _latest_unseen_declines(resource_type, resource_ids).items()
    }


def unseen_declines(resource_type: str, resource_id: str) -> list[dict[str, Any]]:
    owner_id = resolve_owner(resource_type, resource_id)
    by_group = {
        gid: row
        for gid, row in _latest_unseen_declines(resource_type, [resource_id]).get(resource_id, {}).items()
        if row.get("requested_by") == owner_id
    }
    if not by_group:
        return []
    from src.repositories import users_repo

    deciders = users_repo().get_info_by_ids(
        sorted({str(r["decided_by"]) for r in by_group.values() if r.get("decided_by")})
    )
    from app.auth.group_sources import group_labels
    from src.repositories import user_groups_repo

    groups = user_groups_repo()
    out = []
    for gid, row in sorted(by_group.items()):
        decider = deciders.get(str(row.get("decided_by") or "")) or {}
        out.append(
            {
                "group_id": gid,
                "group_name": "Everyone"
                if gid == EVERYONE_TARGET_ID
                else (group_labels.group_label(groups.get(gid) or {}) or gid),
                "decided_by_name": decider.get("name") or decider.get("email"),
                "decided_at": row["decided_at"].isoformat() if row.get("decided_at") else None,
                "note": row.get("note"),
            }
        )
    return out


def mark_declines_seen(
    resource_type: str,
    resource_id: str,
    *,
    owner_id: str,
    until: datetime | None = None,
    group_id: str | None = None,
) -> int:
    """Dismiss the owner's declines. ``group_id`` limits it to one group
    (``everyone`` maps to the carrier group); omitted dismisses all up to ``until``."""
    if resource_type not in _APPROVAL_GATED_TYPES:
        return 0
    requested_group_id: str | None = None
    if group_id:
        requested_group_id = carrier_group_id() if group_id == EVERYONE_TARGET_ID else group_id
        if requested_group_id is None:
            return 0
    from src.repositories import RequiresPostgresBackend, share_requests_repo

    try:
        repo = share_requests_repo()
    except RequiresPostgresBackend:
        return 0
    return repo.mark_declines_seen(
        resource_type, resource_id, requested_by=owner_id, until=until, requested_group_id=requested_group_id
    )


def release_store_review(resource_type: str, resource_id: str, background_tasks: Any) -> None:
    if resource_type != ResourceType.STORE_ENTITY.value or background_tasks is None:
        return
    from app.api.store import release_deferred_review

    try:
        release_deferred_review(resource_id, background_tasks)
    except Exception:
        logger.exception("could not release the deferred review for store entity %s", resource_id)


def approve_pending_for_grant(
    resource_type: str,
    resource_id: str,
    group_id: str,
    *,
    actor_id: str,
    via: str = "access_page",
    background_tasks: Any = None,
) -> bool:
    """Close a waiting request because an admin granted its group elsewhere.

    Returns True when a request was approved (so the caller does not also
    record an ``added`` event for the same grant)."""
    if not approval_gated(resource_type, resource_id):
        return False
    approved = _approve_pending_for_grant(
        resource_type, resource_id, group_id, actor_id=actor_id, via=via, background_tasks=background_tasks
    )
    close_requests_covered_by_everyone(resource_type, resource_id, actor_id=actor_id, via=via)
    return approved


def _approve_pending_for_grant(
    resource_type: str,
    resource_id: str,
    group_id: str,
    *,
    actor_id: str,
    via: str,
    background_tasks: Any,
) -> bool:
    from src.repositories import RequiresPostgresBackend, share_requests_repo

    try:
        repo = share_requests_repo()
    except RequiresPostgresBackend:
        return False
    row = repo.get_pending(resource_type, resource_id, group_id)
    if row is None:
        return False
    from app.api.share_requests_admin import _stale_reason

    if _stale_reason(row):
        declined = repo.decide(
            row["id"],
            status="rejected",
            decided_by=actor_id,
            note="Closed automatically: the request no longer applied when access was granted",
        )
        if declined is not None:
            _audit_request_closed(actor_id, "share_request.rejected", declined, via=via)
            from app.services.agent_share_notify import notify_decision

            try:
                notify_decision(declined)
            except Exception:
                logger.warning("share request %s declined but the notification failed", declined["id"], exc_info=True)
        return False
    decided = repo.decide(row["id"], status="approved", decided_by=actor_id)
    if decided is None:
        return False
    release_store_review(resource_type, resource_id, background_tasks)
    _audit_request_closed(actor_id, "share_request.approved", decided, via=via)
    from app.services.agent_share_notify import notify_decision

    try:
        notify_decision(decided)
    except Exception:
        logger.warning("share request %s approved but the notification failed", decided["id"], exc_info=True)
    from app.services.agent_share_notify import notify_shared_with_you

    try:
        notify_shared_with_you(resource_type, resource_id, group_id, actor_id=actor_id, from_request=True)
    except Exception:
        logger.warning("share request %s approved but recipients were not notified", decided["id"], exc_info=True)
    return True


def share_approval_required(resource_type: str, resource_id: str | None = None) -> bool:
    if resource_type not in _APPROVAL_GATED_TYPES:
        return False
    if resource_id is not None and not approval_gated(resource_type, resource_id):
        return False
    from src.repositories import use_pg

    return use_pg()


def _audit_request_closed(actor_id: str | None, action: str, row: dict[str, Any], *, via: str | None = None) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=actor_id,
        action=action,
        resource=row["id"],
        params={
            "resource_type": row["resource_type"],
            "resource_id": row["resource_id"],
            "requested_group_id": row["requested_group_id"],
            "requested_by": row["requested_by"],
            **({"via": via} if via else {}),
        },
    )


COVERED_BY_EVERYONE = "covered_by_everyone"


def closed_as_covered(row: dict[str, Any]) -> bool:
    from src.repositories.share_requests_pg import COVERED_NOTE

    return row.get("status") == "withdrawn" and row.get("note") == COVERED_NOTE


def close_requests_covered_by_everyone(
    resource_type: str | None = None,
    resource_id: str | None = None,
    *,
    actor_id: str | None = None,
    via: str | None = None,
) -> list[dict[str, Any]]:
    if resource_type is not None and resource_type not in _APPROVAL_GATED_TYPES:
        return []
    from src.repositories import RequiresPostgresBackend, share_requests_repo

    try:
        closed = share_requests_repo().close_covered_by_everyone(
            carrier_group_id=carrier_group_id(),
            resource_type=resource_type,
            resource_id=resource_id,
        )
    except RequiresPostgresBackend:
        return []
    except Exception:
        logger.exception("could not close share requests already covered by everyone")
        return []
    for row in closed:
        _audit_request_closed(actor_id, "share_request.withdrawn", row, via=via or COVERED_BY_EVERYONE)
    if closed:
        from app.services.admin_queue_notify import request_refresh

        request_refresh()
    return closed


def withdraw_pending_shares(resource_type: str, resource_id: str) -> None:
    if resource_type not in _APPROVAL_GATED_TYPES:
        return
    from src.repositories import RequiresPostgresBackend, share_requests_repo

    try:
        repo = share_requests_repo()
    except RequiresPostgresBackend:
        return
    for row in repo.list_pending_for_resource(resource_type, resource_id):
        repo.withdraw(row["id"], withdrawn_by=row["requested_by"])


def record_agent_share_removed(agent_id: str, group_id: str, *, actor_id: str, via: str) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=actor_id,
        action="agent.share_removed",
        resource=f"agent:{agent_id}",
        params={"group_id": group_id, "via": via},
    )
    from app.services.agent_share_notify import notify_owner_share_changed

    notify_owner_share_changed(agent_id, group_id, actor_id=actor_id, via=via, added=False)


def record_agent_share_added(
    agent_id: str,
    group_id: str,
    *,
    actor_id: str,
    via: str,
    prior_group_ids: Collection[str] | None = None,
    notified: set[str] | None = None,
) -> None:
    """A grant was written without closing a request (the request path's
    ``approved`` event already says who granted it). ``prior_group_ids`` /
    ``notified`` carry a multi-group write's snapshot to the recipient notice."""
    from src.audit_helpers import log_safe

    log_safe(
        user_id=actor_id,
        action="agent.share_added",
        resource=f"agent:{agent_id}",
        params={"group_id": group_id, "via": via},
    )
    from app.services.agent_share_notify import notify_owner_share_changed

    notify_owner_share_changed(agent_id, group_id, actor_id=actor_id, via=via, added=True)
    from app.services.agent_share_notify import notify_agent_shared_with_you

    notify_agent_shared_with_you(
        agent_id, group_id, actor_id=actor_id, prior_group_ids=prior_group_ids, notified=notified
    )


def agent_is_ready(agent_id: str) -> bool:
    from src.repositories import agents_repo

    row = agents_repo().get_by_id(agent_id)
    return bool(row) and (row.get("is_default") or (row.get("status") or "draft") == "ready")


def _collection_grants(resource_id: str) -> list[dict[str, Any]]:
    from src.repositories import resource_grants_repo

    return [
        g
        for g in resource_grants_repo().list_all(resource_type=ResourceType.COLLECTION.value)
        if g["resource_id"] == resource_id
    ]


def collection_levels(resource_id: str) -> dict[str, str]:
    from src.grant_access_levels import of as level_of
    from src.grant_scopes import reaches_everyone

    carrier = carrier_group_id()
    return {
        EVERYONE_TARGET_ID if reaches_everyone(g, carrier) else g["group_id"]: level_of(g)
        for g in _collection_grants(resource_id)
    }


def set_collection_levels(
    *,
    resource_id: str,
    levels: dict[str, str],
    actor_id: str,
    is_admin: bool = False,
) -> dict[str, str]:
    from src.grant_access_levels import EDIT, READ
    from src.grant_access_levels import of as level_of
    from src.grant_scopes import reaches_everyone
    from src.repositories import resource_grants_repo

    if levels.get(EVERYONE_TARGET_ID, READ) != READ:
        raise ValueError("everyone_is_read_only")
    allowed = shareable_group_ids(actor_id, is_admin=is_admin)
    carrier = carrier_group_id()
    grants_repo = resource_grants_repo()
    for g in _collection_grants(resource_id):
        audience = EVERYONE_TARGET_ID if reaches_everyone(g, carrier) else g["group_id"]
        if audience not in allowed:
            continue
        wanted = levels.get(audience, READ)
        if wanted not in (READ, EDIT):
            raise ValueError("invalid_level")
        if level_of(g) != wanted:
            grants_repo.update_access_level(g["id"], wanted)
    return collection_levels(resource_id)


def set_shares(
    *,
    resource_type: str,
    resource_id: str,
    group_ids: list[str],
    actor_id: str,
    is_admin: bool = False,
    conn: Any = None,
    also_manage: Collection[str] = (),
    background_tasks: Any = None,
) -> dict[str, Any]:
    """Replace the caller-controllable grants on a resource.

    ``also_manage`` widens the caller-controllable set by groups OUTSIDE
    the shareable set that already hold a grant here — the artifact owner's
    right to keep or remove a group an Admin or a previous owner added
    (PR #2969 decision 2). Such a group left out of ``group_ids`` is then
    removed. The CALLER guarantees each is already granted on some layer
    (the artifact sharing PUT checks both), so this never lets a group in
    that had no access. Empty for every other resource type.

    ``group_ids`` is the desired end state *within the caller's shareable
    set*. Grants to groups outside that set (e.g. one an admin made) are left
    alone — an owner can neither revoke nor forge them.

    One member of that set is not a group: ``grant_scopes.EVERYONE_TARGET_ID``
    means the whole workspace, and writing it produces a grant carrying
    ``scope='everyone'`` rather than a membership-dependent one. That is the
    difference the sentinel exists to make — the old everyone target was the
    seeded group's uuid, so "share with everyone" reached whoever that group
    happened to hold.

    For an approval-gated resource shared by a non-admin actor, a
    newly-requested group is NOT granted immediately — it is queued as a
    ``share_requests`` row for an admin to approve/reject (Track C6). An
    admin actor (regardless of whose agent it is) always takes the
    immediate path, matching every other "admins pass" rule in this module.
    Un-sharing (``to_remove``) is never gated.

    The approval queue is a PG-only ENHANCEMENT, not a new requirement —
    ``share_requests_repo()`` is unreachable on a DuckDB-backed instance
    (``RequiresPostgresBackend``, A3 ratchet). Gating a write behind a repo
    the active backend cannot provide would regress pre-C6 behavior (a
    non-admin owner could always share their own agent instantly), so this
    falls back to the OLD instant-grant path whenever the queue itself is
    unavailable — the approval step simply doesn't exist yet on that
    backend, it isn't a hard failure of the share.

    Returns ``{visibility, group_ids, added, removed, pending_group_ids,
    queued_group_ids}``. ``pending_group_ids`` is every outstanding
    request on the resource (including ones queued by an earlier call);
    ``queued_group_ids`` is only the groups THIS call just queued — the
    signal the endpoint uses to answer 202 instead of 200. Raises
    ``ValueError`` with a stable machine token when a requested group isn't
    shareable by this caller.

    ``conn`` (Postgres only) writes every grant in the CALLER's transaction
    instead of one transaction per row — the artifact sharing PUT commits
    group grants, levels, direct grants and the share-generation bump
    together (spec §1 Atomicity). The returned ``visibility`` / ``group_ids``
    are then the end state this call computed, not a re-read: another
    connection cannot see the uncommitted rows yet. Not combinable with the
    approval queue (``share_requests`` has no connection-taking write), which
    no connection-passing caller needs.
    """
    from src.repositories import RequiresPostgresBackend, resource_grants_repo

    grants_repo = resource_grants_repo()
    existing = current_share_group_ids(resource_type, resource_id)
    prior_grant_groups = {carrier_group_id() if g == EVERYONE_TARGET_ID else g for g in existing}
    notified_users: set[str] = set()
    allowed = shareable_group_ids(actor_id, is_admin=is_admin) | set(also_manage)
    requested = {g for g in group_ids if g}
    forbidden = requested - allowed
    if forbidden:
        raise ValueError("group_not_shareable")

    # Only touch the intersection with `allowed`; everything else is preserved.
    to_add = requested - existing
    to_remove = (existing & allowed) - requested
    if not is_admin:
        to_remove -= admin_added_group_ids(resource_type, resource_id)

    gated = approval_gated(resource_type, resource_id)
    gate_approval = gated and not is_admin
    sr_repo = None
    if gated and conn is None:
        from src.repositories import share_requests_repo

        try:
            sr_repo = share_requests_repo()
        except RequiresPostgresBackend:
            # Backend can't provide the queue — fall through to the
            # instant-grant path below, exactly as if this weren't a
            # gated type at all.
            gate_approval = False
    elif gate_approval:
        raise ValueError("approval_queue_not_transactional")

    carrier = carrier_group_id()
    queued: set[str] = set()
    pending_by_group: dict[str, dict[str, Any]] = {}
    if sr_repo is not None:
        for row in sr_repo.list_pending_for_resource(resource_type, resource_id):
            gid = EVERYONE_TARGET_ID if row["requested_group_id"] == carrier else row["requested_group_id"]
            pending_by_group[gid] = row
    draft_agent = resource_type == "agent" and bool(to_add) and not agent_is_ready(resource_id)
    if draft_agent and to_add - set(pending_by_group):
        raise ValueError("agent_not_ready")
    if gate_approval or draft_agent:
        to_add -= set(pending_by_group)
    if gate_approval and to_add:
        for gid in sorted(to_add):
            requested_group_id = carrier if gid == EVERYONE_TARGET_ID else gid
            if requested_group_id is None:
                continue
            sr_repo.create(
                resource_type=resource_type,
                resource_id=resource_id,
                requested_group_id=requested_group_id,
                requested_by=actor_id,
            )
            queued.add(gid)
        to_add = set()  # nothing granted yet — queued for admin decision

    # Only forwarded when set: a connection-less call keeps the exact
    # repository call it always made.
    tx: dict[str, Any] = {"conn": conn} if conn is not None else {}
    written: set[str] = set()
    for gid in sorted(to_add):
        if gid == EVERYONE_TARGET_ID:
            # The scope needs a row to live on, and `group_id` is NOT NULL.
            # No carrier means no everyone-grant can be written — skip rather
            # than substitute a group of our own, which would share the item
            # with whoever happens to be in it.
            if carrier is None:
                continue
            grants_repo.ensure_grant(
                carrier,
                resource_type,
                resource_id,
                assigned_by=actor_id,
                source=GRANT_SOURCE,
                scope=SCOPE_EVERYONE,
                **tx,
            )
            written.add(gid)
            continue
        grants_repo.ensure_grant(gid, resource_type, resource_id, assigned_by=actor_id, source=GRANT_SOURCE, **tx)
        written.add(gid)
    if written:
        release_store_review(resource_type, resource_id, background_tasks)
    for gid in sorted(to_remove):
        # Un-sharing from everyone deletes the row the scope lives on, which
        # is the carrier's. `list_all(group_id=...)` is still the lookup —
        # only the id it takes differs from the one the caller named.
        lookup_gid = carrier if gid == EVERYONE_TARGET_ID else gid
        if gid == EVERYONE_TARGET_ID and store_template_is_public(resource_type, resource_id):
            from src.repositories import store_entities_repo

            store_entities_repo().set_visibility(resource_id, "hidden")
        if lookup_gid is None:
            continue
        for g in grants_repo.list_all(resource_type=resource_type, group_id=lookup_gid):
            if g["resource_id"] == resource_id:
                grants_repo.delete(g["id"], **tx)
                if resource_type == ResourceType.AGENT.value:
                    record_agent_share_removed(
                        resource_id, lookup_gid, actor_id=actor_id, via="admin" if is_admin else "owner"
                    )

    for gid, row in pending_by_group.items():
        if gid in allowed and gid not in requested:
            if is_admin and row.get("requested_by") != actor_id:
                declined = sr_repo.decide(row["id"], status="rejected", decided_by=actor_id)
                if declined is not None:
                    _audit_request_closed(actor_id, "share_request.rejected", declined)
                    from app.services.agent_share_notify import notify_decision

                    notify_decision(declined)
            elif sr_repo.withdraw(row["id"], withdrawn_by=actor_id) is not None:
                _audit_request_closed(actor_id, "share_request.withdrawn", row)
        elif gid in written:
            decided = sr_repo.decide(row["id"], status="approved", decided_by=actor_id)
            if decided is not None:
                _audit_request_closed(actor_id, "share_request.approved", decided)
                from app.services.agent_share_notify import notify_decision, notify_shared_with_you

                notify_decision(decided)
                notify_shared_with_you(
                    resource_type,
                    resource_id,
                    carrier if gid == EVERYONE_TARGET_ID else gid,
                    actor_id=actor_id,
                    prior_group_ids=prior_grant_groups,
                    notified=notified_users,
                    from_request=True,
                )

    if gated and resource_type != ResourceType.AGENT.value:
        from app.services.agent_share_notify import notify_shared_with_you

        for gid in sorted(written - set(pending_by_group)):
            notify_shared_with_you(
                resource_type,
                resource_id,
                carrier if gid == EVERYONE_TARGET_ID else gid,
                actor_id=actor_id,
                prior_group_ids=prior_grant_groups,
                notified=notified_users,
            )
    if resource_type == ResourceType.AGENT.value:
        for gid in sorted(written - set(pending_by_group)):
            record_agent_share_added(
                resource_id,
                carrier if gid == EVERYONE_TARGET_ID else gid,
                actor_id=actor_id,
                via="admin" if is_admin else "owner",
                prior_group_ids=prior_grant_groups,
                notified=notified_users,
            )

    if resource_type == ResourceType.MEMORY_DOMAIN.value and (to_add or to_remove):
        from src.brain_pages.access import close_tokens
        from src.brain_pages.sync import request_sync

        close_tokens(resource_id)
        request_sync()

    if conn is not None:
        end_state = (existing - to_remove) | written
        return {
            "visibility": visibility_from_group_ids(end_state),
            "group_ids": sorted(end_state),
            "added": sorted(to_add),
            "removed": sorted(to_remove),
            "pending_group_ids": [],
            "queued_group_ids": [],
        }

    if gated:
        for row in close_requests_covered_by_everyone(
            resource_type, resource_id, actor_id=actor_id, via="admin" if is_admin else "owner"
        ):
            queued.discard(row["requested_group_id"])
    if queued or pending_by_group:
        from app.services.admin_queue_notify import request_refresh

        request_refresh()
    return {
        "visibility": visibility_for(resource_type, resource_id),
        "group_ids": sorted(current_share_group_ids(resource_type, resource_id)),
        "added": sorted(to_add),
        "removed": sorted(to_remove),
        "pending_group_ids": sorted(pending_share_group_ids(resource_type, resource_id)),
        "queued_group_ids": sorted(queued),
    }
