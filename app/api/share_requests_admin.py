"""Admin API for the agent-sharing approval queue (Track C6).

  GET   /api/admin/share-requests        require_admin
  PATCH /api/admin/share-requests/{id}   require_admin  -- {"decision": "approve"|"reject"}

The decision rides in the body rather than a verb path segment, mirroring
the existing moderation precedent this router follows on purpose:
``PATCH /api/v1/agents/{agent_id}/memories/{memory_id}`` with an ``action``
field (``app/api/agents_admin.py``'s ``MemoryActionRequest`` /
``_MEMORY_ACTIONS``) — see ``tests/test_api_design_rules.py::
test_no_new_verbs_in_path``, which forbids a new verb-segment in a path.

A non-admin owner's ``PUT /api/sharing/agent/{id}`` queues a
``share_requests`` row instead of writing the ``resource_grants`` row
immediately (``app/services/library_sharing.py::set_shares``). Approve here
is the ONLY place that write actually lands — via the same
``resource_grants_repo().ensure_grant`` the admin-curated ``/admin/access``
layer uses, so an approved share reaches the grantee through the exact same
mechanism C2.3's shared-agent runtime already honors. Reject leaves no
grant.

PG-only (A3 ratchet): every route here resolves ``share_requests_repo()``,
which raises ``RequiresPostgresBackend`` (translated to a ``501`` by the
app-wide handler in ``app/main.py``) on a DuckDB-backed instance — the
approval queue is not available there, same as the rest of the fact-graph
build order's admin surfaces.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth.access import require_admin, require_admin_not_agent_token
from app.cursor import MAX_OFFSET
from app.services.admin_queue_notify import refreshes_admin_queue
from app.services.agent_share_notify import notify_decision, notify_shared_with_you
from app.services.library_sharing import agent_template, close_requests_covered_by_everyone, release_store_review
from src.grant_scopes import EVERYONE, carrier_group_id
from src.repositories import (
    agents_repo,
    audit_repo,
    resource_grants_repo,
    share_requests_repo,
    store_entities_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.service_accounts import refuse_service_account_right

#: What this module is, to `resource_grants.source` (src/grant_sources.py).
GRANT_SOURCE = "share_request"

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/share-requests", tags=["share-requests"])

# Wire vocabulary mirrors MemoryActionRequest's "approve"/"archive" shape
# (present-tense verb IN THE BODY, never in the path). Maps to the stored
# `share_requests.status` values, which stay past-tense ("approved" /
# "rejected") to read correctly as a noun-state once decided.
_DECISIONS = frozenset({"approve", "reject"})
_DECISION_TO_STATUS = {"approve": "approved", "reject": "rejected"}


class ShareRequestDecisionRequest(BaseModel):
    decision: str
    note: Optional[str] = Field(default=None, max_length=500)


class ShareRequestItem(BaseModel):
    """One queued (or decided) agent-share request, resolved display fields
    alongside the raw ids — the exact shape ``_serialize`` has always
    returned."""

    id: str
    resource_type: str
    resource_id: str
    resource_name: str
    resource_kind: str = Field(default="agent", description="agent | template (an agent template).")
    resource_description: Optional[str] = None
    requested_group_id: str
    requested_group_name: str
    is_everyone: bool = Field(default=False, description="The request is to share with everyone.")
    member_count: Optional[int] = Field(
        default=None,
        description="People the approval would reach, without the person who asked. None when it could not be counted.",
    )
    requested_by: str
    requested_by_email: str
    requested_by_name: Optional[str] = None
    requested_by_deleted: bool | None = None
    status: str
    decided_by: Optional[str] = None
    decided_by_email: Optional[str] = None
    decided_at: Optional[str] = None
    note: Optional[str] = None
    created_at: Optional[str] = None


class ShareRequestsListResponse(BaseModel):
    data: List[ShareRequestItem]
    total: int
    limit: int
    skip: int


def _audit(actor_id: str, action: str, resource: str, params: Optional[dict] = None) -> None:
    try:
        audit_repo().log(user_id=actor_id, action=action, resource=resource, params=params)
    except Exception:
        # Audit failures must never break the mutation — see app/api/access.py's
        # identical posture.
        logger.warning("audit log failed for %s/%s", action, resource)


def _display_name(resource_type: str, resource_id: str) -> str:
    if resource_type == "agent":
        row = agents_repo().get_by_id(resource_id)
        if row:
            return row.get("name") or resource_id
    if resource_type == "store_entity":
        template = store_entities_repo().get(resource_id)
        if template:
            return template.get("title") or template.get("name") or resource_id
    return resource_id


def _kind_fields(row: Dict[str, Any]) -> Dict[str, Any]:
    if row["resource_type"] != "store_entity":
        return {"resource_kind": "agent", "resource_description": None}
    template = store_entities_repo().get(row["resource_id"]) or {}
    return {"resource_kind": "template", "resource_description": template.get("description") or None}


def _serialize(row: Dict[str, Any]) -> Dict[str, Any]:
    from app.auth.group_sources import group_labels

    group = user_groups_repo().get(row["requested_group_id"])
    requester = users_repo().get_by_id(row["requested_by"])
    decider = users_repo().get_by_id(row["decided_by"]) if row.get("decided_by") else None
    return {
        "id": row["id"],
        "resource_type": row["resource_type"],
        "resource_id": row["resource_id"],
        "resource_name": _display_name(row["resource_type"], row["resource_id"]),
        **_kind_fields(row),
        "requested_group_id": row["requested_group_id"],
        "requested_group_name": group_labels.group_label(group or {}) or row["requested_group_id"],
        "is_everyone": row["requested_group_id"] == carrier_group_id(),
        "requested_by": row["requested_by"],
        "requested_by_email": (requester or {}).get("email") or "",
        "requested_by_name": (requester or {}).get("name") or None,
        "requested_by_deleted": requester is None,
        "status": row["status"],
        "decided_by": row.get("decided_by"),
        "decided_by_email": (decider or {}).get("email") if decider else None,
        "decided_at": str(row["decided_at"]) if row.get("decided_at") else None,
        "note": row.get("note"),
        "created_at": str(row["created_at"]) if row.get("created_at") else None,
    }


@router.get("", response_model=ShareRequestsListResponse)
async def list_share_requests(
    status: Optional[str] = None,
    resource_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    limit: int = 100,
    skip: Annotated[int, Query(le=MAX_OFFSET)] = 0,
    q: Annotated[str | None, Query(max_length=200)] = None,
    user: dict = Depends(require_admin),
):
    """Comma-separated ``status`` (``pending``/``approved``/``rejected``/``withdrawn``),
    e.g. ``?status=pending``. Omitted returns every decision, newest first —
    the queue is also the audit trail of past approve/reject calls. ``q`` keeps
    the requests whose agent or template name, its description or the person
    who asked holds every word, ignoring case and accents."""
    statuses: Optional[List[str]] = None
    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        invalid = [s for s in statuses if s not in ("pending", "approved", "rejected", "withdrawn")]
        if invalid:
            raise HTTPException(status_code=400, detail=f"invalid_status: {invalid}")
    limit = max(1, min(int(limit), 500))
    skip = max(0, int(skip))

    items, total = share_requests_repo().list_for_admin(
        status=statuses, resource_type=resource_type, resource_id=resource_id, limit=limit, skip=skip, q=q
    )
    return {
        "data": _with_member_counts([_serialize(r) for r in items]),
        "total": total,
        "limit": limit,
        "skip": skip,
    }


def _with_member_counts(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    from app.services.admin_agents_inventory import _attach_member_counts

    holders: Dict[str, List[Dict[str, Any]]] = {}
    for item in items:
        holders.setdefault(item["id"], []).append(
            {"group_id": item["requested_group_id"], "is_everyone": item["is_everyone"]}
        )
    _attach_member_counts(holders, {item["id"]: item["requested_by"] for item in items})
    return [{**item, "member_count": holders[item["id"]][0].get("member_count")} for item in items]


def _stale_reason(req: Dict[str, Any]) -> Optional[str]:
    """Why an approve can no longer land, or ``None`` when it still can.

    A request can sit in the queue for days; the world moves on. Plain
    English on purpose: the admin UI shows this string as-is. No trailing
    period, the UI appends its own sentence after it.
    """
    if req["resource_type"] == "store_entity":
        return _template_stale_reason(req)
    if req["resource_type"] != "agent":
        return None
    agent = agents_repo().get_by_id(req["resource_id"])
    if not agent or agent.get("deleted_at"):
        return "This agent has been deleted, so it can no longer be shared. Decline the request instead"
    if not agent.get("is_default") and (agent.get("status") or "draft") != "ready":
        return "This agent is still a draft. Decline the request, the owner can mark it ready and ask again"
    if agent.get("owner_user_id") != req["requested_by"]:
        return "The person who asked no longer owns this agent. Decline the request, the new owner can ask again"
    owner = users_repo().get_by_id(agent["owner_user_id"])
    if owner is None:
        return "This agent has no owner, so it can't answer anyone. Give it a new owner first"
    if owner.get("active") is False:
        who = owner.get("name") or owner.get("email") or "The owner"
        return f"{who}'s account is deactivated, so the agent can't answer anyone. Give it a new owner first"
    group_id = req["requested_group_id"]
    if group_id != carrier_group_id():
        if user_groups_repo().get(group_id) is None:
            return "This group no longer exists. Decline the request instead"
        if not user_group_members_repo().has_membership(req["requested_by"], group_id):
            return "The person who asked is no longer a member of this group. Decline the request, or add them to the group first"
    return None


def _template_stale_reason(req: Dict[str, Any]) -> Optional[str]:
    template = agent_template(req["resource_id"])
    if template is None:
        return "This template has been deleted, so it can no longer be shared. Decline the request instead"
    if template.get("owner_user_id") != req["requested_by"]:
        return "The person who asked no longer owns this template. Decline the request, the new owner can ask again"
    group_id = req["requested_group_id"]
    if group_id != carrier_group_id():
        if user_groups_repo().get(group_id) is None:
            return "This group no longer exists. Decline the request instead"
        if not user_group_members_repo().has_membership(req["requested_by"], group_id):
            return "The person who asked is no longer a member of this group. Decline the request, or add them to the group first"
    return None


def _decide(
    request_id: str,
    *,
    decision: str,
    user: dict,
    note: Optional[str] = None,
    background_tasks: Optional[BackgroundTasks] = None,
) -> Dict[str, Any]:
    if decision == "approved":
        # Re-check BEFORE flipping the row, so a refusal leaves the request
        # pending (the admin can still decline it). Missing/already-decided
        # requests fall through to decide()'s 404 below.
        pending = share_requests_repo().get(request_id)
        if pending is not None and pending["status"] == "pending":
            if pending["resource_type"] == "agent":
                from src.personal_agent.provisioning import is_personal_agent

                if is_personal_agent(pending["resource_id"]):
                    raise HTTPException(status_code=409, detail="personal_agent_not_shareable")
            reason = _stale_reason(pending)
            if reason:
                raise HTTPException(status_code=409, detail=reason)
            refuse_service_account_right(
                pending["requested_group_id"],
                resource_type=pending["resource_type"],
                scope=EVERYONE if pending["requested_group_id"] == carrier_group_id() else None,
            )
    row = share_requests_repo().decide(request_id, status=decision, decided_by=user["id"], note=note)
    if row is None:
        raise HTTPException(status_code=404, detail="share_request_not_found_or_already_decided")

    if decision == "approved":
        # The one write this whole surface exists to gate — the exact same
        # ensure_grant an admin-curated /admin/access write uses, so C2.3's
        # shared-agent runtime honors it identically either way.
        resource_grants_repo().ensure_grant(
            row["requested_group_id"],
            row["resource_type"],
            row["resource_id"],
            assigned_by=user["id"],
            source=GRANT_SOURCE,
            scope=EVERYONE if row["requested_group_id"] == carrier_group_id() else None,
        )
        release_store_review(row["resource_type"], row["resource_id"], background_tasks)
        close_requests_covered_by_everyone(
            row["resource_type"], row["resource_id"], actor_id=user["id"], via="admin_queue"
        )

    _audit(
        user["id"],
        f"share_request.{decision}",
        request_id,
        {
            "resource_type": row["resource_type"],
            "resource_id": row["resource_id"],
            "requested_group_id": row["requested_group_id"],
            "requested_by": row["requested_by"],
            "note": row.get("note"),
        },
    )
    notify_decision(row)
    if decision == "approved":
        notify_shared_with_you(
            row["resource_type"],
            row["resource_id"],
            row["requested_group_id"],
            actor_id=user["id"],
            from_request=True,
        )
    return _serialize(row)


@router.patch("/{request_id}", response_model=ShareRequestItem)
@refreshes_admin_queue
async def decide_share_request(
    request_id: str,
    payload: ShareRequestDecisionRequest,
    background_tasks: BackgroundTasks,
    user: dict = Depends(require_admin_not_agent_token),
):
    if payload.decision not in _DECISIONS:
        raise HTTPException(
            status_code=400,
            detail=f"invalid_decision: must be one of {sorted(_DECISIONS)}, got {payload.decision!r}",
        )
    note = (payload.note or "").strip() or None
    return _decide(
        request_id,
        decision=_DECISION_TO_STATUS[payload.decision],
        user=user,
        note=note,
        background_tasks=background_tasks,
    )
