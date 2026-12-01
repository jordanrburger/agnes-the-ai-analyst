"""Agent management API — `/api/v1/agents` (CRUD + scope + agent-PAT issuance).

Owner-scoped CRUD over agent profiles (v96, `docs/superpowers/specs/
2026-07-21-agent-profiles-and-agent-api-design.md` §2), per-agent scope
grants, and agent PAT issuance.

Ownership (normative, per the spec's auth matrix):
  - non-owner, non-admin -> 404 on every `{id}` route (existence is not
    leaked to a caller who isn't the owner).
  - admin -> GET allowed (read-only governance); mutations and token
    minting on a foreign agent -> 403 (admin never mints a PAT for
    someone else's agent).

Agent PATs cannot be issued for `'all'`-mode agents (including the default
agent) — token issuance requires all four scope modes to be `'selected'`.
"""

from __future__ import annotations

import functools

import contextlib
import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

import duckdb
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, StringConstraints, model_serializer
from sqlalchemy import exc as sa_exc
from starlette.concurrency import run_in_threadpool

from app.agent_avatar import ACCESSORIES, GLASS_COLORS, GLASS_SHAPES, ROLES, purpose_basis
from app.agent_looks import AgentAvatarLook, avatars_enabled, look_for_agent, looks_for_agents, looks_payload_for_user
from app.agent_templates import BUILTIN_PREFIX
from app.agents_model import (
    REASON_PERSONAL_AGENT_UNDELETABLE,
    build_agent_card,
    is_admin_manageable_system_agent,
    may_manage_agent,
    shared_via_by_agent,
    sharing_summaries,
)
from app.api.agent_templates import DESCRIPTION_MAX, AgentTemplateItem
from app.api._plain_name import plain_name
from app.middleware.nul_character import NUL_REFUSAL, NulCharacterRefused
from app.api.agents_builder_shared import AGENT_SLUG_MAX
from app.api.people_models import AgentAccountability
from app.auth.access import (
    _allowed_ids_for_user,
    is_user_admin,
    require_agent_profiles_enabled,
    require_resource_access,
    unrestricted_admin_reaches,
)
from app.auth.agent_management import (
    refuse_restricted_control_fields,
    require_agent_creator,
    require_agent_editor,
)
from app.auth.dependencies import _get_db, require_session_or_user_pat, require_session_token
from app.auth.elevation import admin_reach
from app.auth.jwt import create_access_token
from app.auth.super_admin import admin_reaches_item
from app.auth_context import AuthContext, build_auth_context
from app.chat.agent_display import initials as agent_initials
from app.chat.tool_runtime import (
    RUN_REVIEW_OFF,
    RUN_REVIEWS,
    RUNTIME_SANDBOX,
    RUNTIME_TOOLS,
    RUNTIMES,
    effective_run_review,
    effective_runtime,
    stored_run_review,
    stored_runtime,
    tools_runtime_available,
)
from app.resource_types import ResourceType
from app.services.agent_activity import RunStates
from app.services.agent_attention_notify import resolve_schedule_attention
from app.services.journey import mark_journey
from app.services.library_sharing import withdraw_pending_shares
from src.agent_instruction_history import RevisionMeta
from src.agent_tool_preflight import run_start_toolset, tools_unavailable_to_caller
from src.audit_helpers import log_safe
from src.corporate_memory.explicit_capture import SuggestRefused, suggest_memory_note
from src.corporate_memory.notebook import notebook_reader, notebook_scope
from src.llm_pricing import answer_model, largest_answer_usd, model_label
from src.corporate_memory.scope import MemoryReader
from src.corporate_memory.scope_moves import ScopeMoveRefused, move
from src.corporate_memory.scope_moves import promote as scope_promote
from src.corporate_memory.scope_moves import withdraw as scope_withdraw
from src.memory_note_flags import note_flags
from src.object_store import object_store
from src.plain_text import CONTROL_CHAR_RE, has_invisible_format, to_plain_text
from src.product_events import emit as product_events
from src.rbac import _credential_surface
from src.repositories import (
    RequiresPostgresBackend,
    access_token_repo,
    agent_action_policy_repo,
    agent_artifacts_repo,
    agent_avatars_repo,
    agent_connection_sign_ins_repo,
    agent_conversation_repo,
    agent_credentials_repo,
    agent_execution_profiles_repo,
    agent_pauses_repo,
    agent_runs_repo,
    agent_schedules_repo,
    agent_triggers_repo,
    agent_webhooks_repo,
    agents_repo,
    audit_repo,
    mcp_sources_repo,
    memory_notes_repo,
    memory_signals_repo,
    resource_grants_repo,
    store_entities_repo,
    use_pg,
    user_agent_listings_repo,
    users_repo,
)
from src.request_memo import active as memo_active
from src.request_memo import memoized, prime, request_memo, request_memo_scope
from src.sharepoint_access.disclosure import agent_sharepoint_collections, agent_sharepoint_collections_for
from src.sharepoint_access.manifest import readable_agent_memories, reader_scopes
from src.sharepoint_access.scope import read_scope_for_request
from src.source_access.principal import is_view_as

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

# Lowercase kebab-case, max 64 chars. "default" is reserved for the one
# seeded-per-owner default agent (created via `agents_repo().get_or_create_default`,
# never through this API).
_SLUG_RE = re.compile(rf"^[a-z0-9][a-z0-9-]{{0,{AGENT_SLUG_MAX - 1}}}$")
_RESERVED_SLUGS = frozenset({"default"})

AGENT_NAME_MAX = 120
_TOKEN_BUDGET_MAX = 2**63 - 1

_SELECTED_MODE_FIELDS = ("plugins_mode", "connections_mode", "tables_mode", "memory_mode")
# `slack_channel` is a ROUTING item, not a data-authority one: holding
# ('slack_channel', <channel_id>) makes @mentions in that channel run this
# agent (services/slack_bot/events.py). The scope-intersection axes each read
# their own item_type, so a binding grants no plugin/table/connection reach.
# At most one non-deleted agent may hold a given channel — enforced below.
# `data_package` and `collection` are DATA-authority items governed by
# `tables_mode`, exactly like `table` — they are what the /agents builder
# declares (`app/api/agents_builder_shared.py::_KNOWLEDGE_ITEM_TYPES`), and
# a declared
# package additionally stands for its member tables (expanded live in
# `src/agent_scope_intersection.py`). Accepted here so the governance API and
# the builder describe one scope model rather than two.
_ITEM_TYPES = frozenset(
    {"plugin", "connection", "table", "data_package", "collection", "memory_domain", "slack_channel"}
)

_SCOPE_MODE_VALUES = frozenset({"all", "selected"})
_MEMORY_WRITE_MODE_VALUES = frozenset({"off", "propose", "auto"})
_GRAPH_MODE_VALUES = frozenset({"all", "none"})
_RUNTIME_VALUES = frozenset(RUNTIMES)
_RUN_REVIEW_VALUES = frozenset(RUN_REVIEWS)

# Mirrors `src.repositories.agents._UPDATABLE` minus `slug` (immutable via
# this API — see `update_agent`; the draft-slug-follow rule still writes it
# internally, just never from a client-supplied value).
_UPDATABLE_FIELDS = frozenset(
    {
        "name",
        "description",
        "system_prompt",
        "model",
        "token_budget_monthly",
        "plugins_mode",
        "connections_mode",
        "tables_mode",
        "memory_mode",
        "memory_write_mode",
        "graph_mode",
        "runtime",
        "run_review",
        # Builder-shape projections (Task C1.1) — the same superset columns
        # the retired `/agents` builder router (`app/api/agents.py`, deleted
        # in Task C1.2) used to write.
        "role",
        "tone",
        "greeting",
        "knowledge",
        "plugins",
        "surfaces",
        "status",
    }
)


class CreateAgentRequest(BaseModel):
    name: str = ""
    # Optional (Task C1.1): auto-derived from `name` when omitted, the same
    # way `app.api.agents_builder_shared._unique_slug` does for the /agents
    # builder — a caller supplying one explicitly keeps the pre-existing
    # contract.
    slug: str | None = None
    description: str | None = None
    system_prompt: str | None = None
    model: str | None = None
    token_budget_monthly: int | None = Field(default=None, ge=0, le=_TOKEN_BUDGET_MAX)
    # --- Builder-shape projections (Task C1.1) — the /agents builder's own
    # wire fields, accepted here so ONE surface can do everything either
    # used to. `instructions` aliases the canonical `system_prompt` column
    # (an explicit `system_prompt` wins if both are sent); the rest are
    # literally the same column names the builder writes.
    instructions: str | None = None
    role: str | None = None
    tone: str | None = None
    greeting: str | None = None
    knowledge: list[str] | None = None
    plugins: list[str] | None = None
    connections: list[str] | None = None
    surfaces: dict[str, bool] | None = None
    #: 'draft' | 'ready'. Omitted keeps the pre-existing v1 default
    #: ('ready') — a v1 client that never mentions status is unaffected.
    status: str | None = None
    #: Start from a Library Agent Template — the same field name the retired
    #: `/agents` builder router used (behaviour only, see
    #: `app.api.agents_builder_shared._template_prefill`).
    template_entity_id: str | None = None
    sign_in_modes: dict[str, str] | None = None
    action_policy: dict[str, dict[str, Any]] | None = None
    graph_mode: str | None = None
    runtime: str | None = None
    run_review: str | None = None
    created_via: Literal["builder", "agents_plus"] | None = None


class UpdateAgentRequest(BaseModel):
    name: str | None = None
    # Accepted only so a PUT that supplies it can be rejected with
    # `slug_immutable` — never applied.
    slug: str | None = None
    description: str | None = None
    system_prompt: str | None = None
    model: str | None = None
    token_budget_monthly: int | None = Field(default=None, ge=0, le=_TOKEN_BUDGET_MAX)
    plugins_mode: str | None = None
    connections_mode: str | None = None
    tables_mode: str | None = None
    memory_mode: str | None = None
    memory_write_mode: str | None = None
    graph_mode: str | None = None
    runtime: str | None = None
    run_review: str | None = None
    sign_in_modes: dict[str, str] | None = None
    action_policy: dict[str, dict[str, Any]] | None = None
    # --- Builder-shape projections (Task C1.1), see CreateAgentRequest.
    instructions: str | None = None
    role: str | None = None
    tone: str | None = None
    greeting: str | None = None
    knowledge: list[str] | None = None
    plugins: list[str] | None = None
    connections: list[str] | None = None
    surfaces: dict[str, bool] | None = None
    status: str | None = None
    parent_agent_id: str | None = None
    unit_path: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] | None = (
        Field(default=None, max_length=16)
    )
    backup_user_id: str | None = None
    leads_unit: str | None = None
    responsibilities: (
        list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]] | None
    ) = Field(default=None, max_length=10)
    computer: str | None = Field(default=None, max_length=64)


class ScopeItem(BaseModel):
    item_type: str
    item_id: str


class SetScopeRequest(BaseModel):
    items: list[ScopeItem] = []
    # Per-collection audience-class pin (2026-08-30 sharepoint-acl-mirroring
    # plan, Task 9; spec §4.2, §7 step 6) — ``{collection_id: class_name}``.
    # Every entry is validated against ``src.audience_classes.
    # audience_class_map()`` (the collection must be TIERED, the class name
    # must be one of ITS configured classes) before being persisted as
    # ``agent_scope`` rows (see ``src.agent_scope_intersection.
    # AUDIENCE_CLASS_PIN_ITEM_TYPE``). ``None`` (omitted) leaves any
    # previously-stored pins untouched; ``{}`` explicitly clears them — the
    # SAME omitted-vs-empty convention Task 8's ``ConfirmScopeBody.
    # audience_classes`` already established for the sibling wizard field,
    # for the same reason: a scope PUT that says nothing about audience
    # tiers must not silently wipe a configured pin. The pin never widens
    # what the agent may reach (enforced in :func:`src.audience_classes.
    # audience_classes_for_caller`, not here) — it only selects, within a
    # tiered collection the agent can already read, which audience-tagged
    # variant it sees, and even then only when the agent's OWNER currently
    # holds that class or better (checked live at resolution time).
    audience_class: dict[str, str] | None = None


class CreateAgentTokenRequest(BaseModel):
    name: str
    expires_in_days: int | None = 90  # null = no expiry


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _refuse_claude_pin(model: str | None) -> None:
    from app.api.server_config_ai_providers import claude_model_refusal
    from app.chat.llm_main import NO_CLAUDE

    reason = claude_model_refusal(model)
    if reason:
        raise _err(422, NO_CLAUDE, reason)


def _require_avatars_enabled() -> None:
    if not avatars_enabled():
        raise _err(404, "not_found", "Not found")


def _avatar_writer(user: dict[str, Any]) -> str | None:
    from app.auth.view_as import active_ticket

    return None if active_ticket() is not None else str(user["id"])


def _avatar_for(
    row: dict[str, Any], writer: str | None = None, prefer: dict[str, str] | None = None
) -> dict[str, str] | None:
    if not avatars_enabled():
        return None
    try:
        return look_for_agent(row, writer=writer, prefer=prefer)
    except Exception:
        logger.warning("agents: could not resolve the avatar of %s", row.get("id"), exc_info=True)
        return None


def _template_look_hint(template_id: str) -> dict[str, str] | None:
    if not template_id:
        return None
    from app.agent_avatar import glass_colour, glass_shape
    from app.agent_looks import builtin_looks

    builtin = builtin_looks().get(template_id)
    if builtin:
        return {"colour": builtin["colour"], "accessory": builtin["accessory"], "shape": builtin["shape"]}
    return {"colour": glass_colour(template_id), "shape": glass_shape(template_id)}


def _attach_avatars(rows: list[dict[str, Any]], data: list[dict[str, Any]], writer: str | None = None) -> None:
    if not rows or not avatars_enabled():
        return
    try:
        looks = looks_for_agents(rows, writer=writer)
    except Exception:
        logger.warning("agents: could not resolve avatars for the agent list", exc_info=True)
        return
    for item in data:
        item["avatar"] = looks.get(str(item["id"]))


def _schedule_counts(owner_user_id: str) -> dict[str, int]:
    """Schedules per agent for the caller's OWN agents, in one read — a
    listing that counted per row would be the same N+1 the scope and binding
    reads above avoid. A shared agent's schedules are counted apart, enabled
    ones only (`_running_schedule_counts`). Fails soft: a card without the
    figure beats no card."""
    from src.repositories import agent_schedules_repo
    from src.request_memo import memoized

    counts: dict[str, int] = {}
    try:
        for row in memoized(
            ("agent_schedules_for_owner", owner_user_id), lambda: agent_schedules_repo().list_for_owner(owner_user_id)
        ):
            counts[str(row.get("agent_id") or "")] = counts.get(str(row.get("agent_id") or ""), 0) + 1
    except Exception:
        logger.warning("agents: counting schedules for %s failed", owner_user_id, exc_info=True)
    return counts


def _running_schedule_counts(agent_ids: set[str]) -> dict[str, int]:
    """Enabled schedules per agent for agents shared with the caller, in one
    read: a count only, so a recipient can tell that the owner runs it on a
    schedule. Fails soft like `_schedule_counts`."""
    from src.repositories import agent_schedules_repo

    counts: dict[str, int] = {}
    try:
        for row in agent_schedules_repo().list_enabled():
            agent_id = str(row.get("agent_id") or "")
            if agent_id in agent_ids:
                counts[agent_id] = counts.get(agent_id, 0) + 1
    except Exception:
        logger.warning("agents: counting shared agents' schedules failed", exc_info=True)
    return counts


def _schedule_count(agent_id: str) -> int:
    """One agent's schedule count, for the single-row routes."""
    from src.repositories import agent_schedules_repo

    if not agent_id:
        return 0
    try:
        return int(agent_schedules_repo().count_for_agent(agent_id))
    except Exception:  # noqa: BLE001 - a card without the figure beats no card
        return 0


def _all_prompt_bindings() -> dict[str, str]:
    """``{agent_id: git_path}`` for every git-bound agent, in ONE query.

    The list endpoint serialises every row, so without this each row would
    cost its own binding lookup. Same shape of fix as its batched
    ``scope_rows``. Degrades to "nothing is bound" on a DuckDB instance,
    which is the truth there.
    """
    from src.repositories import RequiresPostgresBackend, agent_prompt_bindings_repo

    try:
        rows = agent_prompt_bindings_repo().list_bound()
    except RequiresPostgresBackend:
        return {}
    return {r["agent_id"]: r["git_path"] for r in rows}


def _all_artifact_bindings() -> dict[str, str]:
    from src.repositories import RequiresPostgresBackend, agent_prompt_bindings_repo

    try:
        return agent_prompt_bindings_repo().list_artifact_bound()
    except RequiresPostgresBackend:
        return {}


def _voice_enabled_agent_ids() -> set[str]:
    from src.repositories import RequiresPostgresBackend, agent_voice_settings_repo

    try:
        return agent_voice_settings_repo().enabled_agent_ids()
    except RequiresPostgresBackend:
        return set()
    except Exception:
        logger.warning("agents: could not read which agents take calls", exc_info=True)
        return set()


def _voice_enabled(agent_id: str) -> bool:
    from src.repositories import RequiresPostgresBackend, agent_voice_settings_repo

    try:
        return bool(agent_voice_settings_repo().get(agent_id).get("enabled"))
    except RequiresPostgresBackend:
        return False
    except Exception:
        logger.warning("agents: could not read voice settings for %s", agent_id, exc_info=True)
        return False


def _instructions_artifact(row: dict[str, Any], uid: str) -> dict[str, Any]:
    from src.voice.instructions import instruction_artifact_status

    status = instruction_artifact_status(row, {"id": uid, "is_admin": admin_reach(uid)})
    return {key: status[key] for key in ("artifact_id", "title", "editors", "warning")}


def _prompt_binding_git_path(agent_id: str) -> str | None:
    """Repo path this agent's prompt is bound to, or None when unbound.

    Swallows ``RequiresPostgresBackend``: a DuckDB-backed instance has no
    bindings at all, so nothing is ever locked there.
    """
    from src.repositories import RequiresPostgresBackend, agent_prompt_bindings_repo

    # ONLY RequiresPostgresBackend is swallowed: a DuckDB instance has no
    # bindings table, so "unbound" is the truth there. Any other repository
    # error is NOT evidence the agent is unbound — swallowing it would let a
    # transient Postgres failure disable this ownership guard and allow the
    # owner to overwrite a repo-owned prompt's stored fallback. A lock fails
    # CLOSED: the error propagates and the update aborts before it writes.
    try:
        meta = agent_prompt_bindings_repo().get(agent_id)
    except RequiresPostgresBackend:
        return None
    if (meta.get("source_mode") or "editor") != "git":
        return None
    return meta.get("git_path")


def _audit(actor: str, action: str, target: str, params: dict | None = None) -> None:
    try:
        audit_repo().log(user_id=actor, action=action, resource=f"agent:{target}", params=params)
    except Exception:
        pass


