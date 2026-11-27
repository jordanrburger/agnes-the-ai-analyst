from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.resource_types import ResourceType
from src.request_memo import memoized

logger = logging.getLogger(__name__)

KIND_MCP = "mcp_connection"
KIND_SKILL = "skill"
KIND_PLUGIN = "plugin"
KIND_PACKAGE = "data_package"
KIND_TABLE = "table"
KIND_COLLECTION = "collection"
KIND_FILE = "file"
KIND_NOTE = "memory_note"
KIND_INSTRUCTIONS = "instructions"
KIND_HARNESS = "harness"
KINDS = (
    KIND_MCP,
    KIND_SKILL,
    KIND_PLUGIN,
    KIND_PACKAGE,
    KIND_TABLE,
    KIND_COLLECTION,
    KIND_FILE,
    KIND_NOTE,
    KIND_INSTRUCTIONS,
)
ALL_KINDS = (*KINDS, KIND_HARNESS)
DATA_KINDS = frozenset({KIND_PACKAGE, KIND_TABLE, KIND_COLLECTION})
READABLE_KINDS = frozenset({KIND_SKILL, KIND_PLUGIN, KIND_FILE, KIND_NOTE, KIND_INSTRUCTIONS, KIND_HARNESS})
HARNESS_ITEM_SKILL = "skill"
HARNESS_LIST_MAX = 200
KIND_WORDS = {
    KIND_MCP: "connection",
    KIND_SKILL: "skill",
    KIND_PLUGIN: "plugin",
    KIND_PACKAGE: "data package",
    KIND_TABLE: "table",
    KIND_COLLECTION: "collection",
    KIND_FILE: "file",
    KIND_NOTE: "note",
    KIND_INSTRUCTIONS: "instructions",
    KIND_HARNESS: "harness",
}

CONSENT_TEXT = (
    "Everyone who is or later becomes a member of this channel can make the channel's agent use this as you. "
    "What the agent reads or gets through it can appear in the channel, where every member, including people "
    "who join later, can read it. You can withdraw it at any time; what was already said stays in the channel."
)

TITLE_MAX_CHARS = 200
TOOLS_MAX = 50
READ_MAX_CHARS = 200_000
PLUGIN_SKILLS_MAX = 20
PROMPT_CONTEXT_MAX_CHARS = 30_000
NAME_MAX_CHARS = 60

REASON_PENDING = "pending_approval"
REASON_MODE_OFF = "channel_shared_context_disabled"
REASON_LEFT = "contributor_left"
REASON_INACTIVE = "contributor_inactive"
REASON_CHAT_LOST = "contributor_lost_chat"
REASON_LOST_ACCESS = "contributor_lost_access"
REASON_SIGNED_OUT = "contributor_signed_out"
REASON_MISSING = "item_missing"
REASON_PERSONAL = "item_became_personal"
REASON_KIND_CHANNEL = "kind_not_allowed"
REASON_KIND_INSTANCE = "kind_not_allowed_by_instance"
REASON_KIND_SESSION = "kind_not_lent_in_sessions"
REASON_REPOSITORY_NOTE = "repository_derived_note"
SESSION_EXCLUDED_KINDS = frozenset({KIND_NOTE, KIND_INSTRUCTIONS})
REASON_BLOCKED = "blocked_by_policy"
REASON_SECRET = "contains_secret"

ENFORCE_READ_ONLY = "read_only"
ENFORCE_VOCABULARY = frozenset({ENFORCE_READ_ONLY})
GUARD_RAIL_MAX_CHARS = 500
GUARD_RAILS_PER_SHARE_MAX = 20
ARGUMENT_VALUE_MAX_CHARS = 500
RESULT_SUMMARY_MAX_CHARS = 500
_READ_ONLY_TEXT = re.compile(
    r"read[- ]?only|never (create|change|modify|delete|write|send|post|edit|update)|no (writes|changes)|"
    r"don.?t (create|change|modify|delete|write|send|post|edit|update)|do not (create|change|modify|delete|write|send|post|edit|update)",
    re.IGNORECASE,
)

_READ_NAME = re.compile(
    r"(^|_)(get|list|search|read|query|fetch|describe|find|lookup|show|view|count|retrieve|browse|summarize|"
    r"history|status|info|whoami|me)(_|$)"
)
_WRITE_NAME = re.compile(
    r"(^|_)(create|update|delete|remove|send|post|write|set|add|edit|move|archive|trash|upload|merge|close|"
    r"assign|approve|reject|cancel|run|execute|trigger|deploy|publish|invite|share|label|mark|reply|forward|"
    r"respond|schedule|save|patch|put|insert|drop|purge|restore|transfer|enqueue|toggle|reset|submit|grant|"
    r"revoke|enable|disable|sync|refresh|resolve|complete|replace|import|clear|kill|stop|start|pause|resume|"
    r"book|order|buy|pay|charge|refund|call|dial|notify|subscribe|unsubscribe|accept|decline|join|leave|"
    r"block|unblock|ban|follow|unfollow|like|react|pin|unpin|star|rename|copy|duplicate|fork|commit|push)(_|$)"
)


class ContributionError(Exception):
    def __init__(self, status: int, code: str, **detail: Any) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.detail = detail


@dataclass
class Resolved:
    contribution: dict
    reason: str | None
    contributor_name: str
    tables: frozenset[str] = frozenset()
    collections: frozenset[str] = frozenset()
    tools: list[dict] = field(default_factory=list)
    source: dict | None = None
    asset: dict = field(default_factory=dict)
    guard_rails: list[dict] = field(default_factory=list)

    @property
    def enforce(self) -> frozenset[str]:
        return frozenset(e for rail in self.guard_rails for e in (rail.get("enforce") or []))

    @property
    def usable(self) -> bool:
        return self.reason is None

    @property
    def id(self) -> str:
        return str(self.contribution["id"])

    @property
    def kind(self) -> str:
        return str(self.contribution["kind"])


def is_contributed(channel: dict | None) -> bool:
    from src.repositories.chat_channel_contributions_pg import MODE_CONTRIBUTED

    return bool(channel) and channel.get("context_mode") == MODE_CONTRIBUTED


def is_collaborative(channel: dict | None) -> bool:
    from src.repositories.collaborative_sessions_pg import KIND_COLLABORATIVE

    return bool(channel) and channel.get("kind") == KIND_COLLABORATIVE and is_contributed(channel)


def display_name(user: dict | None) -> str:
    if not user:
        return "Someone"
    raw = str(user.get("name") or "").strip() or str(user.get("email") or "").split("@", 1)[0] or "Someone"
    cleaned = "".join(ch if ch.isprintable() else " " for ch in raw)
    return " ".join(cleaned.split())[:NAME_MAX_CHARS] or "Someone"


def _user(user_id: str) -> dict | None:
    from src.repositories import users_repo

    return memoized(("contrib_user", user_id), lambda: users_repo().get_by_id(user_id))


def _repo() -> Any:
    from src.repositories import chat_channel_contributions_repo

    return chat_channel_contributions_repo()


def _reach() -> Callable[[str, str], frozenset[str]]:
    from src.agent_scope_intersection import reach_resolver

    return memoized(("contrib_reach_resolver",), reach_resolver)


