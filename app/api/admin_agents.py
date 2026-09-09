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

from fastapi import APIRouter, Depends, HTTPException

from app.auth.access import require_admin
from app.auth.pat_resolver import pat_is_expired
from app.resource_types import ResourceType
from src.audit_helpers import log_safe
from src.repositories import access_token_repo, agents_repo, resource_grants_repo, users_repo
from src.service_accounts import is_system_identity

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/agents", tags=["admin-agents"])


def _load_live_agent(agent_id: str) -> Dict[str, Any]:
    row = agents_repo().get_by_id(agent_id)
    if not row or row.get("deleted_at") is not None:
        raise HTTPException(status_code=404, detail={"code": "agent_not_found", "message": "no such agent"})
    return row


@router.post("/{agent_id}/revoke-tokens")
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

    row = _load_live_agent(agent_id)
    if row.get("is_default"):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "default_agent_undeletable",
                "message": "the seeded default agent is the plain chat's identity and cannot be deleted",
            },
        )
    # A platform component (the memory curator, the semantic drafter) runs as
    # an agent owned by a synthetic system account. The owner route already
    # treats those as machinery, and deleting one from the inventory would
    # remove a piece of the platform in one click — refused, like the default.
    if is_system_identity(users_repo().get_by_id(row.get("owner_user_id") or "")):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "system_agent_undeletable",
                "message": "this agent is part of the platform, not a person's",
            },
        )
    agents_repo().soft_delete(agent_id)
    # Same belt-and-suspenders order as the owner route: the PAT resolver also
    # rejects a PAT whose agent row is soft-deleted, so a failure past this
    # point cannot leave a live credential behind.
    access_token_repo().revoke_for_agent(agent_id)
    _cascade_delete_agent_resources(agent_id)
    try:
        resource_grants_repo().delete_by_resource(ResourceType.AGENT.value, agent_id)
    except Exception:  # noqa: BLE001 — a dangling grant is visible on /admin/access, a half-delete is not
        logger.warning("admin agents: grant cleanup failed for %s", agent_id, exc_info=True)
    log_safe(
        user_id=user["id"],
        action="agent.admin_delete",
        resource=f"agent:{agent_id}",
        params={"owner_id": row.get("owner_user_id"), "name": row.get("name")},
    )
