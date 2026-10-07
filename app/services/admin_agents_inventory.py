"""The admin inventory of agents — every agent on the instance, whoever owns
it, with the four facts an admin governs it by (TCRD-282 / TCRD-283 item 5).

`/agents` is the OWNER's page and `/api/v1/agents` the owner's API: both list
the caller's own rows plus what was shared to them, so an admin looking for a
colleague's agent found nothing — while `agent` has been a grantable
`ResourceType` all along (an admin could grant what they could not list), and
a leaver's agents, with the agent PATs minted for them, were invisible.

This module is read-only projection over the existing repositories, reached
through the factories so it runs on either app-state backend. It answers, per
agent:

  * who owns it — and whether that person is still active (`users.active`),
    which is what makes "what did this leaver leave behind" a filter rather
    than a memory exercise;
  * what it can reach — an agent runs on its OWNER's authority (owner-intersect,
    `src/agent_scope_intersection.py`), narrowed to what the owner attached, so
    "reach" is expressed relative to the owner, never as rights of its own;
  * who can use it — the groups holding a `ResourceType.AGENT` grant;
  * what credentials it holds — the agent PATs still live for it.

Nothing here writes. The two admin actions live in `app/api/admin_agents.py`.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal

from pydantic import BaseModel

logger = logging.getLogger(__name__)


class AdminAgentReach(BaseModel):
    kind: Literal["all", "narrowed"]
    knowledge: int
    plugins: int
    #: Display names of what the owner attached, for an admin deciding a
    #: share request ("what would this group be able to reach?").
    knowledge_names: list[str] = []
    plugin_names: list[str] = []


class AdminAgentShare(BaseModel):
    group_id: str | None = None
    group: str | None = None
    requirement: str
    granted_by: str | None = None
    granted_at: str | None = None
    source: str | None = None


class AdminAgentPendingShare(BaseModel):
    """One owner request to share this agent with a group, waiting for an
    admin (Track C6). Decided in place with ``PATCH
    /api/admin/share-requests/{request_id}``."""

    request_id: str
    group_id: str | None = None
    group: str
    requested_by_email: str | None = None
    requested_by_owner: bool = False
    is_everyone: bool = False
    created_at: str | None = None


class AdminAgentRow(BaseModel):
    id: str
    name: str
    slug: str | None = None
    role: str
    status: str
    is_default: bool
    owner_id: str | None = None
    owner_email: str | None = None
    owner_name: str | None = None
    owner_state: Literal["unknown", "missing", "system", "active", "deactivated"]
    reach: AdminAgentReach
    shares: list[AdminAgentShare]
    shares_known: bool
    pending_shares: list[AdminAgentPendingShare] = []
    live_tokens: int
    tokens_known: bool
    updated_at: str | None = None


class AdminAgentsInventory(BaseModel):
    rows: list[AdminAgentRow]
    total: int
    leaver_count: int
    leaver_tokens: int
    owners: int
    approvals_enabled: bool = False
    pending_total: int | None = 0


def _token_is_live(token: Dict[str, Any]) -> bool:
    """Unrevoked and unexpired — the shared `pat_is_expired` reading of
    ``expires_at`` (datetime on Postgres, ISO text on DuckDB, naive or aware),
    so this page and the revoke verb count the same tokens."""
    from app.auth.pat_resolver import pat_is_expired

    return token.get("revoked_at") is None and not pat_is_expired(token)


def live_agent_tokens_by_agent() -> Dict[str, int]:
    """`{agent_id: live PAT count}` — one read of the token table, never a
    per-agent query. A token counts while it is unrevoked and unexpired."""
    from src.repositories import access_token_repo

    counts: Dict[str, int] = {}
    for token in access_token_repo().list_all() or []:
        agent_id = token.get("agent_id")
        if not agent_id or not _token_is_live(token):
            continue
        counts[agent_id] = counts.get(agent_id, 0) + 1
    return counts


def reach_of(agent: Dict[str, Any]) -> Dict[str, Any]:
    """How far the agent's authority extends, RELATIVE TO ITS OWNER.

    `all` — every mode column is `'all'`: the runtime passes the owner's
    identity straight through (`agent_is_passthrough`), so the agent reaches
    exactly what its owner reaches — the seeded default is the common case.
    `narrowed` — some mode is not `'all'`, so the runtime intersects. The MODES
    decide, not the attachments: the builder flips a mode to `'selected'`
    whenever the owner attaches something (v122 backfilled older rows), and a
    legacy row with attachments but all-`'all'` modes is enforced as
    passthrough, so labelling it narrowed would understate its reach. The
    attachment counts ride along as detail. Either way the agent never exceeds
    its owner; that is the invariant the page's copy leans on.
    """
    modes = (
        agent.get("plugins_mode"),
        agent.get("connections_mode"),
        agent.get("tables_mode"),
        agent.get("memory_mode"),
    )
    knowledge = agent.get("knowledge") or []
    plugins = agent.get("plugins") or []
    connections = agent.get("connections") or []
    narrowed = any(m != "all" for m in modes)
    return {
        "kind": "narrowed" if narrowed else "all",
        "knowledge": len(knowledge),
        "plugins": len(plugins) + len(connections),
    }


def build_inventory() -> Dict[str, Any]:
    """Rows for `/admin/agents`, plus the aggregates its strip and facets read.

    Every subsystem is read once, batched: agents, their scope rows, all
    users, all agent grants, all groups, all tokens. That is six whole-table
    reads per page load — fine at the scale an admin console runs at today;
    if an instance ever holds tokens or users in the hundreds of thousands,
    the fix is a filtered projection per repository (tokens by agent, users by
    id), not per-row queries. A failure in one of the
    side reads (tokens, grants) degrades THAT column to "unknown" rather than
    taking the page down — the list of agents is the fact the admin came for.
    """
    from app.api.agents_builder_shared import _connection_ids, _decode, _hydrate_builder_axes
    from src.repositories import agents_repo, resource_grants_repo, user_groups_repo, users_repo
    from src.service_accounts import is_system_identity

    repo = agents_repo()
    raw_rows = repo.list_for_admin()
    scope_by_agent = repo.get_scope_for_agents([r["id"] for r in raw_rows]) if raw_rows else {}

    users_by_id: Dict[str, Dict[str, Any]] = {}
    users_known = True
    try:
        users_by_id = {str(u["id"]): u for u in users_repo().list_all() or []}
    except Exception:  # noqa: BLE001 — owner labels degrade to ids, the list still renders
        users_known = False
        logger.exception("admin agents: users read failed; owner state will read as unknown")

    groups: Dict[str, str] = {}
    grants_by_agent: Dict[str, List[Dict[str, Any]]] = {}
    grants_known = True
    try:
        groups = {g["id"]: g.get("name") or g["id"] for g in user_groups_repo().list_all() or []}
        for g in resource_grants_repo().list_all(resource_type="agent") or []:
            assigner = users_by_id.get(str(g.get("assigned_by") or "")) or {}
            grants_by_agent.setdefault(str(g.get("resource_id")), []).append(
                {
                    "group_id": g.get("group_id"),
                    "group": groups.get(g.get("group_id"), g.get("group_id")),
                    "requirement": g.get("requirement") or "available",
                    "granted_by": assigner.get("name")
                    or assigner.get("email")
                    or (g.get("assigned_by") if "@" in str(g.get("assigned_by") or "") else None),
                    "granted_at": str(g["assigned_at"]) if g.get("assigned_at") is not None else None,
                    "source": g.get("source"),
                }
            )
    except Exception:  # noqa: BLE001
        grants_known = False
        logger.exception("admin agents: grants read failed; 'who can use it' will read as unknown")

    from src.repositories import use_pg

    approvals_enabled = use_pg()
    pending_by_agent: Dict[str, List[Dict[str, Any]]] = {}
    pending_total: int | None = 0
    if approvals_enabled:
        try:
            from src.grant_scopes import EVERYONE_TARGET_LABEL, carrier_group_id
            from src.repositories import share_requests_repo

            carrier = carrier_group_id()
            owner_by_agent = {str(r["id"]): r.get("owner_user_id") for r in raw_rows}
            pending_rows, _ = share_requests_repo().list_for_admin(status=["pending"], limit=500)
            granted_pairs = {
                (agent_id, share["group_id"]) for agent_id, shares in grants_by_agent.items() for share in shares
            }
            for req in pending_rows:
                if req.get("resource_type") != "agent":
                    continue
                if (str(req.get("resource_id")), req.get("requested_group_id")) in granted_pairs:
                    continue
                gid = req.get("requested_group_id")
                requester = users_by_id.get(str(req.get("requested_by") or "")) or {}
                pending_by_agent.setdefault(str(req.get("resource_id")), []).append(
                    {
                        "request_id": req["id"],
                        "group_id": gid,
                        "group": EVERYONE_TARGET_LABEL if gid == carrier else groups.get(gid) or gid or "",
                        "requested_by_email": requester.get("email") or req.get("requested_by"),
                        "requested_by_owner": req.get("requested_by")
                        == owner_by_agent.get(str(req.get("resource_id"))),
                        "is_everyone": gid == carrier,
                        "created_at": str(req["created_at"]) if req.get("created_at") is not None else None,
                    }
                )
        except Exception:  # noqa: BLE001
            pending_total = None
            logger.exception("admin agents: share-request read failed; pending approvals will not show")

    tokens_known = True
    try:
        live_tokens = live_agent_tokens_by_agent()
    except Exception:  # noqa: BLE001
        tokens_known = False
        live_tokens = {}
        logger.exception("admin agents: token read failed; token counts will read as unknown")

    rows: List[Dict[str, Any]] = []
    for raw in raw_rows:
        knowledge, plugins = _hydrate_builder_axes(
            raw["id"],
            _decode(raw.get("knowledge"), []),
            _decode(raw.get("plugins"), []),
            scope_rows=scope_by_agent.get(raw["id"], []),
        )
        owner = users_by_id.get(str(raw.get("owner_user_id") or ""))
        owner_active = bool(owner.get("active", True)) if owner else False
        # A synthetic system account (`app/auth/system_users.py`, e.g. the
        # memory curator) is not a person and cannot leave; the row says so
        # rather than listing a robot under a colleague's column.
        owner_is_system = is_system_identity(owner)
        shares = sorted(grants_by_agent.get(raw["id"], []), key=lambda g: str(g["group"]).lower())
        rows.append(
            {
                "id": raw["id"],
                "name": raw.get("name") or raw["id"],
                "slug": raw.get("slug"),
                "role": raw.get("role") or "",
                "status": raw.get("status") or "draft",
                "is_default": bool(raw.get("is_default")),
                "owner_id": raw.get("owner_user_id"),
                "owner_email": (owner or {}).get("email"),
                "owner_name": (owner or {}).get("name") or (owner or {}).get("email") or raw.get("owner_user_id"),
                # `missing` — a SUCCESSFUL, exhaustive users read that lacks this
                # owner id (a hard-deleted account); shown apart from
                # `deactivated` because the two need different next steps.
                # `unknown` — the users read itself failed, so nothing can be
                # said about any owner; never counted as a leaver.
                "owner_state": (
                    "unknown"
                    if not users_known
                    else "missing"
                    if owner is None
                    else "system"
                    if owner_is_system
                    else "active"
                    if owner_active
                    else "deactivated"
                ),
                "reach": reach_of(
                    {
                        **raw,
                        "knowledge": knowledge,
                        "plugins": plugins,
                        "connections": _connection_ids(scope_by_agent.get(raw["id"], [])),
                    }
                ),
                "shares": shares,
                "shares_known": grants_known,
                "pending_shares": pending_by_agent.get(raw["id"], []),
                "live_tokens": live_tokens.get(raw["id"], 0),
                "tokens_known": tokens_known,
                "updated_at": str(raw["updated_at"]) if raw.get("updated_at") is not None else None,
            }
        )

    # What a leaver LEFT BEHIND that an admin can act on. The seeded default is
    # the account's own chat identity — it cannot be deleted and dies with the
    # account — so it only counts while it still holds a live token to revoke;
    # otherwise the strip would invite action on a row that offers none.
    leaver_rows = [
        r for r in rows if r["owner_state"] in ("deactivated", "missing") and (not r["is_default"] or r["live_tokens"])
    ]
    return {
        "rows": rows,
        "total": len(rows),
        "leaver_count": len(leaver_rows),
        "leaver_tokens": sum(r["live_tokens"] for r in leaver_rows),
        "owners": len({r["owner_id"] for r in rows}),
        "approvals_enabled": approvals_enabled,
        "pending_total": None if pending_total is None else sum(len(r["pending_shares"]) for r in rows),
    }


class AgentShareEvent(BaseModel):
    kind: Literal["requested", "added", "approved", "declined", "withdrawn", "removed"]
    at: str | None = None
    actor: str | None = None
    group: str
    note: str | None = None
    via: str | None = None
    request_id: str | None = None
    pending: bool = False
    is_everyone: bool = False


class AgentShareHistory(BaseModel):
    agent_id: str
    approvals_enabled: bool
    events: list[AgentShareEvent]


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def build_share_history(agent_id: str) -> Dict[str, Any]:
    from src.grant_scopes import EVERYONE_TARGET_LABEL, carrier_group_id
    from src.repositories import audit_repo, share_requests_repo, use_pg, user_groups_repo, users_repo

    carrier = carrier_group_id()
    groups = {g["id"]: g.get("name") or g["id"] for g in user_groups_repo().list_all() or []}

    def group_name(gid: str | None) -> str:
        if gid is None:
            return ""
        return EVERYONE_TARGET_LABEL if gid == carrier else groups.get(gid, "a deleted group")

    people: Dict[str, str] = {}

    def person(uid: Any) -> str | None:
        return people.get(str(uid)) if uid else None

    events: List[Dict[str, Any]] = []
    approvals_enabled = use_pg()
    if approvals_enabled:
        rows, _ = share_requests_repo().list_for_admin(resource_type="agent", resource_id=agent_id, limit=500)
        for r in rows:
            gid = r["requested_group_id"]
            base = {"group": group_name(gid), "request_id": r["id"], "is_everyone": gid == carrier}
            events.append(
                {
                    **base,
                    "kind": "requested",
                    "at": _iso(r.get("created_at")),
                    "_actor_id": r.get("requested_by"),
                    "pending": r["status"] == "pending",
                }
            )
            if r["status"] != "pending":
                kind = {"approved": "approved", "rejected": "declined"}.get(r["status"], "withdrawn")
                events.append(
                    {
                        **base,
                        "kind": kind,
                        "at": _iso(r.get("decided_at")),
                        "_actor_id": r.get("decided_by"),
                        "note": r.get("note"),
                    }
                )
    removals, _ = audit_repo().query(action="agent.share_removed", resource=f"agent:{agent_id}", limit=500)
    for a in removals:
        params = a.get("params") or {}
        if isinstance(params, str):
            import json

            try:
                params = json.loads(params)
            except ValueError:
                params = {}
        events.append(
            {
                "kind": "removed",
                "at": _iso(a.get("timestamp")),
                "_actor_id": a.get("user_id"),
                "group": group_name(params.get("group_id")),
                "via": params.get("via"),
            }
        )
    actor_ids = sorted({str(e["_actor_id"]) for e in events if e.get("_actor_id")})
    infos = users_repo().get_info_by_ids(actor_ids) if actor_ids else {}
    for uid in actor_ids:
        info = infos.get(uid) or {}
        people[uid] = info.get("name") or info.get("email") or "a former user"
    for e in events:
        e["actor"] = person(e.pop("_actor_id", None))
    events.sort(key=lambda e: e.get("at") or "", reverse=True)
    return {"agent_id": agent_id, "approvals_enabled": approvals_enabled, "events": events}