def _data_states(keys: Iterable[tuple[str, str]]) -> dict[tuple[str, str], str]:
    from src.repositories import chat_channel_repo

    wanted = frozenset(keys)
    if not wanted:
        return {}
    return memoized(("contrib_policy_states", wanted), lambda: chat_channel_repo().item_policy_states(wanted))


def _table_is_per_person(table_id: str) -> bool:
    from src.repositories import table_registry_repo
    from src.source_access.modes import effective_enforcement_mode, is_bigquery_row

    row = memoized(("contrib_table_row", table_id), lambda: table_registry_repo().get(table_id))
    if row is None or not is_bigquery_row(row):
        return False
    try:
        return effective_enforcement_mode(row) == "passthrough"
    except Exception:
        logger.warning(
            "contributed table %s: enforcement mode unreadable; treating it as per-person", table_id, exc_info=True
        )
        return True


def _open_tables(table_ids: Iterable[str]) -> tuple[list[str], bool]:
    from src.repositories.chat_channels_pg import POLICY_MISSING, POLICY_OPEN

    ids = list(dict.fromkeys(table_ids))
    states = _data_states((ResourceType.TABLE.value, t) for t in ids)
    present = [t for t in ids if states.get((ResourceType.TABLE.value, t), POLICY_MISSING) != POLICY_MISSING]
    usable = [
        t for t in present if states.get((ResourceType.TABLE.value, t)) == POLICY_OPEN and not _table_is_per_person(t)
    ]
    return usable, bool(present)


def tool_is_read_only(tool: dict) -> bool:
    if bool(tool.get("mutating")):
        return False
    hint = tool.get("read_only_hint")
    if hint is True:
        return True
    if hint is False:
        return False
    name = str(tool.get("original_name") or tool.get("exposed_name") or "").lower()
    return bool(_READ_NAME.search(name)) and not _WRITE_NAME.search(name)


def _source_signed_in(source: dict, user_id: str) -> bool:
    from app.api.mcp_policy import PerUserCredentialMissing, enforce_per_user_credential

    try:
        enforce_per_user_credential(source, user_id, agent_id=None)
    except PerUserCredentialMissing:
        return False
    except Exception:
        logger.warning("contributed connection %s: sign-in state unreadable", source.get("id"), exc_info=True)
        return False
    return True


def _tool_usable_by(tool: dict, source_id: str, user_id: str, *, allow_mutating: bool = False) -> bool:
    from app.api.mcp_policy import user_may_use_tool
    from src.repositories.tool_registry import PASSTHROUGH

    if tool.get("source_id") != source_id or tool.get("mode") != PASSTHROUGH or not tool.get("enabled", True):
        return False
    if not allow_mutating and not tool_is_read_only(tool):
        return False
    return user_may_use_tool(tool, user_id)


def _entity_visible(entity: dict, user: dict) -> bool:
    if entity.get("archived_at") is not None or entity.get("visibility_status") == "archived":
        return False
    if entity.get("owner_user_id") == user.get("id"):
        return True
    if entity.get("visibility_status") == "approved":
        return True
    from app.api.store import granted_entity_readable
    from app.auth.access import _user_group_ids
    from src.repositories import resource_grants_repo

    entity_id = str(entity.get("id") or "")
    try:
        grants = resource_grants_repo().list_for_groups(
            sorted(_user_group_ids(str(user.get("id") or ""))), resource_type=ResourceType.STORE_ENTITY.value
        )
    except Exception:
        logger.warning("contributed skill %s: visibility unreadable", entity_id, exc_info=True)
        return False
    granted = any(str(g.get("resource_id")) == entity_id for g in grants)
    return granted and granted_entity_readable(entity)


def _upload_path(row: dict, email: str) -> Path | None:
    from app.chat.workdir import contained_upload_path

    path = contained_upload_path(email, row)
    if path is None or not path.is_file():
        return None
    return path


HARNESS_SCOPE_CONNECTIONS_MAX = 50
FULL_SCOPE = {"connections": None, "data": True, "skills": True}


def normalize_scope(raw: Any) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    connections = raw.get("connections")
    picked = sorted({str(c).strip() for c in connections if str(c).strip()}) if isinstance(connections, list) else []
    return {
        "connections": picked[:HARNESS_SCOPE_CONNECTIONS_MAX],
        "data": bool(raw.get("data")),
        "skills": bool(raw.get("skills")),
    }


def harness_scope(options: dict | None) -> dict:
    return normalize_scope((options or {}).get("scope"))


AGNES_SOURCE_SIGNATURE = 5


def never_lent_tool_names() -> frozenset[str]:
    from app.api.mcp.foundation_tools import (
        AGENT_EXCHANGE_TOOL_NAMES,
        CHAT_SESSION_TOOL_NAMES,
        KNOWLEDGE_REPOSITORY_TOOL_NAMES,
        OWNER_SHARE_TOOL_NAMES,
        PERSONAL_HISTORY_TOOL_NAMES,
        SHARED_KNOWLEDGE_TOOL_NAMES,
    )

    personal = {
        "remember_standing_instruction",
        "personal_agent_rules",
        "personal_agent_rule_set",
        "personal_agent_rule_remove",
    }
    return (
        KNOWLEDGE_REPOSITORY_TOOL_NAMES
        | SHARED_KNOWLEDGE_TOOL_NAMES
        | OWNER_SHARE_TOOL_NAMES
        | PERSONAL_HISTORY_TOOL_NAMES
        | CHAT_SESSION_TOOL_NAMES
        | AGENT_EXCHANGE_TOOL_NAMES
        | personal
    )


def _tool_names(tool: dict) -> set[str]:
    return {str(tool.get(key) or "") for key in ("original_name", "exposed_name")} - {""}


def _is_this_instance(source: dict) -> bool:
    from urllib.parse import urlsplit

    from app.auth.public_url import pinned_public_base_url

    pinned = pinned_public_base_url()
    if not pinned:
        return False
    own = (urlsplit(pinned).hostname or "").lower()
    target = (urlsplit(str(source.get("url") or "")).hostname or "").lower()
    return bool(own) and own == target


def is_agnes_source(source: dict, tools: list[dict]) -> bool:
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    if _is_this_instance(source):
        return True
    names: set[str] = set()
    for tool in tools:
        names |= _tool_names(tool)
    if names & never_lent_tool_names():
        return True
    return len(names & set(FOUNDATION_TOOL_NAMES)) >= AGNES_SOURCE_SIGNATURE


