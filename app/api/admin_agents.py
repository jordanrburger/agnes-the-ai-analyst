"""Admin actions on agents — the two things an admin does to an agent they do
not own (TCRD-282 / TCRD-283 item 5).

`/api/v1/agents` (`app/api/agents_admin.py`) is OWNER-scoped by design: an
admin may read a foreign agent there but every mutation answers 403
`agent_not_owned`, and its only carve-out is the system memory-curator
profile. That is the right rule for the owner's builder — and it left an
admin with no way to act on a leaver's agents, whose agent PATs kept
authenticating (an agent PAT checks that the agent row exists, not that its
owner still does anything).

Two verbs, both `require_admin`, both audited under their own action so the
trail says an ADMIN did it and to whom. Both are plain ``def``: synchronous
repository work and an object-store cascade, zero ``await``s, so they run on
the worker pool rather than the event loop:

  * ``POST /api/admin/agents/{agent_id}/revoke-tokens`` — kill every live PAT
    minted for the agent, keep the agent. The offboarding move when the agent
    itself should survive for a successor.
  * ``DELETE /api/admin/agents/{agent_id}`` — the owner's own delete, done by
    an admin: soft-delete, revoke its PATs, cascade its webhooks / artifacts /
    memories / schedules, drop its sharing grants. Refuses the seeded default
    agent exactly as the owner route does — it is the plain chat's identity.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.people_models import AgentRefOut
from app.auth.access import can_access, require_admin
from app.auth.pat_resolver import pat_is_expired
from app.auth.super_admin import guard_protected_account, require_super_admin_not_agent_token
from app.resource_types import ResourceType
from app.services.agent_share_preview import SharePreview, build_share_preview
from app.services.admin_agents_inventory import (
    AdminAgentsInventory,
    AgentShareHistory,
    build_inventory,
    build_share_history,
)
from src.agent_tool_preflight import ToolsetOut, resolve_agent_toolset
from src.audit_helpers import log_safe
from src.repositories import access_token_repo, agents_repo, resource_grants_repo, users_repo
from src.service_accounts import is_system_identity

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/agents", tags=["admin-agents"])


class AdminAgentTokensRevoked(BaseModel):
    agent_id: str
    revoked: int


class AdminAgentTransferRequest(BaseModel):
    new_owner_user_id: str = Field(min_length=1)


class AdminAgentTransferred(BaseModel):
    agent_id: str
    owner_id: str
    owner_name: str | None = None
    slug: str
    previous_owner_id: str
    revoked_tokens: int
    shared_groups: int
    detached_agents: list[AgentRefOut] = Field(
        default_factory=list,
        description="The agents that sat under this one; they stay with their owner and no longer sit under it.",
    )
    detached_from: AgentRefOut | None = Field(
        default=None,
        description="The agent this one sat under before the transfer; it no longer sits under it and now sits in the new owner's unit.",
    )


@router.get("", response_model=AdminAgentsInventory)
def admin_list_agents(user: dict = Depends(require_admin)) -> Dict[str, Any]:
    """Every agent on the instance, whoever owns it, with its owner's state,
    reach, sharing and live token count — the inventory /admin/agents renders."""
    return build_inventory()


@router.get("/{agent_id}/sharing-history", response_model=AgentShareHistory)
def admin_agent_sharing_history(agent_id: str, user: dict = Depends(require_admin)) -> Dict[str, Any]:
    """Who asked to share this agent with which group, who approved, declined
    or removed it, and why — newest first. Backs the agent panel on
    /admin/agents."""
    if agents_repo().get_by_id(agent_id) is None:
        raise HTTPException(status_code=404, detail="agent_not_found")
    return build_share_history(agent_id)


@router.get("/{agent_id}/share-preview", response_model=SharePreview)
def admin_agent_share_preview(
    agent_id: str,
    group_id: str = Query(..., min_length=1),
    show_all: bool = Query(False, alias="all", description="List every row of an open-ended area, not the first 50."),
    user: dict = Depends(require_admin),
) -> Dict[str, Any]:
    """What an admin approves by letting one group use this agent: the data
    packages, collections, memory domains, skills and connections the group
    would reach through the owner's access, with what is inside them, what
    the group already holds, and what acts as the owner or can change data.
    `group_id` is a group id, or the Everyone carrier / `everyone` sentinel."""
    from src.grant_scopes import EVERYONE_TARGET_ID, EVERYONE_TARGET_LABEL, carrier_group_id
    from src.repositories import user_groups_repo

    agent = agents_repo().get_by_id(agent_id)
    if not agent or agent.get("deleted_at") is not None:
        raise HTTPException(status_code=404, detail="agent_not_found")
    is_everyone = group_id == EVERYONE_TARGET_ID or group_id == carrier_group_id()
    if is_everyone:
        group_name = EVERYONE_TARGET_LABEL
    else:
        group = user_groups_repo().get(group_id)
        if not group:
            raise HTTPException(status_code=404, detail="group_not_found")
        from app.auth.group_sources import group_labels

        group_name = group_labels.group_label(group) or group_id
    return build_share_preview(agent, group_id, group_name, is_everyone, show_all)


def _load_live_agent(agent_id: str) -> Dict[str, Any]:
    row = agents_repo().get_by_id(agent_id)
    if not row or row.get("deleted_at") is not None:
        raise HTTPException(status_code=404, detail={"code": "agent_not_found", "message": "no such agent"})
    return row


def _load_agent_for_delete(agent_id: str) -> Dict[str, Any]:
    """Like `_load_live_agent`, but a SOFT-DELETED row is accepted: the delete
    below is several independent writes (soft-delete, token revocation, the
    resource cascade, grant cleanup), so a failure after the first one leaves
    a half-deleted agent whose retry must be able to finish the job rather
    than 404 on the tombstone. Only a row that never existed is a 404."""
    row = agents_repo().get_by_id(agent_id)
    if not row:
        raise HTTPException(status_code=404, detail={"code": "agent_not_found", "message": "no such agent"})
    return row


def _audit_tools_inspection(
    admin_id: str, agent_id: str, person_id: str | None, surface: str, engine: str | None, result: str
) -> None:
    log_safe(
        user_id=admin_id,
        action="admin.agent_tools_inspect",
        resource=f"agent:{agent_id}",
        params={"agent_id": agent_id, "evaluated_user_id": person_id, "surface": surface, "engine": engine},
        result=result,
    )


def _inspected_person(identifier: str) -> Dict[str, Any] | None:
    users = users_repo()
    return users.get_by_id(identifier) or users.get_by_email(identifier)


@router.get("/{agent_id}/tools", response_model=ToolsetOut)
def admin_agent_tools(
    agent_id: str,
    person: str = Query(..., alias="user", description="User id or email whose tools are inspected"),
    surface: Literal["interactive", "api"] = "interactive",
    admin: dict = Depends(require_admin),
) -> ToolsetOut:
    """The passthrough tools a named person would have on this agent, each with a reason when one is missing.

    Read-only diagnostic for an admin. It evaluates the named person's
    identity the way a run starts for them, and has no execution path: no
    token, session, upstream call or rate-limit allowance is used. The result
    is the same sanitized shape the person gets from
    `GET /api/v1/agents/{slug}/tools`, plus `evaluated_user_id`. Audited as
    `admin.agent_tools_inspect`.
    """
    try:
        agent = _load_live_agent(agent_id)
    except HTTPException:
        _audit_tools_inspection(admin["id"], agent_id, None, surface, None, "agent_not_found")
        raise
    row = _inspected_person(person)
    if row is None:
        _audit_tools_inspection(admin["id"], agent_id, None, surface, None, "user_not_found")
        raise HTTPException(status_code=404, detail={"code": "user_not_found", "message": "no such user"})
    person_id = str(row["id"])
    if not bool(row.get("active", True)):
        _audit_tools_inspection(admin["id"], agent_id, person_id, surface, None, "user_inactive")
        raise HTTPException(status_code=409, detail={"code": "user_inactive", "message": "that user is deactivated"})
    if agents_repo().get_runnable_by_slug(person_id, agent_id) is None or not can_access(
        person_id, ResourceType.CHAT.value, "chat"
    ):
        _audit_tools_inspection(admin["id"], agent_id, person_id, surface, None, "agent_not_runnable_by_user")
        raise HTTPException(
            status_code=409,
            detail={"code": "agent_not_runnable_by_user", "message": "that user cannot run this agent"},
        )
    toolset = resolve_agent_toolset(
        agent,
        evaluated_user_id=person_id,
        surface=surface,
        viewer="admin",
        include_evaluated_user=True,
    )
    _audit_tools_inspection(admin["id"], agent_id, person_id, surface, toolset.engine, toolset.check)
    return toolset


@router.post("/{agent_id}/revoke-tokens", response_model=AdminAgentTokensRevoked)
def admin_revoke_agent_tokens(agent_id: str, user: dict = Depends(require_admin)) -> Dict[str, Any]:
    """Revoke every live agent PAT minted for this agent; the agent stays."""
    row = _load_live_agent(agent_id)
    tokens = access_token_repo()
    # Every unrevoked row is revoked (an expired credential is still debris),
    # but only the ones that were LIVE — unrevoked and unexpired, the shared
    # `pat_is_expired` reading — are reported, so the answer and the audit row
    # agree with the inventory's own count.
    live = [t for t in tokens.list_for_agent(agent_id, include_revoked=False) or [] if not pat_is_expired(t)]
    tokens.revoke_for_agent(agent_id)
    log_safe(
        user_id=user["id"],
        action="agent.admin_tokens_revoke",
        resource=f"agent:{agent_id}",
        params={"owner_id": row.get("owner_user_id"), "revoked": len(live)},
    )
    return {"agent_id": agent_id, "revoked": len(live)}


@router.delete("/{agent_id}", status_code=204)
def admin_delete_agent(agent_id: str, user: dict = Depends(require_admin)) -> None:
    """The owner's delete, performed by an admin — same cascade, own audit action."""
    # The cascade helper is the owner route's own, imported so the two deletes
    # can never drift apart in what they clean up.
    import anyio

    from app.api.agents_admin import _cascade_delete_agent_resources, agent_delete_fence, end_runners
    from src.repositories import chat_session_repo

    row = _load_agent_for_delete(agent_id)
    if row.get("is_default"):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "default_agent_undeletable",
                "message": "the seeded default agent is the plain chat's identity and cannot be deleted",
            },
        )
    # A platform component (the memory curator, the semantic drafter) runs as
    # an agent owned by a synthetic system account. Deleting one from the
    # inventory would remove a piece of the platform in one click — refused,
    # like the default. Deliberately BROADER than the owner route's
    # `_is_admin_manageable_system_agent` (which lets an admin edit the
    # memory curator's profile): editing a system profile is maintenance,
    # deleting it is not, so every system-owned agent is protected here.
    if is_system_identity(users_repo().get_by_id(row.get("owner_user_id") or "")):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "system_agent_undeletable",
                "message": "this agent is part of the platform, not a person's",
            },
        )
    # Soft-delete FIRST, as the owner route does: the PAT resolver refuses a
    # token whose agent row is soft-deleted, so from this line on no credential
    # of this agent authenticates whatever happens below. On a retry of a
    # half-finished delete the row is already a tombstone and this is a no-op.
    if row.get("deleted_at") is None:
        with agent_delete_fence(agent_id):
            agents_repo().soft_delete(agent_id)
    from app.services.agent_share_notify import sync_owner_declines

    sync_owner_declines(agent_id)
    anyio.from_thread.run(end_runners, agent_id, chat_session_repo())
    # The cleanup steps are independent writes and each is idempotent (revoke
    # of already-revoked rows, deletes of already-deleted rows). If one fails,
    # the audit row says so and the caller gets a retryable 500 — and because
    # `_load_agent_for_delete` accepts the tombstone, the retry resumes here.
    try:
        access_token_repo().revoke_for_agent(agent_id)
        _cascade_delete_agent_resources(agent_id)
        resource_grants_repo().delete_by_resource(ResourceType.AGENT.value, agent_id)
    except Exception as exc:  # noqa: BLE001 — recorded, then surfaced as retryable
        logger.exception("admin agents: cleanup incomplete for %s", agent_id)
        log_safe(
            user_id=user["id"],
            action="agent.admin_delete",
            resource=f"agent:{agent_id}",
            params={"owner_id": row.get("owner_user_id"), "name": row.get("name"), "cleanup_complete": False},
        )
        raise HTTPException(
            status_code=500,
            detail={
                "code": "agent_cleanup_incomplete",
                "message": "the agent is deleted and its tokens are dead, but cleanup did not finish — retry the delete",
            },
        ) from exc
    log_safe(
        user_id=user["id"],
        action="agent.admin_delete",
        resource=f"agent:{agent_id}",
        params={"owner_id": row.get("owner_user_id"), "name": row.get("name"), "cleanup_complete": True},
    )


