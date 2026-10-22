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
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal

from pydantic import BaseModel, Field, model_serializer

from app.agent_looks import AgentAvatarLook, avatars_enabled, looks_for_agents

logger = logging.getLogger(__name__)

_PENDING_PAGE = 500


class AdminAgentReachItem(BaseModel):
    type: Literal["data_package", "collection", "memory_domain", "skill", "connection"]
    name: str
    acts_as_owner: bool = False


class AdminAgentReach(BaseModel):
    kind: Literal["all", "narrowed"]
    knowledge: int
    plugins: int
    #: Display names of what the owner attached, for an admin deciding a
    #: share request ("what would this group be able to reach?").
    knowledge_names: list[str] = []
    plugin_names: list[str] = []
    #: Per area: does the agent use everything its owner has ("all") or only
    #: what was attached ("selected")? Lets an admin say which areas open up.
    tables_mode: Literal["all", "selected"] = "selected"
    plugins_mode: Literal["all", "selected"] = "selected"
    connections_mode: Literal["all", "selected"] = "selected"
    memory_mode: Literal["all", "selected"] = "selected"
    #: Counts of what the owner attached, by type (the vocabulary the share
    #: review uses). Attachments whose registry could not be read count nowhere.
    packages: int = 0
    collections: int = 0
    memory_domains: int = 0
    skills: int = 0
    connections: int = 0
    items: list[AdminAgentReachItem] = []


class AdminAgentShare(BaseModel):
    group_id: str | None = None
    group: str | None = None
    is_everyone: bool = False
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
    #: People the approval would reach: the group's members, or every person
    #: on the instance for Everyone. ``None`` when it could not be counted.
    member_count: int | None = None
    #: Items the group cannot reach today, memory excluded and identity-aware (a
    #: connection that would run with the owner's login is new even where the
    #: group holds the source); ``None`` when that cannot be told (Everyone, or
    #: nothing could be checked, or the summary was skipped).
    new_count: int | None = None
    #: Every item the agent would give the group, memory excluded; ``None`` when
    #: not summarised.
    total_count: int | None = None
    #: Memory domains, counted on their own; ``None`` when not summarised.
    memory_count: int | None = None
    #: A connection would act with the owner's login / can change data;
    #: ``None`` when not summarised.
    acts_as_owner: bool | None = None
    can_change_data: bool | None = None
    #: ``high`` / ``review`` / ``low`` / ``blocked``, from the same rules as the
    #: share preview. ``None`` only when the request could not be rated at all.
    severity: Literal["high", "review", "low", "blocked"] | None = None
    #: Why, as stable codes (see ``SharePreview.severity_reasons``).
    severity_reasons: list[str] = []
    #: One plain line for the list ("Keboola as Dana · 5 new").
    why: str | None = None
    created_at: str | None = None


class AdminAgentRunHealth(BaseModel):
    """How the agent's scheduled runs have gone over the last 7 days. Counts and times only."""

    state: Literal["ok", "running", "failing", "stuck"]
    runs_7d: int = 0
    failed_7d: int = 0
    last_run_at: str | None = None
    owner_notified: bool = False
    failed: bool = False


class AdminAgentFailure(BaseModel):
    """The newest scheduled run that failed and is still unhandled, in plain words."""

    run_id: str
    reason: str | None = None
    at: str | None = None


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
    run_health: AdminAgentRunHealth | None = None
    run_health_known: bool = False
    asking: int = Field(
        default=0,
        description="How many of the agent's schedules have a question or approval waiting for its owner.",
    )
    failed: bool = Field(default=False, description="A scheduled run failed and its owner has not marked it handled.")
    stuck: bool = Field(default=False, description="A scheduled run is still going after the stuck threshold.")
    running: bool = Field(default=False, description="A scheduled run is going now.")
    last_failure: AdminAgentFailure | None = Field(
        default=None, description="Why the newest unhandled failed run failed, while `failed` is set."
    )
    avatar: AgentAvatarLook | None = Field(
        default=None,
        description="The agent's glass-bot look. Present only while the avatar switch is on.",
    )

    @model_serializer(mode="wrap")
    def _omit_unset_avatar(self, handler):
        data = handler(self)
        if "avatar" not in self.model_fields_set:
            data.pop("avatar", None)
        return data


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
        "tables_mode": "all" if agent.get("tables_mode") == "all" else "selected",
        "plugins_mode": "all" if agent.get("plugins_mode") == "all" else "selected",
        "connections_mode": "all" if agent.get("connections_mode") == "all" else "selected",
        "memory_mode": "all" if agent.get("memory_mode") == "all" else "selected",
    }


