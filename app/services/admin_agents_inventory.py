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
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _as_datetime(value: Any) -> Optional[datetime]:
    """Token timestamps come back as `datetime` on Postgres and either
    `datetime` or ISO text on DuckDB depending on the writer; compare them
    as one type, and treat the unparseable as "unknown" (not expired)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _token_is_live(token: Dict[str, Any], now: datetime) -> bool:
    if token.get("revoked_at") is not None:
        return False
    expires = _as_datetime(token.get("expires_at"))
    return expires is None or expires > now


def live_agent_tokens_by_agent() -> Dict[str, int]:
    """`{agent_id: live PAT count}` — one read of the token table, never a
    per-agent query. A token counts while it is unrevoked and unexpired."""
    from src.repositories import access_token_repo

    now = datetime.now(timezone.utc)
    counts: Dict[str, int] = {}
    for token in access_token_repo().list_all() or []:
        agent_id = token.get("agent_id")
        if not agent_id or not _token_is_live(token, now):
            continue
        counts[agent_id] = counts.get(agent_id, 0) + 1
    return counts


def reach_of(agent: Dict[str, Any]) -> Dict[str, Any]:
    """How far the agent's authority extends, RELATIVE TO ITS OWNER.

    `all` — every mode column is `'all'` and nothing is attached: the agent
    reaches exactly what its owner reaches (the seeded default is the common
    case). `narrowed` — the owner attached knowledge and/or capabilities, or
    pinned a mode to `'selected'`: the agent reaches a subset of the owner's
    access. Either way it never exceeds the owner; that is the invariant the
    page's copy leans on.
    """
    modes = (
        agent.get("plugins_mode"),
        agent.get("connections_mode"),
        agent.get("tables_mode"),
        agent.get("memory_mode"),
    )
    knowledge = agent.get("knowledge") or []
    plugins = agent.get("plugins") or []
    narrowed = any(m and m != "all" for m in modes) or bool(knowledge) or bool(plugins)
    return {
        "kind": "narrowed" if narrowed else "all",
        "knowledge": len(knowledge),
        "plugins": len(plugins),
    }


def build_inventory() -> Dict[str, Any]:
    """Rows for `/admin/agents`, plus the aggregates its strip and facets read.

    Every subsystem is read once, batched: agents, their scope rows, all
    users, all agent grants, all groups, all tokens. A failure in one of the
    side reads (tokens, grants) degrades THAT column to "unknown" rather than
    taking the page down — the list of agents is the fact the admin came for.
    """
    from app.api.agents_admin import _serialize
    from app.auth.system_users import is_system_account
    from src.repositories import agents_repo, resource_grants_repo, user_groups_repo, users_repo

    repo = agents_repo()
    raw_rows = repo.list_for_admin()
    scope_by_agent = repo.get_scope_for_agents([r["id"] for r in raw_rows]) if raw_rows else {}

    users_by_id: Dict[str, Dict[str, Any]] = {}
    try:
        users_by_id = {str(u["id"]): u for u in users_repo().list_all() or []}
    except Exception:  # noqa: BLE001 — owner labels degrade to ids, the list still renders
        logger.exception("admin agents: users read failed; owners will show as ids")

    groups: Dict[str, str] = {}
    grants_by_agent: Dict[str, List[Dict[str, Any]]] = {}
    grants_known = True
    try:
        groups = {g["id"]: g.get("name") or g["id"] for g in user_groups_repo().list_all() or []}
        for g in resource_grants_repo().list_all(resource_type="agent") or []:
            grants_by_agent.setdefault(str(g.get("resource_id")), []).append(
                {
                    "group_id": g.get("group_id"),
                    "group": groups.get(g.get("group_id"), g.get("group_id")),
                    "requirement": g.get("requirement") or "available",
                }
            )
    except Exception:  # noqa: BLE001
        grants_known = False
        logger.exception("admin agents: grants read failed; 'who can use it' will read as unknown")

    tokens_known = True
    try:
        live_tokens = live_agent_tokens_by_agent()
    except Exception:  # noqa: BLE001
        tokens_known = False
        live_tokens = {}
        logger.exception("admin agents: token read failed; token counts will read as unknown")

    rows: List[Dict[str, Any]] = []
    for raw in raw_rows:
        # uid=None: no policy disclosure and no per-row owner lookup — the
        # owner is joined below from the single users read.
        agent = _serialize(raw, scope_rows=scope_by_agent.get(raw["id"], []), uid=None)
        owner = users_by_id.get(str(raw.get("owner_user_id") or ""))
        owner_active = bool(owner.get("active", True)) if owner else False
        # A synthetic system account (`app/auth/system_users.py`, e.g. the
        # memory curator) is not a person and cannot leave; the row says so
        # rather than listing a robot under a colleague's column.
        owner_is_system = is_system_account(owner)
        shares = sorted(grants_by_agent.get(raw["id"], []), key=lambda g: str(g["group"]).lower())
        rows.append(
            {
                "id": raw["id"],
                "name": raw.get("name") or raw["id"],
                "slug": raw.get("slug"),
                "role": agent.get("role") or "",
                "status": agent.get("status") or "draft",
                "is_default": bool(raw.get("is_default")),
                "owner_id": raw.get("owner_user_id"),
                "owner_email": (owner or {}).get("email"),
                "owner_name": (owner or {}).get("name") or (owner or {}).get("email") or raw.get("owner_user_id"),
                # `missing` — the owner row is gone entirely (a hard-deleted
                # account); shown apart from `deactivated` because the two
                # need different next steps.
                "owner_state": (
                    "missing"
                    if owner is None
                    else "system"
                    if owner_is_system
                    else "active"
                    if owner_active
                    else "deactivated"
                ),
                "reach": reach_of(agent),
                "shares": shares,
                "shares_known": grants_known,
                "live_tokens": live_tokens.get(raw["id"], 0),
                "tokens_known": tokens_known,
                "updated_at": agent.get("updated_at"),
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
    }