def _policied_tables_disclosure(knowledge: list[str], owner_user_id: str | None) -> list[dict[str, Any]]:
    """Tables in ``knowledge`` (this agent's attached data packages) that
    carry an access policy, diagnosed for the agent's OWNER (design doc
    §12). Bounded and cheap in the common case: an empty ``knowledge`` list
    (most agents) short-circuits before any query, and a live per-table
    check only runs for a package a caller has actually attached — the same
    self-audit cost `/api/me/effective-access` already accepts, applied to
    a strictly smaller set (this agent's own scope, not every table the
    caller can reach).

    A Slack channel bound to this agent, or a scheduled run, answers
    EVERYONE with this OWNER's slice — never the person actually asking —
    so the owner must see it here, on every read of their own agent,
    whether that read lands on the `/agents` page or `agnes agent show`.
    A direct caller (agent-as-API, chat, a delegated turn) is filtered by
    ITS OWN identity instead (`src/access_policy.py::_resolve_identity`)
    and is unaffected by what this reports.
    """
    if not knowledge or not owner_user_id:
        return []
    owner = users_repo().get_by_id(owner_user_id)
    if not owner:
        return []
    from app.services.agent_ingredients import policy_disclosure_for_knowledge

    return policy_disclosure_for_knowledge(knowledge, {"id": owner["id"], "email": owner.get("email")})


def _serialized_connections(agent_id: str, scope_rows: list[dict[str, Any]] | None) -> list[str]:
    from app.api.agents_builder_shared import _connection_ids

    if scope_rows is None:
        try:
            scope_rows = agents_repo().get_scope(agent_id)
        except Exception as e:
            logger.warning("agents: could not read connections for %s: %s", agent_id, e)
            return []
    return _connection_ids(scope_rows)


def _assigned_computer_id(row: dict[str, Any], uid: str | None) -> str | None:
    from src.computers.config import enabled
    from src.repositories import RequiresPostgresBackend, computers_repo

    if uid is None or str(row.get("owner_user_id")) != str(uid) or not enabled():
        return None
    try:
        link = computers_repo().assignment(str(row["id"]))
    except RequiresPostgresBackend:
        return None
    return str(link["computer_id"]) if link is not None else None