_OPEN_AREA_WORDS = (
    ("tables_mode", "data"),
    ("plugins_mode", "skills"),
    ("connections_mode", "connections"),
    ("memory_mode", "memory"),
)

REACH_FACETS = {
    "all": "Everything the owner can reach",
    "attached": "Only what was attached",
    "areas": "Everything in some areas",
    "none": "Nothing attached yet",
}


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _list_words(parts: List[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} and {parts[-1]}"


def _reach_owner(row: Dict[str, Any]) -> str:
    name = row.get("owner_name") or ""
    if not name:
        return "the owner"
    return name if row.get("owner_state") == "system" else name.split(" ")[0]


def _attached_parts(reach: Dict[str, Any]) -> List[str]:
    data = (reach.get("packages") or 0) + (reach.get("collections") or 0)
    counts = (
        (data, "data source", "data sources"),
        (reach.get("memory_domains") or 0, "memory domain", "memory domains"),
        (reach.get("skills") or 0, "skill", "skills"),
        (reach.get("connections") or 0, "connection", "connections"),
    )
    typed = [_plural(n, one, many) for n, one, many in counts if n]
    if typed:
        return typed
    total = (reach.get("knowledge") or 0) + (reach.get("plugins") or 0)
    return [_plural(total, "item", "items")] if total else []


def _reach_shape(row: Dict[str, Any]) -> tuple[str, List[str], List[str]]:
    reach = row.get("reach") or {}
    open_areas = [word for mode, word in _OPEN_AREA_WORDS if reach.get(mode) == "all"]
    attached = _attached_parts(reach)
    if reach.get("kind") == "all":
        return "all", open_areas, attached
    if attached:
        return "attached", open_areas, attached
    return ("areas" if open_areas else "none"), open_areas, attached


def reach_words(row: Dict[str, Any]) -> Dict[str, str | None]:
    owner = _reach_owner(row)
    branch, open_areas, attached = _reach_shape(row)
    areas = f"{owner} can reach in {_list_words(open_areas)}" if open_areas else ""
    facet = REACH_FACETS[branch]
    if branch == "all":
        return {"text": f"Everything {owner} can reach", "extra": None, "facet": facet}
    if branch == "attached":
        extra = f"Plus everything {areas}" if areas else None
        return {"text": f"Only what {owner} attached: {', '.join(attached)}", "extra": extra, "facet": facet}
    if branch == "areas":
        return {"text": f"Everything {areas}, nothing else", "extra": None, "facet": facet}
    return {"text": "Nothing attached yet", "extra": None, "facet": facet}


def _attachment_name_lookup() -> Dict[str, Dict[str, str]]:
    """``{kind: {id: display name}}`` for what owners attach to agents
    (``knowledge`` is the union of ``package``, ``domain`` and ``collection``).

    One whole-table read per registry (the same batched posture as the rest
    of the inventory), never one lookup per agent. A registry that fails to
    read is simply absent: callers fall back to the raw id."""
    from src.repositories import data_packages_repo, file_corpora_repo, mcp_sources_repo, memory_domains_repo

    readers = {
        "package": (lambda: data_packages_repo().list(limit=100000),),
        "domain": (lambda: memory_domains_repo().list(limit=100000),),
        "collection": (lambda: file_corpora_repo().list_all(),),
        "connection": (lambda: mcp_sources_repo().list_all(),),
    }
    out: Dict[str, Dict[str, str]] = {"knowledge": {}, "connection": {}, "package": {}, "domain": {}, "collection": {}}
    for kind, fns in readers.items():
        for fn in fns:
            try:
                for item in fn() or []:
                    name = str(item.get("name") or item["id"])
                    out[kind][str(item["id"])] = name
                    if kind != "connection":
                        out["knowledge"][str(item["id"])] = name
            except Exception:  # noqa: BLE001 — names degrade to ids
                logger.warning("admin agents: %s name read failed; showing ids", kind, exc_info=True)
    return out


def _owner_sign_ins(agent_ids: List[str]) -> Dict[str, set[str]]:
    from app.api.mcp_policy import uses_personal_login
    from src.repositories import RequiresPostgresBackend, agent_connection_sign_ins_repo, mcp_sources_repo

    try:
        modes = agent_connection_sign_ins_repo().modes_for_agents(agent_ids)
        personal = {str(src["id"]) for src in mcp_sources_repo().list_all() or [] if uses_personal_login(src)}
    except RequiresPostgresBackend:
        return {}
    except Exception:
        logger.warning("admin agents: connection sign-ins unreadable", exc_info=True)
        return {}
    return {
        agent_id: {source for source, mode in by_source.items() if mode == "owner" and source in personal}
        for agent_id, by_source in modes.items()
    }


_ACRONYMS = frozenset(
    {
        "ai",
        "api",
        "arr",
        "bi",
        "crm",
        "csv",
        "kpi",
        "mrr",
        "nps",
        "pdf",
        "q1",
        "q2",
        "q3",
        "q4",
        "roi",
        "sql",
        "ui",
        "url",
    }
)
_SLUG = re.compile(r"^[a-z0-9]+(?:[-_][a-z0-9]+)+$")


def friendly_name(name: str) -> str:
    if not _SLUG.match(name):
        return name
    words = re.split(r"[-_]+", name)
    return " ".join(
        w.upper() if w in _ACRONYMS else w[:1].upper() + w[1:] if i == 0 else w for i, w in enumerate(words)
    )


def _plugin_label(item_id: str) -> str:
    return friendly_name(item_id.split("/", 1)[1] if "/" in item_id else item_id)


def _attach_member_counts(
    pending_by_agent: Dict[str, List[Dict[str, Any]]],
    owner_by_agent: Dict[str, Any] | None = None,
) -> None:
    """Fill ``member_count`` on every pending share: ONE grouped query for all
    requested groups, plus the people total for the Everyone carrier. A group's
    count is its ACTIVE members, without the agent's owner (who already has the
    agent). A failed count leaves ``None`` (the page then omits the number) — it
    never hides the request itself."""
    requests = [req for reqs in pending_by_agent.values() for req in reqs]
    for req in requests:
        req.setdefault("member_count", None)
    owners = owner_by_agent or {}
    owner_of_request = {
        id(req): str(owners.get(agent_id) or "") for agent_id, reqs in pending_by_agent.items() for req in reqs
    }
    try:
        from src.repositories import user_group_members_repo, users_repo

        group_ids = [str(r["group_id"]) for r in requests if r.get("group_id") and not r.get("is_everyone")]
        active = user_group_members_repo().list_active_member_ids_by_group(group_ids) if group_ids else {}
        counts = {
            id(r): len([u for u in active.get(str(r["group_id"]), []) if u != owner_of_request[id(r)]])
            for r in requests
            if r.get("group_id") and not r.get("is_everyone")
        }
        people = users_repo().count_people() if any(r.get("is_everyone") for r in requests) else None
    except Exception:  # noqa: BLE001
        logger.exception("admin agents: group sizes unavailable; requests will show without a head count")
        return
    for req in requests:
        if req.get("is_everyone"):
            req["member_count"] = people
        elif req.get("group_id"):
            req["member_count"] = counts.get(id(req))


def _attach_share_summaries(
    pending_by_agent: Dict[str, List[Dict[str, Any]]],
    agents_by_id: Dict[str, Dict[str, Any]],
    users_by_id: Dict[str, Dict[str, Any]] | None = None,
    users_known: bool = True,
) -> None:
    """Fill the list facts (``new_count``, ``total_count``, ``memory_count``,
    ``acts_as_owner``, ``can_change_data``, severity and ``why``) on the first
    ``SUMMARY_REQUEST_CAP`` pending shares by reusing the share-preview
    projection. Pending requests are few and the list is admin-only. A failed or
    skipped summary leaves the counts ``None`` and rates the request from what
    the inventory already knows (always at least ``review``: it was not checked);
    it never hides the request."""
    from app.services.agent_share_preview import (
        SUMMARY_REQUEST_CAP,
        ShareFacts,
        _owner_state,
        build_share_preview,
        compute_severity,
        summarize_share_preview,
    )

    def fallback(agent: Dict[str, Any] | None, req: Dict[str, Any]) -> None:
        if agent is None:
            return
        owner = (users_by_id or {}).get(str(agent.get("owner_user_id") or ""))
        facts = ShareFacts(
            owner_state=_owner_state(owner, users_known),
            owner_name=(owner or {}).get("name") or (owner or {}).get("email"),
            is_everyone=bool(req.get("is_everyone")),
            all_data=agent.get("tables_mode") == "all",
            all_connections=agent.get("connections_mode") == "all",
            draft=(agent.get("status") or "draft") != "ready",
            unchecked=True,
        )
        req["severity"], req["severity_reasons"], req["why"] = compute_severity(facts)

    done = 0
    for agent_id, reqs in pending_by_agent.items():
        agent = agents_by_id.get(agent_id)
        for req in reqs:
            for key in ("new_count", "total_count", "memory_count", "acts_as_owner", "can_change_data"):
                req.setdefault(key, None)
            req.setdefault("severity", None)
            req.setdefault("severity_reasons", [])
            req.setdefault("why", None)
            if agent is None or done >= SUMMARY_REQUEST_CAP or not req.get("group_id"):
                fallback(agent, req)
                continue
            done += 1
            try:
                preview = build_share_preview(
                    agent, str(req["group_id"]), str(req.get("group") or ""), bool(req.get("is_everyone"))
                )
                req.update(summarize_share_preview(preview))
            except Exception:  # noqa: BLE001
                logger.exception("admin agents: share summary failed for request %s", req.get("request_id"))
                fallback(agent, req)


def _last_failures(agent_ids: list[str]) -> dict[str, dict[str, Any]]:
    from app.chat.agent_run_cards import plain_error
    from src.repositories import agent_runs_repo

    out: dict[str, dict[str, Any]] = {}
    for agent_id in agent_ids:
        try:
            runs = agent_runs_repo().list_for_agent(agent_id, trigger_kind="schedule", limit=10)
        except Exception:
            logger.exception("admin agents: last failure of %s could not be read", agent_id)
            continue
        run = next(
            (r for r in runs if r.get("status") in ("failed", "error") and r.get("acknowledged_at") is None), None
        )
        if run is None:
            continue
        plain = plain_error(run.get("error_message") or run.get("attention_reason"), run.get("error_code"))
        out[agent_id] = {
            "run_id": str(run["id"]),
            "reason": plain["text"] if plain else None,
            "at": _iso(run.get("finished_at") or run.get("started_at")),
        }
    return out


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

    users_by_email = {str(u["email"]).lower(): u for u in users_by_id.values() if u.get("email")}

    groups: Dict[str, str] = {}
    grants_by_agent: Dict[str, List[Dict[str, Any]]] = {}
    grants_known = True
    try:
        groups = {g["id"]: g.get("name") or g["id"] for g in user_groups_repo().list_all() or []}
        from src.grant_scopes import carrier_group_id

        everyone_carrier = carrier_group_id()
        for g in resource_grants_repo().list_all(resource_type="agent") or []:
            # Admin writers store their id, the Access page stores their email.
            assigner = (
                users_by_id.get(str(g.get("assigned_by") or ""))
                or users_by_email.get(str(g.get("assigned_by") or "").lower())
                or {}
            )
            grants_by_agent.setdefault(str(g.get("resource_id")), []).append(
                {
                    "group_id": g.get("group_id"),
                    "group": groups.get(g.get("group_id"), g.get("group_id")),
                    "is_everyone": everyone_carrier is not None and g.get("group_id") == everyone_carrier,
                    "requirement": g.get("requirement") or "available",
                    # Same name -> email chain the history timeline uses for its
                    # actor, so one admin never reads as two different people.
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
            sr_repo = share_requests_repo()
            pending_total = sr_repo.count_pending_for_live_resources("agent")
            pending_rows: list[dict[str, Any]] = []
            while True:
                page, _ = sr_repo.list_for_admin(
                    status=["pending"], resource_type="agent", limit=_PENDING_PAGE, skip=len(pending_rows)
                )
                pending_rows.extend(page)
                if len(page) < _PENDING_PAGE:
                    break
            for req in pending_rows:
                if req.get("resource_type") != "agent":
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
            _attach_member_counts(pending_by_agent, owner_by_agent)
            _attach_share_summaries(pending_by_agent, {str(r["id"]): r for r in raw_rows}, users_by_id, users_known)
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

    from app.services.agent_activity import RunStates, run_health_for_agents, run_states_for_owner

    found_health = run_health_for_agents([str(r["id"]) for r in raw_rows])
    run_health = found_health or {}
    runs = RunStates()
    for owner_id in sorted({str(r.get("owner_user_id")) for r in raw_rows if r["id"] in run_health}):
        run_states_for_owner(owner_id, runs)
    failures = _last_failures(sorted(runs.failed))
    attachment_names: Dict[str, Dict[str, str]] | None = None
    owner_sign_ins: Dict[str, set[str]] | None = None
    looks: Dict[str, Dict[str, str]] = {}
    if avatars_enabled():
        try:
            looks = looks_for_agents(raw_rows, allow_ai=False)
        except Exception:
            logger.warning("admin agents: avatars unavailable", exc_info=True)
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
        connection_ids = _connection_ids(scope_by_agent.get(raw["id"], []))
        reach = reach_of({**raw, "knowledge": knowledge, "plugins": plugins, "connections": connection_ids})
        reach.update(
            knowledge_names=[],
            plugin_names=[],
            packages=0,
            collections=0,
            memory_domains=0,
            skills=0,
            connections=0,
            items=[],
        )
        if knowledge or plugins or connection_ids:
            if attachment_names is None:
                attachment_names = _attachment_name_lookup()
            if owner_sign_ins is None and connection_ids:
                owner_sign_ins = _owner_sign_ins([str(r["id"]) for r in raw_rows])
            reach["packages"] = sum(1 for k in knowledge if str(k) in attachment_names["package"])
            reach["collections"] = sum(1 for k in knowledge if str(k) in attachment_names["collection"])
            reach["memory_domains"] = sum(1 for k in knowledge if str(k) in attachment_names["domain"])
            reach["skills"] = len(plugins)
            reach["connections"] = len(connection_ids)
            reach["knowledge_names"] = [attachment_names["knowledge"].get(str(k), str(k)) for k in knowledge]
            reach["plugin_names"] = [_plugin_label(str(p)) for p in plugins] + [
                attachment_names["connection"].get(c, c) for c in connection_ids
            ]
            knowledge_kinds = (("package", "data_package"), ("collection", "collection"), ("domain", "memory_domain"))
            reach["items"] = (
                [
                    {"type": item_type, "name": attachment_names[kind][str(k)]}
                    for k in knowledge
                    for kind, item_type in knowledge_kinds
                    if str(k) in attachment_names[kind]
                ]
                + [{"type": "skill", "name": _plugin_label(str(p))} for p in plugins]
                + [
                    {
                        "type": "connection",
                        "name": attachment_names["connection"].get(c, c),
                        "acts_as_owner": c in (owner_sign_ins or {}).get(raw["id"], set()),
                    }
                    for c in connection_ids
                ]
            )
        rows.append(
            {
                "id": raw["id"],
                **({"avatar": looks.get(str(raw["id"]))} if looks else {}),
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
                "reach": reach,
                "shares": shares,
                "shares_known": grants_known,
                "pending_shares": pending_by_agent.get(raw["id"], []),
                "live_tokens": live_tokens.get(raw["id"], 0),
                "tokens_known": tokens_known,
                "updated_at": str(raw["updated_at"]) if raw.get("updated_at") is not None else None,
                "run_health": run_health.get(raw["id"]),
                "run_health_known": found_health is not None,
                "asking": runs.asking.get(raw["id"], 0),
                "failed": raw["id"] in runs.failed,
                "stuck": (run_health.get(raw["id"]) or {}).get("state") == "stuck",
                "running": raw["id"] in runs.running,
                "last_failure": failures.get(raw["id"]),
            }
        )

    # What a leaver LEFT BEHIND that an admin can act on. The seeded default is
    # the account's own chat identity — it cannot be deleted and dies with the
    # account — so it only counts while it still holds a live token to revoke;
    # otherwise the strip would invite action on a row that offers none.
    leaver_rows = [
        r for r in rows if r["owner_state"] in ("deactivated", "missing") and (not r["is_default"] or r["live_tokens"])
    ]
    leaver_ids = {r["id"] for r in leaver_rows}
    rows = [r for r in rows if not r["is_default"] or r["id"] in leaver_ids]
    rows.sort(key=lambda r: r["owner_state"] == "system")
    return {
        "rows": rows,
        "total": len(rows),
        "leaver_count": len(leaver_rows),
        "leaver_tokens": sum(r["live_tokens"] for r in leaver_rows),
        "owners": len({r["owner_id"] for r in rows}),
        "approvals_enabled": approvals_enabled,
        "pending_total": pending_total,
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
    from app.services.library_sharing import COVERED_BY_EVERYONE, closed_as_covered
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

    def audit_params(entry: Dict[str, Any]) -> Dict[str, Any]:
        params = entry.get("params") or {}
        if isinstance(params, str):
            import json

            try:
                params = json.loads(params)
            except ValueError:
                params = {}
        return params if isinstance(params, dict) else {}

    events: List[Dict[str, Any]] = []
    approvals_enabled = use_pg()
    if approvals_enabled:
        rows, _ = share_requests_repo().list_for_admin(resource_type="agent", resource_id=agent_id, limit=500)
        # How an approval happened (Access page vs the queue) lives on its audit
        # row, not on the request: the `q` scan is narrowed to this agent here.
        approval_via: Dict[str, str] = {}
        if any(r["status"] == "approved" for r in rows):
            approvals, _ = audit_repo().query(
                action="share_request.approved", q=agent_id, since=datetime(2000, 1, 1, tzinfo=timezone.utc), limit=500
            )
            for a in approvals:
                p = audit_params(a)
                if p.get("resource_id") == agent_id and p.get("via"):
                    approval_via[str(a.get("resource"))] = str(p["via"])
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
                        **({"via": approval_via[r["id"]]} if kind == "approved" and r["id"] in approval_via else {}),
                        **({"via": COVERED_BY_EVERYONE} if closed_as_covered(r) else {}),
                    }
                )
    for kind, action in (("removed", "agent.share_removed"), ("added", "agent.share_added")):
        entries, _ = audit_repo().query(action=action, resource=f"agent:{agent_id}", limit=500)
        for a in entries:
            params = audit_params(a)
            events.append(
                {
                    "kind": kind,
                    "at": _iso(a.get("timestamp")),
                    "_actor_id": a.get("user_id"),
                    "group": group_name(params.get("group_id")),
                    "via": params.get("via"),
                    "is_everyone": params.get("group_id") == carrier,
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