def _harness_assets(contributor: dict, scope: dict) -> dict:
    from app.api.mcp_policy import visible_mcp_source_ids
    from src.repositories import mcp_sources_repo, tool_registry_repo
    from src.repositories.chat_channels_pg import POLICY_OPEN

    uid = str(contributor["id"])
    reach = _reach()
    tables: list[str] = []
    collections: frozenset[str] = frozenset()
    if scope["data"]:
        tables, _present = _open_tables(sorted(reach(uid, ResourceType.TABLE.value)))
        collection_ids = reach(uid, ResourceType.COLLECTION.value)
        states = _data_states((ResourceType.COLLECTION.value, c) for c in collection_ids)
        collections = frozenset(
            c for c in collection_ids if states.get((ResourceType.COLLECTION.value, c)) == POLICY_OPEN
        )
    picked = scope["connections"]
    enabled = memoized(("contrib_sources_enabled",), lambda: mcp_sources_repo().list_all(enabled_only=True))
    visible = set(visible_mcp_source_ids(uid, [s["id"] for s in enabled]))
    sources: dict[str, dict] = {}
    tools: list[dict] = []
    for source in enabled:
        if picked is not None and source["id"] not in picked:
            continue
        if source["id"] not in visible or not _source_signed_in(source, uid):
            continue
        source_tools = memoized(
            ("contrib_source_tools", source["id"]),
            lambda sid=source["id"]: tool_registry_repo().list_for_source(sid),
        )
        if is_agnes_source(source, source_tools):
            continue
        usable = [t for t in source_tools if _tool_usable_by(t, source["id"], uid)]
        if not usable:
            continue
        sources[source["id"]] = source
        tools.extend(usable)
    repo = _repo()
    skills = (
        [
            {"id": r["id"], "title": r["name"], "kind": kind}
            for kind in (KIND_SKILL, KIND_PLUGIN)
            for r in repo.list_store_entities(uid, kind, limit=HARNESS_LIST_MAX)
        ]
        if scope["skills"]
        else []
    )
    return {
        "sources": sources,
        "tools": tools,
        "tables": frozenset(tables),
        "collections": collections,
        "skills": skills,
        "scope": scope,
    }


def harness_options(user: dict) -> dict:
    from src.chat_channels.guard_rail_classifier import model_configured

    a = _harness_assets(user, FULL_SCOPE)
    sources = a["sources"]
    return {
        "decision_function_ready": model_configured(),
        "connections": [
            {
                "id": sid,
                "name": str(source.get("name") or sid),
                "tools": sum(1 for t in a["tools"] if t.get("source_id") == sid),
            }
            for sid, source in sources.items()
        ],
        "tables": len(a["tables"]),
        "collections": len(a["collections"]),
        "skills": len(a["skills"]),
    }


def check_item(kind: str, ref_id: str | None, options: dict, contributor: dict) -> tuple[str | None, dict]:
    uid = str(contributor["id"])
    reach = _reach()
    if kind == KIND_INSTRUCTIONS:
        return None, {}
    if kind == KIND_HARNESS:
        return None, _harness_assets(contributor, harness_scope(options))
    if not ref_id:
        return REASON_MISSING, {}
    if kind == KIND_TABLE:
        usable, present = _open_tables([ref_id])
        if not present:
            return REASON_MISSING, {}
        if not usable:
            return REASON_PERSONAL, {}
        if ref_id not in reach(uid, ResourceType.TABLE.value):
            return REASON_LOST_ACCESS, {}
        return None, {"tables": frozenset({ref_id})}
    if kind == KIND_PACKAGE:
        from src.repositories import data_packages_repo

        package = memoized(("contrib_package", ref_id), lambda: data_packages_repo().get(ref_id))
        if package is None:
            return REASON_MISSING, {}
        ids = [
            t["id"] for t in memoized(("contrib_pkg_tables", ref_id), lambda: data_packages_repo().list_tables(ref_id))
        ]
        usable, _present = _open_tables(ids)
        if ids and not usable:
            return REASON_PERSONAL, {"package": package}
        readable = frozenset(t for t in usable if t in reach(uid, ResourceType.TABLE.value))
        if not readable:
            return REASON_LOST_ACCESS, {"package": package}
        return None, {"tables": readable, "package": package}
    if kind == KIND_COLLECTION:
        from src.repositories.chat_channels_pg import POLICY_MISSING, POLICY_OPEN

        state = _data_states([(ResourceType.COLLECTION.value, ref_id)]).get(
            (ResourceType.COLLECTION.value, ref_id), POLICY_MISSING
        )
        if state == POLICY_MISSING:
            return REASON_MISSING, {}
        if state != POLICY_OPEN:
            return REASON_PERSONAL, {}
        if ref_id not in reach(uid, ResourceType.COLLECTION.value):
            return REASON_LOST_ACCESS, {}
        return None, {"collections": frozenset({ref_id})}
    if kind == KIND_MCP:
        from app.api.mcp_policy import mcp_source_is_visible_to
        from src.repositories import mcp_sources_repo, tool_registry_repo

        source = memoized(("contrib_source", ref_id), lambda: mcp_sources_repo().get(ref_id))
        if source is None or not source.get("enabled", True):
            return REASON_MISSING, {}
        if not mcp_source_is_visible_to(uid, ref_id):
            return REASON_LOST_ACCESS, {"source": source}
        if not _source_signed_in(source, uid):
            return REASON_SIGNED_OUT, {"source": source}
        tools = []
        for tool_id in options.get("tools") or []:
            tool = memoized(("contrib_tool", tool_id), lambda tid=tool_id: tool_registry_repo().get(tid))
            if tool is not None and _tool_usable_by(tool, ref_id, uid):
                tools.append(tool)
        if not tools:
            return REASON_LOST_ACCESS, {"source": source}
        return None, {"source": source, "tools": tools}
    if kind in (KIND_SKILL, KIND_PLUGIN):
        from src.repositories import store_entities_repo

        entity = memoized(("contrib_entity", ref_id), lambda: store_entities_repo().get(ref_id))
        if entity is None or entity.get("type") != kind:
            return REASON_MISSING, {}
        if not _entity_visible(entity, contributor):
            return REASON_LOST_ACCESS, {"entity": entity}
        return None, {"entity": entity}
    if kind == KIND_FILE:
        from src.repositories import chat_uploads_repo

        row = memoized(("contrib_upload", ref_id), lambda: chat_uploads_repo().get(ref_id))
        email = str(contributor.get("email") or "")
        if row is None:
            return REASON_MISSING, {}
        if str(row.get("owner_email") or "").lower() != email.lower():
            return REASON_LOST_ACCESS, {}
        path = _upload_path(row, str(row.get("owner_email") or email))
        if path is None:
            return REASON_MISSING, {}
        return None, {"upload": row, "path": path}
    if kind == KIND_NOTE:
        from src.corporate_memory.scope import KIND_AGENT_USER, KIND_USER
        from src.corporate_memory.scope_moves import PERSONAL_REPO

        note = memoized(("contrib_note", ref_id), lambda: _repo().get_memory_note(ref_id))
        if note is None or note.get("status") != "active":
            return REASON_MISSING, {}
        if note.get("source_kind") == PERSONAL_REPO:
            return REASON_REPOSITORY_NOTE, {}
        if note.get("scope_user_id") != uid or note.get("scope_kind") not in (KIND_USER, KIND_AGENT_USER):
            return REASON_LOST_ACCESS, {}
        return None, {"note": note}
    return REASON_MISSING, {}


