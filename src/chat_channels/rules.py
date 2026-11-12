from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.resource_types import ResourceType
from src.agent_runnable import granted_agent_ids, runnable_agent_ids
from src.chat_channels.config import shared_context_enabled
from src.chat_channels.contributions import is_contributed
from src.request_memo import memoized

DECLARABLE_TYPES = (
    ResourceType.DATA_PACKAGE.value,
    ResourceType.TABLE.value,
    ResourceType.COLLECTION.value,
)
CONCRETE_TYPES = (ResourceType.TABLE.value, ResourceType.COLLECTION.value)

STATUS_OPEN = "open"
STATUS_BLOCKED = "blocked"
STATUS_SEALED = "sealed"
STATUS_ARCHIVED = "archived"
STATUS_AGENT_UNAVAILABLE = "agent_unavailable"

REASON_ACCOUNT_INACTIVE = "account_inactive"
REASON_CHAT_LOST = "chat_access_lost"
REASON_SCOPE_LOST = "scope_not_shared"


class ScopeError(Exception):
    def __init__(self, code: str, detail: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail or {}


@dataclass
class ChannelState:
    status: str
    problems: dict[str, dict] = field(default_factory=dict)
    sealed_items: list[str] = field(default_factory=list)
    agent_code: str | None = None


def item_key(item: dict) -> str:
    return f"{item['resource_type']}:{item['resource_id']}"


def expand_scope(declared: list[dict], *, limit: int) -> list[dict]:
    from src.repositories import chat_channel_repo, data_packages_repo

    concrete: dict[tuple[str, str], dict] = {}
    for entry in declared:
        kind = entry.get("type")
        ident = entry.get("id")
        if kind not in DECLARABLE_TYPES or not isinstance(ident, str) or not ident:
            raise ScopeError("scope_item_invalid", {"type": kind, "id": ident})
        if kind == ResourceType.DATA_PACKAGE.value:
            package = data_packages_repo().get(ident)
            if package is None:
                raise ScopeError("scope_item_not_found", {"type": kind, "id": ident})
            for table in data_packages_repo().list_tables(ident):
                concrete.setdefault(
                    (ResourceType.TABLE.value, table["id"]),
                    {
                        "resource_type": ResourceType.TABLE.value,
                        "resource_id": table["id"],
                        "declared_resource_type": kind,
                        "declared_resource_id": ident,
                    },
                )
        else:
            concrete.setdefault(
                (kind, ident),
                {
                    "resource_type": kind,
                    "resource_id": ident,
                    "declared_resource_type": kind,
                    "declared_resource_id": ident,
                },
            )
        if len(concrete) > limit:
            raise ScopeError("scope_too_large", {"limit": limit})
    if declared and not concrete:
        raise ScopeError("scope_required")
    items = sorted(concrete.values(), key=lambda i: (i["resource_type"], i["resource_id"]))
    states = chat_channel_repo().item_policy_states((i["resource_type"], i["resource_id"]) for i in items)
    from src.repositories.chat_channels_pg import POLICY_MISSING, POLICY_OPEN

    for item in items:
        state = states.get((item["resource_type"], item["resource_id"]), POLICY_MISSING)
        if state == POLICY_MISSING:
            raise ScopeError("scope_item_not_found", {"type": item["resource_type"], "id": item["resource_id"]})
        if state != POLICY_OPEN:
            raise ScopeError(
                "scope_item_restricted",
                {"type": item["resource_type"], "id": item["resource_id"], "reason": state.split(":", 1)[1]},
            )
        item["policy_state"] = state
    return items


def reach_gaps(user_ids: list[str], items: list[dict], reach: Any = None) -> dict[str, list[str]]:
    from src.agent_scope_intersection import reach_resolver

    reach = reach or reach_resolver()
    gaps: dict[str, list[str]] = {}
    for user_id in user_ids:
        missing = [item_key(i) for i in items if i["resource_id"] not in reach(user_id, i["resource_type"])]
        if missing:
            gaps[user_id] = missing
    return gaps


def _chat_allowed(user_id: str) -> bool:
    from app.auth.access import can_access

    return memoized(("chat_allowed", user_id), lambda: bool(can_access(user_id, ResourceType.CHAT.value, "chat", None)))


def user_is_active(user_id: str) -> bool:
    from src.repositories import users_repo

    def compute() -> bool:
        info = users_repo().get_info_by_ids([user_id]).get(user_id)
        return info is not None and bool(info.get("active", True))

    return memoized(("user_active", user_id), compute)


def prime_users_active(user_ids: list[str]) -> None:
    from src.repositories import users_repo
    from src.request_memo import prime

    ids = sorted(set(user_ids))
    if not ids:
        return
    info = users_repo().get_info_by_ids(ids)
    for user_id in ids:
        row = info.get(user_id)
        prime(("user_active", user_id), row is not None and bool(row.get("active", True)))


def policy_states(items: list[dict]) -> dict[tuple[str, str], str]:
    from src.repositories import chat_channel_repo

    keys = frozenset((i["resource_type"], i["resource_id"]) for i in items)
    return memoized(("item_policy_states", keys), lambda: chat_channel_repo().item_policy_states(keys))


def channel_member(channel_id: str, user_id: str) -> dict | None:
    from src.repositories import chat_channel_repo

    return memoized(
        ("channel_member", channel_id, user_id), lambda: chat_channel_repo().get_member(channel_id, user_id)
    )


def member_problems(user_ids: list[str], items: list[dict], reach: Any = None) -> dict[str, dict]:
    problems: dict[str, dict] = {}
    live: list[str] = []
    for user_id in user_ids:
        if not user_is_active(user_id):
            problems[user_id] = {"reason": REASON_ACCOUNT_INACTIVE, "items": []}
        elif not _chat_allowed(user_id):
            problems[user_id] = {"reason": REASON_CHAT_LOST, "items": []}
        else:
            live.append(user_id)
    for user_id, missing in reach_gaps(live, items, reach).items():
        problems[user_id] = {"reason": REASON_SCOPE_LOST, "items": missing}
    return problems


def sealed_item_keys(items: list[dict], states: dict[tuple[str, str], str] | None = None) -> list[str]:
    states = policy_states(items) if states is None else states
    return sorted(
        item_key(i) for i in items if states.get((i["resource_type"], i["resource_id"])) != i.get("policy_state")
    )


def agent_unavailable_code(agent_id: str) -> str | None:
    from src.repositories import agents_repo

    agent = memoized(("agent_row", agent_id), lambda: agents_repo().get_by_id(agent_id))
    if agent is None or agent.get("deleted_at") is not None:
        return "channel_agent_unavailable"
    if not user_is_active(agent.get("owner_user_id") or ""):
        return "channel_agent_unavailable"
    if not bool(agent.get("allow_in_channels")):
        return "agent_not_allowed_in_channels"
    return None


def user_may_run_agent(user_id: str, agent_id: str) -> bool:
    from src.repositories import agents_repo

    agent = memoized(
        ("runnable_agent", user_id, agent_id), lambda: agents_repo().get_runnable_by_slug(user_id, agent_id)
    )
    return agent is not None and agent["id"] == agent_id and agent.get("deleted_at") is None


def evaluate_channel(
    channel: dict,
    members: list[dict],
    items: list[dict],
    reach: Any = None,
    states: dict[tuple[str, str], str] | None = None,
) -> ChannelState:
    if channel.get("archived_at") is not None:
        return ChannelState(status=STATUS_ARCHIVED)
    sealed = sealed_item_keys(items, states)
    if sealed:
        return ChannelState(status=STATUS_SEALED, sealed_items=sealed)
    agent_code = agent_unavailable_code(channel["agent_id"])
    problems = member_problems([m["user_id"] for m in members], items, reach)
    if agent_code is not None:
        return ChannelState(status=STATUS_AGENT_UNAVAILABLE, problems=problems, agent_code=agent_code)
    if problems and not is_contributed(channel):
        return ChannelState(status=STATUS_BLOCKED, problems=problems)
    return ChannelState(status=STATUS_OPEN, problems=problems)


def agent_gap_keys(agent_id: str, items: list[dict]) -> list[str]:
    from src.agent_scope_intersection import resolve_agent_authority

    authority = resolve_agent_authority(agent_id)
    return sorted(item_key(i) for i in items if i["resource_id"] not in authority.get(i["resource_type"], frozenset()))


def reconcile_channel(
    channel_id: str, *, channel: dict | None = None, items: list[dict] | None = None
) -> tuple[dict, list[dict]]:
    from src.repositories import chat_channel_repo

    repo = chat_channel_repo()
    if channel is None:
        channel = repo.get_channel(channel_id)
    if channel is None:
        raise LookupError(channel_id)
    if items is None:
        items = repo.list_scope_items(channel_id)
    sealed = sealed_item_keys(items)
    gap = agent_gap_keys(channel["agent_id"], items)
    sealed_reason = "policy_changed:" + ",".join(sealed) if sealed else None
    agent_gap = "agent_lost:" + ",".join(gap) if gap else None
    if (channel.get("sealed_reason") or None) == sealed_reason and (channel.get("agent_gap") or None) == agent_gap:
        return channel, []
    return repo.set_state(channel_id, sealed_reason=sealed_reason, agent_gap=agent_gap)


def turn_conditions(
    channel: dict,
    members: list[dict],
    actor_user_id: str,
    items: list[dict],
    problems: dict[str, dict] | None = None,
) -> tuple[str, dict] | None:
    from app.chat.agent_conversations import conversations_enabled
    from src.chat_channels.config import channels_enabled

    if not channels_enabled() or not conversations_enabled():
        return "chat_channels_disabled", {}
    contributed = is_contributed(channel)
    if contributed and not shared_context_enabled():
        return "channel_shared_context_disabled", {}
    if channel.get("archived_at") is not None:
        return "channel_archived", {}
    sealed = sealed_item_keys(items)
    if sealed:
        return "channel_sealed", {"items": sealed}
    agent_code = agent_unavailable_code(channel["agent_id"])
    if agent_code is not None:
        return agent_code, {}
    member_ids = [m["user_id"] for m in members]
    if actor_user_id not in member_ids:
        return "not_a_member", {}
    if not contributed and not user_may_run_agent(actor_user_id, channel["agent_id"]):
        return "mention_requires_agent_access", {}
    if problems is None:
        problems = member_problems(member_ids, items)
    if actor_user_id in problems:
        reason = problems[actor_user_id]["reason"]
        if reason == REASON_CHAT_LOST:
            return "chat_access_denied", {}
        return "channel_scope_not_shared", {}
    if problems and not contributed:
        return "channel_scope_not_shared", {"members": sorted(problems)}
    return None


def merge_intersection(
    authority: dict[str, frozenset[str]],
    items: list[dict],
    member_ids: list[str],
) -> dict[str, frozenset[str]]:
    from src.agent_scope_intersection import reach_resolver

    reach = reach_resolver()
    result: dict[str, frozenset[str]] = {}
    for resource_type in CONCRETE_TYPES:
        allowed = frozenset(i["resource_id"] for i in items if i["resource_type"] == resource_type)
        allowed = allowed & frozenset(authority.get(resource_type, frozenset()))
        for user_id in member_ids:
            allowed = allowed & reach(user_id, resource_type)
        if allowed:
            result[resource_type] = allowed
    return result


def build_channel_principal(session_id: str, turn_id: str, attempt: int) -> tuple[Any, str | None]:
    from app.auth.session_principal import ChannelPrincipal
    from src.agent_scope_intersection import resolve_agent_authority
    from src.chat_channels.config import channels_enabled
    from src.repositories import chat_channel_repo, chat_session_repo

    if not channels_enabled():
        return None, "chat_channels_disabled"
    repo = chat_channel_repo()
    session = chat_session_repo().get_session(session_id)
    thread_id = getattr(session, "channel_thread_id", None) if session is not None else None
    if not thread_id:
        return None, "channel_seat_unknown"
    thread = repo.get_thread(thread_id)
    turn = repo.get_turn(turn_id)
    if thread is None or turn is None or turn["thread_id"] != thread_id:
        return None, "channel_turn_unknown"
    if turn["status"] != "running" or int(turn["attempt"]) != int(attempt):
        return None, "channel_turn_not_running"
    channel = repo.get_channel(thread["channel_id"])
    if channel is None or channel["agent_id"] != getattr(session, "agent_id", None):
        return None, "channel_seat_unknown"
    if int(turn["context_epoch"]) != int(channel["context_epoch"]):
        return None, "context_epoch_changed"
    members = repo.list_members(channel["id"])
    items = repo.list_scope_items(channel["id"])
    refusal = turn_conditions(channel, members, turn["actor_user_id"], items)
    if refusal is not None:
        return None, refusal[0]
    member_ids = [m["user_id"] for m in members]
    if is_contributed(channel):
        from src.chat_channels.contributions import contributed_reach

        intersection = contributed_reach(channel)
    else:
        intersection = merge_intersection(resolve_agent_authority(channel["agent_id"]), items, member_ids)
    principal = ChannelPrincipal(
        session_id=session_id,
        channel_id=channel["id"],
        thread_id=thread_id,
        agent_id=channel["agent_id"],
        member_user_ids=tuple(member_ids),
        turn_id=turn_id,
        attempt=int(attempt),
        actor_user_id=turn["actor_user_id"],
        intersection=intersection,
    )
    return principal, None


def readable_refusal(
    channel: dict,
    user_id: str,
    items: list[dict],
    *,
    reach: Any = None,
    chat_allowed: bool | None = None,
    states: dict[tuple[str, str], str] | None = None,
    member_known: bool = False,
) -> tuple[str, dict] | None:
    from src.chat_channels.config import channels_enabled

    if not channels_enabled():
        return "chat_channels_disabled", {}
    if not member_known and channel_member(channel["id"], user_id) is None:
        return "channel_not_found", {}
    if not (_chat_allowed(user_id) if chat_allowed is None else chat_allowed):
        return "chat_access_denied", {}
    if sealed_item_keys(items, states):
        return "channel_sealed", {}
    gaps = reach_gaps([user_id], items, reach)
    if user_id in gaps:
        return "channel_scope_not_shared", {}
    return None


UNBOUNDED_LIST_LIMIT = 2**31 - 1


def prime_agents(agents: dict[str, dict | None]) -> None:
    from src.request_memo import prime

    for agent_id, row in agents.items():
        prime(("agent_row", agent_id), row)
    prime_users_active([a["owner_user_id"] for a in agents.values() if a and a.get("owner_user_id")])


def runnable_channel_agents(user_id: str) -> list[dict]:
    from src.repositories import agents_repo

    repo = agents_repo()
    candidates = {a["id"]: a for a in repo.list_for_user(user_id)}
    missing = [agent_id for agent_id in sorted(granted_agent_ids(user_id)) if agent_id not in candidates]
    candidates.update(repo.get_by_ids(missing))
    prime_agents(candidates)
    runnable = runnable_agent_ids(user_id, candidates)
    available = [
        a
        for a in candidates.values()
        if a.get("deleted_at") is None
        and a.get("status") != "scratch"
        and agent_unavailable_code(a["id"]) is None
        and a["id"] in runnable
    ]
    return sorted(available, key=lambda a: (str(a.get("name") or "").lower(), a["id"]))


def scope_options(user_id: str, agent_id: str) -> dict[str, list[dict]]:
    from src.agent_scope_intersection import reach_resolver, resolve_agent_authority
    from src.repositories import chat_channel_repo, data_packages_repo, file_corpora_repo, table_registry_repo
    from src.repositories.chat_channels_pg import POLICY_OPEN

    reach = reach_resolver()
    authority = resolve_agent_authority(agent_id)

    def allowed(resource_type: str) -> frozenset[str]:
        return reach(user_id, resource_type) & frozenset(authority.get(resource_type, frozenset()))

    tables = allowed(ResourceType.TABLE.value)
    collections = allowed(ResourceType.COLLECTION.value)
    keys = [(ResourceType.TABLE.value, rid) for rid in tables] + [
        (ResourceType.COLLECTION.value, rid) for rid in collections
    ]
    states = chat_channel_repo().item_policy_states(keys)
    open_tables = frozenset(rid for rid in tables if states.get((ResourceType.TABLE.value, rid)) == POLICY_OPEN)
    open_collections = frozenset(
        rid for rid in collections if states.get((ResourceType.COLLECTION.value, rid)) == POLICY_OPEN
    )
    table_names = dict(table_registry_repo().list_name_index())
    members = data_packages_repo().list_member_ids_bulk()
    packages = [
        {"id": p["id"], "name": p["name"], "table_count": len(members.get(p["id"], []))}
        for p in data_packages_repo().list(limit=UNBOUNDED_LIST_LIMIT)
        if members.get(p["id"]) and all(tid in open_tables for tid in members[p["id"]])
    ]
    return {
        "data_packages": packages,
        "tables": [
            {"id": rid, "name": table_names.get(rid) or rid}
            for rid in sorted(open_tables, key=lambda r: (str(table_names.get(r) or r).lower(), r))
        ],
        "collections": [
            {"id": c["id"], "name": c["name"]} for c in file_corpora_repo().list_all() if c["id"] in open_collections
        ],
    }