def _serialize(
    row: dict[str, Any],
    *,
    scope_rows: list[dict[str, Any]] | None = None,
    prompt_bindings: dict[str, str] | None = None,
    artifact_bindings: dict[str, str] | None = None,
    uid: str | None = None,
    owner_names: dict[str, dict[str, Any]] | None = None,
    auth: AuthContext | None = None,
    schedule_counts: dict[str, int] | None = None,
    sign_in_modes: dict[str, dict[str, str]] | None = None,
    action_policies: dict[str, dict[str, dict[str, Any]]] | None = None,
    shared_via: dict[str, dict[str, Any]] | None = None,
    voice_enabled_ids: set[str] | None = None,
    sharepoint_collections_by_agent: dict[str, list[dict[str, str]]] | None = None,
    with_toolset: bool = True,
    personal_modes: dict[str, str] | None = None,
    caller_is_admin: bool | None = None,
    index_only: bool = False,
    personal_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Wire shape for one agent row.

    Builder-shape projections (Task C1.1): `knowledge`/`plugins`/`surfaces`
    are opaque JSON TEXT columns — decoded here into real lists/dicts so a
    caller sees the same round-trip shape the retired `/agents` builder
    router showed, not an unparsed string. `knowledge`/`plugins` are
    additionally hydrated from `agent_scope` when the JSON columns are empty
    (`app.api.agents_builder_shared._hydrate_builder_axes`) — an agent
    scoped through `agnes agent scope set` or the `PUT .../scope` route
    never touches those columns, so without this a v1 read would show "no
    declaration" for an agent that in fact has real scope. `instructions`
    aliases the canonical `system_prompt` column under the builder's own
    field name.
    `scope_rows` lets a caller (the list endpoint) supply a batched read so
    hydrating every row does not turn a listing into an N+1 — see
    `list_agents`'s own `scope_by_agent` pattern.

    `uid`, when given, adds `mine` (Task C1.2) — the caller's OWN builder
    field name for "did I create this row". The web chat agent picker
    (`app/web/static/js/chat.js::_refreshAgents`) uses it to group agents
    shared with the caller under "Shared with you", and /agents to render
    them read-only. Every route below passes its caller's id, matching the
    builder's own `_agent_out`, which computed `mine` unconditionally.
    """
    from app.api.agents_builder_shared import _decode, _hydrate_builder_axes

    admin_cache: list[bool] = [] if caller_is_admin is None else [caller_is_admin]

    def caller_admin() -> bool:
        if not admin_cache:
            admin_cache.append(admin_reach(uid))
        return admin_cache[0]

    def caller_reaches() -> bool:
        return caller_admin() and admin_reaches_item(row.get("owner_user_id"), str(uid))

    out = dict(row)
    parent_id = out.get("parent_agent_id")
    if parent_id and uid is not None and str(row.get("owner_user_id")) != str(uid):
        from src.people.place import nameable_agent_ids

        if parent_id not in nameable_agent_ids(str(uid), [parent_id], admin=bool(auth and auth.admin_elevated)):
            out["parent_agent_id"] = None
    for key in ("created_at", "updated_at", "deleted_at"):
        if out.get(key) is not None:
            out[key] = str(out[key])
    out["instructions"] = out.get("system_prompt") or ""
    out["graph_mode"] = out.get("graph_mode") or "all"
    out["runtime"] = stored_runtime(out)
    out["effective_runtime"] = effective_runtime(out)
    out["run_review"] = stored_run_review(out)
    out["effective_run_review"] = effective_run_review(out)
    out.pop("memory_auto_notice_at", None)
    if out.get("is_default") and use_pg():
        from app.chat.user_memory import write_mode_of

        owner = str(out.get("owner_user_id") or "")
        known = personal_modes.get(owner) if personal_modes is not None else None
        out["memory_write_mode"] = known or write_mode_of(out)
    if voice_enabled_ids is not None:
        out["voice_enabled"] = str(out.get("id") or "") in voice_enabled_ids
    else:
        out["voice_enabled"] = _voice_enabled(str(out.get("id") or ""))
    if personal_ids is None:
        personal_ids = _personal_agent_ids([out])
    out["personal_agent"] = str(out.get("id") or "") in personal_ids
    modes_by_agent = sign_in_modes if sign_in_modes is not None else _sign_in_modes_by_agent([out["id"]])
    out["sign_in_modes"] = modes_by_agent.get(out["id"], {})
    policies_by_agent = action_policies if action_policies is not None else _action_policies_by_agent([out["id"]])
    out["action_policy"] = policies_by_agent.get(out["id"], {})
    # The card's "· N schedules". The list endpoint hands in one batched
    # count for the whole page (`schedule_counts`); a single-row read counts
    # its one agent, so a card re-rendered from `GET /agents/{id}` after a
    # save does not lose the figure the listing gave it.
    agent_key = str(out.get("id") or "")
    if schedule_counts is not None:
        out["schedule_count"] = schedule_counts.get(agent_key, 0)
    else:
        out["schedule_count"] = _schedule_count(agent_key)
    # Binding state so the builder can render the prompt read-only with a
    # pointer to the repo file, instead of offering an editable textarea
    # whose save would 409 (2026-09-21 git-bound-agent-prompts design).
    # `prompt_bindings`, like `scope_rows`, lets the list endpoint supply one
    # batched read — this serializer runs per row there, and a per-row binding
    # lookup would be exactly the N+1 the note above warns about.
    if prompt_bindings is not None:
        bound_git_path = prompt_bindings.get(agent_key)
    else:
        bound_git_path = _prompt_binding_git_path(agent_key)
    out["prompt_binding"] = {"source_mode": "git", "git_path": bound_git_path} if bound_git_path else None

    # The monogram this agent wears wherever it appears — the chat list, the
    # rail, the activity table and (since the QA pass) its own card. Derived
    # here rather than in the browser so the rule has ONE implementation: an
    # agent reading as "DH" in one place and something else in another is two
    # agents as far as anyone looking at it is concerned.
    out["initials"] = agent_initials(row.get("name") or "")
    knowledge, plugins = _hydrate_builder_axes(
        row["id"],
        _decode(row.get("knowledge"), []),
        _decode(row.get("plugins"), []),
        scope_rows=scope_rows,
    )
    out["knowledge"] = knowledge
    out["plugins"] = plugins
    out["connections"] = _serialized_connections(row["id"], scope_rows)
    out["surfaces"] = _decode(row.get("surfaces"), {})
    out["computer"] = _assigned_computer_id(row, uid)
    # Design doc §12 disclosure — computed from the HYDRATED `knowledge`
    # above (not the raw JSON column), so a governance-scoped agent whose
    # declaration only lives in `agent_scope` rows is covered too.
    #
    # Surfaced to the OWNER (and an admin) only. `GET /api/v1/agents*` also
    # admits a READ-only grantee (`_load_agent`'s auth matrix), and this
    # block carries the owner's live `rows_visible` / `reason` / `note` on
    # tables the grantee may hold no grant on at all — owner-private, the
    # same way the memory notebook is (see `list_memories`). A grantee's
    # own runs bind the grantee's identity, so the owner's slice is of no
    # operational use to them either; they get an empty list, never a 404.
    owner_id_for_disclosure = row.get("owner_user_id")
    disclose = uid is not None and (uid == owner_id_for_disclosure or caller_reaches())
    policied = _policied_tables_disclosure(knowledge, owner_id_for_disclosure) if disclose and not index_only else []
    out["policied_tables"] = policied
    out["policied_tables_in_scope"] = [t["table_id"] for t in policied]
    if not disclose or index_only:
        sharepoint_collections = []
    elif sharepoint_collections_by_agent is not None:
        sharepoint_collections = sharepoint_collections_by_agent.get(row["id"], [])
    else:
        sharepoint_collections = agent_sharepoint_collections(row["id"])
    if sharepoint_collections:
        out["sharepoint_collections_in_scope"] = sharepoint_collections
    out["instructions_artifact"] = None
    if disclose and uid is not None and not index_only:
        if artifact_bindings is None:
            from src.voice.instructions import bound_artifact_id

            bound_artifact = bound_artifact_id(row)
        else:
            bound_artifact = artifact_bindings.get(agent_key)
        if bound_artifact is not None:
            out["instructions_artifact"] = _instructions_artifact(row, uid)
    if uid is not None:
        mine = row.get("owner_user_id") == uid
        out["mine"] = mine
        if with_toolset:
            out.update(run_start_toolset(row, uid) or {})
        else:
            out["tools_unavailable"] = [] if mine else tools_unavailable_to_caller(row, uid)
        # A row the caller does NOT own says whose it is, so the /agents page
        # can label a shared card ("Owned by …") instead of rendering it
        # indistinguishable from the caller's own — with a Delete button that
        # can only ever 403 (`require_owner=True` below). Own rows carry no
        # `owner_name`; the absence is what the page keys the label on.
        # `owner_names` is the list route's batched `get_info_by_ids` read;
        # single-row callers leave it None and resolve here.
        if not mine and (owner_id := row.get("owner_user_id")):
            if owner_names is None:
                owner_names = users_repo().get_info_by_ids([owner_id])
            info = owner_names.get(owner_id)
            if info:
                out["owner_name"] = info.get("name") or info.get("email")
                out["owner_active"] = info.get("active") is not False
            # TEAG-220: `(owner_user_id, slug)` is the only unique key on
            # `agents.slug` (`AgentsRepository.get_by_slug`), so the real
            # slug is meaningless outside its owner's namespace — a grantee
            # who calls a runtime route (`/api/v1/agents/{slug}/...`) with it
            # 404s. `get_runnable_by_slug` already falls back to treating a
            # non-owner's `slug` argument as the target's id; report that id
            # here under the same `slug` field so a caller who round-trips
            # this listing into `agent_ask`/`/responses` actually resolves.
            # EXCEPT the admin-manageable system-agent carve-out
            # (`may_manage_agent`, e.g. `memory-curator`): that profile is
            # config-only (no chat runtime ever spawns from it), and the
            # admin UI/API address it by its well-known slug, not an id — the
            # substitution would break that management path for no runtime
            # benefit, since this row is never resolved through
            # `get_runnable_by_slug` in the first place.
            if not may_manage_agent(row, uid=uid, is_admin=caller_admin()):
                out["owner_slug"] = row.get("slug")
                out["slug"] = out["id"]
    if uid is not None and auth is not None:
        # Additive projection (spec §5.7) — one function computes what the
        # web page's own `agentCard`/`agentCounts`/`ownedByHtml` JS derives
        # today, so the web card, `GET /api/v1/agents`, and `agnes agent
        # list --json` can never answer "is this agent ready" differently.
        # Built from `out` (post-hydration), never the raw `row`, so a
        # governance-scoped agent's `knowledge`/`plugins` counts and its
        # `owner_name` above are exactly what a caller reading `out` sees.
        shared = None
        if out.get("mine") is False:
            if shared_via is None:
                shared_via = shared_via_by_agent(uid)
            shared = shared_via.get(str(out["id"]))
        out["card"] = build_agent_card(out, auth, shared)
    if uid is not None and not (uid == row.get("owner_user_id") or caller_reaches()):
        # A recipient reads what the agent does through `/reach`, which names
        # only what they could see themselves. The raw attachment ids would
        # tell them what exists on the instance, so they are not sent. The
        # card's counts (numbers only) were derived above and stay;
        # `attachments_withheld` tells a script reading both why they differ.
        out["knowledge"] = []
        out["plugins"] = []
        out["connections"] = []
        out["attachments_withheld"] = True
        out["action_policy"] = {}
        # Sign-in modes say whose login a connection uses — the one thing a
        # recipient must not be misled about — so keep the modes for the
        # connections they can see and drop only the ones they can't.
        modes = out.get("sign_in_modes") or {}
        if modes:
            from app.api.mcp_policy import visible_mcp_source_ids

            try:
                visible = visible_mcp_source_ids(uid, list(modes))
            except Exception:
                logger.warning("agents: sign-in mode visibility check failed for %s", out.get("id"), exc_info=True)
                visible = frozenset()
            out["sign_in_modes"] = {k: v for k, v in modes.items() if k in visible}
    return out


def _validate_new_slug(slug: str) -> None:
    if not _SLUG_RE.match(slug):
        raise _err(
            400,
            "invalid_slug",
            "slug must be lowercase kebab-case (^[a-z0-9][a-z0-9-]{0,63}$)",
        )
    if slug in _RESERVED_SLUGS:
        raise _err(400, "slug_reserved", f"slug '{slug}' is reserved for the seeded default agent")
    from app.api.agents_builder_shared import _looks_like_agent_id

    if _looks_like_agent_id(slug):
        # TEAG-220 (Devin review on PR #2865): agent ids are always
        # `str(uuid.uuid4())`, and `get_runnable_by_slug` checks the caller's
        # own slug namespace before falling back to an id lookup — an owned
        # slug shaped like some OTHER agent's id would silently run this
        # agent instead of the one a caller meant to address by that id.
        raise _err(400, "invalid_slug", "slug cannot look like a UUID — that shape is reserved for agent ids")


def _validate_mode_values(updates: dict[str, Any]) -> None:
    """400 `invalid_mode` for any of the five mode fields set to a value
    outside its domain (`_UPDATABLE_FIELDS`/Pydantic only checks presence
    and type, not the enumerated value set)."""
    for field in _SELECTED_MODE_FIELDS:
        value = updates.get(field)
        if value is not None and value not in _SCOPE_MODE_VALUES:
            raise _err(
                400,
                "invalid_mode",
                f"{field} must be one of {sorted(_SCOPE_MODE_VALUES)}, got '{value}'",
            )
    memory_write_mode = updates.get("memory_write_mode")
    if memory_write_mode is not None and memory_write_mode not in _MEMORY_WRITE_MODE_VALUES:
        raise _err(
            400,
            "invalid_mode",
            f"memory_write_mode must be one of {sorted(_MEMORY_WRITE_MODE_VALUES)}, got '{memory_write_mode}'",
        )
    graph_mode = updates.get("graph_mode")
    if graph_mode is not None and graph_mode not in _GRAPH_MODE_VALUES:
        raise _err(
            400,
            "invalid_mode",
            f"graph_mode must be one of {sorted(_GRAPH_MODE_VALUES)}, got '{graph_mode}'",
        )


def _validate_runtime(runtime: str | None, current: str | None) -> None:
    if runtime is None:
        return
    if runtime not in _RUNTIME_VALUES:
        raise _err(400, "invalid_mode", f"runtime must be one of {sorted(_RUNTIME_VALUES)}, got '{runtime}'")
    if runtime == RUNTIME_TOOLS and current != RUNTIME_TOOLS and not tools_runtime_available():
        if not use_pg():
            raise RequiresPostgresBackend("agents.runtime")
        raise _err(
            409,
            "tools_runtime_unavailable",
            "the tools runtime needs the in-process LLM runtime (switch inprocess_llm_runtime); "
            "this agent keeps running in a sandbox",
        )


def _validate_run_review(run_review: str | None, current: str | None) -> None:
    from connectors.llm.routing import routing_enabled

    if run_review is None:
        return
    if run_review not in _RUN_REVIEW_VALUES:
        raise _err(400, "invalid_mode", f"run_review must be one of {sorted(_RUN_REVIEW_VALUES)}, got '{run_review}'")
    if run_review != RUN_REVIEW_OFF and run_review != current and not routing_enabled():
        if not use_pg():
            raise RequiresPostgresBackend("agents.run_review")
        raise _err(
            409,
            "run_review_unavailable",
            "reviewing an agent's runs needs the llm_model_routing switch; the agent's runs stay unreviewed",
        )


def _agent_is_shared(agent_id: str) -> bool:
    from app.services.library_sharing import current_share_group_ids
    from src.repositories import RequiresPostgresBackend, share_requests_repo

    if current_share_group_ids("agent", agent_id):
        return True
    try:
        return bool(share_requests_repo().list_pending_for_resource("agent", agent_id))
    except RequiresPostgresBackend:
        return False


def _validate_status(value: str | None) -> None:
    if value not in {"draft", "ready"}:
        raise _err(400, "invalid_status", f"status must be one of ['draft', 'ready'], got '{value}'")


def _validated_agent_name(value: Any) -> str:
    raw = value if isinstance(value, str) else ""
    name = raw.strip()
    if not name or len(name) > AGENT_NAME_MAX or CONTROL_CHAR_RE.search(raw) or has_invisible_format(name):
        raise _err(
            400,
            "invalid_name",
            f"name must be 1 to {AGENT_NAME_MAX} characters of plain text (no line breaks, control or invisible formatting characters)",
        )
    return name


def _placeholder_name(payload: CreateAgentRequest) -> str:
    from app.instance_config import get_agent_builder_retired
    from src.agent_chat_setup.names import PLACEHOLDER_AGENT_NAME
    from src.agent_chat_setup.switch import enabled

    if payload.created_via == "agents_plus" and get_agent_builder_retired() and enabled():
        return PLACEHOLDER_AGENT_NAME
    return ""


def _generated_name(user: dict[str, Any]) -> str:
    from src.agent_chat_setup.names import generated_agent_name
    from src.agent_chat_setup.switch import enabled

    return generated_agent_name(f"{user['id']}:{uuid.uuid4()}") if enabled() else ""


def _refuse_beyond_creator(
    user: dict[str, Any], conn: duckdb.DuckDBPyConnection, knowledge: list[str], plugins: list[str]
) -> None:
    from app.api.agents_builder_shared import _canonical_plugin_id, _classify_knowledge, scope_item_refused
    from src.agent_chat_setup.switch import enabled

    if not enabled() or not (knowledge or plugins) or admin_reach(user, conn):
        return
    domains = [item_id for item_type, item_id in _classify_knowledge(knowledge) if item_type == "memory_domain"]
    if domains:
        readable = _allowed_ids_for_user(user["id"], ResourceType.MEMORY_DOMAIN.value, conn)
        for domain_id in domains:
            if domain_id not in readable:
                raise scope_item_refused("memory_domain", domain_id)
    granted_plugins = _allowed_ids_for_user(user["id"], ResourceType.MARKETPLACE_PLUGIN.value, conn)
    for plugin_id in plugins:
        if not (plugin_id or "").strip() or _canonical_plugin_id(plugin_id.strip()) in granted_plugins:
            continue
        if not _plugin_visible(plugin_id, user, conn):
            raise scope_item_refused("plugin", plugin_id)


def _refuse_new_items_beyond_creator(
    agent_id: str,
    before: dict[str, Any],
    supplied: dict[str, Any],
    user: dict[str, Any],
    conn: duckdb.DuckDBPyConnection,
) -> None:
    if not (supplied.get("knowledge") or supplied.get("plugins")):
        return
    from app.api.agents_builder_shared import _decode, _hydrate_builder_axes

    held_knowledge, held_plugins = _hydrate_builder_axes(
        agent_id, _decode(before.get("knowledge"), []), _decode(before.get("plugins"), [])
    )
    _refuse_beyond_creator(
        user,
        conn,
        [k for k in supplied.get("knowledge") or [] if k not in held_knowledge],
        [p for p in supplied.get("plugins") or [] if p not in held_plugins],
    )


def _plain_agent_name(value: str, limit: int = AGENT_NAME_MAX) -> str:
    return to_plain_text(value or "").strip()[:limit].strip()


def _validate_description(value: str | None) -> None:
    if value is not None and len(value) > DESCRIPTION_MAX:
        raise _err(400, "invalid_description", f"description can have at most {DESCRIPTION_MAX} characters")


def _is_token_live(token: dict[str, Any]) -> bool:
    """A token is live if it isn't revoked and (has no expiry, or hasn't
    expired yet). Mirrors the expiry-comparison hardening in
    `app.auth.pat_resolver.resolve_token_to_user` (naive-datetime /
    ISO-string rows from either backend)."""
    if token.get("revoked_at") is not None:
        return False
    expires_at = token.get("expires_at")
    if expires_at is None:
        return True
    if isinstance(expires_at, str):
        expires_at = datetime.fromisoformat(expires_at)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return datetime.now(UTC) <= expires_at


def _personal_modes(rows: list[dict[str, Any]]) -> dict[str, str]:
    owners = [str(r["owner_user_id"]) for r in rows if r.get("is_default") and r.get("owner_user_id")]
    if not owners or not use_pg():
        return {}
    from app.chat.user_memory import personal_modes

    return personal_modes(owners)


def _personal_agent_ids(rows: list[dict[str, Any]]) -> set[str]:
    from src.personal_agent.provisioning import personal_agent_ids

    if not rows:
        return set()
    return personal_agent_ids([str(r["id"]) for r in rows])


def _sign_in_modes_by_agent(agent_ids: list[str]) -> dict[str, dict[str, str]]:
    try:
        return agent_connection_sign_ins_repo().modes_for_agents(agent_ids)
    except RequiresPostgresBackend:
        return {}


def _action_policies_by_agent(agent_ids: list[str]) -> dict[str, dict[str, dict[str, Any]]]:
    try:
        return agent_action_policy_repo().policies_for_agents(agent_ids)
    except RequiresPostgresBackend:
        return {}


def _validated_action_policy(
    requested: dict[str, Any] | None, *, is_default: bool = False, warnings: list[str] | None = None
) -> dict[str, Any] | None:
    if requested is None:
        return None
    from src.agent_action_policy import InvalidActionPolicy, schema_mismatch, validate_policy

    try:
        policy = validate_policy(requested)
    except InvalidActionPolicy as exc:
        raise _err(400, "invalid_action_policy", str(exc)) from exc
    if not policy:
        return {}
    if not use_pg():
        raise RequiresPostgresBackend("agent action policies")
    if is_default:
        raise _err(400, "action_policy_on_default_agent", "the default agent cannot have an action policy")
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    unknown = []
    tools = {}
    for tool_id in policy:
        tool = tool_registry_repo().get(tool_id)
        if tool is None or tool.get("mode") != PASSTHROUGH or not tool.get("enabled", True):
            unknown.append(tool_id)
        else:
            tools[tool_id] = tool
    if unknown:
        raise _err(400, "unknown_action_tool", f"not an enabled passthrough tool: {sorted(unknown)}")
    from app.api.mcp_policy import uses_personal_login

    shared_login = sorted(
        tool_id
        for tool_id, tool in tools.items()
        if not uses_personal_login(mcp_sources_repo().get(tool.get("source_id")) or {})
    )
    if shared_login:
        raise _err(
            422,
            "action_tool_needs_personal_sign_in",
            f"an action runs with the reader's own sign-in, but these tools belong to connections with a shared "
            f"login: {shared_login}",
        )
    for tool_id, constraints in policy.items():
        schema = tools[tool_id].get("input_schema")
        properties = schema.get("properties") if isinstance(schema, dict) else None
        if not isinstance(properties, dict):
            if constraints and warnings is not None:
                warnings.append(
                    f"{tool_id}: the tool publishes no argument schema, so its constraints were not checked"
                )
            continue
        bad = sorted(set(constraints) - set(properties))
        if bad:
            raise _err(
                422,
                "unknown_action_argument",
                f"{tool_id} has no argument(s) {bad}; valid arguments: {sorted(properties)}",
            )
        for name, rule in constraints.items():
            mismatch = schema_mismatch(name, properties[name], rule)
            if mismatch:
                raise _err(422, "action_argument_type_mismatch", f"{tool_id}: {mismatch}")
    return policy


def _validated_sign_in_modes(requested: dict[str, str] | None) -> dict[str, str] | None:
    if requested is None:
        return None
    from src.repositories.agent_connection_sign_ins_pg import EACH_PERSON, SIGN_IN_MODES

    bad_modes = sorted({m for m in requested.values() if m not in SIGN_IN_MODES})
    if bad_modes:
        raise _err(400, "invalid_sign_in_mode", f"sign-in mode must be one of {sorted(SIGN_IN_MODES)}: {bad_modes}")
    modes = {sid: mode for sid, mode in sorted(requested.items()) if mode != EACH_PERSON}
    if not use_pg():
        if modes:
            raise RequiresPostgresBackend("per-connection sign-in modes")
        return None
    from app.api.mcp_policy import uses_personal_login
    from src.repositories import mcp_sources_repo

    sources = {s["id"]: s for s in mcp_sources_repo().list_all()}
    bad = [sid for sid in modes if sid not in sources or not uses_personal_login(sources[sid])]
    if bad:
        raise _err(
            400,
            "not_a_personal_sign_in",
            f"only a connection that signs in with each person's own login has a sign-in mode: {bad}",
        )
    return modes


def _load_agent(
    agent_id: str,
    user: dict,
    conn: duckdb.DuckDBPyConnection | None,
    *,
    require_owner: bool,
    allow_grantee: bool = True,
) -> dict[str, Any]:
    """Fetch `agent_id`, enforcing the ownership/admin/grantee auth matrix.

    404s for anyone who isn't the owner, an admin, or (READ-only, Task
    C1.1) a grantee — existence of another user's agent is never leaked.
    Admins pass the existence check (so GET works for governance) but
    `require_owner=True` (every mutating route, including token issuance)
    still 403s them on a foreign agent — UNLESS the agent is one of the
    admin-manageable system profiles (`app.agents_model.
    is_admin_manageable_system_agent`, issue #1971): those are
    organizational configuration owned by a synthetic identity, not a
    human's personal agent, so an admin may manage them through this same
    route. A grantee (a `ResourceType.AGENT`
    row via one of the caller's groups — the /agents builder's own sharing
    reach, `app.api.agents_builder_shared._granted_agent_ids`) may likewise
    only READ:
    `require_owner=True` 404s a grantee exactly like any other non-owner,
    non-admin caller — a share conveys *use*, never *manage*.

    `allow_grantee` (default True) narrows the READ path further: some
    read-only routes carry data that a share must NOT convey even though a
    grantee may otherwise run/inspect the agent — the private memory
    notebook (`GET /{agent_id}/memories`) is owner-or-admin only, so it
    passes `require_owner=False, allow_grantee=False`: admin god-mode still
    reads (unaffected by this flag), a grantee 404s exactly like
    `require_owner=True` would, existence never leaked.
    """
    row = memoized(("agent_row", agent_id), lambda: agents_repo().get_by_id(agent_id))
    if not row or row.get("deleted_at") is not None:
        raise _err(404, "agent_not_found", "Agent not found")
    is_owner = row["owner_user_id"] == user["id"]
    if not is_owner:
        if admin_reach(user["id"], conn) and admin_reaches_item(row["owner_user_id"], user["id"], conn):
            # Same predicate `build_agent_card`'s `management` block calls
            # (Task 8 review, Important 4) — `may_manage_agent` with
            # `is_admin=True` reduces to `is_admin_manageable_system_agent`
            # here since `is_owner` is already known False, but sharing the
            # call keeps the two from drifting apart on a future change.
            if require_owner and not may_manage_agent(row, uid=user["id"], is_admin=True):
                raise _err(403, "agent_not_owned", "Admins may inspect but not modify another user's agent")
        else:
            from app.api.agents_builder_shared import _granted_agent_ids

            if require_owner or not allow_grantee or agent_id not in _granted_agent_ids(user["id"]):
                raise _err(404, "agent_not_found", "Agent not found")
    return row


@router.post("", status_code=201)
async def create_agent(
    payload: CreateAgentRequest,
    user: dict = Depends(require_agent_creator),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    refuse_restricted_control_fields(user, set(payload.model_dump(exclude_unset=True)))
    created = await run_in_threadpool(create_agent_profile, payload, user, conn)
    if payload.created_via != "builder":
        try:
            await run_in_threadpool(_open_setup_conversation, created, user)
        except Exception:
            logger.warning("agent %s: the setup questions could not be posted", created.get("id"), exc_info=True)
    return created


def _open_setup_conversation(created: dict[str, Any], user: dict[str, Any]) -> None:
    from app.chat.agent_conversations import conversations_enabled
    from src.agent_chat_setup.opening import seed_opening
    from src.agent_chat_setup.switch import enabled

    if not (enabled() and conversations_enabled() and use_pg()) or created.get("status") != "ready":
        return
    agent = agents_repo().get_by_id(str(created["id"]))
    if agent is None:
        return
    conversation, _ = agent_conversation_repo().ensure_main(user_email=user["email"], agent_id=str(agent["id"]))
    seed_opening(agent, conversation.id)


def _agent_write_transaction() -> contextlib.AbstractContextManager[None]:
    if not use_pg():
        return contextlib.nullcontext()
    from src.db_pg import bound_transaction

    return bound_transaction()


def create_agent_profile(
    payload: CreateAgentRequest,
    user: dict[str, Any],
    conn: duckdb.DuckDBPyConnection,
    *,
    validate_scope: Callable[[list[str], list[str], list[str]], None] | None = None,
    apply_template_presets: bool = True,
    operation_agent_id: str | None = None,
    modes_all: list[str] | None = None,
):
    _refuse_claude_pin(payload.model)
    with _agent_write_transaction():
        return _create_agent_profile(
            payload,
            user,
            conn,
            validate_scope=validate_scope,
            apply_template_presets=apply_template_presets,
            operation_agent_id=operation_agent_id,
            modes_all=modes_all,
        )


def _create_agent_profile(
    payload: CreateAgentRequest,
    user: dict[str, Any],
    conn: duckdb.DuckDBPyConnection,
    *,
    validate_scope: Callable[[list[str], list[str], list[str]], None] | None,
    apply_template_presets: bool,
    operation_agent_id: str | None,
    modes_all: list[str] | None,
):
    modes = {field: "all" if field in (modes_all or []) else "selected" for field in _SELECTED_MODE_FIELDS}
    prefill: dict[str, Any] = {}
    presets: dict[str, Any] = {}
    if payload.template_entity_id:
        from app.agent_templates import load_builtin
        from app.api.agents_builder_shared import _template_prefill
        from src.chief_of_staff.provisioning import enabled as chief_of_staff_enabled

        prefill = _template_prefill(payload.template_entity_id, user)
        if (
            apply_template_presets
            and payload.template_entity_id.startswith(BUILTIN_PREFIX)
            and chief_of_staff_enabled()
        ):
            presets = (load_builtin(payload.template_entity_id[len(BUILTIN_PREFIX) :]) or {}).get("presets") or {}
    from app.agent_template_presets import apply_presets, merged_connections, merged_sign_in_modes, plan_presets

    preset_plan = plan_presets(presets, user["id"])
    connections = merged_connections(preset_plan, payload.connections)

    name = _validated_agent_name(
        payload.name
        if payload.name.strip()
        else _plain_agent_name(prefill.get("name", "")) or _placeholder_name(payload) or _generated_name(user)
    )
    _validate_description(payload.description)

    def _field(key: str, given: str | None, fallback: str = "") -> str:
        """Caller's value, else the template's, else a fallback — mirrored
        the retired `/agents` builder router's own closure of the same
        name."""
        if (given or "").strip():
            return given
        return prefill.get(key) or fallback

    if payload.knowledge is None and prefill.get("knowledge"):
        payload.knowledge = list(prefill["knowledge"])

    named_by_template = not payload.name.strip()
    slug = "" if named_by_template else (payload.slug or "").strip()
    slug_derived = not slug
    if slug:
        _validate_new_slug(slug)
    else:
        # Auto-derive, exactly like the /agents builder does when the
        # caller has no opinion on the address (Task C1.1).
        from app.api.agents_builder_shared import _auto_slug, _unique_slug

        slug = _unique_slug(_auto_slug(name), user["id"])

    repo = agents_repo()
    existing = repo.get_by_id(operation_agent_id) if operation_agent_id else None
    if existing is not None and (
        existing.get("owner_user_id") != user["id"]
        or existing.get("slug") != slug
        or existing.get("deleted_at") is not None
        or existing.get("status") != "draft"
    ):
        raise _err(409, "creation_conflict", "Agent creation changed")
    occupied = repo.get_by_slug(user["id"], slug) if not slug_derived else None
    if occupied is not None and occupied.get("id") != operation_agent_id:
        raise _err(409, "slug_taken", f"slug '{slug}' is already in use")

    # status: 'ready' unless the caller explicitly asks for 'draft' (the
    # builder-shape create). A pre-existing v1 client never sends `status`,
    # so it keeps landing on 'ready' — this route's original rationale
    # (an explicit, caller-chosen or auto-derived slug means the agent is
    # published) still holds by default. Opting into 'draft' is what makes
    # the slug-follow rule below live: `_draft_slug_rename` only re-derives
    # the slug for a `status='draft'` row, so a 'ready' agent's slug is
    # frozen exactly as before. See `_v114_to_v115` (src/db.py) for the
    # one-time backfill the original builder-address bug required.
    status = (payload.status or "").strip() or "ready"
    _validate_status(status)

    system_prompt_given = payload.system_prompt if payload.system_prompt is not None else payload.instructions
    system_prompt = _field("instructions", system_prompt_given, "") or None

    from app.api.agents_builder_shared import _validated_connections

    _validated_connections(connections, user["id"])
    sign_in_modes = _validated_sign_in_modes(merged_sign_in_modes(preset_plan, payload.sign_in_modes))
    action_policy = _validated_action_policy(payload.action_policy)
    graph_mode = payload.graph_mode or "all"
    _validate_mode_values({"graph_mode": graph_mode})
    runtime = RUNTIME_SANDBOX if payload.runtime is None else payload.runtime
    _validate_runtime(runtime, None)
    run_review = RUN_REVIEW_OFF if payload.run_review is None else payload.run_review
    _validate_run_review(run_review, None)

    if validate_scope is not None:
        validate_scope(payload.knowledge or [], payload.plugins or [], connections or [])
    _refuse_beyond_creator(user, conn, payload.knowledge or [], payload.plugins or [])

    from app.agent_avatar import new_agent_id

    named = [a for a in repo.list_for_admin() if not a.get("is_default")]
    agent_id = operation_agent_id or new_agent_id(
        (a["id"] for a in named if a["owner_user_id"] == user["id"]),
        (a["id"] for a in named if a["owner_user_id"] != user["id"]),
    )
    while existing is None:
        try:
            repo.create(
                id=agent_id,
                owner_user_id=user["id"],
                name=name,
                slug=slug,
                description=payload.description,
                system_prompt=system_prompt,
                model=payload.model,
                token_budget_monthly=payload.token_budget_monthly,
                **modes,
                graph_mode=graph_mode,
                runtime=runtime,
                run_review=run_review,
                status=status,
                role=_field("role", payload.role, ""),
                tone=_field("tone", payload.tone, "concise"),
                greeting=_field("greeting", payload.greeting, ""),
                knowledge=json.dumps(payload.knowledge) if payload.knowledge is not None else None,
                plugins=json.dumps(payload.plugins) if payload.plugins is not None else None,
                surfaces=json.dumps(payload.surfaces) if payload.surfaces is not None else None,
                revision=RevisionMeta(by=user["id"]),
            )
            break
        except (duckdb.ConstraintException, duckdb.TransactionException, sa_exc.IntegrityError):
            if operation_agent_id:
                existing = repo.get_by_id(operation_agent_id)
                if existing is not None and (
                    existing.get("owner_user_id") == user["id"]
                    and existing.get("slug") == slug
                    and existing.get("deleted_at") is None
                    and existing.get("status") == "draft"
                ):
                    break
            retry_slug = _unique_slug(_auto_slug(name), user["id"]) if slug_derived else slug
            if retry_slug == slug:
                raise _err(409, "slug_taken", f"slug '{slug}' is already in use") from None
            slug = retry_slug

    # SAME scope-write path as the /agents builder (Task C1.1) — one
    # enforcement mapping regardless of which surface created the agent.
    # A no-op for a plain (non-builder-shape) create: a brand-new agent has
    # no existing `agent_scope` rows to replace.
    from app.api.agents_builder_shared import _sync_builder_scope

    _sync_builder_scope(agent_id, payload.knowledge or [], payload.plugins or [], user["id"], connections=connections)

    if sign_in_modes:
        agent_connection_sign_ins_repo().replace(agent_id, sign_in_modes, user["id"])
    if action_policy:
        agent_action_policy_repo().replace(agent_id, action_policy, user["id"])
    preset_result = apply_presets(agent_id, user["id"], preset_plan, presets) if presets else None

    template_id = (payload.template_entity_id or "").strip()
    if template_id and not template_id.startswith(BUILTIN_PREFIX):
        try:
            store_entities_repo().bump_install_count(template_id, 1)
        except Exception:
            logger.warning("agents: could not count a use of template %s", template_id, exc_info=True)

    row = repo.get_by_id(agent_id)
    _audit(
        user["id"],
        "agent.create",
        agent_id,
        {
            "slug": slug,
            "sign_in_modes": sign_in_modes or {},
            "action_tools": sorted(action_policy or {}),
            **({"template_id": template_id} if template_id else {}),
            **({"presets": preset_result} if preset_result else {}),
            **({"created_via": payload.created_via} if payload.created_via else {}),
        },
    )
    product_events.record(
        "agent.created",
        actor=user,
        object_id=agent_id,
        agent_slug=slug,
        source_ref=("agent", agent_id),
        attrs={"origin": payload.created_via},
    )
    # Same "Create your first agent" onboarding step the retired /agents
    # builder router marked (Task C1.2) — v1 create had never marked it, so
    # an agent built through the (now sole) v1 path counts toward it too.
    mark_journey(user["id"], agent_created=True)
    created = _serialize(row, uid=user["id"], auth=build_auth_context(user, conn=conn))  # type: ignore[arg-type]
    if avatars_enabled() and row:
        created["avatar"] = _avatar_for(row, _avatar_writer(user), _template_look_hint(template_id))
    if preset_result is not None:
        created["presets"] = preset_result
    return created


@router.get("", dependencies=[Depends(request_memo_scope)])
def list_agents(
    user: dict = Depends(require_session_or_user_pat(allow_stack_surface=True)),
    runnable: bool = Query(
        False,
        description=(
            "When true, the response is scoped to exactly the agents the caller may "
            "start a session against (owned, or shared via a ResourceType.AGENT grant) "
            "— the data source for a runtime agent picker (e.g. `agnes chat`)."
        ),
    ),
    view: Literal["full", "picker"] = Query(
        "full",
        description=(
            "`picker` returns only what an agent picker shows (id, slug, name, role, greeting, status, "
            "monogram, ownership) for the same owned-or-granted agents, without the card, counts, "
            "toolset or sharing detail. It always lists runnable agents."
        ),
    ),
):
    """The caller's own agents plus any shared into a group they belong to
    (Task C1.1 — same reach as the /agents builder's `list_agents`, via the
    same `ResourceType.AGENT` grant).

    ``runnable=true`` (C2.3) additionally filters to rows
    `agents_repo().get_runnable_by_slug` would actually resolve for this
    caller — the same owned-or-granted check the runtime routes
    (`/api/v1/agents/{slug}/...`) enforce, so this list can never claim an
    agent is runnable that the runtime would then 404. Today that check
    happens to accept every row this endpoint already returns, but it goes
    through the real resolver rather than re-deriving "owned or granted" a
    second time, so the two cannot drift apart later (e.g. a per-agent
    runtime precondition added down the line).
    """
    if view == "picker":
        return {"data": _agent_picker_rows(user), "has_more": False, "next_cursor": None}
    return {
        "data": _agent_rows(user, runnable=runnable),
        "has_more": False,
        "next_cursor": None,
    }


class _PhaseClock:
    def __init__(self) -> None:
        self.start = time.perf_counter()
        self.last = self.start
        self.marks: list[tuple[str, float]] = []

    def lap(self, name: str) -> None:
        now = time.perf_counter()
        self.marks.append((name, now - self.last))
        self.last = now

    def span(self, name: str, since: float) -> None:
        self.marks.append((name, time.perf_counter() - since))

    def header(self) -> str:
        marks = [*self.marks, ("handler_total", time.perf_counter() - self.start)]
        return ", ".join(f"{name};dur={seconds * 1000:.1f}" for name, seconds in marks)


_phase_clock: ContextVar[_PhaseClock | None] = ContextVar("agents_index_phase_clock", default=None)


def _lap(name: str) -> None:
    clock = _phase_clock.get()
    if clock is not None:
        clock.lap(name)


def _agent_rows(user: dict, *, runnable: bool = False, index_only: bool = False) -> list[dict[str, Any]]:
    if memo_active():
        return _agent_rows_in_request(user, runnable, index_only)
    with request_memo():
        return _agent_rows_in_request(user, runnable, index_only)


def _owned_and_granted_rows(uid: str) -> tuple[list[dict[str, Any]], set[str]]:
    from app.api.agents_builder_shared import _granted_agent_ids

    repo = agents_repo()
    rows: list[dict[str, Any]] = list(repo.list_for_user(uid))
    seen = {r["id"] for r in rows}
    granted_for_caller = _granted_agent_ids(uid)
    granted_rows = repo.get_by_ids([a for a in granted_for_caller if a not in seen])
    for agent_id in granted_for_caller:
        row = granted_rows.get(agent_id)
        if row and row.get("deleted_at") is None:
            rows.append(row)
            seen.add(agent_id)
    return rows, granted_for_caller


def _agent_picker_rows(user: dict) -> list[dict[str, Any]]:
    with request_memo():
        uid = user["id"]
        rows, granted_for_caller = _owned_and_granted_rows(uid)
        rows = [r for r in rows if r.get("owner_user_id") == uid or r["id"] in granted_for_caller]
        shared = [r for r in rows if r.get("owner_user_id") != uid]
        owner_ids = sorted({r["owner_user_id"] for r in shared if r.get("owner_user_id")})
        owner_names = users_repo().get_info_by_ids(owner_ids) if owner_ids else {}
        shared_via = shared_via_by_agent(uid, with_writers=False) if shared else {}
        voice_enabled_ids = _voice_enabled_agent_ids() if rows else set()
        data = []
        for r in rows:
            mine = r.get("owner_user_id") == uid
            item: dict[str, Any] = {
                "id": r["id"],
                "slug": r.get("slug"),
                "name": r.get("name"),
                "role": r.get("role"),
                "description": r.get("description"),
                "greeting": r.get("greeting"),
                "status": r.get("status"),
                "is_default": bool(r.get("is_default")),
                "mine": mine,
                "initials": agent_initials(r.get("name") or ""),
                "model": r.get("model") or None,
                "answer_max_usd": largest_answer_usd(answer_model(r.get("model"))),
                "answer_model": model_label(answer_model(r.get("model"))),
                "voice_enabled": str(r["id"]) in voice_enabled_ids,
            }
            if not mine:
                info = owner_names.get(r.get("owner_user_id")) or {}
                owner_name = (info.get("name") or info.get("email")) if info else None
                via = shared_via.get(str(r["id"])) or {}
                item["owner_name"] = owner_name
                item["owner_active"] = info.get("active") is not False if info else True
                item["card"] = {
                    "ownership": {
                        "kind": "shared",
                        "owner_name": owner_name,
                        "owner_active": item["owner_active"],
                        "via_groups": [{"id": v["id"], "name": v["name"]} for v in via.get("via_groups") or []],
                        "via_everyone": bool(via.get("via_everyone")),
                    }
                }
                if not may_manage_agent(r, uid=uid, is_admin=is_admin_manageable_system_agent(r) and admin_reach(uid)):
                    item["owner_slug"] = r.get("slug")
                    item["slug"] = r["id"]
            else:
                item["card"] = {"ownership": {"kind": "default" if r.get("is_default") else "mine", "owner_name": None}}
            data.append(item)
        return data


def _agent_rows_in_request(user: dict, runnable: bool, index_only: bool = False) -> list[dict[str, Any]]:
    repo = agents_repo()
    uid = user["id"]
    _lap("rows_pre")
    rows, granted_for_caller = _owned_and_granted_rows(uid)
    _lap("rows_owned_granted")
    if runnable:
        rows = [r for r in rows if r.get("owner_user_id") == uid or r["id"] in granted_for_caller]
    # ONE scope read for the whole page — `_serialize` hydrates an empty
    # knowledge/plugins declaration from `agent_scope`, and per-agent reads
    # would turn this listing into an N+1 (mirrors the retired `/agents`
    # builder router's own batched read, Devin Review on #1520).
    scope_by_agent = repo.get_scope_for_agents([r["id"] for r in rows]) if rows else {}
    _lap("rows_scopes")
    # Same reason, one line down: ONE binding read for the whole listing
    # rather than one per row (2026-09-21 git-bound-agent-prompts design).
    bindings_by_agent = _all_prompt_bindings() if rows else {}
    artifact_bindings_by_agent = _all_artifact_bindings() if rows else {}
    voice_enabled_ids = _voice_enabled_agent_ids() if rows else set()
    _lap("rows_bindings_voice")
    # ONE schedule count for the whole page, same reason.
    schedules_by_agent = _schedule_counts(uid) if rows else {}
    shared_ids = {str(r["id"]) for r in rows if r.get("owner_user_id") != uid}
    if shared_ids:
        schedules_by_agent.update(_running_schedule_counts(shared_ids))
    _lap("rows_schedule_counts")
    # ONE owner-name read for every shared row (`_serialize` would otherwise
    # resolve each foreign owner one query at a time — same N+1 shape as the
    # scope read above).
    foreign_owner_ids = sorted(
        {r["owner_user_id"] for r in rows if r.get("owner_user_id") and r["owner_user_id"] != uid}
    )
    owner_names = users_repo().get_info_by_ids(foreign_owner_ids) if foreign_owner_ids else {}
    _lap("rows_owner_names")
    # ONE classification for the whole page (never per row) — the same
    # `AuthContext` `build_agent_card` reads for every row's `management`
    # block, so a PAT caller's cards agree with each other on why they can't
    # manage an agent from here.
    auth = build_auth_context(user)
    _lap("rows_auth")
    modes_by_agent = _sign_in_modes_by_agent([r["id"] for r in rows])
    _lap("rows_sign_in_modes")
    policies_by_agent = _action_policies_by_agent([r["id"] for r in rows])
    _lap("rows_action_policies")
    for r in rows:
        prime(("agent_row", r["id"]), r)
        prime(("agent_scope_rows", r["id"]), scope_by_agent.get(r["id"], []))
        prime(("sign_in_modes", r["id"]), modes_by_agent.get(r["id"], {}))
        prime(("action_policy", r["id"]), policies_by_agent.get(r["id"], {}))
    # ONE grant resolution for every shared card's "via <group>" line.
    shared_via = shared_via_by_agent(uid) if any(r.get("owner_user_id") != uid for r in rows) else {}
    _lap("rows_shared_via")
    caller_is_admin = admin_reach(uid)
    _lap("rows_admin_check")
    sharepoint_by_agent = (
        {}
        if index_only
        else agent_sharepoint_collections_for(
            [
                r
                for r in rows
                if r.get("owner_user_id") == uid
                or (caller_is_admin and admin_reaches_item(r.get("owner_user_id"), uid))
            ],
            scope_by_agent,
        )
    )
    personal_modes = _personal_modes(rows)
    personal_ids = _personal_agent_ids(rows)
    _lap("rows_sharepoint_personal")
    data = [
        _serialize(
            r,
            personal_modes=personal_modes,
            scope_rows=scope_by_agent.get(r["id"], []),
            prompt_bindings=bindings_by_agent,
            artifact_bindings=artifact_bindings_by_agent,
            uid=uid,
            owner_names=owner_names,
            auth=auth,
            schedule_counts=schedules_by_agent,
            sign_in_modes=modes_by_agent,
            action_policies=policies_by_agent,
            shared_via=shared_via,
            voice_enabled_ids=voice_enabled_ids,
            sharepoint_collections_by_agent=sharepoint_by_agent,
            with_toolset=False,
            caller_is_admin=caller_is_admin,
            index_only=index_only,
            personal_ids=personal_ids,
        )
        for r in rows
    ]
    _lap("rows_serialize")
    _attach_avatars(rows, data, _avatar_writer(user))
    _lap("rows_avatars")
    sharing = sharing_summaries(
        [d["id"] for d in data if d.get("mine") and isinstance(d.get("card"), dict)],
        actor_is_admin=auth.is_admin,
        owner_id=uid,
    )
    for d in data:
        if d["id"] in sharing:
            d["card"]["sharing"] = sharing[d["id"]]
    _lap("rows_sharing")
    return data


class AgentIndexOwnership(BaseModel):
    kind: str
    owner_name: str | None = None
    owner_active: bool = True
    via_groups: list[str] = []
    via_everyone: bool = False


class AgentIndexSharing(BaseModel):
    visibility: str
    groups: list[str] = []
    pending: list[str] = []
    rejected: list[str] = []
    rejected_notes: dict[str, str] = Field(
        default={},
        description="The reason an admin gave for each declined group, by group name, when they gave one.",
    )
    approval_required: bool = False


class AgentIndexCounts(BaseModel):
    knowledge: int = 0
    tools: int = 0
    schedules: int = 0


class AgentIndexRow(BaseModel):
    id: str
    slug: str | None = None
    name: str
    role: str | None = None
    status: str
    is_default: bool = False
    mine: bool = False
    editable: bool = False
    deletable: bool = False
    voice_enabled: bool = False
    personal_agent: bool = Field(
        default=False,
        description="The agent is its owner's personal agent: the one agent bound to them, never shared.",
    )
    listed: bool = Field(
        default=True,
        description=(
            "The agent shows in the caller's Agents list. Always true for the caller's own agents; an agent shared "
            "with them is listed only once they add it (`PUT /api/v1/agents/{agent_id}/listing`)."
        ),
    )
    updated_at: str | None = None
    counts: AgentIndexCounts
    ownership: AgentIndexOwnership
    sharing: AgentIndexSharing | None = None
    ingredients: list[str] = []
    tools_unavailable: int = 0
    attention: int = 0
    asking: int = Field(
        default=0,
        description="How many of the agent's schedules have a question or approval waiting for the owner.",
    )
    running: bool = False
    failed: bool = Field(
        default=False,
        description="A scheduled run failed and its owner has not marked it handled.",
    )
    stuck: bool = Field(
        default=False,
        description="One of the agent's schedules has its newest run still going after the stuck threshold.",
    )
    avatar: AgentAvatarLook | None = Field(
        default=None,
        description=(
            "The agent's glass-bot look. Present only while the avatar switch is on; null for the default agent, "
            "which draws Agnes's own mark."
        ),
    )
    accountability: AgentAccountability | None = Field(
        default=None,
        description="Where the agent sits and whom to ask about it. Present only while the People section is on.",
    )

    @model_serializer(mode="wrap")
    def _omit_unset_avatar(self, handler):
        data = handler(self)
        if "avatar" not in self.model_fields_set:
            data.pop("avatar", None)
        if "accountability" not in self.model_fields_set:
            data.pop("accountability", None)
        return data


class AgentsIndexResponse(BaseModel):
    agents: list[AgentIndexRow]
    attention_total: int = 0
    chat_enabled: bool = False
    can_chat: bool = False
    is_admin: bool = False
    run_cancel_enabled: bool = Field(
        default=False,
        description="Whether a running agent run can be stopped on this instance.",
    )
    listing_available: bool = Field(
        default=False,
        description="Whether the caller can choose which shared agents their Agents list shows (Postgres only).",
    )


def _ingredient_label(ref: str) -> str:
    tail = ref.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ").strip()
    return tail[:1].upper() + tail[1:] if tail else ref


def _index_row(
    d: dict[str, Any],
    *,
    names: dict[str, str],
    runs: RunStates,
    health: dict[str, dict[str, Any]],
    accountability: dict[str, dict[str, Any]] | None = None,
    listings: dict[str, bool] | None = None,
) -> AgentIndexRow:
    card = d.get("card") if isinstance(d.get("card"), dict) else {}
    ownership = card.get("ownership") or {}
    management = card.get("management") or {}
    sharing = card.get("sharing")
    refs = [str(k) for k in d.get("knowledge") or []] + [str(p) for p in d.get("plugins") or []]
    avatar = {"avatar": d["avatar"]} if "avatar" in d else {}
    place: dict[str, Any] = (
        {"accountability": AgentAccountability.model_validate(accountability[d["id"]])}
        if accountability and d["id"] in accountability
        else {}
    )
    return AgentIndexRow(
        **avatar,
        **place,
        id=d["id"],
        slug=d.get("slug"),
        name=d.get("name") or "",
        role=card.get("role") or d.get("role"),
        status=card.get("status") or d.get("status") or "draft",
        is_default=bool(d.get("is_default")),
        mine=bool(d.get("mine")),
        editable=bool((management.get("edit") or {}).get("available")),
        deletable=bool((management.get("delete") or {}).get("available")),
        voice_enabled=bool(d.get("voice_enabled")),
        personal_agent=bool(d.get("personal_agent")),
        listed=_listed(d, listings),
        updated_at=str(d["updated_at"]) if d.get("updated_at") else None,
        counts=AgentIndexCounts(
            **{
                k: int(v or 0)
                for k, v in (card.get("counts") or {}).items()
                if k in {"knowledge", "tools", "schedules"}
            }
        ),
        ownership=AgentIndexOwnership(
            kind=ownership.get("kind") or ("mine" if d.get("mine") else "shared"),
            owner_name=ownership.get("owner_name"),
            owner_active=ownership.get("owner_active", True) is not False,
            via_groups=[g.get("name", "") for g in ownership.get("via_groups") or [] if isinstance(g, dict)],
            via_everyone=bool(ownership.get("via_everyone")),
        ),
        sharing=AgentIndexSharing(**sharing) if isinstance(sharing, dict) else None,
        ingredients=[names.get(r) or _ingredient_label(r) for r in refs],
        tools_unavailable=len(d.get("tools_unavailable") or []),
        attention=runs.attention.get(d["id"], 0),
        asking=runs.asking.get(d["id"], 0),
        running=d["id"] in runs.running,
        failed=d["id"] in runs.failed,
        stuck=bool(d.get("mine")) and (health.get(d["id"]) or {}).get("state") == "stuck",
    )


def _listed(d: dict[str, Any], listings: dict[str, bool] | None) -> bool:
    if d.get("mine") or d.get("is_default") or listings is None:
        return True
    return listings.get(d["id"], False)


def _listings_for(user: dict) -> dict[str, bool] | None:
    if not use_pg():
        return None
    return user_agent_listings_repo().for_user(user["id"], user.get("email") or "")


class AgentListingRequest(BaseModel):
    listed: bool


class AgentListingResponse(BaseModel):
    agent_id: str
    listed: bool


class AvatarLooksResponse(BaseModel):
    v: int = Field(description="Shape version of the payload.")
    looks: dict[str, list[str]] = Field(
        description=(
            "Agent id to [colour, accessory, shape] for every agent the caller can see, built-in templates included."
        )
    )


class UpdateAvatarRequest(BaseModel):
    colour: str | None = None
    accessory: str | None = None
    shape: str | None = None


@router.get(
    "/avatar-looks",
    response_model=AvatarLooksResponse,
)
def agent_avatar_looks(
    user: Annotated[dict, Depends(require_session_or_user_pat(allow_stack_surface=True))],
) -> dict[str, Any]:
    """The glass-bot look of every agent the caller can see, as `[colour, accessory, shape]` keyed by agent id.

    Covers the caller's own agents, the agents shared with them and the built-in agent templates
    (`builtin:<slug>`). The default agent is left out: it draws Agnes's own mark. Answers 404 while the
    avatar switch is off.
    """
    from app.auth.view_as import active_ticket

    _require_avatars_enabled()
    return looks_payload_for_user(user, write=active_ticket() is None)


@router.put(
    "/{agent_id}/avatar",
    response_model=AgentAvatarLook,
)
def set_agent_avatar(
    agent_id: str,
    payload: UpdateAvatarRequest,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
) -> dict[str, str]:
    """Pick an agent's avatar colour, accessory and/or shape by hand.

    Allowed to whoever may edit the agent. A field left out keeps its current value. The choice is kept
    (`source: owner`) until it is cleared with `DELETE`, whatever the agent's purpose later becomes. Needs a
    Postgres-backed instance (501 otherwise); 404 while the avatar switch is off.
    """
    _require_avatars_enabled()
    row = _load_agent(agent_id, user, None, require_owner=True)
    repo = agent_avatars_repo()
    if row.get("is_default"):
        raise _err(400, "default_agent_avatar", "the default agent always wears Agnes's own mark")
    if payload.colour is None and payload.accessory is None and payload.shape is None:
        raise _err(400, "empty_update", "send a colour, an accessory, a shape or any of them together")
    if payload.colour is not None and payload.colour not in GLASS_COLORS:
        raise _err(400, "invalid_colour", f"colour must be one of {', '.join(GLASS_COLORS)}")
    if payload.accessory is not None and payload.accessory not in ACCESSORIES:
        raise _err(400, "invalid_accessory", f"accessory must be one of {', '.join(ACCESSORIES)}")
    if payload.shape is not None and payload.shape not in GLASS_SHAPES:
        raise _err(400, "invalid_shape", f"shape must be one of {', '.join(GLASS_SHAPES)}")
    current = look_for_agent(row, allow_ai=False) or {}
    colour = payload.colour or current.get("colour") or GLASS_COLORS[0]
    accessory = payload.accessory or current.get("accessory") or ROLES["general"]
    shape = payload.shape or current.get("shape") or GLASS_SHAPES[0]
    role = next((key for key, value in ROLES.items() if value == accessory), None)
    repo.upsert(
        agent_id,
        colour=colour,
        accessory=accessory,
        shape=shape,
        role=role,
        source="owner",
        basis=purpose_basis(row),
    )
    return {"colour": colour, "accessory": accessory, "shape": shape, "source": "owner"}


@router.delete(
    "/{agent_id}/avatar",
    response_model=AgentAvatarLook,
)
def reset_agent_avatar(
    agent_id: str,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
) -> dict[str, str]:
    """Let Agnes choose the agent's avatar again.

    Clears the stored look and picks a fresh one from the agent's purpose (a keyword rule first, refined by a
    model when one is available). Returns the new look. Same permission as `PUT`; 501 on a DuckDB-backed
    instance; 404 while the avatar switch is off.
    """
    _require_avatars_enabled()
    row = _load_agent(agent_id, user, None, require_owner=True)
    repo = agent_avatars_repo()
    if row.get("is_default"):
        raise _err(400, "default_agent_avatar", "the default agent always wears Agnes's own mark")
    repo.delete(agent_id)
    look = look_for_agent(row, writer=_avatar_writer(user))
    if look is None:
        raise _err(404, "agent_not_found", "Agent not found")
    return look


@router.put(
    "/{agent_id}/listing",
    response_model=AgentListingResponse,
    dependencies=[Depends(require_resource_access(ResourceType.AGENT, "{agent_id}"))],
)
def set_agent_listing(
    agent_id: str,
    payload: AgentListingRequest,
    user: dict = Depends(require_session_token),
) -> AgentListingResponse:
    """Add an agent shared with the caller to their Agents list, or take it off again.

    Changes only the caller's own list, never the share: an agent left off the list still opens by its link and
    still runs. The caller's own agents are always listed (400 `own_agent`). Needs a Postgres-backed instance
    (501 otherwise).
    """
    if not use_pg():
        raise _err(501, "listing_unavailable", "Choosing which shared agents to list needs a Postgres-backed instance")
    row = _load_agent(agent_id, user, None, require_owner=False)
    if row.get("owner_user_id") == user["id"] or row.get("is_default"):
        raise _err(400, "own_agent", "Your own agents are always in your list")
    listed = user_agent_listings_repo().set_listed(user["id"], row["id"], payload.listed)
    return AgentListingResponse(agent_id=row["id"], listed=listed)


@router.get("/index", response_model=AgentsIndexResponse, dependencies=[Depends(request_memo_scope)])
def agents_index(
    request: Request,
    response: Response,
    user: dict = Depends(require_session_token),
) -> AgentsIndexResponse:
    """Everything the agents list draws: the caller's own and shared agents as
    cards, with what each one is doing (a run going, a run that failed,
    schedules that need the owner) and whether this caller can chat with them."""
    from app.api.chat import chat_is_available
    from app.auth.access import can_access
    from app.chat.agent_run_cancel import enabled as run_cancel_enabled
    from app.services.agent_activity import run_health_for_agents, run_states_for_owner
    from app.services.agent_ingredients import knowledge_source_names_for

    is_admin = is_user_admin(user["id"])
    clock = _PhaseClock() if is_admin else None
    token = _phase_clock.set(clock)
    try:
        rows_started = time.perf_counter()
        rows = _agent_rows(user, index_only=True)
        _lap("rows")
        if clock is not None:
            clock.span("rows_total", rows_started)
        names = knowledge_source_names_for(user)
        _lap("names")
        runs = run_states_for_owner(user["id"])
        _lap("runs")
        health = run_health_for_agents([d["id"] for d in rows if d.get("mine")]) or {}
        _lap("health")
        chat_enabled = chat_is_available(request.app)
        can_chat = chat_enabled and can_access(user["id"], ResourceType.CHAT.value, "chat")
        _lap("chat_access")
        places = _accountability(rows, user)
        _lap("accountability")
        listings = _listings_for(user)
        _lap("listings")
        body = AgentsIndexResponse(
            agents=[
                _index_row(d, names=names, runs=runs, health=health, accountability=places, listings=listings)
                for d in rows
            ],
            attention_total=sum(runs.attention.values()),
            chat_enabled=chat_enabled,
            can_chat=can_chat,
            is_admin=is_admin,
            run_cancel_enabled=run_cancel_enabled(getattr(request.app.state, "chat_config", None)),
            listing_available=use_pg(),
        )
        _lap("build")
    finally:
        _phase_clock.reset(token)
    if clock is not None:
        response.headers["Server-Timing"] = clock.header()
    return body


def _accountability(rows: list[dict[str, Any]], user: Any) -> dict[str, dict[str, Any]] | None:
    from app.api.people_gate import sees_private_agents
    from src.people.place import accountability_for
    from src.people.switch import people_enabled

    if not rows or not use_pg() or not people_enabled():
        return None
    return accountability_for(rows, str(user["id"]), admin=sees_private_agents(user))


def _capabilities(agent_id: str, caller_id: str) -> list[dict[str, Any]] | None:
    from src.people.switch import people_enabled

    if not use_pg() or not people_enabled():
        return None
    from src.people.capabilities import for_agent

    return for_agent(agent_id, caller_id)


def _attach_sharing(out: dict[str, Any], user: dict, auth: Any) -> None:
    """Give the owner's own single-agent card the same ``sharing`` summary the
    list carries, so a re-rendered card (after a save) keeps its Share state."""
    if out.get("mine") and isinstance(out.get("card"), dict):
        summary = sharing_summaries([out["id"]], actor_is_admin=auth.is_admin, owner_id=user["id"])
        if out["id"] in summary:
            out["card"]["sharing"] = summary[out["id"]]


@router.get("/{agent_id}", dependencies=[Depends(request_memo_scope)])
def get_agent(
    agent_id: str,
    user: dict = Depends(require_session_or_user_pat(allow_stack_surface=True)),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    row = _load_agent(agent_id, user, conn, require_owner=False)
    # One scope read, reused both for the builder-shape hydration in
    # `_serialize` and for the raw `scope` list below.
    scope_rows = agents_repo().get_scope(agent_id)
    auth = build_auth_context(user, conn=conn)
    out = _serialize(row, scope_rows=scope_rows, uid=user["id"], auth=auth)
    _attach_sharing(out, user, auth)
    if avatars_enabled():
        out["avatar"] = _avatar_for(row, _avatar_writer(user))
    places = _accountability([row], user)
    if places and row["id"] in places:
        out["accountability"] = places[row["id"]]
    capabilities = _capabilities(row["id"], user["id"])
    if capabilities is not None:
        out["capabilities"] = capabilities
    _attach_responsibilities(out, row["id"])
    # Detail view carries the scope items so callers (the CLI's replace-not-
    # merge warning, the wiring runbooks) can see what a scope PUT would drop
    # without a second bespoke endpoint. List view stays lean.
    # Owner and admin only: scope rows carry the attached item ids.
    if user["id"] == row.get("owner_user_id") or (
        admin_reach(user["id"], conn) and admin_reaches_item(row.get("owner_user_id"), user["id"], conn)
    ):
        out["scope"] = scope_rows
    return out


class ReachItem(BaseModel):
    """One thing the agent reaches that the caller may see, with the page that opens it."""

    type: str
    name: str
    id: str | None = None
    href: str | None = Field(default=None, description="The item's own page, only when the caller can open it.")
    state: Literal["expired", "not_connected"] | None = Field(
        default=None,
        description="Connections only: the caller's own sign-in is expired or missing, so the agent cannot use it for them.",
    )
    fix_href: str | None = Field(default=None, description="Where the caller fixes `state`.")
    logo: str | None = Field(default=None, description="Connections only: the service's logo, when one ships.")
    display_name: str | None = Field(
        default=None, description="Connections only: the name people know the service by, e.g. `Slack`."
    )
    acts_as_owner: bool | None = Field(
        default=None, description="Connections only: runs with the owner's login, not the caller's."
    )
    owner_state: Literal["ok", "expired", "not_connected"] | None = Field(
        default=None,
        description="Connections that run with the owner's login only: whether the owner's own sign-in works, so the people it is shared with can be told when runs that need it will fail.",
    )
    acts_as_sentence: str | None = Field(
        default=None,
        description="Connections that run with the owner's login only: the sentence to show about it, whose account it uses, or that it fails on the owner's side.",
    )


class ReachHidden(BaseModel):
    type: str
    count: int
    label: str | None = None


class ReachArea(BaseModel):
    area: str
    open_ended: bool
    access: Literal["owner", "viewer"] | None = Field(
        default=None,
        description="People the agent is shared with only: whose access the agent uses in this area, the owner's (limited to the agent's scope) or the viewer's own sign-in.",
    )
    heading: str | None = Field(
        default=None, description="People the agent is shared with only: the sentence that introduces this area."
    )
    items: list[ReachItem] = []
    hidden_count: int = 0
    hidden_label: str | None = None
    hidden: list[ReachHidden] = []
    unresolved: bool | None = None


class ReachActor(BaseModel):
    name: str


class AgentReachResponse(BaseModel):
    agent_id: str
    owner_name: str | None = None
    areas: list[ReachArea] = []
    acts_as_owner: list[ReachActor] = []
    acts_as_owner_hidden: int = 0
    unavailable: bool | None = None
    missing: int = Field(
        default=0,
        description="Attached data packages, memory domains or collections that no longer exist, so the agent cannot use them.",
    )


@router.get(
    "/{agent_id}/reach",
    response_model=AgentReachResponse,
    response_model_exclude_unset=True,
    dependencies=[Depends(request_memo_scope)],
)
def get_agent_reach(
    agent_id: str,
    user: dict = Depends(require_session_or_user_pat(allow_stack_surface=True)),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """What this agent can reach, as the caller sees it: named items the caller
    could see themselves, a count (never names) for the rest, and the
    connections that run with the owner's login. Owner, grantee or admin;
    anyone else gets the same 404 as every other agent read."""
    from app.services.agent_recipient_reach import build_recipient_reach

    row = _load_agent(agent_id, user, conn, require_owner=False)
    return build_recipient_reach(
        row,
        caller_id=user["id"],
        caller_is_admin=unrestricted_admin_reaches(user, row["owner_user_id"], conn),
        viewer=user,
        caller_surface=_credential_surface(user),
    )


class ActionToolOut(BaseModel):
    tool_id: str
    source_id: str
    source_name: str
    name: str
    description: str | None = None
    input_schema: dict[str, Any] | None = None
    mutating: bool = False
    usable_in_action_mode: bool = True


class ActionToolsResponse(BaseModel):
    tools: list[ActionToolOut]


def action_tools_of(agent: dict[str, Any]) -> list[dict[str, Any]]:
    from app.api.agent_tool_approvals import _reachable_passthrough_tools
    from app.api.mcp_policy import uses_personal_login
    from src.mcp_catalog import own_display_name
    from src.wallet.access_classify import without_purchased

    sources = {s["id"]: s for s in without_purchased(mcp_sources_repo().list_all(enabled_only=True))}
    tools = []
    for tool in _reachable_passthrough_tools(agent, ignore_action_policy=True):
        source = sources.get(tool.get("source_id"))
        if source is None:
            continue
        source_name = own_display_name(source) or source.get("name") or source["id"]
        schema = tool.get("input_schema")
        tools.append(
            {
                "tool_id": tool["tool_id"],
                "source_id": tool["source_id"],
                "source_name": source_name,
                "name": tool.get("exposed_name") or tool["tool_id"],
                "description": tool.get("description"),
                "input_schema": schema if isinstance(schema, dict) else None,
                "mutating": bool(tool.get("mutating")),
                "usable_in_action_mode": uses_personal_login(source),
            }
        )
    tools.sort(key=lambda t: (t["source_name"], t["name"]))
    return tools


@router.get("/{agent_id}/action-tools", response_model=ActionToolsResponse)
def list_agent_action_tools(
    agent_id: str,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """MCP tools this agent can reach, with their input schemas, for building
    its action policy. Whoever may edit the agent; the list is the agent's own
    reach (its owner's grants narrowed to its connections), never wider."""
    if not use_pg():
        raise RequiresPostgresBackend("agent action policies")
    agent = _load_agent(agent_id, user, conn, require_owner=True)
    return {"tools": action_tools_of(agent)}


def _checked_agent_computer(before: dict[str, Any], supplied: dict[str, Any], user: dict) -> str | None:
    if "computer" not in supplied or supplied["computer"] is None:
        return None
    from app.api.agent_settings_fields import checked_computer
    from src.computers.config import enabled as computers_enabled

    if not computers_enabled():
        raise HTTPException(status_code=404, detail="computers_disabled")
    if str(before.get("owner_user_id")) != str(user["id"]):
        raise _err(403, "agent_not_owned", "Only the agent's owner can choose its computer")
    return checked_computer(supplied["computer"], str(user["id"]))


@router.put("/{agent_id}")
async def update_agent(
    agent_id: str,
    payload: UpdateAgentRequest,
    user: Annotated[dict, Depends(require_agent_editor)],
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    before = _load_agent(agent_id, user, conn, require_owner=True)

    supplied = payload.model_dump(exclude_unset=True)
    if "model" in supplied and supplied["model"] != before.get("model"):
        _refuse_claude_pin(supplied["model"])
    if "slug" in supplied:
        raise _err(400, "slug_immutable", "slug cannot be changed after creation")
    place_requested = _requested_place(supplied, before, user)
    responsibilities = _requested_responsibilities(supplied, before, user)
    responsibilities_change_id: str | None = None
    refuse_restricted_control_fields(user, set(supplied))
    if before["owner_user_id"] != user["id"] and user.get("credential_surface") not in (None, "all"):
        raise _err(403, "agent_not_owned", "Only the owner can edit this agent with this credential")
    _refuse_new_items_beyond_creator(agent_id, before, supplied, user, conn)

    # Builder-shape wire fields (Task C1.1): `instructions` aliases the
    # canonical `system_prompt` column (an explicit `system_prompt` in the
    # same payload wins); `knowledge`/`plugins`/`surfaces` are opaque JSON
    # text on the row, encoded here exactly like the retired `/agents`
    # builder router encoded them.
    updates: dict[str, Any] = {
        k: v for k, v in supplied.items() if k not in ("instructions", "connections", "computer")
    }
    if "instructions" in supplied and "system_prompt" not in updates:
        updates["system_prompt"] = supplied["instructions"]

    # A git-bound prompt is owned by the template repo (2026-09-21
    # git-bound-agent-prompts design). Checked AFTER the `instructions` alias
    # is folded in, so both spellings of the field are covered by one guard.
    # Only the prompt is locked — every other field stays editable.
    # Compared against the CURRENT stored value, not merely present in the
    # payload: the /agents builder serialises every editable field on every
    # save (`agentPayload`), so a presence check would 409 an owner who only
    # changed the tone. A no-op round-trip of the unchanged prompt is not an
    # edit, and skipping the lookup for it also keeps the common save cheap.
    prompt_changed = "system_prompt" in updates and (updates["system_prompt"] or "") != (
        before.get("system_prompt") or ""
    )
    if prompt_changed:
        bound_path = _prompt_binding_git_path(agent_id)
        if bound_path:
            raise _err(
                409,
                "source_owned",
                f"this agent's prompt is bound to {bound_path} in the template repo; "
                "edit it there, or ask an admin to unbind it",
            )
    for key in ("knowledge", "plugins", "surfaces"):
        if key in updates:
            updates[key] = json.dumps(updates[key])

    # Same forced-narrowing default as the retired /agents builder router's
    # own PATCH (its `rescope` block) — closing the reopened half of #1520.
    # A knowledge/plugins edit re-derives the enforced scope, and any mode
    # axis the caller did NOT set explicitly in
    # THIS request must not keep sitting at 'all' just because this route
    # forgot to touch it — that is exactly how the seeded default agent
    # (born at mode='all' on all four axes,
    # `src.repositories.agents.get_or_create_default`, reachable through
    # this route since only DELETE is guarded against it) turns a "narrow to
    # one package" PUT into cosmetic `knowledge` with the owner's whole
    # stack still riding underneath every untouched axis. An axis the caller
    # DID set explicitly in this same request (`setdefault` no-ops) is left
    # alone — explicit is intentional, `_validate_mode_values` below still
    # gates it and the widen-to-'all' guard below still applies to it.
    rescope = "knowledge" in supplied or "plugins" in supplied or "connections" in supplied
    if rescope:
        for field in _SELECTED_MODE_FIELDS:
            updates.setdefault(field, "selected")

    # Belt-and-suspenders: today `set(updates)` (Pydantic's exclude_unset
    # field set, minus slug/instructions) is always a subset of
    # _UPDATABLE_FIELDS by construction — UpdateAgentRequest declares no
    # other fields. Keeps this guard live so a future field added to the
    # request model without a matching _UPDATABLE_FIELDS entry fails loudly
    # instead of silently reaching `agents_repo().update()`.
    sign_in_modes = _validated_sign_in_modes(updates.pop("sign_in_modes", None))
    action_policy_warnings: list[str] = []
    action_policy = _validated_action_policy(
        updates.pop("action_policy", None), is_default=bool(before.get("is_default")), warnings=action_policy_warnings
    )
    bad = set(updates) - _UPDATABLE_FIELDS
    if bad:
        raise _err(400, "invalid_field", f"cannot update field(s): {sorted(bad)}")

    _validate_mode_values(updates)
    if "runtime" in updates and updates["runtime"] is None:
        raise _err(400, "invalid_mode", f"runtime must be one of {sorted(_RUNTIME_VALUES)}, got null")
    _validate_runtime(updates.get("runtime"), stored_runtime(before))
    if "run_review" in updates and updates["run_review"] is None:
        raise _err(400, "invalid_mode", f"run_review must be one of {sorted(_RUN_REVIEW_VALUES)}, got null")
    _validate_run_review(updates.get("run_review"), stored_run_review(before))
    if "name" in updates and updates["name"] != before.get("name"):
        updates["name"] = _validated_agent_name(updates["name"])
    if "description" in updates and updates["description"] != before.get("description"):
        _validate_description(updates["description"])
    if "status" in updates:
        _validate_status(updates["status"])
        if before.get("is_default") and updates["status"] != "ready":
            raise _err(400, "invalid_status", "the default agent is always 'ready'")
        was_ready = (before.get("status") or "draft") == "ready"
        if updates["status"] == "ready" and not was_ready:
            name = str(updates.get("name", before.get("name")) or "").strip()
            role = str(updates.get("role", before.get("role")) or "").strip()
            instructions = str(updates.get("system_prompt", before.get("system_prompt")) or "").strip()
            if not name or not (role or instructions):
                raise _err(400, "agent_not_ready_to_publish", "an agent needs a name and a role before it is ready")
        if updates["status"] == "draft" and was_ready and _agent_is_shared(agent_id):
            raise _err(
                409,
                "agent_is_shared",
                "remove its shares and withdraw its requests before moving it back to draft",
            )

    # Widen-to-'all' guard (spec §2): agent PATs are issuable only while all
    # four scope modes are 'selected', but that's an issuance-time check —
    # 'all' mirrors the owner's LIVE stack, so widening any scope mode to
    # 'all' *after* a PAT already exists would silently upgrade that PAT
    # into a full-user credential (every plugin/connection/table/memory
    # domain the owner has or ever installs). Issuance-time gating alone
    # doesn't survive a later widen, so re-check here: reject the widen
    # while a live (non-revoked, non-expired) agent PAT exists.
    widened_to_all = [
        field for field in _SELECTED_MODE_FIELDS if updates.get(field) == "all" and before.get(field) != "all"
    ]
    if widened_to_all and any(_is_token_live(t) for t in access_token_repo().list_for_agent(agent_id)):
        raise _err(
            409,
            "agent_has_live_tokens",
            "revoke agent tokens before widening scope to 'all'",
        )
    if widened_to_all:
        # Same after-the-fact widening hazard as the PAT rule above, for
        # Slack bindings: a binding is refused on an all-'all' agent at
        # scope-PUT time, but widening every mode AFTER binding would land
        # in the same place — channel turns riding the owner's plain
        # identity. Re-check here.
        current = agents_repo().get_by_id(agent_id) or {}
        effective = {f: updates.get(f, current.get(f)) for f in _SELECTED_MODE_FIELDS}
        if all(v == "all" for v in effective.values()) and any(
            i.get("item_type") == "slack_channel" for i in agents_repo().get_scope(agent_id)
        ):
            raise _err(
                409,
                "agent_has_slack_binding",
                "remove the agent's slack_channel binding(s) before widening every "
                "scope mode to 'all' — a bound channel must never run turns under "
                "the owner's plain identity",
            )

    # Renaming a draft re-derives its slug, exactly like the retired
    # /agents builder router's own PATCH did
    # (`app.api.agents_builder_shared._draft_slug_rename`, Task C1.1). Inert
    # for every pre-existing v1 agent — this route only ever
    # created `status='ready'` rows until this task, and 'ready' never
    # re-derives.
    from app.api.agents_builder_shared import _draft_slug_rename

    new_slug = _draft_slug_rename(before, updates.get("name"), before.get("owner_user_id") or user["id"])
    if new_slug:
        updates["slug"] = new_slug

    computer = _checked_agent_computer(before, supplied, user)

    if "connections" in supplied:
        from app.api.agents_builder_shared import _validated_connections

        _validated_connections(
            supplied["connections"],
            user["id"],
            {i["item_id"] for i in agents_repo().get_scope(agent_id) if i.get("item_type") == "connection"},
        )

    place_values = _validated_place_values(before, place_requested, user)

    if sign_in_modes is not None and sign_in_modes != _sign_in_modes_by_agent([agent_id]).get(agent_id, {}):
        agent_connection_sign_ins_repo().replace(agent_id, sign_in_modes, user["id"])
        _audit(user["id"], "agent.update", agent_id, {"fields": ["sign_in_modes"], "sign_in_modes": sign_in_modes})

    if action_policy is not None and action_policy != _action_policies_by_agent([agent_id]).get(agent_id, {}):
        agent_action_policy_repo().replace(agent_id, action_policy, user["id"])
        _audit(
            user["id"],
            "agent.update",
            agent_id,
            {"fields": ["action_policy"], "action_tools": sorted(action_policy)},
        )

    if updates:
        agents_repo().update(agent_id, revision=RevisionMeta(by=user["id"]), **updates)
        _audit(user["id"], "agent.update", agent_id, {"fields": sorted(updates)})
        if updates.get("memory_write_mode") and before.get("is_default") and use_pg():
            from app.chat.user_memory import set_personal_mode

            set_personal_mode(str(before["owner_user_id"]), updates["memory_write_mode"])

        # KNOWN, ACCEPTED RACE: the lock above and this write are separate
        # transactions, and a bind lands in a DIFFERENT table
        # (`instance_templates`), so an admin binding in that window lets this
        # prompt edit through onto a now-bound agent.
        #
        # A compensating re-check used to sit here, reverting the prompt and
        # raising 409. It was removed because it was worse than the race: the
        # raise returned BEFORE `_sync_builder_scope` below, so a save that
        # also changed knowledge/plugins committed the JSON columns while the
        # enforced `agent_scope` rows stayed old — reads and enforcement
        # disagreeing, which is a real correctness problem rather than a
        # cosmetic one. It also made a 409 mean "partially applied".
        #
        # What the race actually costs: `agents.system_prompt` is the
        # FALLBACK while bound, never the effective prompt (that is the repo
        # file), so behaviour is correct throughout. The stale value only
        # surfaces on a later unbind — and what it holds is the owner's own
        # most recent edit, which is a defensible thing to return to.
        # Serialising two rare admin actions, or unwinding a partial write,
        # is not worth paying for that.

    # SAME scope-write path as the /agents builder (Task C1.1): a
    # knowledge/plugins PUT replaces the builder-owned `agent_scope` rows
    # while preserving governance-owned ones (slack_channel/table/
    # connection) — `_sync_builder_scope` handles both. The unsent axis is
    # read back off the SAME hydrated view the builder shows
    # (`_hydrate_builder_axes`), not the raw JSON columns, so a PUT
    # touching only one axis cannot silently wipe the other.
    if rescope:
        from app.api.agents_builder_shared import _decode, _hydrate_builder_axes, _sync_builder_scope

        held_knowledge, held_plugins = _hydrate_builder_axes(
            agent_id,
            _decode(before.get("knowledge"), []),
            _decode(before.get("plugins"), []),
        )
        _sync_builder_scope(
            agent_id,
            supplied.get("knowledge", held_knowledge),
            supplied.get("plugins", held_plugins),
            user["id"],
            connections=supplied.get("connections"),
        )

    if place_requested:
        from src.people.place import apply_place

        apply_place(before, place_values, user["id"])
        _audit(user["id"], "agent.update", agent_id, {"fields": sorted(place_requested)})
    if responsibilities is not None:
        from app.api.agent_settings_changes import _agent_lock, record_owner_responsibilities
        from src.people.agent_responsibilities import apply_responsibilities, origins_of, texts_of

        with _agent_lock(agent_id):
            held, origins = texts_of(agent_id), origins_of(agent_id)
            apply_responsibilities(agent_id, responsibilities, user["id"], None)
            try:
                responsibilities_change_id = record_owner_responsibilities(
                    agent_id, user["id"], held, origins, responsibilities
                )
            except Exception:
                apply_responsibilities(agent_id, held, user["id"], None, origins)
                raise
        _audit(
            user["id"],
            "agent.update",
            agent_id,
            {"fields": ["responsibilities"], "counts": {"responsibilities": len(responsibilities)}},
        )
    if computer is not None:
        from app.api.agent_settings_fields import apply_computer

        apply_computer(agents_repo().get_by_id(agent_id) or before, computer, user["id"])
        _audit(user["id"], "agent.update", agent_id, {"fields": ["computer"]})

    auth = build_auth_context(user, conn=conn)
    updated = agents_repo().get_by_id(agent_id)
    out = _serialize(updated, uid=user["id"], auth=auth)  # type: ignore[arg-type]
    if action_policy_warnings:
        out["action_policy_warnings"] = action_policy_warnings
    _attach_sharing(out, user, auth)
    if avatars_enabled() and updated:
        out["avatar"] = _avatar_for(updated, _avatar_writer(user))
    places = _accountability([updated], user) if updated else None
    if places and agent_id in places:
        out["accountability"] = places[agent_id]
    _attach_responsibilities(out, agent_id)
    if responsibilities_change_id:
        out["responsibilities_change_id"] = responsibilities_change_id
    return out


def _requested_responsibilities(supplied: dict[str, Any], before: dict[str, Any], user: dict) -> list[str] | None:
    if "responsibilities" not in supplied:
        return None
    asked = supplied.pop("responsibilities")
    if asked is None:
        return None
    from app.api.people_gate import require_people_for_agent_route

    require_people_for_agent_route()
    if before.get("owner_user_id") != user["id"]:
        raise _err(403, "agent_not_owned", "Only the owner can change what this agent answers for")
    return list(dict.fromkeys(asked))


def _attach_responsibilities(out: dict[str, Any], agent_id: str) -> None:
    from src.people.switch import people_enabled

    if not use_pg() or not people_enabled():
        return
    from src.people.agent_responsibilities import responsibilities_view

    out["responsibilities"] = responsibilities_view([agent_id]).get(agent_id, [])


def _requested_place(supplied: dict[str, Any], before: dict[str, Any], user: dict) -> dict[str, Any]:
    from src.people.place import PLACE_KEYS

    requested = {key: supplied.pop(key) for key in PLACE_KEYS if key in supplied}
    if not requested:
        return {}
    from app.api.people_gate import require_people_for_agent_route

    require_people_for_agent_route()
    if before.get("owner_user_id") != user["id"]:
        raise _err(403, "agent_not_owned", "Only the owner can change where this agent sits")
    return requested


def _validated_place_values(before: dict[str, Any], requested: dict[str, Any], user: dict) -> dict[str, Any]:
    if not requested:
        return {}
    from app.auth.access import is_admin_session
    from src.people.place import validated_place

    return validated_place(before, requested, user["id"], admin=is_admin_session(user))


class SaveAgentTemplateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    access: Literal["private", "everyone"] = "private"
    group_ids: list[str] | None = None


@router.post("/{agent_id}/template", status_code=201, response_model=AgentTemplateItem)
async def save_agent_as_template(
    agent_id: str,
    payload: SaveAgentTemplateRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    from app.api.agent_templates import (
        ShareView,
        _slug_for,
        _validate_name_encoding,
        own_template_item,
        template_markdown,
    )
    from app.api.store import CreateFromMarkdownBody, _resolve_owner_displays, create_entity_from_markdown
    from app.services.library_sharing import set_shares, shareable_group_ids
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.store_guardrails.content_check import _min_body_chars, _min_desc_chars

    row = _load_agent(agent_id, user, conn, require_owner=True)
    if row.get("is_default"):
        raise _err(400, "default_agent_not_templatable", "the default agent cannot be saved as a template")
    if not (row.get("system_prompt") or "").strip():
        raise _err(400, "agent_has_no_instructions", "the agent has no instructions to save")

    title = (payload.name or "").strip() or row["name"]
    _validate_name_encoding(title)
    description = (
        (payload.description or "").strip()
        or (row.get("description") or "").strip()
        or (row.get("role") or "").strip()
        or title
    )
    min_description = _min_desc_chars()
    if len(description) < min_description:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "template_description_too_short",
                "message": f"the description needs at least {min_description} characters",
                "min": min_description,
            },
        )
    min_body = _min_body_chars()
    if len((row.get("system_prompt") or "").strip()) < min_body:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "template_instructions_too_short",
                "message": f"the instructions need at least {min_body} characters",
                "min": min_body,
            },
        )
    group_ids = [g for g in (payload.group_ids or []) if g]
    if payload.access == "everyone" and EVERYONE_TARGET_ID not in group_ids:
        group_ids.append(EVERYONE_TARGET_ID)
    if EVERYONE_TARGET_ID in group_ids:
        from app.auth.critical_actions import SHARE_WITH_EVERYONE, require_person_ok

        await run_in_threadpool(
            require_person_ok, request, user, what=SHARE_WITH_EVERYONE, resource=f"agent_template:{agent_id}"
        )
    admin = is_user_admin(user["id"], conn)
    if set(group_ids) - shareable_group_ids(user["id"], is_admin=admin):
        raise _err(403, "group_not_shareable", "you cannot share into one of those groups")

    slug = _slug_for(title, user["id"])
    while True:
        try:
            created = await create_entity_from_markdown(
                CreateFromMarkdownBody(
                    type="agent",
                    name=slug,
                    title=title,
                    description=description,
                    skill_md=template_markdown(row, slug, title, description),
                    access="private",
                ),
                background_tasks,
                request,
                user=user,
                conn=conn,
            )
            break
        except HTTPException as exc:
            if not (isinstance(exc.detail, dict) and exc.detail.get("code") == "conflict_owner_name"):
                raise
            retry_slug = _slug_for(title, user["id"])
            if retry_slug == slug:
                raise
            slug = retry_slug
    if group_ids:
        set_shares(
            resource_type="store_entity",
            resource_id=created.id,
            group_ids=group_ids,
            actor_id=user["id"],
            is_admin=admin,
            background_tasks=background_tasks,
        )
    entity = await run_in_threadpool(lambda: store_entities_repo().get(created.id))
    owners = _resolve_owner_displays([user["id"]])
    _audit(user["id"], "agent.save_template", agent_id, {"entity_id": created.id})
    return own_template_item(entity, ShareView([created.id], user["id"]), owners)