@dataclass
class ChannelContext:
    channel: dict
    policy: dict
    blocks: frozenset[tuple[str, str]]
    member_ids: frozenset[str]
    items: list[Resolved]

    def usable(self) -> list[Resolved]:
        return [r for r in self.items if r.usable]

    def find(self, contribution_id: str) -> Resolved | None:
        return next((r for r in self.items if r.id == contribution_id), None)

    def data_reach(self) -> dict[str, frozenset[str]]:
        tables: set[str] = set()
        collections: set[str] = set()
        for r in self.usable():
            tables |= r.tables
            collections |= r.collections
        out: dict[str, frozenset[str]] = {}
        if tables:
            out[ResourceType.TABLE.value] = frozenset(tables)
        if collections:
            out[ResourceType.COLLECTION.value] = frozenset(collections)
        return out

    def data_provenance(self) -> dict[tuple[str, str], list[str]]:
        out: dict[tuple[str, str], list[str]] = {}
        for r in self.usable():
            for t in sorted(r.tables):
                out.setdefault((ResourceType.TABLE.value, t), []).append(r.contributor_name)
            for c in sorted(r.collections):
                out.setdefault((ResourceType.COLLECTION.value, c), []).append(r.contributor_name)
        return out


def kind_allowed(kind: str, policy: dict, channel: dict | None = None) -> str | None:
    from src.chat_channels.config import instance_contribution_kinds

    if kind in SESSION_EXCLUDED_KINDS and is_collaborative(channel):
        return REASON_KIND_SESSION
    instance = instance_contribution_kinds()
    if instance is not None and kind not in instance:
        return REASON_KIND_INSTANCE
    allowed = policy.get("allowed_kinds")
    if allowed and kind not in allowed:
        return REASON_KIND_CHANNEL
    return None


def _channel_of(contribution: dict) -> dict | None:
    from src.repositories import chat_channel_repo

    channel_id = str(contribution["channel_id"])
    return memoized(("contrib_channel", channel_id), lambda: chat_channel_repo().get_channel(channel_id))


def resolve_one(
    contribution: dict,
    *,
    policy: dict,
    blocks: frozenset[tuple[str, str]],
    member_ids: frozenset[str],
    joined_at: dict[str, Any] | None = None,
    guard_rails: list[dict] | None = None,
) -> Resolved:
    from src.chat_channels.config import shared_context_enabled
    from src.chat_channels.rules import _chat_allowed, user_is_active
    from src.repositories.chat_channel_contributions_pg import STATUS_ACTIVE, STATUS_PENDING

    uid = str(contribution["contributed_by_user_id"])
    person = _user(uid)
    name = display_name(person)
    status = contribution["status"]

    rails = list(guard_rails or [])

    def ended(reason: str) -> Resolved:
        return Resolved(contribution=contribution, reason=reason, contributor_name=name, guard_rails=rails)

    if status == STATUS_PENDING:
        return ended(REASON_PENDING)
    if status != STATUS_ACTIVE:
        return ended(contribution.get("status_reason") or status)
    if not shared_context_enabled():
        return ended(REASON_MODE_OFF)
    if uid not in member_ids:
        return ended(REASON_LEFT)
    joined = (joined_at or {}).get(uid)
    if joined is not None and contribution.get("created_at") is not None and contribution["created_at"] < joined:
        return ended(REASON_LEFT)
    if person is None or not user_is_active(uid):
        return ended(REASON_INACTIVE)
    if not _chat_allowed(uid):
        return ended(REASON_CHAT_LOST)
    if contribution["kind"] == KIND_HARNESS:
        from src.chat_channels.config import collaborative_sessions_enabled

        if not collaborative_sessions_enabled():
            return ended(REASON_MODE_OFF)
    else:
        kind_reason = kind_allowed(contribution["kind"], policy, _channel_of(contribution))
        if kind_reason is not None:
            return ended(kind_reason)
    if contribution.get("ref_id") and (contribution["kind"], contribution["ref_id"]) in blocks:
        return ended(REASON_BLOCKED)
    try:
        reason, asset = check_item(contribution["kind"], contribution.get("ref_id"), contribution["options"], person)
    except Exception:
        logger.warning("contribution %s could not be checked", contribution["id"], exc_info=True)
        reason, asset = REASON_MISSING, {}
    if reason is None and (asset.get("tables") or asset.get("collections")):
        blocked_tables = frozenset(ref for kind, ref in blocks if kind == KIND_TABLE)
        blocked_collections = frozenset(ref for kind, ref in blocks if kind == KIND_COLLECTION)
        asset = {
            **asset,
            "tables": frozenset(asset.get("tables") or frozenset()) - blocked_tables,
            "collections": frozenset(asset.get("collections") or frozenset()) - blocked_collections,
        }
        if not asset["tables"] and not asset["collections"] and contribution["kind"] != KIND_HARNESS:
            reason = REASON_BLOCKED
    return Resolved(
        contribution=contribution,
        reason=reason,
        contributor_name=name,
        tables=asset.get("tables", frozenset()) if reason is None else frozenset(),
        collections=asset.get("collections", frozenset()) if reason is None else frozenset(),
        tools=asset.get("tools", []) if reason is None else [],
        source=asset.get("source"),
        asset=asset,
        guard_rails=rails,
    )


def effective_context(channel: dict, *, include_ended: bool = False) -> ChannelContext:
    from src.repositories import chat_channel_repo

    repo = _repo()
    policy = repo.get_policy(channel["id"])
    blocks = frozenset((b["kind"], b["ref_id"]) for b in repo.list_blocks(channel["id"]))
    members = chat_channel_repo().list_members(channel["id"])
    member_ids = frozenset(m["user_id"] for m in members)
    joined_at = {m["user_id"]: m.get("joined_at") for m in members}
    rows = repo.list_for_channel(channel["id"], include_ended=include_ended)
    rails = repo.guard_rails_for(c["id"] for c in rows)
    docs = member_rail_docs(channel)
    items = [
        resolve_one(
            c,
            policy=policy,
            blocks=blocks,
            member_ids=member_ids,
            joined_at=joined_at,
            guard_rails=rails_with_doc(c, rails.get(c["id"], []), docs),
        )
        for c in rows
    ]
    return ChannelContext(channel=channel, policy=policy, blocks=blocks, member_ids=member_ids, items=items)


def member_rail_docs(channel: dict) -> dict[str, str]:
    if not is_collaborative(channel):
        return {}
    from src.repositories import collaborative_sessions_repo

    rows = memoized(
        ("collab_member_rails", channel["id"]),
        lambda: collaborative_sessions_repo().guard_rails_for_channel(channel["id"]),
    )
    return {uid: str(row.get("markdown") or "") for uid, row in rows.items() if row.get("markdown")}


def rails_with_doc(contribution: dict, rails: list[dict], docs: dict[str, str]) -> list[dict]:
    doc = docs.get(str(contribution["contributed_by_user_id"]))
    if not doc:
        return rails
    return [{"guard_rail_id": None, "text": doc, "enforce": [], "document": True}, *rails]


def cached_context(channel: dict) -> ChannelContext:
    from src.chat_channels import context_cache

    return context_cache.get_or_build(channel, False, lambda: effective_context(channel))


def contributed_reach(channel: dict) -> dict[str, frozenset[str]]:
    return cached_context(channel).data_reach()


def _clean(text: str) -> str:
    return "".join(ch if ch.isprintable() or ch in "\n\t" else " " for ch in text).strip()


def _secret_check(text: str) -> None:
    from src.store_guardrails.static_scan import secret_findings

    findings = secret_findings(text)
    if findings:
        raise ContributionError(422, "contribution_contains_secret", findings=findings)


def _text_limit_check(text: str) -> None:
    from src.chat_channels.config import contribution_text_max_chars

    limit = contribution_text_max_chars()
    if len(text) > limit:
        raise ContributionError(422, "contribution_text_too_long", limit=limit)


