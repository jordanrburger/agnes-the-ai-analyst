"""The Agents card projection — one function behind the web cards and the CLI.

Spec: §5.7. The /agents page derives status, counts and ownership in
JavaScript today (app/web/templates/agents.html::agentCard / agentCounts /
ownedByHtml); `agnes agent list` derives nothing and the desktop would have
to derive all of it. One server projection is what stops three answers to
"is this agent ready".
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from app.auth_context import CREDENTIAL_SESSION, AuthContext

# Re-exported from `app.library_model` (review fix round 1, Minor 9) rather
# than re-declared: the string means the exact same thing in both places —
# "this credential cannot use a mutating route regardless of ownership" — so
# one literal, not two that could drift on a rename.
from app.library_model import REASON_INTERACTIVE_SESSION_REQUIRED
from src.chief_of_staff.provisioning import enabled as chief_of_staff_enabled

logger = logging.getLogger(__name__)

#: Why a control is unavailable. `default_agent_undeletable` is the 400
#: `DELETE /api/v1/agents/{id}` answers for the seeded agent.
REASON_NOT_OWNER = "not_owner"
REASON_DEFAULT_AGENT_UNDELETABLE = "default_agent_undeletable"
REASON_CHIEF_OF_STAFF_UNDELETABLE = "chief_of_staff_undeletable"
REASON_PERSONAL_AGENT_UNDELETABLE = "personal_agent_undeletable"


def builder_path(agent_id: str) -> str:
    """Where the builder for one agent lives on the web."""
    return f"/agents?open={agent_id}"


def _counts(row: dict[str, Any]) -> dict[str, int]:
    surfaces = row.get("surfaces") or {}
    return {
        "knowledge": len(row.get("knowledge") or []),
        "tools": len(row.get("plugins") or []) + len(row.get("connections") or []),
        "surfaces": len([k for k, v in surfaces.items() if v]) if isinstance(surfaces, dict) else len(surfaces),
        # How many schedules run this agent unattended. A schedule is a
        # surface — the one where the agent acts with nobody watching — and a
        # card that listed "web chat" but not "3 schedules" could not tell a
        # passive agent from an autonomous one. Supplied by the serializer
        # (`schedule_count`); absent means unknown and reads as none.
        "schedules": int(row.get("schedule_count") or 0),
    }


def is_admin_manageable_system_agent(row: dict[str, Any]) -> bool:
    """True iff ``row`` is owned by a recognized SYSTEM identity whose
    profile is organizational configuration, not a human's personal agent.

    Narrow, explicit allowlist (issue #1971 Part 1) — currently just the
    seeded ``memory-curator`` profile. The blanket "admin may inspect but
    not modify a foreign agent" rule exists to protect a HUMAN's own agent
    config from admin overreach; that privacy rationale does not apply to a
    profile nobody personally owns, and without this carve-out
    "admin-gated editing through the existing agents UI/API" would be
    unreachable by anyone — the profile's owner is a synthetic user nothing
    ever authenticates as, so ``is_owner`` is always False for every real
    caller, admin included.

    Moved here (from ``app.api.agents_admin``, Task 8 fix round 1 /
    Important 4) so ``_load_agent``'s mutation gate and
    ``build_agent_card``'s ``management`` block share ONE predicate
    (``may_manage_agent`` below) instead of two copies of the same rule
    drifting apart.
    """
    owner_user_id = row.get("owner_user_id")
    if not owner_user_id:
        return False
    try:
        from app.auth.system_users import MEMORY_CURATOR_USER_EMAIL
        from src.repositories import users_repo

        from src.request_memo import memoized

        owner = memoized(
            ("user_by_email", MEMORY_CURATOR_USER_EMAIL),
            lambda: users_repo().get_by_email(MEMORY_CURATOR_USER_EMAIL),
        )
    except Exception:
        return False
    return bool(owner) and owner.get("id") == owner_user_id


def may_manage_agent(row: dict[str, Any], *, uid: str, is_admin: bool) -> bool:
    """True iff ``uid`` may mutate ``row`` — the EXACT predicate
    ``app.api.agents_admin._load_agent(require_owner=True)`` enforces: the
    owner, or an admin managing one of the allowlisted system-owned
    profiles (``is_admin_manageable_system_agent``). Sharing a row into a
    caller's group conveys *use*, never *manage*, so a grantee who is
    neither the owner nor an admin never passes here regardless of any
    ``mine``/``is_default`` flag on the row.

    The route and the card both call this — never a re-derived copy of the
    rule — so a client that gates its controls on ``card.management`` can
    never see an action the server would in fact refuse, or hide one the
    server would actually perform (Task 8 review, Important 4).
    """
    if row.get("owner_user_id") == uid:
        return True
    if not is_admin:
        return False
    return is_admin_manageable_system_agent(row)


def shared_via_by_agent(uid: str, *, with_writers: bool = True) -> dict[str, dict[str, Any]]:
    """``{agent_id: {"via_groups": [{id, name}], "via_everyone": bool}}`` for
    every AGENT grant that reaches ``uid``, in ONE read.

    Built on ``grants_reaching_user`` (the resolver behind
    ``GET /api/me/effective-access``), so the card and the Profile page name
    the same groups. ``via_groups`` holds the caller's own groups only, never
    the Everyone carrier (that audience is ``via_everyone``), sorted by name.
    Display data: nothing here decides who may run an agent.
    """
    from app.resource_types import ResourceType
    from src.grant_scopes import AUDIENCE_KIND_SCOPE, grants_reaching_user

    out: dict[str, dict[str, Any]] = {}
    try:
        rows = grants_reaching_user(uid)
    except Exception:
        logger.warning("agents: could not resolve which groups share agents with %s", uid, exc_info=True)
        return out
    for g in rows:
        if g.get("resource_type") != ResourceType.AGENT.value:
            continue
        entry = out.setdefault(str(g["resource_id"]), {"via_groups": [], "via_everyone": False})
        writer = {"assigned_by": g.get("assigned_by"), "assigned_at": g.get("assigned_at"), "source": g.get("source")}
        if g.get("audience_kind") == AUDIENCE_KIND_SCOPE:
            entry["via_everyone"] = True
            entry["_everyone_writer"] = writer
        elif not any(v["id"] == g["audience"] for v in entry["via_groups"]):
            entry["via_groups"].append({"id": g["audience"], "name": g["audience_name"], "_writer": writer})
    if with_writers:
        _attach_approved_requests(out)
        _name_grant_writers(out)
    for entry in out.values():
        entry["via_groups"].sort(key=lambda v: (str(v["name"]).lower(), v["id"]))
    return out


def _writers(entry: dict[str, Any]) -> list[dict[str, Any]]:
    return [w for w in [entry.get("_everyone_writer"), *[v["_writer"] for v in entry["via_groups"]]] if w]


def _name_grant_writers(out: dict[str, dict[str, Any]]) -> None:
    writer_ids = sorted({str(w["assigned_by"]) for e in out.values() for w in _writers(e) if w.get("assigned_by")})
    people: dict[str, dict[str, Any]] = {}
    try:
        from src.repositories import users_repo

        users = users_repo()
        people = dict(users.get_info_by_ids([w for w in writer_ids if "@" not in w]) or {})
        for email in (w for w in writer_ids if "@" in w):
            row = users.get_by_email_ci(email)
            if row:
                people[email] = row
    except Exception:
        logger.warning("agents: grant writers unreadable; shared-by stays the owner", exc_info=True)
    for entry in out.values():
        for w in _writers(entry):
            who = people.get(str(w.get("assigned_by") or "")) or {}
            w["assigned_by_id"] = who.get("id")
            w["assigned_by_name"] = who.get("name") or who.get("email")


_GRANT_WRITTEN_WITH_DECISION = timedelta(minutes=2)


def _granted_by_decision(request: dict[str, Any], assigned_at: Any) -> bool:
    decided_at = request.get("decided_at")
    if not isinstance(decided_at, datetime) or not isinstance(assigned_at, datetime):
        return True
    if (decided_at.tzinfo is None) != (assigned_at.tzinfo is None):
        decided_at, assigned_at = decided_at.replace(tzinfo=None), assigned_at.replace(tzinfo=None)
    return abs(assigned_at - decided_at) <= _GRANT_WRITTEN_WITH_DECISION


def _attach_approved_requests(out: dict[str, dict[str, Any]]) -> None:
    from app.resource_types import ResourceType

    try:
        from src.grant_scopes import carrier_group_id
        from src.repositories import RequiresPostgresBackend, share_requests_repo

        try:
            latest = share_requests_repo().list_latest_per_group(ResourceType.AGENT.value, sorted(out))
        except RequiresPostgresBackend:
            return
        carrier = str(carrier_group_id())
    except Exception:
        logger.warning("agents: share requests unreadable; shared-by falls back to the grant writer", exc_info=True)
        return
    approved = {
        (str(r["resource_id"]), str(r["requested_group_id"])): r for r in latest if r.get("status") == "approved"
    }
    for agent_id, entry in out.items():
        pairs = [(entry.get("_everyone_writer"), carrier)] + [(v["_writer"], str(v["id"])) for v in entry["via_groups"]]
        for writer, group_id in pairs:
            request = approved.get((agent_id, group_id)) if writer else None
            if request and _granted_by_decision(request, writer.get("assigned_at")):
                writer["approved_for"] = str(request.get("requested_by") or "")


def _added_by(writer: dict[str, Any] | None, owner_id: Any) -> str | None:
    if not writer or not writer.get("assigned_by"):
        return None
    owner = str(owner_id or "")
    if (
        writer.get("source") == "share_request"
        or writer.get("approved_for") == owner
        or owner
        in (
            str(writer["assigned_by"]),
            str(writer.get("assigned_by_id") or ""),
        )
    ):
        return None
    return writer.get("assigned_by_name") or "an admin"


def _ownership(row: dict[str, Any], shared: dict[str, Any] | None = None) -> dict[str, Any]:
    """Precedence MUST match the web card's own trailing control
    (`agents.html::agentCard`/`headActionsHtml`, both now driven by this
    field): a row the caller does not own is "shared" REGARDLESS of
    `is_default` — a shared default agent still names its owner ("Owned by
    Dana"), never a bare "Default" tag, because the caller did not seed it
    and cannot manage it either way. `is_default` only distinguishes the
    caller's OWN default agent from an ordinary owned row. Getting this
    order backwards is exactly Task 8 review Important 1: checking
    `is_default` before ownership silently drops `owner_name` for a shared
    default agent.
    """
    if row.get("mine") is False:
        shared = shared or {}
        return {
            "kind": "shared",
            "owner_name": row.get("owner_name"),
            "owner_active": row.get("owner_active") is not False,
            "via_groups": [
                {"id": v["id"], "name": v["name"], "added_by": _added_by(v.get("_writer"), row.get("owner_user_id"))}
                for v in shared.get("via_groups") or []
            ],
            "via_everyone": bool(shared.get("via_everyone")),
            "via_everyone_added_by": _added_by(shared.get("_everyone_writer"), row.get("owner_user_id"))
            if shared.get("via_everyone")
            else None,
        }
    if row.get("is_default"):
        return {"kind": "default", "owner_name": None}
    return {"kind": "mine", "owner_name": None}


def _control(*, allowed: bool, reason: str | None, agent_id: str, interactive: bool) -> dict[str, Any]:
    if allowed and interactive:
        return {"available": True, "location": "native", "reason": None, "path": builder_path(agent_id)}
    return {
        "available": False,
        "location": "browser",
        "reason": reason or (None if interactive else REASON_INTERACTIVE_SESSION_REQUIRED),
        "path": builder_path(agent_id),
    }


def build_agent_card(row: dict[str, Any], auth: AuthContext, shared: dict[str, Any] | None = None) -> dict[str, Any]:
    """The card fields for one agent row, for THIS caller's credential."""
    interactive = auth.credential == CREDENTIAL_SESSION
    agent_id = str(row.get("id") or "")
    # `may_manage_agent` — never a re-derived `mine`/`is_default` guess — is
    # what keeps `management` from contradicting `_load_agent`'s own gate
    # for the admin-manageable system-agent carve-out (Task 8 review,
    # Important 4).
    owns = may_manage_agent(row, uid=auth.account_id, is_admin=auth.admin_elevated)
    chief_of_staff = bool(row.get("personal_agent")) and chief_of_staff_enabled()
    return {
        "status": "ready" if (row.get("status") or "") == "ready" else "draft",
        "role": row.get("role") or "",
        "counts": _counts(row),
        "slug": row.get("slug") or None,
        "ownership": _ownership(row, shared),
        "management": {
            "edit": _control(
                allowed=owns,
                reason=None if owns else REASON_NOT_OWNER,
                agent_id=agent_id,
                interactive=interactive,
            ),
            "delete": _control(
                allowed=owns and not row.get("is_default") and not row.get("personal_agent"),
                reason=(
                    REASON_DEFAULT_AGENT_UNDELETABLE
                    if row.get("is_default")
                    else REASON_CHIEF_OF_STAFF_UNDELETABLE
                    if chief_of_staff
                    else REASON_PERSONAL_AGENT_UNDELETABLE
                    if row.get("personal_agent")
                    else (None if owns else REASON_NOT_OWNER)
                ),
                agent_id=agent_id,
                interactive=interactive,
            ),
        },
    }


def sharing_summaries(
    agent_ids: list[str], *, actor_is_admin: bool = False, owner_id: str | None = None
) -> dict[str, dict[str, Any]]:
    from app.resource_types import ResourceType
    from app.services.library_sharing import (
        pending_share_group_ids_by_resource,
        recent_decline_notes_by_resource,
        recently_rejected_group_ids_by_resource,
        share_approval_required,
        share_group_ids_by_resource,
        visibility_from_group_ids,
    )
    from app.auth.group_sources import group_labels
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.repositories import user_groups_repo

    if not agent_ids:
        return {}
    agent_type = ResourceType.AGENT.value
    granted = share_group_ids_by_resource(agent_type)
    pending = pending_share_group_ids_by_resource(agent_type, agent_ids)
    rejected = recently_rejected_group_ids_by_resource(agent_type, agent_ids, requested_by=owner_id)
    decline_notes = recent_decline_notes_by_resource(agent_type, agent_ids, requested_by=owner_id)
    try:
        names = {g["id"]: group_labels.group_label(g) or g["id"] for g in user_groups_repo().list_all() or []}
    except Exception:
        logger.warning("agents: group names unreadable; sharing summaries omitted", exc_info=True)
        return {}
    names[EVERYONE_TARGET_ID] = "Everyone"

    def labels(ids: set[str]) -> list[str]:
        return sorted((names.get(g, g) for g in ids), key=lambda n: (n != names[EVERYONE_TARGET_ID], n.lower()))

    approval_required = share_approval_required(agent_type) and not actor_is_admin
    out: dict[str, dict[str, Any]] = {}
    for agent_id in agent_ids:
        got = granted.get(agent_id, set())
        declined = rejected.get(agent_id, set()) - got - pending.get(agent_id, set())
        out[agent_id] = {
            "visibility": visibility_from_group_ids(got),
            "groups": labels(got),
            "pending": labels(pending.get(agent_id, set()) - got),
            "rejected": labels(declined),
            "rejected_notes": {
                names.get(gid, gid): note for gid, note in decline_notes.get(agent_id, {}).items() if gid in declined
            },
            "approval_required": approval_required,
        }
    return out