def _plugin_visible(plugin_id: str, user: dict, conn: duckdb.DuckDBPyConnection) -> bool:
    from app.api.agents_builder_shared import _canonical_plugin_id
    from app.api.store import _enforce_visibility

    canonical = _canonical_plugin_id(plugin_id.strip())
    if "/" in canonical:
        return canonical in _allowed_ids_for_user(user["id"], ResourceType.MARKETPLACE_PLUGIN.value, conn)
    entity = store_entities_repo().get(canonical)
    if not entity or entity.get("visibility_status") == "archived":
        return False
    try:
        _enforce_visibility(entity, user, conn)
    except HTTPException:
        return False
    return True


class DroppedKind(BaseModel):
    type: str = Field(
        description="What was left out: data_package, memory_domain, collection, table, connection, skill, or missing (attached but no longer exists)."
    )
    count: int


class DuplicatedAgentOut(BaseModel):
    id: str
    slug: str
    name: str
    status: str
    dropped_items: int
    dropped: list[DroppedKind] = Field(
        default_factory=list,
        description="The left-out items counted by kind, never by name: they are items the caller cannot see.",
    )


@router.post("/{agent_id}/duplicate", status_code=201, response_model=DuplicatedAgentOut)
async def duplicate_agent(
    agent_id: str,
    user: dict = Depends(require_agent_creator),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Make your own copy of an agent you can use.

    The copy is named "<name> (copy)" and keeps the role, instructions, tone,
    greeting and model, and the plugins, connections, tables and memory scope
    modes: an `all` mode on the copy reaches what you can reach yourself.
    Attached data, memory domains, plugins and connections
    are copied only where you have access yourself; the rest are left out,
    counted in `dropped_items` and by kind in `dropped` (never by name). Schedules, sharing, tokens, memories, sign-in modes and the
    action policy are never copied. Any user who can use the agent may copy it;
    the default agent cannot be copied (`default_agent_not_duplicable`). A
    stack-surface or connector credential cannot copy an agent with an `all`
    mode (`full_surface_credential_required`).
    """
    from app.api.agents_builder_shared import _classify_knowledge, _decode
    from src.agent_scope_intersection import first_inaccessible_data_item

    row = _load_agent(agent_id, user, conn, require_owner=False)
    if row.get("is_default"):
        raise _err(400, "default_agent_not_duplicable", "the default agent cannot be duplicated")
    await run_in_threadpool(_refuse_claude_pin, row.get("model"))

    scope = await run_in_threadpool(lambda: agents_repo().get_scope(agent_id))
    knowledge_ids = [str(k) for k in (_decode(row.get("knowledge"), []) or [])]
    knowledge_ids += [r["item_id"] for r in scope if r["item_type"] in {"data_package", "memory_domain", "collection"}]
    knowledge_ids = list(dict.fromkeys(knowledge_ids))
    connection_ids = list(dict.fromkeys(r["item_id"] for r in scope if r["item_type"] == "connection"))

    admin = admin_reach(user["id"], conn)
    classified = _classify_knowledge(knowledge_ids)
    left_out: dict[str, int] = {}

    def _leave_out(kind: str, n: int = 1) -> None:
        if n > 0:
            left_out[kind] = left_out.get(kind, 0) + n

    _leave_out("missing", len(knowledge_ids) - len(classified))
    readable_domains = (
        frozenset() if admin else _allowed_ids_for_user(user["id"], ResourceType.MEMORY_DOMAIN.value, conn)
    )
    kept_knowledge: list[str] = []
    for pair in classified:
        if pair[0] == "memory_domain":
            readable = admin or pair[1] in readable_domains
        else:
            readable = first_inaccessible_data_item(user["id"], [pair]) is None
        if readable:
            kept_knowledge.append(pair[1])
        else:
            _leave_out(pair[0])
    kept_connections: list[str] = []
    for connection_id in connection_ids:
        if first_inaccessible_data_item(user["id"], [("connection", connection_id)]) is None:
            kept_connections.append(connection_id)
        else:
            _leave_out("connection")
    kept_tables: list[str] = []
    for table_id in dict.fromkeys(r["item_id"] for r in scope if r["item_type"] == "table"):
        if first_inaccessible_data_item(user["id"], [("table", table_id)]) is None:
            kept_tables.append(table_id)
        else:
            _leave_out("table")

    is_owner = row["owner_user_id"] == user["id"]
    status = "draft" if is_owner and row.get("status") == "draft" else "ready"
    plugins = list(dict.fromkeys(r["item_id"] for r in scope if r["item_type"] == "plugin"))
    kept_plugins = [p for p in plugins if admin or _plugin_visible(p, user, conn)]
    _leave_out("skill", len(plugins) - len(kept_plugins))
    dropped = sum(left_out.values())
    modes_all = [field for field in _SELECTED_MODE_FIELDS if row.get(field) == "all"]
    refuse_restricted_control_fields(user, set(modes_all))
    request = CreateAgentRequest(
        name=f"{_plain_agent_name(row['name'] or '', AGENT_NAME_MAX - len(' (copy)'))} (copy)",
        description=(row.get("description") or "")[:DESCRIPTION_MAX] or None,
        instructions=row.get("system_prompt"),
        model=row.get("model"),
        role=row.get("role"),
        tone=row.get("tone"),
        greeting=row.get("greeting"),
        graph_mode=row.get("graph_mode"),
        runtime=effective_runtime(row),
        run_review=effective_run_review(row),
        knowledge=kept_knowledge,
        plugins=kept_plugins,
        connections=kept_connections,
        status=status,
    )

    def _write_copy() -> dict[str, Any]:
        with _agent_write_transaction():
            created = create_agent_profile(request, user, conn, modes_all=modes_all)
            if stored_run_review(row) != created.get("run_review"):
                agents_repo().update(created["id"], run_review=stored_run_review(row))
            if kept_tables:
                copy_scope = [(r["item_type"], r["item_id"]) for r in agents_repo().get_scope(created["id"])]
                agents_repo().set_scope(
                    created["id"], copy_scope + [("table", t) for t in kept_tables], granted_by=user["id"]
                )
            _audit(
                user["id"],
                "agent.duplicate",
                created["id"],
                {"source_agent_id": agent_id, "dropped": dropped, "modes_all": modes_all},
            )
        return created

    created = await run_in_threadpool(_write_copy)
    return DuplicatedAgentOut(
        id=created["id"],
        slug=created["slug"],
        name=created["name"],
        status=created["status"],
        dropped_items=dropped,
        dropped=[DroppedKind(type=kind, count=n) for kind, n in left_out.items()],
    )


@router.delete("/{agent_id}", status_code=204)
async def delete_agent(
    agent_id: str,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    row = _load_agent(agent_id, user, conn, require_owner=True)
    refuse_undeletable(row)
    computer = await run_in_threadpool(_own_computer, row, user)
    await run_in_threadpool(delete_agent_profile, row, user)
    from src.repositories import chat_session_repo

    await end_runners(str(row["id"]), await run_in_threadpool(chat_session_repo))
    from src.computers import service as computers_service

    await run_in_threadpool(computers_service.retire_for_deleted_agent, str(row["id"]), computer)


async def end_runners(agent_id: str, repo: Any) -> None:
    from app.api.chat import forward_kill_to_owner
    from app.chat.manager import AGENT_DELETED_KILL_REASON, end_agent_runners, get_current_chat_manager

    unconfirmed = await end_agent_runners(
        agent_id,
        repo=repo,
        forward_kill=functools.partial(forward_kill_to_owner, reason=AGENT_DELETED_KILL_REASON, confirm=True),
        manager=get_current_chat_manager(),
    )
    if unconfirmed:
        logger.warning(
            "agent %s deleted; the gateways holding %s did not confirm stopping them in time", agent_id, unconfirmed
        )


@contextmanager
def agent_delete_fence(agent_id: str) -> Iterator[None]:
    from src.repositories import agent_settings_changes_repo
    from src.repositories.agent_settings_changes_pg import AgentLockBusy

    if not use_pg():
        yield
        return
    with ExitStack() as stack:
        try:
            stack.enter_context(agent_settings_changes_repo().agent_use_fence(agent_id, exclusive=True))
        except AgentLockBusy as exc:
            raise _err(409, "agent_in_use", "A message or run is landing on this agent right now; try again.") from exc
        yield


def refuse_undeletable(row: dict[str, Any]) -> None:
    if row.get("is_default"):
        raise _err(400, "default_agent_undeletable", "the default agent cannot be deleted")
    from src.chief_of_staff.provisioning import UNDELETABLE_CODE, is_chief_of_staff

    if is_chief_of_staff(row):
        raise _err(409, UNDELETABLE_CODE, "your Chief of Staff is your personal agent and cannot be deleted")
    from src.personal_agent.provisioning import is_personal_agent

    if is_personal_agent(str(row.get("id") or "")):
        raise _err(
            409,
            REASON_PERSONAL_AGENT_UNDELETABLE,
            "your personal agent cannot be deleted; pause it in Agent settings instead",
        )


def delete_agent_profile(
    row: dict[str, Any],
    user: dict[str, Any],
    audit_params: dict[str, Any] | None = None,
    *,
    soft_deleted: bool = False,
) -> None:
    agent_id = str(row["id"])
    if not soft_deleted:
        refuse_undeletable(row)
        with agent_delete_fence(agent_id):
            agents_repo().soft_delete(agent_id)
    from app.services.agent_share_notify import sync_owner_declines

    sync_owner_declines(agent_id)
    access_token_repo().revoke_for_agent(agent_id)
    _cascade_delete_agent_resources(agent_id)
    try:
        resource_grants_repo().delete_by_resource(ResourceType.AGENT.value, agent_id)
    except Exception:
        logger.warning("agents_admin: grant cleanup failed for %s", agent_id, exc_info=True)
    try:
        from src.repositories import chat_session_repo

        chat_session_repo().release_profile_subject(agent_id)
    except Exception:
        logger.warning("agents_admin: builder-session release failed for %s", agent_id, exc_info=True)
    _audit(user["id"], "agent.delete", agent_id, audit_params)


def _own_computer(row: dict[str, Any], user: dict[str, Any]) -> dict[str, Any] | None:
    from src.computers import service as computers_service

    try:
        computer, source = computers_service.agent_computer(row, user["id"])
    except Exception:
        logger.warning("agents_admin: the computer of %s could not be read", row.get("id"), exc_info=True)
        return None
    return computer if source == "own" else None


def _unbind_agent_prompt(agent_id: str) -> None:
    """Drop a deleted agent's prompt binding ROW.

    ``instance_templates.key`` has no foreign key to ``agents``, so nothing
    reaps this row on its own. ``delete`` rather than ``unbind``: unbinding
    would leave an editor-mode row behind for an agent that no longer exists,
    which is the orphan this is supposed to prevent. An orphan is inert —
    only a live agent's render path resolves a binding — so this stays
    best-effort like the rest of the cascade.
    """
    from src.repositories import RequiresPostgresBackend, agent_prompt_bindings_repo

    try:
        agent_prompt_bindings_repo().delete(agent_id)
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("agent %s: prompt-binding cleanup failed", agent_id)


def _clear_artifact_chat_pins(agent_id: str) -> None:
    """Unpin a deleted agent from every artifact whose ``chat_agent_id`` names
    it (Ask Agnes, spec §5.2: "cleared automatically if the agent is
    deleted"). ``artifacts.chat_agent_id`` carries no FK — agents are soft-
    deleted — so nothing else ever clears it, and a stale pin would make the
    companion refuse every session on that artifact for an agent nobody can
    see any more.

    Best-effort in BOTH directions, unlike the row cascades above: the
    artifacts tables are Postgres-only (typed ``RequiresPostgresBackend`` on a
    DuckDB instance, where nothing was ever pinned), and a real failure is
    logged rather than raised — the pin is a display/behaviour preference,
    not the agent's own data, and the delete above has already committed.
    """
    from src.repositories import artifacts_repo

    try:
        cleared = artifacts_repo().clear_chat_agent(agent_id)
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.warning("agent.delete cascade: artifact chat-agent unpin failed for %s", agent_id, exc_info=True)
        return
    if cleared:
        logger.info("agent.delete cascade: unpinned agent %s from %d artifact(s)", agent_id, cleared)


def _cascade_delete_agent_resources(agent_id: str) -> None:
    """Delete standing resources owned by a just-deleted agent: outbound
    webhook registrations (C14, agent-api V1b Task 8), harvested sandbox
    artifacts (both their `agent_artifacts` rows and their object-store
    blobs, same task), and the agent's private memory notebook (C5,
    agent-api V1c Task 2).

    Best-effort on the blob deletes only — a single `delete_object` failure
    is logged and skipped rather than aborting the cascade (an orphaned
    blob under a deleted agent's `agent-artifacts/{session_id}/...` prefix
    is a cheap, non-sensitive leak; leaving the agent half-deleted because
    one blob's DELETE 5xx'd is worse). The `agent_artifacts` / `memory_items`
    row deletes themselves are NOT best-effort — those are ordinary DB
    statements on the same connection/transaction discipline as the rest of
    this route.
    """
    _unbind_agent_prompt(agent_id)
    withdraw_pending_shares(ResourceType.AGENT.value, agent_id)
    from src.agent_flags import close_for_agent

    close_for_agent(agent_id)
    webhook_count = len(agent_webhooks_repo().list_for_agent(agent_id))
    if webhook_count:
        agent_webhooks_repo().delete_for_agent(agent_id)

    artifact_rows = agent_artifacts_repo().list_for_agent(agent_id)
    if artifact_rows:
        store = object_store()
        if store is not None:
            for row in artifact_rows:
                try:
                    store.delete_object(row["object_key"])
                except Exception:
                    logger.exception(
                        "agent.delete cascade: failed to delete object-store blob %s for agent %s — "
                        "leaving it orphaned, continuing",
                        row.get("object_key"),
                        agent_id,
                    )
        agent_artifacts_repo().delete_for_agent(agent_id)

    _erase_agent_notebook(agent_id)
    _erase_agent_lessons(agent_id)

    # Schedules die with the agent (agent-schedules design, v119) — without
    # this the rows sit orphaned forever, invisibly: the run-due sweep skips
    # soft-deleted agents, so nothing ever surfaces the leak.
    for schedule in agent_schedules_repo().list_for_agent(agent_id):
        resolve_schedule_attention(schedule.get("id"), "Agent deleted")
    agent_schedules_repo().delete_for_agent(agent_id)

    # Runs die with the agent too (agent-operations-surface wave 1). Wrapped
    # rather than bare for exactly ONE condition: `agent_runs` is
    # Postgres-only (A3 ratchet), so on a DuckDB-backed instance the factory
    # raises for a table that never held anything here, and a delete that
    # already removed the agent must still return 204 rather than 501.
    #
    # Deliberately NOT a bare `except Exception`. A real delete failure on
    # Postgres must propagate exactly as the schedules and memories cascades
    # above do — the rows carry the run prompts, and swallowing the error
    # would leave them orphaned under a deleted agent with nothing to
    # surface the leak.
    try:
        agent_runs_repo().delete_for_agent(agent_id)
    except RequiresPostgresBackend:
        logger.info(
            "agent.delete cascade: agent_runs is Postgres-only; nothing to delete for agent %s",
            agent_id,
        )

    from src.repositories import agent_schedule_proposals_repo

    try:
        agent_schedule_proposals_repo().delete_for_agent(agent_id)
    except RequiresPostgresBackend:
        pass

    # Unattended tool approvals die with the agent (§B, 2026-09-23 autonomous
    # coding agents). The FK cascade never fires — the agent row is soft-
    # deleted — so this is explicit. Same one-condition tolerance as
    # `agent_runs` above: Postgres-only, nothing to delete on DuckDB.
    from src.repositories import agent_tool_approvals_repo

    try:
        agent_tool_approvals_repo().delete_for_agent(agent_id)
    except RequiresPostgresBackend:
        pass

    # Inbound triggers die with the agent too: a live fire URL on a deleted
    # agent is an entry point nobody can see any more. Same one-condition
    # tolerance as agent_runs above — Postgres-only table.
    try:
        agent_triggers_repo().delete_for_agent(agent_id)
    except RequiresPostgresBackend:
        pass

    _clear_artifact_chat_pins(agent_id)

    # The execution profile (0151_agent_execution_profiles) dies with the
    # agent too. Its FK cascades only on a HARD delete and agents are
    # soft-deleted, so this is what actually removes it. Same narrow
    # RequiresPostgresBackend tolerance as agent_runs above: the table is
    # Postgres-only and never held anything on a DuckDB instance.
    try:
        agent_execution_profiles_repo().delete_for_agent(agent_id)
    except RequiresPostgresBackend:
        pass

    try:
        agent_pauses_repo().delete_for_agent(agent_id)
    except RequiresPostgresBackend:
        pass

    # The agent's own credentials (agent credential vault, 0148). The FK's
    # ON DELETE CASCADE only fires on a hard delete, and agents are soft-
    # deleted — so without this a deleted agent's tokens would sit encrypted
    # at rest forever. Same Postgres-only tolerance as agent_runs above, and
    # for the same reason a real failure propagates.
    try:
        agent_credentials_repo().delete_for_agent(agent_id)
    except RequiresPostgresBackend:
        logger.info(
            "agent.delete cascade: agent_credentials is Postgres-only; nothing to delete for agent %s",
            agent_id,
        )

    try:
        agent_connection_sign_ins_repo().delete_for_agent(agent_id)
    except RequiresPostgresBackend:
        pass

    try:
        agent_action_policy_repo().delete_for_agent(agent_id)
    except RequiresPostgresBackend:
        pass

    try:
        agent_avatars_repo().delete(agent_id)
    except RequiresPostgresBackend:
        pass


@router.put("/{agent_id}/scope")
async def set_agent_scope(
    agent_id: str,
    payload: SetScopeRequest,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    _load_agent(agent_id, user, conn, require_owner=True)

    items: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in payload.items:
        if item.item_type not in _ITEM_TYPES:
            raise _err(
                400,
                "invalid_item_type",
                f"item_type must be one of {sorted(_ITEM_TYPES)}, got '{item.item_type}'",
            )
        key = (item.item_type, item.item_id)
        # Dedupe (item_type, item_id) pairs, preserving first-seen order —
        # the composite PK on `agent_scope` means a duplicate pair in one
        # request would otherwise 500 on the second INSERT.
        if key in seen:
            continue
        seen.add(key)
        items.append(key)

    # D-C2 staged write-gate (task C2.1): a non-admin writer may only grant
    # a DATA-authority item (table/data_package/collection/connection) they
    # currently hold themselves — admins are unconditioned. See
    # `src.agent_scope_intersection` module docstring for the full contract.
    from src.agent_scope_intersection import first_inaccessible_data_item

    held = {(i["item_type"], i["item_id"]) for i in agents_repo().get_scope(agent_id)}
    offender = first_inaccessible_data_item(user["id"], [pair for pair in items if pair not in held], conn)
    if offender is not None:
        from app.api.agents_builder_shared import scope_item_refused

        raise scope_item_refused(*offender)

    has_binding = any(item_type == "slack_channel" for item_type, _ in items)
    if has_binding:
        from src.agent_scope_intersection import agent_is_passthrough

        agent_row = agents_repo().get_by_id(agent_id)
        if agent_row is not None and agent_is_passthrough(agent_row):
            # A routed session runs AS the owner; for an all-'all' agent the
            # broker's passthrough optimization would mint the owner's PLAIN
            # identity (admin short-circuit included) — binding one would
            # lend every gated channel member the owner's full authority.
            # Require at least one 'selected' mode so routed turns always
            # carry the enforced AgentPrincipal.
            raise _err(
                400,
                "binding_requires_selected_scope",
                "an agent with every scope mode set to 'all' cannot hold a slack_channel "
                "binding — set at least one of plugins/connections/tables/memory to "
                "'selected' first, so channel turns run under the enforced agent scope "
                "instead of the owner's plain identity",
            )

    for item_type, item_id in items:
        if item_type != "slack_channel":
            continue
        holder = agents_repo().agent_for_scope_item("slack_channel", item_id)
        if holder is not None and holder["id"] != agent_id:
            # Name the holder only when the caller could see it anyway
            # (their own agent, or an admin) — the module invariant is that
            # a foreign agent's existence/slug is never leaked, and the slug
            # doubles as the public /responses address.
            if holder.get("owner_user_id") == user["id"] or admin_reach(user["id"]):
                who = f"agent '{holder.get('slug') or holder['id']}'"
            else:
                who = "another user's agent"
            raise _err(
                409,
                "slack_channel_taken",
                f"slack channel '{item_id}' is already bound to {who} — unbind it there first (one agent per channel)",
            )

    # Audience-class pin (2026-08-30 sharepoint-acl-mirroring plan, Task 9;
    # spec §4.2, §7 step 6) — stored as ordinary `agent_scope` rows (see
    # `src.agent_scope_intersection.AUDIENCE_CLASS_PIN_ITEM_TYPE`), so they
    # have to be folded into the SAME `set_scope` call: it replaces the
    # whole row set for this agent, and unlike the plain scope `items`
    # above (this endpoint's own job is to set them wholesale), the pin
    # follows `ConfirmScopeBody.audience_classes`'s omitted-vs-empty
    # convention — `None` preserves whatever was already stored.
    from src.agent_scope_intersection import AUDIENCE_CLASS_PIN_ITEM_TYPE

    audience_class_out: dict[str, str] = {}
    if payload.audience_class is None:
        for row in agents_repo().get_scope(agent_id):
            if row.get("item_type") != AUDIENCE_CLASS_PIN_ITEM_TYPE:
                continue
            item_id = row.get("item_id") or ""
            collection_id, sep, class_name = item_id.partition(":")
            if sep and collection_id and class_name:
                audience_class_out[collection_id] = class_name
    else:
        from src.audience_classes import audience_class_map

        class_map = audience_class_map()
        for collection_id, class_name in payload.audience_class.items():
            classes = class_map.get(collection_id)
            if not classes:
                raise _err(
                    400,
                    "invalid_audience_class_collection",
                    f"'{collection_id}' is not a tiered SharePoint-mirrored collection",
                )
            if class_name not in {name for name, _ in classes}:
                raise _err(
                    400,
                    "invalid_audience_class_name",
                    f"'{class_name}' is not a configured audience class for collection '{collection_id}'",
                )
            audience_class_out[collection_id] = class_name

    items.extend(
        (AUDIENCE_CLASS_PIN_ITEM_TYPE, f"{collection_id}:{class_name}")
        for collection_id, class_name in audience_class_out.items()
    )

    agents_repo().set_scope(agent_id, items, granted_by=user["id"])
    _audit(user["id"], "agent.scope.set", agent_id, {"count": len(items)})
    return {
        "items": [{"item_type": t, "item_id": i} for t, i in items if t != AUDIENCE_CLASS_PIN_ITEM_TYPE],
        "audience_class": audience_class_out,
    }


@router.post("/{agent_id}/tokens")
async def create_agent_token(
    agent_id: str,
    payload: CreateAgentTokenRequest,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    row = _load_agent(agent_id, user, conn, require_owner=True)

    if not all(row.get(field) == "selected" for field in _SELECTED_MODE_FIELDS):
        raise _err(
            403,
            "agent_not_selected_mode",
            "agent PATs require all four scope modes (plugins/connections/tables/memory) "
            "to be 'selected' — never for 'all'-mode agents",
        )

    try:
        name = plain_name(payload.name)
    except HTTPException as refused:
        raise _err(refused.status_code, "invalid_name", str(refused.detail)) from None
    except NulCharacterRefused:
        raise _err(422, "invalid_name", NUL_REFUSAL["detail"]) from None
    if payload.expires_in_days is not None and payload.expires_in_days <= 0:
        raise _err(400, "invalid_expiry", "expires_in_days must be a positive integer")
    if payload.expires_in_days is not None and payload.expires_in_days > 3650:
        raise _err(400, "invalid_expiry", "expires_in_days must not exceed 3650 (10 years)")

    omit_exp = payload.expires_in_days is None
    expires_delta = timedelta(days=payload.expires_in_days) if payload.expires_in_days is not None else None
    expires_at = datetime.now(UTC) + expires_delta if expires_delta is not None else None

    # jti / prefix / hash mechanics mirror app/api/tokens.py::create_token
    # exactly. CRITICAL: the DB row's agent_id and the JWT's agent_id claim
    # must both be set to the SAME agent_id — kept in sync by construction
    # here (one `agent_id` local var feeds both `extra_claims` and
    # `repo.create`), not by two independently-derived values.
    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id=user["id"],
        email=user["email"],
        token_id=token_id,
        typ="agent_pat",
        expires_delta=expires_delta,
        omit_exp=omit_exp,
        extra_claims={"agent_id": agent_id},
    )
    prefix = token_id.replace("-", "")[:8]
    token_hash = hashlib.sha256(jwt_token.encode()).hexdigest()
    access_token_repo().create(
        id=token_id,
        user_id=user["id"],
        name=name,
        token_hash=token_hash,
        prefix=prefix,
        expires_at=expires_at,
        agent_id=agent_id,
    )
    _audit(user["id"], "agent.token.create", token_id, {"agent_id": agent_id, "name": name})

    return {
        "id": token_id,
        "name": name,
        "prefix": prefix,
        "agent_id": agent_id,
        "token": jwt_token,  # returned EXACTLY ONCE; never retrievable again
        "expires_at": str(expires_at) if expires_at else None,
        "created_at": str(datetime.now(UTC)),
    }


# ---------------------------------------------------------------------------
# Memory management — inspect/approve/archive/delete (agent-api V1c Task 5)
# ---------------------------------------------------------------------------

_MEMORY_ACTIONS = frozenset(
    {"approve", "archive", "revert", "undo", "edit", "restore", "suggest", "share", "unshare", "promote", "withdraw"}
)

_SUGGEST_REFUSALS = {
    "memory_not_pending": "Only a note waiting for your decision can be suggested for everyone",
    "organization_scope_unavailable": "Suggesting a fact for everyone is not turned on on this instance",
    "memory_rate_limited": "Too many suggestions in the last hour; try again later",
    "invalid_organization_note": "Only a fact you stated yourself, not one that replaces another note, can be suggested for everyone",
}


_SCOPE_MOVE_REFUSALS = {
    "memory_not_shareable": "Only an agent's notes can be shared with its callers; a note about you stays yours",
    "repository_derived_note": "A note from your knowledge repository stays with you; it cannot be shared",
    "private_source_note": "This note's source is private, or can't be confirmed as not private, so it stays with you",
    "repository_note_not_shared": "Only a note from a repository page labelled normal whose front matter says "
    "`federation_scope: org` can be suggested for everyone",
    "memory_not_active": "Only an active note can be suggested for everyone this way",
    "empty_content": "The statement to suggest cannot be empty",
    "statement_too_long": "The statement to suggest is too long",
    "memory_rate_limited": "Too many suggestions in the last hour; try again later",
    "promotion_pending": "This note was already suggested for everyone and is waiting for review",
    "promotion_settled": "The suggestion was already decided, so there is nothing to withdraw",
    "promotion_not_submitted": "This note has no suggestion waiting for review",
    "invalid_organization_note": _SUGGEST_REFUSALS["invalid_organization_note"],
}


def _scope_move_refused(actor: str, action: str, memory_id: str, agent_id: str, exc: ScopeMoveRefused) -> HTTPException:
    log_safe(
        user_id=actor,
        action=f"agent.memory.{action}",
        resource=f"agent:{memory_id}",
        params={"agent_id": agent_id},
        result=f"denied:{exc.code}",
    )
    return _err(exc.status, exc.code, _SCOPE_MOVE_REFUSALS[exc.code])


class MemoryActionRequest(BaseModel):
    action: str
    content: str | None = None


class MemoryCreateRequest(BaseModel):
    content: str


class MemoryPromotion(BaseModel):
    status: str
    target_kind: str | None = None
    mark: str | None = None


class MemoryPromotionDraft(BaseModel):
    statement: str | None = None
    reason: str | None = None


class MemoryPromotionDraftRequest(BaseModel):
    content: str | None = Field(
        default=None,
        max_length=2000,
        description="The owner's edited text of a waiting note; the draft is made from it instead of the stored note.",
    )


class MemoryOrganizationStatement(BaseModel):
    item_id: str
    statement: str


class MemoryRow(BaseModel):
    id: str
    agent_id: str
    content: str
    status: str
    source_session_id: str | None = None
    created_at: str | None = None
    activated_at: str | None = None
    archived_at: str | None = None
    origin: str | None = None
    reason: str | None = None
    replaces_id: str | None = None
    written_by_user_id: str | None = None
    shared_at: str | None = None
    client: str | None = None
    client_session_id: str | None = None
    added_automatically: bool = False
    flags: list[dict[str, Any]] = []
    in_budget: bool | None = None
    promotion: MemoryPromotion | None = None
    organization_statement: MemoryOrganizationStatement | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_in_budget(self, handler):
        data = handler(self)
        for key in ("in_budget", "promotion", "organization_statement"):
            if data.get(key) is None:
                data.pop(key, None)
        return data


class MemoryListResponse(BaseModel):
    data: list[MemoryRow]
    has_more: bool = False
    next_cursor: str | None = None
    can_suggest: bool | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_can_suggest(self, handler):
        data = handler(self)
        if data.get("can_suggest") is None:
            data.pop("can_suggest", None)
        return data


def _refuse_note_text(content: str) -> None:
    from app.api.agent_memory import current_memory_config, validate_note_content

    refusal = validate_note_content(content, current_memory_config())
    if refusal == "empty_content":
        raise _err(400, refusal, "The note text cannot be empty")
    if refusal == "memory_too_large":
        raise _err(413, refusal, "The note text is too long")


def _erase_agent_notebook(agent_id: str) -> None:
    try:
        memory_notes_repo().erase_agent(agent_id)
    except RequiresPostgresBackend:
        return


def _notebook_reader(agent: dict[str, Any], user: dict[str, Any]) -> MemoryReader:
    return notebook_reader(agent, str(user["id"]), governance=True)


def _in_budget_ids(agent: dict[str, Any], reader: MemoryReader) -> set:
    from app.chat.session_memory import within_share
    from src.corporate_memory.allocation import AGENT, PERSONAL

    active_rows = memory_notes_repo().list_active(reader=reader)
    owners = sorted({str(r["owner_user_id"]) for r in active_rows if r.get("owner_user_id")})
    active_rows = readable_agent_memories(reader_scopes(owners), active_rows)
    return {m["id"] for m in within_share(active_rows, PERSONAL if agent.get("is_default") else AGENT)}


def _promotion_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("memory_promotion"))


def _promotions(rows: list[dict[str, Any]], reader: MemoryReader) -> dict[str, Any]:
    from src.repositories import memory_item_links_repo

    return memory_item_links_repo().latest_for_items([str(r["id"]) for r in rows], reader=reader)


def _organization_statements(rows: list[dict[str, Any]], user: dict[str, Any]) -> dict[str, dict]:
    from src.corporate_memory.note_context import organization_statements_for

    return organization_statements_for(rows, user)


def _serialize_memory(
    row: dict[str, Any],
    in_budget_ids: set,
    promotions: dict[str, Any] | None = None,
    organization: dict[str, dict] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": row["id"],
        "agent_id": row["agent_id"],
        "content": row["content"],
        "status": row["status"],
        "source_session_id": row.get("source_session_id"),
        "created_at": str(row["created_at"]) if row.get("created_at") is not None else None,
        "activated_at": str(row["activated_at"]) if row.get("activated_at") is not None else None,
        "archived_at": str(row["archived_at"]) if row.get("archived_at") is not None else None,
        "origin": row.get("origin"),
        "reason": row.get("reason"),
        "replaces_id": row.get("replaces_id"),
        "written_by_user_id": row.get("written_by_user_id"),
        "shared_at": str(row["shared_at"]) if row.get("shared_at") is not None else None,
        "client": row.get("client"),
        "client_session_id": row.get("client_session_id"),
        "added_automatically": row.get("auto_applied_at") is not None,
        "flags": note_flags(row["content"]),
    }
    # Only meaningful for active rows — pending/archived memories never
    # materialize into a spawn regardless of budget, so the key is omitted
    # rather than misleadingly reporting `false`.
    if row["status"] == "active":
        out["in_budget"] = row["id"] in in_budget_ids
    if promotions is not None:
        from src.corporate_memory.promotion import promotion_state

        out["promotion"] = promotion_state(promotions, str(row["id"]))
    if organization and str(row["id"]) in organization:
        out["organization_statement"] = organization[str(row["id"])]
    return out


def _refresh_capture_notice(agent: dict[str, Any], note: dict[str, Any]) -> None:
    if not (note.get("captured_signal_id") or note.get("auto_applied_at")):
        return
    from app.services.memory_capture_notify import refresh_agent_capture_notice, refresh_memory_capture_notice

    if agent.get("is_default"):
        refresh_memory_capture_notice(str(agent["owner_user_id"]))
    else:
        refresh_agent_capture_notice(agent)


def _erase_agent_lessons(agent_id: str) -> None:
    from app.services.memory_capture_notify import resolve_agent_capture_notice
    from src.corporate_memory.agent_capture import erase_lessons_of_agent

    try:
        erase_lessons_of_agent(agent_id)
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("agent memory: captured lessons not erased for deleted agent %s", agent_id)
    resolve_agent_capture_notice(agent_id)


def _record_personal_decline(agent_id: str, note: dict) -> None:
    from src.corporate_memory.personal_capture import content_hash

    agent = agents_repo().get_by_id(agent_id)
    if not agent:
        return
    digest = content_hash(str(note.get("content") or ""))
    try:
        signals = memory_signals_repo()
        if agent.get("is_default"):
            signals.record_personal_decline(owner_user_id=str(agent["owner_user_id"]), content_hash=digest)
            signals.delete_personal_for_note(str(note.get("id") or ""))
        else:
            signals.record_agent_decline(agent_id=agent_id, content_hash=digest)
            signals.delete_agent_signal_for_note(str(note.get("id") or ""))
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("agent memory: personal decline not recorded for %s", agent_id)


def _load_agent_memory(agent: dict[str, Any], memory_id: str, reader: MemoryReader) -> dict[str, Any]:
    row = memory_notes_repo().get(memory_id, reader=reader)
    if row is None or row["agent_id"] != agent["id"]:
        raise _err(404, "memory_not_found", "Memory not found")
    return row


@router.get("/{agent_id}/memories", response_model=MemoryListResponse)
async def list_agent_memories(
    agent_id: str,
    status: str | None = None,
    user: dict = Depends(require_session_or_user_pat()),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    # Owner/admin only — UNLIKE get_agent, a READ-only grantee (C2.3, a
    # ResourceType.AGENT grant) does NOT pass here. The memory notebook is
    # the agent's PRIVATE notebook (CLAUDE.md: "owners inspect/approve/
    # archive/delete"); a share conveys run+read-the-agent, never read the
    # owner's private notes. allow_grantee=False 404s a grantee exactly like
    # the mutation routes below (existence-hiding); require_owner stays
    # False so admin god-mode can still inspect, same as get_agent.
    agent = _load_agent(agent_id, user, conn, require_owner=False, allow_grantee=False)
    viewing_as = is_view_as(user)
    if agent.get("is_default") and (viewing_as or str(agent["owner_user_id"]) != str(user["id"])):
        raise _err(404, "agent_not_found", "Agent not found")
    return owner_notebook(agent, user, status, viewing_as=viewing_as)


def owner_notebook(
    agent: dict[str, Any], user: dict[str, Any], status: str | None, *, viewing_as: bool = False
) -> dict[str, Any]:
    reader = MemoryReader.agent_shared(str(agent["id"])) if viewing_as else _notebook_reader(agent, user)
    rows = readable_agent_memories(
        [read_scope_for_request(user)], memory_notes_repo().list(reader=reader, status=status)
    )
    in_budget_ids = _in_budget_ids(agent, reader)
    curator = not viewing_as and str(agent["owner_user_id"]) == str(user["id"]) and _promotion_on()
    promotions = _promotions(rows, reader) if curator else None
    organization = _organization_statements(rows, user) if curator and agent.get("is_default") else None
    body: dict[str, Any] = {
        "data": [_serialize_memory(r, in_budget_ids, promotions, organization) for r in rows],
        "has_more": False,
        "next_cursor": None,
    }
    if curator:
        from src.corporate_memory.explicit_capture import organization_capture_available

        body["can_suggest"] = organization_capture_available()
    return body


@router.post("/{agent_id}/memories", status_code=201, response_model=MemoryRow)
async def create_agent_memory(
    agent_id: str,
    payload: MemoryCreateRequest,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Add a note to an agent's notebook as its owner. It is active at once."""
    agent = _load_agent(agent_id, user, conn, require_owner=True)
    return add_owner_note(agent, user, payload.content)


def add_owner_note(agent: dict[str, Any], user: dict[str, Any], content: str) -> dict[str, Any]:
    _refuse_note_text(content)
    memory_id = str(uuid.uuid4())
    reader = _notebook_reader(agent, user)
    memory_notes_repo().create(
        id=memory_id,
        scope=notebook_scope(agent, str(user["id"])),
        content=content,
        status="active",
        created_by=user["id"],
        reader=reader,
        origin="stated",
    )
    from src.sharepoint_access.dependencies import SubjectKind, record

    record(SubjectKind.AGENT_MEMORY, memory_id, [])
    _audit(user["id"], "agent.memory.create", memory_id, {"agent_id": str(agent["id"]), "content_length": len(content)})
    row = memory_notes_repo().get(memory_id, reader=reader)
    return _serialize_memory(row, _in_budget_ids(agent, reader))


@router.patch("/{agent_id}/memories/{memory_id}", response_model=MemoryRow)
async def update_agent_memory(
    agent_id: str,
    memory_id: str,
    payload: MemoryActionRequest,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    agent = _load_agent(agent_id, user, conn, require_owner=True)
    reader = _notebook_reader(agent, user)
    target = _load_agent_memory(agent, memory_id, reader)

    if payload.action not in _MEMORY_ACTIONS:
        raise _err(
            400,
            "invalid_action",
            f"action must be one of {sorted(_MEMORY_ACTIONS)}, got '{payload.action}'",
        )
    if target["status"] == "suggested":
        raise _err(409, "memory_suggested", "This note was suggested for everyone; it is no longer in your notebook")

    if payload.action == "promote":
        _require_promotion()
    if payload.content is not None and payload.action not in ("approve", "edit", "suggest", "promote"):
        raise _err(
            400, "content_not_allowed", "content can only be sent with the approve, edit, suggest or promote action"
        )
    if payload.action == "promote" and payload.content is None:
        raise _err(400, "content_required", "The promote action needs the statement to suggest")
    if payload.action == "edit" and payload.content is None:
        raise _err(400, "content_required", "The edit action needs the new text")
    if payload.action == "approve" and payload.content is not None and target["status"] != "pending":
        raise _err(409, "memory_not_pending", "Only a pending note can be approved with edited text")
    if payload.action == "edit" and target["status"] != "active":
        raise _err(409, "memory_not_active", "Only an active note can be edited")
    if payload.action == "restore" and target["status"] != "archived":
        raise _err(409, "memory_not_archived", "Only a removed note can be restored")
    if payload.content is not None and payload.action != "promote":
        _refuse_note_text(payload.content)

    if payload.action == "approve" and agent.get("is_default"):
        from app.chat.user_memory import personal_mode

        if personal_mode(str(agent["owner_user_id"])) == "off":
            raise _err(403, "memory_writes_disabled", "Memory about you is turned off")
    if payload.action == "revert" and target["status"] != "active":
        raise _err(409, "memory_not_active", "Only an active note can be returned to a proposal")
    if payload.action == "undo" and target["status"] != "active":
        raise _err(409, "memory_not_active", "Only an active note can be undone")

    repo = memory_notes_repo()
    audit_params: dict[str, Any] = {"agent_id": agent_id}
    if payload.action == "revert":
        repo.revert(memory_id, reader=reader)
        if target.get("replaces_id"):
            audit_params["replaces_id"] = target["replaces_id"]
    elif payload.action == "undo":
        if not repo.undo(memory_id, reader=reader):
            raise _err(409, "memory_not_active", "Only an active note can be undone")
        if target.get("replaces_id"):
            audit_params["replaces_id"] = target["replaces_id"]
    elif payload.action == "approve":
        repo.approve(memory_id, reader=reader, content=payload.content)
        if payload.content is not None:
            audit_params["edited"] = True
            audit_params["content_length"] = len(payload.content)
        if target.get("replaces_id"):
            audit_params["replaces_id"] = target["replaces_id"]
    elif payload.action == "edit":
        if not repo.update_content(memory_id, payload.content, reader=reader):
            raise _err(409, "memory_not_active", "Only an active note can be edited")
        audit_params["content_length"] = len(payload.content)
    elif payload.action == "restore":
        if not repo.restore(memory_id, reader=reader):
            raise _err(409, "memory_superseded", "A newer note replaced this one; edit that note instead")
    elif payload.action in ("share", "unshare"):
        try:
            move(memory_id, "share" if payload.action == "share" else "unshare", reader=reader)
        except ScopeMoveRefused as exc:
            raise _scope_move_refused(user["id"], payload.action, memory_id, agent_id, exc) from exc
    elif payload.action == "promote":
        from app.api.agent_memory import current_memory_config

        try:
            promoted = scope_promote(
                memory_id,
                str(payload.content),
                actor_user_id=str(user["id"]),
                writes_per_hour=current_memory_config().agent_memory_writes_per_hour,
                reader=reader,
            )
        except ScopeMoveRefused as exc:
            raise _scope_move_refused(user["id"], payload.action, memory_id, agent_id, exc) from exc
        audit_params["statement_length"] = promoted["statement_length"] if promoted else 0
    elif payload.action == "withdraw":
        try:
            scope_withdraw(memory_id, reader=reader)
        except ScopeMoveRefused as exc:
            raise _scope_move_refused(user["id"], payload.action, memory_id, agent_id, exc) from exc
    elif payload.action == "suggest":
        from app.api.agent_memory import current_memory_config

        try:
            signal = suggest_memory_note(
                note=target, user_id=user["id"], content=payload.content, cfg=current_memory_config()
            )
        except SuggestRefused as exc:
            if exc.code in _SCOPE_MOVE_REFUSALS:
                raise _scope_move_refused(
                    user["id"], payload.action, memory_id, agent_id, ScopeMoveRefused(exc.status_code, exc.code)
                ) from exc
            raise _err(exc.status_code, exc.code, _SUGGEST_REFUSALS[exc.code]) from exc
        audit_params["signal_id"] = signal["id"]
        if payload.content is not None:
            audit_params["edited"] = True
            audit_params["content_length"] = len(payload.content)
    else:
        repo.archive(memory_id, reader=reader)
        _record_personal_decline(agent_id, target)
    _audit(user["id"], f"agent.memory.{payload.action}", memory_id, audit_params)
    _refresh_capture_notice(agent, target)
    if payload.action == "approve" and target["status"] == "pending":
        product_events.record(
            "agent.proposal_decided",
            actor=user,
            object_id=agent_id,
            agent_slug=agent.get("slug"),
            source_ref=("agent_memory", memory_id),
            attrs={"decision": "approve", "kind": "memory"},
        )

    updated = repo.get(memory_id, reader=reader)
    assert updated is not None
    promotions = _promotions([updated], reader) if _promotion_on() else None
    return _serialize_memory(updated, _in_budget_ids(agent, reader), promotions)


def _require_promotion() -> None:
    from src.corporate_memory.explicit_capture import organization_capture_available

    if not _promotion_on():
        raise _err(404, "promotion_unavailable", "Suggesting a note for everyone is not turned on on this instance")
    if not organization_capture_available():
        raise _err(
            501, "organization_scope_unavailable", "Suggesting a fact for everyone is not turned on on this instance"
        )


@router.post("/{agent_id}/memories/{memory_id}/promotion-draft", response_model=MemoryPromotionDraft)
def draft_agent_memory_promotion(
    agent_id: str,
    memory_id: str,
    body: MemoryPromotionDraftRequest | None = None,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Draft a generalised statement from an active or waiting note for its owner to edit and suggest for everyone.

    `statement` is empty, with a `reason`, when the model gives no usable draft; the note's own text is never
    offered in its place. Needs an interactive sign-in and the `memory_promotion` switch.
    """
    from src.corporate_memory.promotion import check_draftable, draft_statement
    from src.corporate_memory.scope_moves import ORGANISATION_REVIEW, refuse_leaving

    _require_promotion()
    agent = _load_agent(agent_id, user, conn, require_owner=True)
    reader = _notebook_reader(agent, user)
    target = _load_agent_memory(agent, memory_id, reader)
    try:
        check_draftable(target, str(user["id"]))
        refuse_leaving(target, ORGANISATION_REVIEW)
    except ScopeMoveRefused as exc:
        raise _scope_move_refused(user["id"], "promotion_draft", memory_id, agent_id, exc) from exc
    edited = (body.content or "").strip() if body is not None else ""
    draft = draft_statement(edited or str(target["content"]), note_id=memory_id)
    _audit(
        user["id"],
        "agent.memory.promotion_draft",
        memory_id,
        {"agent_id": agent_id, "drafted": draft.statement is not None, "reason": draft.reason, "edited": bool(edited)},
    )
    return {"statement": draft.statement, "reason": draft.reason}


@router.delete("/{agent_id}/memories/{memory_id}", status_code=204)
async def delete_agent_memory(
    agent_id: str,
    memory_id: str,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    agent = _load_agent(agent_id, user, conn, require_owner=True)
    reader = _notebook_reader(agent, user)
    note = _load_agent_memory(agent, memory_id, reader)

    _record_personal_decline(agent_id, note)
    memory_notes_repo().erase(memory_id, reader=reader)
    _audit(user["id"], "agent.memory.delete", memory_id, {"agent_id": agent_id})
    _refresh_capture_notice(agent, note)
    if note["status"] == "pending":
        product_events.record(
            "agent.proposal_decided",
            actor=user,
            object_id=agent_id,
            agent_slug=agent.get("slug"),
            source_ref=("agent_memory", memory_id),
            attrs={"decision": "reject", "kind": "memory"},
        )