def _require_usable(reason: str | None, kind: str, ref_id: str | None) -> None:
    if reason is None:
        return
    if reason == REASON_REPOSITORY_NOTE:
        raise ContributionError(422, "contribution_kind_not_allowed", kind=kind, id=ref_id, reason=reason)
    code = {
        REASON_MISSING: "contribution_item_not_found",
        REASON_PERSONAL: "contribution_personal_data",
        REASON_SIGNED_OUT: "contributor_not_signed_in",
    }.get(reason, "contributor_lacks_item")
    raise ContributionError(404 if code == "contribution_item_not_found" else 422, code, kind=kind, id=ref_id)


def _pick_tools(source_id: str, requested: list[str] | None, user_id: str) -> list[dict]:
    from src.repositories import tool_registry_repo

    available = tool_registry_repo().list_for_source(source_id)
    by_key: dict[str, dict] = {}
    for tool in available:
        for key in (tool.get("tool_id"), tool.get("exposed_name"), tool.get("original_name")):
            if key:
                by_key.setdefault(str(key), tool)
    if not requested:
        picked = [t for t in available if _tool_usable_by(t, source_id, user_id)]
        if not picked:
            raise ContributionError(422, "contributor_lacks_item", kind=KIND_MCP, id=source_id, reason="no_read_tools")
        return picked[:TOOLS_MAX]
    if len(requested) > TOOLS_MAX:
        raise ContributionError(422, "contribution_too_many_tools", limit=TOOLS_MAX)
    picked = []
    for name in dict.fromkeys(requested):
        tool = by_key.get(name)
        if tool is None:
            raise ContributionError(404, "contribution_item_not_found", kind="tool", id=name)
        if not tool_is_read_only(tool):
            raise ContributionError(422, "contribution_tool_mutating", tool=name)
        if not _tool_usable_by(tool, source_id, user_id):
            raise ContributionError(422, "contributor_lacks_item", kind="tool", id=name)
        picked.append(tool)
    return picked


def prepare(
    *,
    kind: str,
    ref_id: str | None,
    title: str | None,
    body: str | None,
    tools: list[str] | None,
    contributor: dict,
) -> dict:
    if kind not in KINDS:
        raise ContributionError(422, "contribution_kind_invalid", kind=kind)
    uid = str(contributor["id"])
    ref = (ref_id or "").strip() or None
    text = _clean(body) if body else None
    if kind == KIND_INSTRUCTIONS:
        if not text:
            raise ContributionError(422, "contribution_text_required")
        _text_limit_check(text)
        _secret_check(text)
        name = _clean(title or "") or text.splitlines()[0]
        return {"kind": kind, "ref_id": None, "title": name[:TITLE_MAX_CHARS], "body": text, "options": {}}
    if not ref:
        raise ContributionError(422, "contribution_ref_required", kind=kind)
    if text:
        raise ContributionError(422, "contribution_body_not_used", kind=kind)
    options: dict = {}
    if kind == KIND_MCP:
        from src.repositories import mcp_sources_repo

        source = mcp_sources_repo().get(ref)
        if source is None or not source.get("enabled", True):
            raise ContributionError(404, "contribution_item_not_found", kind=kind, id=ref)
        picked = _pick_tools(ref, tools, uid)
        options = {"tools": [t["tool_id"] for t in picked]}
    elif tools:
        raise ContributionError(422, "contribution_tools_not_used", kind=kind)
    reason, asset = check_item(kind, ref, options, contributor)
    _require_usable(reason, kind, ref)
    default_title = _default_title(kind, ref, asset)
    if kind == KIND_FILE:
        content = _read_file(asset["path"], limit=READ_MAX_CHARS)
        if content is None:
            raise ContributionError(422, "contribution_file_not_text", id=ref)
        _secret_check(content)
    if kind == KIND_NOTE:
        _secret_check(str(asset["note"].get("statement") or ""))
    name = _clean(title or "") or default_title
    return {"kind": kind, "ref_id": ref, "title": name[:TITLE_MAX_CHARS], "body": None, "options": options}


def _default_title(kind: str, ref: str, asset: dict) -> str:
    if kind == KIND_TABLE:
        from src.repositories import table_registry_repo

        row = table_registry_repo().get(ref) or {}
        return str(row.get("name") or ref)
    if kind == KIND_PACKAGE:
        return str((asset.get("package") or {}).get("name") or ref)
    if kind == KIND_COLLECTION:
        from src.repositories import file_corpora_repo

        row = file_corpora_repo().get(ref) or {}
        return str(row.get("name") or ref)
    if kind == KIND_MCP:
        return str((asset.get("source") or {}).get("name") or ref)
    if kind in (KIND_SKILL, KIND_PLUGIN):
        return str((asset.get("entity") or {}).get("name") or ref)
    if kind == KIND_FILE:
        return str((asset.get("upload") or {}).get("filename") or ref)
    if kind == KIND_NOTE:
        return str((asset.get("note") or {}).get("title") or ref)
    return ref


def _read_file(path: Path, *, limit: int) -> str | None:
    try:
        with path.open("rb") as stream:
            raw = stream.read(limit * 4 + 1)
    except OSError:
        return None
    if b"\x00" in raw[:8192]:
        return None
    text = raw.decode("utf-8", errors="replace")
    return text[:limit]


def _skill_texts(entity: dict, *, limit: int) -> list[tuple[str, str]]:
    from app.api.store import _iter_bundle_files, _plugin_dir

    root = _plugin_dir(str(entity["id"]))
    if not root.is_dir():
        return []
    out: list[tuple[str, str]] = []
    used = 0
    for path in _iter_bundle_files(root, "SKILL.md"):
        if len(out) >= PLUGIN_SKILLS_MAX or used >= limit:
            break
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = text[: max(limit - used, 0)]
        used += len(text)
        out.append((path.parent.name, text))
        if entity.get("type") == KIND_SKILL:
            break
    return out


def _refuse_secret_at_use(text: str) -> None:
    from src.store_guardrails.static_scan import secret_findings

    if secret_findings(text):
        raise ContributionError(409, "contribution_unusable", reason=REASON_SECRET)


def rails_text(r: Resolved) -> str:
    return "; ".join(" ".join(_clean(rail["text"]).split()) for rail in r.guard_rails)


def harness_summary(r: Resolved) -> str:
    a = r.asset
    parts: list[str] = []
    sources = a.get("sources") or {}
    if sources:
        names = ", ".join(_clean(str(s.get("name") or sid)) for sid, s in list(sources.items())[:10])
        parts.append(f"{len(sources)} connection(s) with {len(r.tools)} tool(s): {names}")
    if r.tables or r.collections:
        parts.append(f"{len(r.tables)} table(s), {len(r.collections)} collection(s)")
    if a.get("skills"):
        parts.append(f"{len(a['skills'])} skill(s)")
    return "; ".join(parts) or "nothing usable right now"