def _transfer_refusal(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _notify_new_owner(agent: dict[str, Any], new_owner_id: str, admin_id: str) -> None:
    try:
        from datetime import UTC, datetime

        from app.notifications import publish_notification
        from src.notification_wording import person_name, row_body

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        publish_notification(
            new_owner_id,
            {
                "kind": "agent_transferred",
                "title": " ".join((agent.get("name") or "An agent").split()),
                "body": row_body("Now yours", person_name(users_repo().get_by_id(admin_id), "An admin")),
                "url": f"/agents?open={agent['id']}",
                "event_key": f"agent_transferred:{agent['id']}:{new_owner_id}:{stamp}",
                "target_type": "agent",
                "target_id": agent["id"],
            },
        )
    except Exception:
        logger.warning("admin agents: new-owner notice failed for %s", agent.get("id"), exc_info=True)


def _transfer(agent_id: str, *, from_user_id: str, to_user_id: str, slug: str) -> dict[str, Any] | None:
    from src.repositories import agent_place_repo, use_pg

    if not use_pg():
        moved = agents_repo().transfer_owner(agent_id, from_user_id=from_user_id, to_user_id=to_user_id, slug=slug)
        return {"parent": None, "children": []} if moved else None
    return agent_place_repo().transfer_owner(agent_id, from_user_id=from_user_id, to_user_id=to_user_id, slug=slug)


@router.post("/{agent_id}/transfer-ownership", response_model=AdminAgentTransferred)
def admin_transfer_agent(
    agent_id: str, body: AdminAgentTransferRequest, user: dict = Depends(require_super_admin_not_agent_token)
) -> dict[str, Any]:
    """Hand an agent to another active person.

    The agent keeps its configuration, schedules, memories and the groups it
    is shared with, and its run history moves to the new owner. Its address (slug) is kept unless the new owner already
    uses it, in which case it gets the next free one. Its webhooks are removed,
    since they post to addresses the old owner chose. Every scope row the old
    owner authorised is re-attributed to the new owner, so the agent reaches
    only what the new owner can; rows an admin granted it directly stay. Its
    live agent PATs are revoked, since they were issued by the old owner. The
    new owner gets an Inbox notice. Audited as ``agent.admin_transfer``.
    Refuses the seeded default agent, platform agents, an unknown or
    deactivated person, and the current owner. The agents that sat under it
    stay with their owner and no longer sit under it, and each stays in the
    unit it was in: a unit it followed from this agent becomes its own, and
    one that sat in an agent-led unit, which it leaves, keeps the unit that
    agent-led unit sits in; they are listed in ``detached_agents``. The agent itself no longer
    sits under the agent it sat under, named in ``detached_from``, and takes
    its place from the new owner: it sits in the new owner's unit, leads no
    agent-led unit and has no backup until the new owner names one. The
    transfer is all or nothing: a refused one leaves every link as it was.
    """
    from app.api.agents_builder_shared import _DEFAULT_AGENT_SLUG, _looks_like_agent_id, _unique_slug

    row = _load_live_agent(agent_id)
    if row.get("is_default"):
        raise _transfer_refusal(
            400, "default_agent_untransferable", "the built-in agent stays with its account and cannot be transferred"
        )
    users = users_repo()
    old_owner_id = str(row.get("owner_user_id") or "")
    if is_system_identity(users.get_by_id(old_owner_id)):
        raise _transfer_refusal(
            400, "system_agent_untransferable", "this agent is part of the platform, not a person's"
        )
    guard_protected_account(old_owner_id, user)
    new_owner = users.get_by_id(body.new_owner_user_id)
    if new_owner is None:
        raise _transfer_refusal(404, "user_not_found", "no such user")
    if is_system_identity(new_owner):
        raise _transfer_refusal(400, "system_user_cannot_own", "a platform account cannot own a person's agent")
    new_owner_id = str(new_owner["id"])
    if new_owner_id == old_owner_id:
        raise _transfer_refusal(409, "already_owner", "that person already owns this agent")
    if not bool(new_owner.get("active", True)):
        raise _transfer_refusal(409, "user_inactive", "that user is deactivated")

    import duckdb
    from sqlalchemy import exc as sa_exc

    slug = str(row.get("slug") or "agent")
    if (
        slug == _DEFAULT_AGENT_SLUG
        or _looks_like_agent_id(slug)
        or agents_repo().get_by_slug(new_owner_id, slug, include_deleted=True) is not None
    ):
        slug = _unique_slug(slug, new_owner_id)
    live = [
        t for t in access_token_repo().list_for_agent(agent_id, include_revoked=False) or [] if not pat_is_expired(t)
    ]
    try:
        place = _transfer(agent_id, from_user_id=old_owner_id, to_user_id=new_owner_id, slug=slug)
    except (duckdb.ConstraintException, sa_exc.IntegrityError):
        place = None
    if place is None:
        raise _transfer_refusal(409, "agent_changed", "the agent changed while it was being transferred — try again")
    detached = place["children"]
    shared_groups = {
        str(g["group_id"])
        for g in resource_grants_repo().list_all(resource_type=ResourceType.AGENT.value)
        if str(g.get("resource_id")) == agent_id
    }

    from app.services.agent_share_notify import sync_owner_declines

    sync_owner_declines(agent_id)
    _notify_new_owner(row, new_owner_id, user["id"])
    log_safe(
        user_id=user["id"],
        action="agent.admin_transfer",
        resource=f"agent:{agent_id}",
        params={
            "from_owner_id": old_owner_id,
            "to_owner_id": new_owner_id,
            "previous_slug": row.get("slug"),
            "slug": slug,
            "revoked_tokens": len(live),
            "shared_groups": len(shared_groups),
            "detached": len(detached),
            "detached_from": (place["parent"] or {}).get("id"),
        },
    )
    return {
        "agent_id": agent_id,
        "owner_id": new_owner_id,
        "owner_name": new_owner.get("name") or new_owner.get("email"),
        "slug": slug,
        "previous_owner_id": old_owner_id,
        "revoked_tokens": len(live),
        "shared_groups": len(shared_groups),
        "detached_agents": detached,
        "detached_from": place["parent"],
    }
