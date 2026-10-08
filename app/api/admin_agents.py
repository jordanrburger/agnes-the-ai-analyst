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

No transfer-of-ownership verb here on purpose: `agents.slug` is unique PER
OWNER and `agent_scope.granted_by` records who authorised each row, so moving
an agent to another person is a design question (slug collisions, whose
authority the scope now runs on), not a column update. The page says so.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.pat_resolver import pat_is_expired
from app.resource_types import ResourceType
from app.services.agent_share_preview import SharePreview, build_share_preview
from app.services.admin_agents_inventory import (
    AdminAgentsInventory,
    AgentShareHistory,
    build_inventory,
    build_share_history,
)
from src.audit_helpers import log_safe
from src.repositories import access_token_repo, agents_repo, resource_grants_repo, users_repo
from src.service_accounts import is_system_identity

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/agents", tags=["admin-agents"])


class AdminAgentTokensRevoked(BaseModel):
    agent_id: str
    revoked: int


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
        group_name = group.get("name") or group_id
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
    from app.api.agents_admin import _cascade_delete_agent_resources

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
        agents_repo().soft_delete(agent_id)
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