def harness_item(r: Resolved, item: str) -> str:
    a = r.asset
    kind, _sep, ref = item.partition(":")
    if kind == HARNESS_ITEM_SKILL and ref:
        from src.repositories import store_entities_repo

        if not any(sk["id"] == ref for sk in a.get("skills") or []):
            raise ContributionError(404, "harness_item_not_found", item=item)
        entity = store_entities_repo().get(ref)
        parts = _skill_texts(entity, limit=READ_MAX_CHARS) if entity else []
        if not parts:
            raise ContributionError(404, "harness_item_not_found", item=item)
        return "\n\n".join(f"## Skill {name}\n\n{text}" for name, text in parts)
    raise ContributionError(422, "harness_item_invalid", item=item)


def harness_index(r: Resolved) -> str:
    a = r.asset
    lines = ["Connections, call a tool with channel_contributed_tool (contribution_id, tool, arguments):"]
    sources = a.get("sources") or {}
    for sid, source in sources.items():
        lines.append(f"- connection «{_clean(str(source.get('name') or sid))}»")
        for tool in r.tools:
            if tool.get("source_id") != sid:
                continue
            access = "reads only" if tool_is_read_only(tool) else "can change things"
            lines.append(
                f"  - {tool.get('exposed_name') or tool.get('original_name')} ({access}): {tool.get('description') or ''}"
            )
            if tool.get("input_schema"):
                lines.append(f"    input schema: {tool['input_schema']}")
    if not sources:
        lines.append("- none signed in")
    lines.append("")
    lines.append(
        f"Data: {len(r.tables)} table(s) and {len(r.collections)} collection(s), read with the data tools "
        "(catalog, schema, sample, query, collections_*); the catalog names this member on each."
    )
    lines.append("")
    lines.append("Read one of these with channel_context_read and item=<value>:")
    for sk in a.get("skills") or []:
        lines.append(f"- skill:{sk['id']}: {KIND_WORDS.get(sk['kind'], sk['kind'])} «{_clean(str(sk['title']))}»")
    return "\n".join(lines)


def provenance_line(r: Resolved) -> str:
    head = f"Contributed by {r.contributor_name} ({KIND_WORDS.get(r.kind, r.kind)} «{r.contribution['title']}»)"
    rails = rails_text(r)
    return f"{head} · guard rails, follow them for every member: {rails}" if rails else head


def read_content(r: Resolved, *, item: str | None = None) -> str:
    kind = r.kind
    head = provenance_line(r)
    if kind == KIND_HARNESS:
        body = harness_item(r, item) if item else harness_index(r)
        return f"{head}\n\n{body}"
    if item:
        raise ContributionError(422, "harness_item_invalid", item=item, kind=kind)
    if kind == KIND_INSTRUCTIONS:
        return f"{head}\n\n{r.contribution.get('body') or ''}"
    if kind == KIND_NOTE:
        note = r.asset["note"]
        text = f"# {note.get('title') or ''}\n\n{note.get('statement') or ''}"
        _refuse_secret_at_use(text)
        return f"{head}\n\n{text}"
    if kind == KIND_FILE:
        text = _read_file(r.asset["path"], limit=READ_MAX_CHARS)
        if text is None:
            raise ContributionError(409, "contribution_unusable", reason=REASON_MISSING)
        _refuse_secret_at_use(text)
        return f"{head}\n\n{text}"
    if kind in (KIND_SKILL, KIND_PLUGIN):
        parts = _skill_texts(r.asset["entity"], limit=READ_MAX_CHARS)
        if not parts:
            raise ContributionError(409, "contribution_unusable", reason=REASON_MISSING)
        body = "\n\n".join(f"## Skill {name}\n\n{text}" for name, text in parts)
        return f"{head}\n\n{body}"
    if kind in DATA_KINDS:
        lines = [head, "", "Read it with the data tools (catalog, schema, sample, query, collections_*):"]
        lines += [f"- table {t}" for t in sorted(r.tables)]
        lines += [f"- collection {c}" for c in sorted(r.collections)]
        return "\n".join(lines)
    if kind == KIND_MCP:
        lines = [head, "", "Call these with channel_contributed_tool (contribution_id, tool, arguments):"]
        for tool in r.tools:
            lines.append(f"- {tool.get('exposed_name') or tool.get('original_name')}: {tool.get('description') or ''}")
            if tool.get("input_schema"):
                lines.append(f"  input schema: {tool['input_schema']}")
        return "\n".join(lines)
    raise ContributionError(409, "contribution_unusable", reason=REASON_MISSING)


def describe(r: Resolved) -> dict:
    out = {
        "id": r.id,
        "kind": r.kind,
        "title": r.contribution["title"],
        "contributed_by": r.contributor_name,
        "provenance": provenance_line(r),
        "guard_rails": [rail_view(rail) for rail in r.guard_rails],
    }
    if r.kind == KIND_MCP:
        out["tools"] = [
            {"name": t.get("exposed_name") or t.get("original_name"), "description": t.get("description") or ""}
            for t in r.tools
        ]
    elif r.kind == KIND_HARNESS:
        out["summary"] = harness_summary(r)
        out["tools"] = [
            {"name": t.get("exposed_name") or t.get("original_name"), "description": t.get("description") or ""}
            for t in r.tools
        ]
        out["read_with"] = "channel_context_read (item: skill:<id>)"
    elif r.kind in DATA_KINDS:
        out["tables"] = sorted(r.tables)
        out["collections"] = sorted(r.collections)
    else:
        out["read_with"] = "channel_context_read"
    return out


def prompt_block(ctx: ChannelContext) -> str:
    usable = ctx.usable()
    if not usable:
        return ""
    lines = ["Channel context contributed by members (use it, and say whose it is when you rely on it):"]
    for r in usable:
        if r.kind == KIND_INSTRUCTIONS:
            continue
        line = f"- {KIND_WORDS.get(r.kind, r.kind)} «{_clean(r.contribution['title'])}» — from {r.contributor_name} (id {r.id})"
        if r.kind == KIND_HARNESS:
            line += f": {harness_summary(r)}"
        rails = rails_text(r)
        lines.append(f"{line} · guard rails: {rails}" if rails else line)
    instructions = [r for r in usable if r.kind == KIND_INSTRUCTIONS]
    for r in instructions:
        lines.append("")
        lines.append(f"Instructions from {r.contributor_name} («{_clean(r.contribution['title'])}»):")
        lines.append(_clean(r.contribution.get("body") or ""))
        rails = rails_text(r)
        if rails:
            lines.append(f"Guard rails on these instructions: {rails}")
    if any(r.guard_rails for r in usable):
        lines.append("")
        lines.append(
            "Guard rails are the contributor's conditions for using their item. They bind you for every "
            "member's question, also the contributor's own. If a request would break one, refuse that part "
            "and name the guard rail."
        )
    text = "\n".join(lines)
    if len(text) > PROMPT_CONTEXT_MAX_CHARS:
        text = text[:PROMPT_CONTEXT_MAX_CHARS] + "\n[channel context truncated; call channel_context for the rest]"
    return text


def record_use(r: Resolved, *, turn_id: str | None, actor_user_id: str | None, channel_id: str, how: str) -> None:
    from src.audit_helpers import log_safe

    if turn_id:
        try:
            _repo().record_use(r.id, turn_id=turn_id, actor_user_id=actor_user_id)
        except Exception:
            logger.warning("contribution use of %s not recorded", r.id, exc_info=True)
    log_safe(
        user_id=actor_user_id,
        action="chat_channel.contribution_use",
        resource=f"chat_channel:{channel_id}",
        params={
            "contribution_id": r.id,
            "kind": r.kind,
            "ref_id": r.contribution.get("ref_id"),
            "contributor_user_id": r.contribution["contributed_by_user_id"],
            "turn_id": turn_id,
            "how": how,
        },
    )


async def call_contributed_tool(r: Resolved, tool_name: str, arguments: dict, *, channel_id: str) -> tuple[bool, str]:
    import asyncio

    from app.api.mcp_policy import (
        CallerAuthority,
        enforce_agent_tool_arguments,
        enforce_passthrough_access,
        enforce_per_user_credential,
        enforce_personal_sign_in,
        enforce_source_url_runtime_policy,
        redact_response,
    )
    from connectors.mcp.client import call_tool_async
    from src.audit_helpers import log_safe

    tool = next(
        (t for t in r.tools if tool_name in (t.get("exposed_name"), t.get("original_name"), t.get("tool_id"))),
        None,
    )
    if tool is None:
        raise ContributionError(403, "contribution_tool_not_shared", tool=tool_name)
    read_only_rail = next((rail for rail in r.guard_rails if ENFORCE_READ_ONLY in (rail.get("enforce") or [])), None)
    if read_only_rail is not None and not tool_is_read_only(tool):
        raise ContributionError(403, "contribution_guard_rail", tool=tool_name, guard_rail=read_only_rail["text"])
    if not tool_is_read_only(tool):
        raise ContributionError(403, "contribution_tool_mutating", tool=tool_name)
    source = (r.asset.get("sources") or {}).get(tool.get("source_id")) or r.source or {}
    contributor_id = str(r.contribution["contributed_by_user_id"])
    authority = CallerAuthority(user_id=contributor_id, is_admin=False, restricted=True)
    try:
        await asyncio.to_thread(enforce_passthrough_access, tool, authority)
        enforce_source_url_runtime_policy(source)
        sign_in_user = await asyncio.to_thread(enforce_personal_sign_in, tool, source, authority)
        if sign_in_user != contributor_id:
            raise ContributionError(403, "contribution_unusable", reason=REASON_SIGNED_OUT)
        await asyncio.to_thread(enforce_per_user_credential, source, contributor_id, None)
        enforce_agent_tool_arguments(tool, authority, arguments)
    except ContributionError:
        raise
    except Exception as exc:
        log_safe(
            user_id=contributor_id,
            action="mcp.passthrough_denied",
            resource=f"mcp_tool:{tool.get('tool_id')}",
            result="denied",
            params={"reason": type(exc).__name__, "channel": channel_id, "contribution_id": r.id},
        )
        raise ContributionError(403, "contribution_tool_refused", tool=tool_name, detail=str(exc)[:500]) from exc
    try:
        result = await call_tool_async(
            source, tool["original_name"], arguments=arguments, caller_user_id=contributor_id
        )
    except Exception as exc:
        logger.warning("contributed tool %s failed", tool.get("tool_id"), exc_info=True)
        raise ContributionError(502, "contribution_tool_failed", tool=tool_name, detail=type(exc).__name__) from exc
    text, _data = redact_response(
        text=result.text,
        data=result.data,
        pii_fields=tool.get("pii_fields") if isinstance(tool.get("pii_fields"), list) else None,
    )
    log_safe(
        user_id=contributor_id,
        action="mcp.passthrough_call",
        resource=f"mcp_source:{tool['source_id']}",
        params={
            "tool_id": tool.get("tool_id"),
            "is_error": result.is_error,
            "signed_in_as": contributor_id,
            "channel": channel_id,
            "contribution_id": r.id,
        },
    )
    what = "lent harness" if r.kind == KIND_HARNESS else "contributed connection"
    head = f"Result from {source.get('name') or source.get('id')} as {r.contributor_name} ({what})"
    rails = rails_text(r)
    if rails:
        head += f"\nGuard rails from {r.contributor_name}, follow them in what you say: {rails}"
    return bool(result.is_error), f"{head}\n\n{text}"


def options_for(kind: str, user: dict) -> list[dict]:
    from src.repositories.chat_channels_pg import POLICY_OPEN

    uid = str(user["id"])
    reach = _reach()
    if kind == KIND_TABLE:
        from src.repositories import table_registry_repo

        ids = sorted(reach(uid, ResourceType.TABLE.value))
        usable, _ = _open_tables(ids)
        names = dict(table_registry_repo().list_name_index())
        return [
            {"id": t, "title": names.get(t) or t} for t in sorted(usable, key=lambda t: str(names.get(t) or t).lower())
        ]
    if kind == KIND_PACKAGE:
        from src.repositories import data_packages_repo

        readable = reach(uid, ResourceType.TABLE.value)
        members = data_packages_repo().list_member_ids_bulk()
        out = []
        for package in data_packages_repo().list(limit=2**31 - 1):
            ids = members.get(package["id"]) or []
            usable, _ = _open_tables(ids)
            mine = [t for t in usable if t in readable]
            if mine:
                out.append({"id": package["id"], "title": package["name"], "tables": len(mine)})
        return out
    if kind == KIND_COLLECTION:
        from src.repositories import file_corpora_repo

        ids = reach(uid, ResourceType.COLLECTION.value)
        states = _data_states((ResourceType.COLLECTION.value, c) for c in ids)
        return [
            {"id": c["id"], "title": c["name"]}
            for c in file_corpora_repo().list_all()
            if c["id"] in ids and states.get((ResourceType.COLLECTION.value, c["id"])) == POLICY_OPEN
        ]
    if kind == KIND_MCP:
        from app.api.mcp_policy import visible_mcp_source_ids
        from src.mcp_catalog import own_display_name
        from src.repositories import mcp_sources_repo, tool_registry_repo

        sources = [s for s in mcp_sources_repo().list_all(enabled_only=True)]
        visible = set(visible_mcp_source_ids(uid, [s["id"] for s in sources]))
        out = []
        for source in sources:
            if source["id"] not in visible:
                continue
            tools = [
                t for t in tool_registry_repo().list_for_source(source["id"]) if _tool_usable_by(t, source["id"], uid)
            ]
            if not tools:
                continue
            out.append(
                {
                    "id": source["id"],
                    "title": own_display_name(source) or source.get("name") or source["id"],
                    "signed_in": _source_signed_in(source, uid),
                    "tools": [
                        {
                            "id": t["tool_id"],
                            "name": t.get("exposed_name") or t.get("original_name"),
                            "description": t.get("description") or "",
                        }
                        for t in tools
                    ],
                }
            )
        return out
    if kind in (KIND_SKILL, KIND_PLUGIN):
        rows = _repo().list_store_entities(uid, kind)
        return [
            {
                "id": r["id"],
                "title": r["name"],
                "description": r.get("description") or "",
                "own": r["owner_user_id"] == uid,
            }
            for r in rows
        ]
    if kind == KIND_NOTE:
        return [{"id": r["id"], "title": r["title"]} for r in _repo().list_personal_notes(uid)]
    if kind == KIND_FILE:
        return [
            {"id": r["id"], "title": r["filename"], "created_at": r["created_at"]}
            for r in _repo().list_uploads(str(user.get("email") or ""))
        ]
    if kind == KIND_INSTRUCTIONS:
        return []
    raise ContributionError(422, "contribution_kind_invalid", kind=kind)


DATA_TOOL_TABLE_ARGS = {"schema": "table", "sample": "table"}
DATA_TOOL_COLLECTION_ARGS = {
    "collection_get": "collection_id",
    "collection_files": "collection_id",
    "collection_file_preview": "collection_id",
    "collections_document_counts": "collection_id",
    "collections_search": "collection_id",
}


def _table_name(table_id: str) -> str:
    from src.repositories import table_registry_repo

    row = memoized(("contrib_table_row", table_id), lambda: table_registry_repo().get(table_id)) or {}
    return str(row.get("name") or table_id)


def uses_item(r: Resolved, tool_name: str, arguments: dict) -> bool:
    if not isinstance(arguments, dict):
        return False
    if tool_name in DATA_TOOL_TABLE_ARGS:
        wanted = str(arguments.get(DATA_TOOL_TABLE_ARGS[tool_name]) or "").lower()
        return bool(wanted) and any(wanted in (t.lower(), _table_name(t).lower()) for t in r.tables)
    if tool_name == "query":
        sql = str(arguments.get("sql") or "").lower()
        for t in r.tables:
            names = {t.lower(), _table_name(t).lower()}
            if any(re.search(rf"(?<![\w.]){re.escape(n)}(?![\w])", sql) for n in names if n):
                return True
        return False
    if tool_name in DATA_TOOL_COLLECTION_ARGS:
        wanted = str(arguments.get(DATA_TOOL_COLLECTION_ARGS[tool_name]) or "")
        return bool(wanted) and wanted in r.collections
    return False


def data_uses(ctx: ChannelContext, tool_name: str, arguments: dict) -> list[Resolved]:
    return [r for r in ctx.usable() if r.kind in DATA_KINDS and uses_item(r, tool_name, arguments)]


def data_provenance_note(ctx: ChannelContext) -> str:
    provenance = ctx.data_provenance()
    if not provenance:
        return ""
    lines = ["Contributed by (data item -> member):"]
    for (kind, ident), names in sorted(provenance.items()):
        label = _table_name(ident) if kind == ResourceType.TABLE.value else ident
        lines.append(f"- {kind} {label}: {', '.join(dict.fromkeys(names))}")
    return "\n".join(lines)


def suggest_enforce(text: str) -> list[str]:
    return [ENFORCE_READ_ONLY] if _READ_ONLY_TEXT.search(text or "") else []


def rail_view(rail: dict) -> dict:
    enforce = [e for e in (rail.get("enforce") or []) if e in ENFORCE_VOCABULARY]
    return {
        "guard_rail_id": rail.get("guard_rail_id") or rail.get("id"),
        "text": rail.get("text") or "",
        "enforce": enforce,
        "enforced": bool(enforce),
    }


def clean_rail_text(text: Any) -> str:
    from src.store_guardrails.static_scan import secret_findings

    if not isinstance(text, str):
        raise ContributionError(422, "guard_rail_invalid", reason="text_required")
    cleaned = " ".join(_clean(text).split())
    if not cleaned:
        raise ContributionError(422, "guard_rail_invalid", reason="text_required")
    if len(cleaned) > GUARD_RAIL_MAX_CHARS:
        raise ContributionError(422, "guard_rail_invalid", reason="too_long", limit=GUARD_RAIL_MAX_CHARS)
    if secret_findings(cleaned):
        raise ContributionError(422, "guard_rail_contains_secret")
    return cleaned


def clean_enforce(enforce: Any, text: str) -> list[str]:
    if enforce is None:
        return suggest_enforce(text)
    if not isinstance(enforce, list) or any(e not in ENFORCE_VOCABULARY for e in enforce):
        raise ContributionError(422, "guard_rail_invalid", reason="unknown_enforce", allowed=sorted(ENFORCE_VOCABULARY))
    return sorted(set(enforce))


def resolve_rails(rails_in: list[dict] | None, user: dict) -> list[dict]:
    if not rails_in:
        return []
    if len(rails_in) > GUARD_RAILS_PER_SHARE_MAX:
        raise ContributionError(422, "guard_rail_invalid", reason="too_many", limit=GUARD_RAILS_PER_SHARE_MAX)
    repo = _repo()
    out: list[dict] = []
    seen: set[str] = set()
    for entry in rails_in:
        rail_id = entry.get("id") if isinstance(entry, dict) else None
        if rail_id:
            rail = repo.get_guard_rail(rail_id)
            if rail is None or rail["user_id"] != user["id"] or rail.get("retired_at") is not None:
                raise ContributionError(404, "guard_rail_not_found", id=rail_id)
        else:
            text = clean_rail_text((entry or {}).get("text"))
            rail = repo.create_guard_rail(
                user["id"], text=text, enforce=clean_enforce((entry or {}).get("enforce"), text)
            )
        if rail["id"] in seen:
            continue
        seen.add(rail["id"])
        out.append({"guard_rail_id": rail["id"], "text": rail["text"], "enforce": list(rail.get("enforce") or [])})
    return out


def _cut(value: Any) -> Any:
    if isinstance(value, str):
        return value[:ARGUMENT_VALUE_MAX_CHARS]
    if isinstance(value, dict):
        return {str(k)[:100]: _cut(v) for k, v in list(value.items())[:50]}
    if isinstance(value, list):
        return [_cut(v) for v in value[:50]]
    return value


def record_call(
    r: Resolved | None,
    *,
    channel_id: str,
    turn_id: str | None,
    actor_user_id: str | None,
    tool: str,
    arguments: dict | None,
    status: str,
    result: str | None = None,
    blocked_by: str | None = None,
    classifier_decision: str | None = None,
    classifier_reason: str | None = None,
    question_id: str | None = None,
) -> None:
    try:
        _repo().record_tool_call(
            channel_id=channel_id,
            turn_id=turn_id,
            contribution_id=r.id if r is not None else None,
            contributor_user_id=r.contribution["contributed_by_user_id"] if r is not None else None,
            actor_user_id=actor_user_id,
            tool=tool[:200],
            arguments=_cut(arguments or {}),
            status=status,
            result_summary=(result or "")[:RESULT_SUMMARY_MAX_CHARS] or None,
            guard_rails=[rail["text"] for rail in r.guard_rails] if r is not None else [],
            blocked_by=blocked_by,
            classifier_decision=classifier_decision,
            classifier_reason=classifier_reason,
            question_id=question_id,
        )
    except Exception:
        logger.warning("tool call on %s not recorded", r.id if r is not None else tool, exc_info=True)


def record_data_call(
    channel: dict, *, turn_id: str | None, actor_user_id: str | None, tool: str, arguments: dict, result: str | None
) -> list[Resolved]:
    if not is_contributed(channel):
        return []
    ctx = cached_context(channel)
    used = data_uses(ctx, tool, arguments)
    for r in used:
        record_use(r, turn_id=turn_id, actor_user_id=actor_user_id, channel_id=channel["id"], how=f"data:{tool}")
        record_call(
            r,
            channel_id=channel["id"],
            turn_id=turn_id,
            actor_user_id=actor_user_id,
            tool=tool,
            arguments=arguments,
            status="done",
            result=result,
        )
    return used
