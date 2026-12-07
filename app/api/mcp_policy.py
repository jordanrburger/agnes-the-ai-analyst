"""Policy Engine for Universal MCP passthrough calls (RFC #461 §3).

Three independent gates, each driven by a column on ``tool_registry``:

* ``mutating`` (BOOLEAN) — when true, the tool is invokable by admins and
  by callers whose groups hold a ``tool_grants`` row with
  ``allow_mutating=TRUE`` for it (v121 — the "separate ``mutating_grant``
  row" the POC reserved). Read-only-by-default stands: a plain grant does
  not open a mutating tool; the per-tool opt-in is an explicit admin act.
  An ``AgentPrincipal`` rides its owner's groups with ``is_admin`` forced
  False, so an agent reaches exactly the mutating tools its owner's groups
  were opted into — still narrowed by its connection scope below.

* ``pii_fields`` (JSON list[str]) — recursive-redact every value whose
  *key* matches an entry in the list. Applied to both ``text`` (when
  the upstream returned JSON content) and ``data`` (the parsed dict).
  Replacement token is the string ``"[REDACTED]"`` — picked so it
  survives JSON round-trip and is grep-able in audit logs.

* ``rate_limit_pm`` (INT, per-minute, per-user, per-tool) — in-memory
  token bucket keyed on ``(tool_id, user_id)``. Cleared on app restart
  (the cowork pattern: rate-limit per session, not per ever). When the
  count of timestamps within the last 60s reaches the cap, ``check``
  returns the seconds-until-next-slot for the caller's 429 Retry-After.

Each helper is independent and pure-ish (rate-limit uses a module-level
dict guarded by a lock). The invoke endpoint wires them in order:
mutating → rate-limit → forward → redact response.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple
from urllib.parse import urlsplit

from app.instance_config import get_public_url

if TYPE_CHECKING:
    from src.net.mcp_source_url import UrlVerdict

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Mutating gate
# ---------------------------------------------------------------------------


class MutatingNotAllowed(Exception):
    """Raised by ``check_mutating`` when a caller without mutating authority
    (admin, or a group grant with ``allow_mutating=TRUE``) invokes a
    mutating tool."""


def check_mutating(
    tool: Dict[str, Any],
    *,
    is_admin: bool,
    group_ids: Optional[List[str]] = None,
) -> None:
    """Raise ``MutatingNotAllowed`` unless the caller may run a mutating tool.

    No-op for tools whose registry row has ``mutating=False`` (the read-only
    default), for admin callers (curation + testing flow), and — since v121 —
    for callers whose ``group_ids`` hold a ``tool_grants`` row with
    ``allow_mutating=TRUE`` for this tool. ``group_ids`` are the caller's
    resolved groups (an ``AgentPrincipal``'s OWNER groups — the owner's
    grants are the agent's ceiling); ``None``/empty fails closed to the
    pre-v121 admin-or-bust behavior.
    """
    if not bool(tool.get("mutating", False)):
        return
    if is_admin:
        return
    if group_ids and _mutating_granted_to_groups(str(tool.get("tool_id")), list(group_ids)):
        return
    raise MutatingNotAllowed(
        f"tool {tool.get('tool_id')!r} is marked mutating; it requires an admin caller "
        f"or a group grant with allow_mutating=TRUE"
    )


def _granted_to_groups(tool_id: Any, group_ids: List[str]) -> bool:
    from src import request_memo
    from src.repositories import tool_registry_repo

    if not group_ids:
        return False
    if not request_memo.active():
        from src import refresh_auth_cache

        tools = tool_registry_repo()
        return refresh_auth_cache.refresh_cached(
            ("tool_registry.is_granted_to_groups", tool_id, frozenset(group_ids)),
            lambda: tools.is_granted_to_groups(tool_id, group_ids),
            on=tools,
        )
    ordered = sorted(group_ids)
    granted = request_memo.memoized(
        ("granted_tool_ids", tuple(ordered)), lambda: tool_registry_repo().granted_tool_ids_for_groups(ordered)
    )
    return tool_id in granted


def _mutating_granted_to_groups(tool_id: str, group_ids: List[str]) -> bool:
    from src import request_memo
    from src.repositories import tool_registry_repo

    if not request_memo.active():
        return tool_registry_repo().is_mutating_granted_to_groups(tool_id, group_ids)
    ordered = sorted(group_ids)
    granted = request_memo.memoized(
        ("mutating_granted_tool_ids", tuple(ordered)),
        lambda: tool_registry_repo().mutating_granted_tool_ids_for_groups(ordered),
    )
    return tool_id in granted


# ---------------------------------------------------------------------------
# Grant gate + combined authorization
# ---------------------------------------------------------------------------


class GrantDenied(Exception):
    """Raised when the caller's groups have no ``tool_grants`` row for a tool."""


class ConnectionNotInScope(GrantDenied):
    """Raised when an agent whose ``connections_mode='selected'`` reaches a
    tool belonging to an MCP source outside its ``connection`` scope.

    Subclasses ``GrantDenied`` so every existing handler (REST → 403, MCP
    transports → tool error) maps it correctly without a new except-arm; the
    distinct type + message keep the *reason* diagnosable.
    """


class SourceNotGranted(GrantDenied):
    """Raised when the caller's groups hold no ``ResourceType.MCP_SOURCE``
    grant for the tool's source (TCRD-236), and the source is not exempt
    under the backward-compat default (see
    :func:`visible_mcp_source_ids`).

    Subclasses ``GrantDenied`` for the same reason ``ConnectionNotInScope``
    does — every existing handler already maps that exception to the right
    transport error with no new except-arm.
    """


@dataclass(frozen=True)
class CallerAuthority:
    """Who a passthrough call runs as, normalized across caller shapes.

    ``enforce_passthrough_access`` and ``_visible_passthrough_tools`` both
    accept a bare user id (transports), a user dict (REST), or a restricted
    ``Principal`` (agent-session token). This collapses all three
    into the three facts the gates need, so the listing and the call seam can
    never disagree about who the caller is.
    """

    #: Whose group memberships authorize the call. For an ``AgentPrincipal``
    #: this is the OWNER — an agent's authority is a restriction of its
    #: owner's, so the owner's ``tool_grants`` are the ceiling.
    user_id: Optional[str]
    #: NEVER true for a restricted principal, even when the resolved
    #: ``user_id`` belongs to an admin: an admin-owned agent must not inherit
    #: the tool-grant / mutating short-circuit.
    is_admin: bool = False
    #: Set only for an ``AgentPrincipal`` — triggers the connection-scope gate.
    agent_id: Optional[str] = None
    #: True for any ``Principal``; a restricted caller with no resolvable
    #: ``user_id`` (co-session: several owners, none authoritative) fails
    #: closed everywhere.
    restricted: bool = False
    driven_by_non_owner: bool = False
    driver_user_id: Optional[str] = None
    sign_in_modes: Optional[Tuple[Tuple[str, str], ...]] = ()
    action_mode: bool = False
    session_id: Optional[str] = None
    channel_answer: bool = False
    read_via: Optional[str] = None
    rate_limit_as: Optional[str] = None

    @property
    def rate_limit_user_id(self) -> Optional[str]:
        if self.rate_limit_as:
            return self.rate_limit_as
        if self.driven_by_non_owner and self.driver_user_id:
            return self.driver_user_id
        return self.user_id

    def sign_in_mode(self, source_id: Optional[str]) -> str:
        from src.repositories.agent_connection_sign_ins_pg import EACH_PERSON, OWNER_ONLY

        if self.sign_in_modes is None:
            return OWNER_ONLY
        return dict(self.sign_in_modes).get(source_id or "", EACH_PERSON)


def caller_authority(caller: Any) -> CallerAuthority:
    """Normalize a caller (user id / user dict / ``Principal`` / ``None``)
    into a :class:`CallerAuthority`. See that class for the semantics."""
    from app.auth.access import is_user_admin
    from app.auth.scoring_identity import SCORING_VIA, runner_user_id
    from app.auth.session_principal import AgentPrincipal, PRINCIPAL_TYPES
    from src.source_access.principal import read_actor

    if caller is None:
        return CallerAuthority(user_id=None)
    if isinstance(caller, CallerAuthority):
        # Already normalized (see :func:`agent_call_authority`) — pass through
        # unchanged so a restriction built by the call site is never re-widened.
        return caller
    if isinstance(caller, PRINCIPAL_TYPES):
        if isinstance(caller, AgentPrincipal):
            return agent_principal_authority(
                caller.agent_id,
                caller.owner_user_id,
                caller.caller_user_id,
                action_mode=caller.action_mode,
                session_id=caller.session_id if caller.action_mode else None,
                channel_answer=caller.channel_answer,
            )
        return CallerAuthority(user_id=None, restricted=True)
    user_id = caller.get("id") if isinstance(caller, dict) else caller
    user_id = str(user_id) if user_id else None
    actor = read_actor(caller)
    read_via = actor.via if actor is not None else None
    if read_via == SCORING_VIA:
        runner = runner_user_id()
        if runner is None:
            return CallerAuthority(user_id=None, restricted=True, read_via=read_via)
        return CallerAuthority(user_id=user_id, is_admin=False, read_via=read_via, rate_limit_as=runner)
    return CallerAuthority(user_id=user_id, is_admin=bool(user_id) and is_user_admin(user_id), read_via=read_via)


def agent_principal_authority(
    agent_id: Optional[str],
    owner_user_id: Optional[str],
    caller_user_id: Optional[str],
    *,
    action_mode: bool = False,
    session_id: Optional[str] = None,
    channel_answer: bool = False,
) -> CallerAuthority:
    driven_by_non_owner = not caller_user_id or caller_user_id != owner_user_id
    return CallerAuthority(
        user_id=owner_user_id or None,
        is_admin=False,
        agent_id=agent_id,
        restricted=True,
        driven_by_non_owner=driven_by_non_owner,
        driver_user_id=caller_user_id or None,
        sign_in_modes=_frozen_modes(agent_sign_in_modes(agent_id)) if driven_by_non_owner else (),
        action_mode=action_mode,
        session_id=session_id,
        channel_answer=channel_answer,
    )


def agent_sign_in_modes(agent_id: Optional[str]) -> Optional[dict[str, str]]:
    if not agent_id:
        return {}
    from src.repositories import RequiresPostgresBackend, agent_connection_sign_ins_repo

    from src.request_memo import memoized

    try:
        return memoized(
            ("sign_in_modes", str(agent_id)), lambda: agent_connection_sign_ins_repo().modes_for_agent(str(agent_id))
        )
    except RequiresPostgresBackend:
        return {}
    except Exception:
        logger.warning(
            "agent_sign_in_modes: agent %s lookup failed; keeping its sign-ins to the owner", agent_id, exc_info=True
        )
        return None


def _frozen_modes(modes: Optional[dict[str, str]]) -> Optional[Tuple[Tuple[str, str], ...]]:
    return None if modes is None else tuple(sorted(modes.items()))


def agent_call_authority(caller: Any, agent_id: Optional[str]) -> CallerAuthority:
    """The authority a passthrough call runs under once ``agent_id`` — the
    agent the call is made FOR (:func:`credential_agent_id`) — is known.

    With no agent this is plain :func:`caller_authority`. With one, the call
    runs as a restricted principal on the owner's groups with ``is_admin``
    forced false — the same shape an ``AgentPrincipal`` resolves to — even
    when ``caller`` is the owner's bare id or user dict (a passthrough agent's plain owner JWT carrying a
    ``chat_session_id`` claim). Without this an admin-owned agent took the
    admin short-circuit on tool grants, source visibility and the mutating
    gate, i.e. inherited its owner's admin authority. Every passthrough
    listing and call seam builds its authority here, so discovery and
    authorization agree.

    The one agent that stays on the owner's own authority is the owner's
    DEFAULT agent (``is_default``): every web chat session is attributed to
    it (``app/api/chat._default_agent_id``, "behavior otherwise unchanged"),
    so it is the owner's own interactive chat, not a separate identity. A
    lookup failure fails closed — restricted.
    """
    base = caller_authority(caller)
    if not agent_id or base.restricted or not base.user_id:
        return base
    try:
        from src.repositories import agents_repo

        agent = agents_repo().get_by_id(str(agent_id), include_managed=True)
        if agent and agent.get("is_default") and str(agent.get("owner_user_id")) == base.user_id:
            return base
    except Exception:
        logger.warning("agent_call_authority: agent %s lookup failed; gating as restricted", agent_id, exc_info=True)
    return CallerAuthority(
        user_id=base.user_id,
        is_admin=False,
        agent_id=str(agent_id),
        restricted=True,
        read_via=base.read_via,
        rate_limit_as=base.rate_limit_as,
    )


class AgentIdentityUnavailable(Exception):
    """A forward carries an agent's session (``chat_session_id``) but the
    agent behind it could not be resolved. Raised instead of returning
    ``None``: ``None`` means "no agent", which would gate the call as the
    owner — their full grants and admin short-circuit — for a caller that is
    in fact an agent."""


def credential_agent_id(caller: Any, *, chat_session_id: Optional[str] = None) -> Optional[str]:
    """The agent whose OWN credentials (``agent_credentials``) a forward made
    by ``caller`` should use, or ``None`` — the one helper every forward path
    (REST passthrough, the Streamable MCP transport)
    resolves through, so they cannot disagree about whose credential rides.

    Two shapes reach a forward on an agent's behalf:

    - an ``AgentPrincipal`` (a scope-limited agent's live session token): its
      ``agent_id``;
    - a plain owner JWT carrying a ``chat_session_id`` claim — what the broker
      (``app.api.broker._mint_identity_jwt``) mints for
      a PASSTHROUGH agent (all four modes ``'all'``, session user == owner),
      whose authority equals its owner's and so needs no restricted
      principal. The agent is the session's ``chat_sessions.agent_id``, and
      only when that agent is live and ``caller`` is its owner — the claim is
      server-minted, and the owner check keeps a session of someone else's
      agent from lending that agent's credential.

    A session with no agent or a
    deleted agent → ``None``: the forward then uses the pre-existing
    credential chain, unchanged. A lookup that FAILS raises
    :class:`AgentIdentityUnavailable` — fail closed, since the session may
    well be an agent's and ``None`` would restore the owner's authority.
    """
    from app.auth.session_principal import AgentPrincipal, PRINCIPAL_TYPES

    if caller is None:
        return None
    if isinstance(caller, AgentPrincipal):
        return caller.agent_id or None
    if isinstance(caller, PRINCIPAL_TYPES):
        return None
    user_id = caller.get("id") if isinstance(caller, dict) else caller
    if not user_id or not chat_session_id:
        return None
    try:
        from src.repositories import agents_repo, chat_session_repo

        session = chat_session_repo().get_session(chat_session_id)
        if session is None:
            return None
        from src.agent_action_policy import is_action_mode_session

        if is_action_mode_session(session):
            raise AgentIdentityUnavailable(chat_session_id)
        agent_id = getattr(session, "agent_id", None)
        if not agent_id:
            return None
        agent = agents_repo().get_by_id(agent_id, include_managed=True)
        if not agent or agent.get("deleted_at") is not None:
            return None
        if str(agent.get("owner_user_id")) != str(user_id):
            return None
        return str(agent_id)
    except Exception as exc:
        logger.warning(
            "credential_agent_id: session %s lookup failed — refusing the call", chat_session_id, exc_info=True
        )
        raise AgentIdentityUnavailable(chat_session_id) from exc


def connection_scope_ids(authority: CallerAuthority) -> Optional[frozenset]:
    """The MCP source ids this caller may reach, or ``None`` for no filter.

    ``None`` for every non-agent caller and for an agent that leaves
    ``connections_mode='all'``; otherwise the agent's declared ``connection``
    scope (possibly empty). One helper for both the listing and the call seam
    so discovery and authorization cannot drift.
    """
    if not authority.agent_id:
        return None
    from src.agent_scope_intersection import agent_scope_filter

    return agent_scope_filter(authority.agent_id, "connections_mode", "connection")


def _mcp_source_ids_without_any_grant(source_ids: Iterable[str]) -> set:
    """Among ``source_ids``, those holding NO ``mcp_source`` grant row for
    ANY group — i.e. a source nobody has ever narrowed. Treated as
    visible-to-everyone (see :func:`visible_mcp_source_ids`), which is what
    keeps every already-registered source working the moment ``ResourceType.
    MCP_SOURCE`` ships even where the boot/registration-time grandfather
    seed (``src/mcp_source_grants.py``) has not yet run for it.
    """
    ids = set(source_ids)
    if not ids:
        return set()
    from src import refresh_auth_cache
    from src.repositories import resource_grants_repo
    from src.request_memo import memoized

    from app.resource_types import ResourceType

    grants = resource_grants_repo()
    granted_anywhere = memoized(
        ("mcp_source_ids_with_any_grant",),
        lambda: refresh_auth_cache.refresh_cached(
            ("resource_grants.mcp_source_ids_with_any_grant",),
            lambda: {g["resource_id"] for g in grants.list_all(resource_type=ResourceType.MCP_SOURCE.value)},
            on=grants,
        ),
    )
    return ids - granted_anywhere


def visible_mcp_source_ids(user_id: Optional[str], source_ids: Iterable[str]) -> frozenset:
    """Subset of ``source_ids`` visible to ``user_id`` under the
    ``ResourceType.MCP_SOURCE`` gate (TCRD-236): explicitly granted to one
    of the caller's groups, OR ungated (the source holds no ``mcp_source``
    grant row at all — the backward-compat default; see
    :func:`_mcp_source_ids_without_any_grant`).

    Never short-circuits for admin — that bypass is the CALLER's job (every
    caller here already branches on ``authority.is_admin`` before reaching
    this), matching every other non-short-circuiting grant primitive in
    ``app.auth.access``.
    """
    ids = set(source_ids)
    if not ids or not user_id:
        return frozenset()
    from app.auth.access import _allowed_ids_for_user
    from app.resource_types import ResourceType

    from src.wallet.access_classify import purchased_source_ids

    granted = _allowed_ids_for_user(user_id, ResourceType.MCP_SOURCE.value)
    ungated = _mcp_source_ids_without_any_grant(ids)
    return frozenset((granted | ungated) & ids) - purchased_source_ids()


def refuse_purchased_access_source(source_id: str | None, *, user_id: str | None, surface: str) -> None:
    from fastapi import HTTPException

    from src.audit_helpers import log_safe
    from src.wallet.access_classify import is_purchased_source

    if is_purchased_source(source_id):
        log_safe(
            user_id=user_id,
            action="wallet.access.generic_mutation_refused",
            resource=f"mcp_source:{source_id}",
            params={"surface": surface},
        )
        raise HTTPException(
            status_code=409,
            detail={
                "error": "purchased_access_managed",
                "message": "This MCP source belongs to a Purchased Access and is managed through the wallet.",
            },
        )


def mcp_source_is_visible_to(user_id: Optional[str], source_id: Optional[str]) -> bool:
    """Single-source convenience wrapper around :func:`visible_mcp_source_ids`
    for the call seam (``enforce_passthrough_access``)."""
    if not user_id or not source_id:
        return False
    from src.request_memo import memoized

    return memoized(
        ("mcp_source_visible", user_id, source_id),
        lambda: source_id in visible_mcp_source_ids(user_id, [source_id]),
    )


def enforce_passthrough_access(
    tool: Dict[str, Any],
    caller: Any,
    before_rate_limit: Optional[Callable[[], None]] = None,
    *,
    consume_rate_limit: bool = True,
) -> None:
    """Full authorization gate for a single passthrough invocation.

    The one gate stack shared by the REST endpoint
    (``app/api/mcp_passthrough.invoke_passthrough_tool``) and the SSE /
    Streamable-HTTP transport closures (``app/api/mcp/tools_generator``), so the
    interactive-forward paths can't drift apart. Runs, in order:

    1. **grant** — admin short-circuits; otherwise the caller must be in a group
       listed in ``tool_grants`` for this tool (``GrantDenied`` on miss);
    2. **source** — the tool's MCP source must be visible to the caller under
       ``ResourceType.MCP_SOURCE`` (TCRD-236): granted to one of the caller's
       groups, or ungated (no ``mcp_source`` grant exists for it at all — the
       backward-compat default; see :func:`visible_mcp_source_ids`)
       (``SourceNotGranted``, a ``GrantDenied`` subclass — same "discovery
       must not outrun authorization" reasoning as the connection-scope gate
       below: hiding a source from the listing is not enough on its own);
    3. **mutating** — a ``mutating`` tool needs an admin caller or a caller
       group whose grant carries ``allow_mutating=TRUE``
       (``MutatingNotAllowed``);
    4. **connection scope** — an agent whose ``connections_mode='selected'``
       may only reach tools on an MCP source it declared
       (``ConnectionNotInScope``). This is the *call* seam of the same filter
       the listing applies: hiding a tool from ``tools/list`` is discovery,
       not authorization, so an agent that names an unlisted tool directly is
       refused here;
    5. **rate limit** — per-(tool, user) token bucket (``RateLimited``).

    ``caller`` is a bare user id (transports), a user dict (REST), a restricted
    ``Principal``, or ``None`` when the transport could not resolve an identity
    from the request (absent / invalid token). ``None`` — and a principal
    with no single owner — is treated as a non-admin caller
    with no groups, so the grant check **fails closed**; an unauthenticated
    forward is never allowed. An ``AgentPrincipal`` resolves to its owner's
    groups with ``is_admin`` forced false, so an admin-owned agent gets the
    owner's grants and nothing more.

    Callers map the typed exceptions onto their transport's error surface (REST:
    403/429 HTTP; MCP transports: a tool error). Backend-aware: resolves RBAC
    through the repo factory (``tool_registry_repo``) + ``app.auth.access`` so it
    reads the active state backend (DuckDB or Postgres).
    """
    authority = caller_authority(caller)
    _enforce_access_gates(tool, authority)
    if not consume_rate_limit:
        return
    if before_rate_limit is not None:
        before_rate_limit()
    check_rate_limit(tool.get("tool_id"), authority.rate_limit_user_id or "", tool.get("rate_limit_pm"))


def _enforce_access_gates(tool: Dict[str, Any], authority: CallerAuthority, *, include_mutating: bool = True) -> None:
    try:
        _run_access_gates(tool, authority, include_mutating=include_mutating)
    except (GrantDenied, MutatingNotAllowed) as exc:
        if not getattr(exc, "step_recorded", False):
            note_denial(authority, tool, type(exc).__name__)
        raise


def _run_access_gates(tool: Dict[str, Any], authority: CallerAuthority, *, include_mutating: bool = True) -> None:
    from app.auth.access import tool_grant_group_ids

    tool_id = tool.get("tool_id")
    if authority.channel_answer:
        from src.source_access.channel_reach import everyone_tool_ids

        from src.repositories import mcp_sources_repo
        from src.source_access.channel_reach import CHANNEL_DATA_HINT

        if tool_id not in everyone_tool_ids():
            raise GrantDenied(f"tool {tool_id!r} is limited to certain people and is not available in a channel")
        if uses_personal_login(mcp_sources_repo().get(tool.get("source_id")) or {}):
            raise GrantDenied(CHANNEL_DATA_HINT)
    group_ids: List[str] = []
    if not authority.is_admin:
        group_ids = list(tool_grant_group_ids(authority.user_id)) if authority.user_id else []
        if not _granted_to_groups(tool_id, group_ids):
            raise GrantDenied(f"no grant on tool {tool_id!r} for your groups")
        if not mcp_source_is_visible_to(authority.user_id, tool.get("source_id")):
            raise SourceNotGranted(
                f"no grant on source {tool.get('source_id')!r} for your groups",
            )
    else:
        from src.wallet.access_classify import is_purchased_source

        if is_purchased_source(tool.get("source_id")):
            raise SourceNotGranted(f"source {tool.get('source_id')!r} is a Purchased Access")
    if _is_scoring(authority) and not _attested_read_only(tool):
        raise MutatingNotAllowed(f"tool {tool_id!r} is not marked read-only, so a Brain Score attempt cannot call it")
    if include_mutating:
        check_mutating(tool, is_admin=authority.is_admin, group_ids=group_ids)
    allowed_sources = connection_scope_ids(authority)
    if allowed_sources is not None and tool.get("source_id") not in allowed_sources:
        raise ConnectionNotInScope(
            f"tool {tool_id!r} belongs to a connection outside this agent's scope",
        )
    enforce_agent_tool_policy(tool, authority)


class ToolNotInActionPolicy(GrantDenied):
    pass


class ActionArgumentRefused(GrantDenied):
    pass


class ActionPolicyUnavailable(GrantDenied):
    def __init__(self) -> None:
        super().__init__("Could not check this agent's action policy right now. Try again in a moment.")


class ScoringPersonalSignInRefused(GrantDenied):
    def __init__(self) -> None:
        from src.source_access.session_origin import BRAIN_SCORE_HINT

        super().__init__(BRAIN_SCORE_HINT)


class ReaderSignInRequired(GrantDenied):
    def __init__(self, source_label: str):
        super().__init__(f"{source_label} does not sign in with each person's own account, so an action cannot use it.")


def agent_tool_policy(agent_id: Optional[str]) -> Optional[dict[str, dict[str, Any]]]:
    if not agent_id:
        return None
    from src.repositories import RequiresPostgresBackend, agent_action_policy_repo

    from src.request_memo import memoized

    try:
        policy = memoized(
            ("action_policy", str(agent_id)), lambda: agent_action_policy_repo().policy_for_agent(str(agent_id))
        )
    except RequiresPostgresBackend:
        return None
    except Exception as exc:
        logger.warning("agent_tool_policy: agent %s lookup failed; refusing", agent_id, exc_info=True)
        raise ActionPolicyUnavailable() from exc
    return policy or None


def authority_policy(
    authority: "CallerAuthority", fresh: bool = False
) -> tuple[Optional[dict[str, dict[str, Any]]], Any]:
    if authority.action_mode and authority.session_id:
        from src.workflows.agent_claims import StepClaimRevoked, step_policy

        try:
            found = step_policy(authority.session_id, fresh=fresh)
        except StepClaimRevoked as exc:
            note_denial(authority, {}, exc.code)
            raise ToolNotInActionPolicy(f"this workflow step can no longer use tools ({exc.code})") from exc
        except Exception as exc:
            raise ActionPolicyUnavailable() from exc
        if found is not None:
            return found
    return agent_tool_policy(authority.agent_id), None


_record_denials: ContextVar[bool] = ContextVar("record_step_denials", default=True)


@contextmanager
def discovery_only() -> Iterator[None]:
    token = _record_denials.set(False)
    try:
        yield
    finally:
        _record_denials.reset(token)


def note_denial(authority: CallerAuthority, tool: Dict[str, Any], code: str) -> None:
    if _record_denials.get() and authority.action_mode and authority.session_id:
        from src.workflows.agent_claims import note_step_refusal

        note_step_refusal(authority.session_id, code, str(tool.get("tool_id") or "") or None)


def _refused(authority: CallerAuthority, tool: Dict[str, Any], code: str, exc: GrantDenied) -> GrantDenied:
    note_denial(authority, tool, code)
    exc.step_recorded = True  # type: ignore[attr-defined]
    return exc


def _refuse_step_write(tool: Dict[str, Any], step: Any, authority: CallerAuthority) -> None:
    if step is not None and tool.get("mutating"):
        raise _refused(
            authority,
            tool,
            "step_write",
            ToolNotInActionPolicy(f"tool {tool.get('tool_id')!r} writes, which a workflow step cannot do"),
        )


def enforce_agent_tool_policy(tool: Dict[str, Any], authority: CallerAuthority) -> None:
    if not authority.agent_id:
        return
    policy, step = authority_policy(authority)
    if policy is None:
        if authority.action_mode:
            raise _refused(
                authority,
                tool,
                "no_action_policy",
                ToolNotInActionPolicy("this agent has no action policy, so it has no tools in action mode"),
            )
        return
    _refuse_step_write(tool, step, authority)
    if tool.get("tool_id") not in policy:
        raise _refused(
            authority,
            tool,
            "tool_not_in_policy",
            ToolNotInActionPolicy(f"tool {tool.get('tool_id')!r} is not allowed by this agent's action policy"),
        )


def filter_by_agent_tool_policy(rows: List[Dict[str, Any]], authority: CallerAuthority) -> List[Dict[str, Any]]:
    if not authority.agent_id:
        return rows
    try:
        with discovery_only():
            policy, _step = authority_policy(authority)
    except (ActionPolicyUnavailable, ToolNotInActionPolicy):
        return []
    if policy is None:
        return [] if authority.action_mode else rows
    return [t for t in rows if t.get("tool_id") in policy]


def enforce_agent_tool_arguments(tool: Dict[str, Any], authority: CallerAuthority, arguments: Dict[str, Any]) -> None:
    if not authority.agent_id:
        return
    from src.agent_action_policy import argument_violation

    policy, step = authority_policy(authority, fresh=True)
    if policy is None:
        if authority.action_mode:
            raise _refused(
                authority,
                tool,
                "no_action_policy",
                ToolNotInActionPolicy("this agent has no action policy, so it has no tools in action mode"),
            )
        return
    _refuse_step_write(tool, step, authority)
    constraints = policy.get(tool.get("tool_id"))
    if constraints is None:
        raise _refused(
            authority,
            tool,
            "tool_not_in_policy",
            ToolNotInActionPolicy(f"tool {tool.get('tool_id')!r} is not allowed by this agent's action policy"),
        )
    violation = argument_violation(constraints, arguments)
    if violation:
        raise _refused(authority, tool, "argument_refused", ActionArgumentRefused(violation))
    if step is not None:
        for name in step.tool_forbidden.get(str(tool.get("tool_id")), ()):
            if arguments.get(name) is not None:
                raise _refused(
                    authority,
                    tool,
                    "argument_refused",
                    ActionArgumentRefused(f"argument {name!r} may not be set by a workflow step on this tool"),
                )


def forward_agent_id(authority: CallerAuthority, agent_id: Optional[str]) -> Optional[str]:
    return None if authority.action_mode else agent_id


def enforce_action_sign_in(tool: Dict[str, Any], source: Dict[str, Any], authority: CallerAuthority) -> str:
    label = source.get("name") or source["id"]
    reader = authority.driver_user_id or authority.user_id
    if not reader or not uses_personal_login(source):
        raise ReaderSignInRequired(label)
    if not user_may_use_tool(tool, reader):
        raise GrantDenied(f"no grant on tool {tool.get('tool_id')!r} for your groups")
    from app.auth.access import tool_grant_group_ids

    check_mutating(tool, is_admin=False, group_ids=list(tool_grant_group_ids(reader)))
    return reader


def reconnect_href(source_id: str) -> str:
    from urllib.parse import quote

    return f"/settings/connections?source={quote(str(source_id), safe='')}"


# Remedy message templates. Web-first when a public URL is configured so a
# user in web chat / Cowork gets a clickable path; CLI fallback otherwise so an
# unset public URL degrades gracefully instead of emitting a broken link. Both
# live here as constants so every transport emits identical text.
_REMEDY_WEB = (
    "You are not connected to {label!r}. Open {base}{path} and add your token, then try again."
)
_REMEDY_CLI = "You are not connected to {label!r}. Run `agnes mcp my-secret set {sid}` to connect your own account."
_REMEDY_WEB_OAUTH = (
    "You are not connected to {label!r}. Open {base}{path}, choose "
    '"Connect with {label}" to sign in with your own account, then try again.'
)
_REMEDY_CLI_OAUTH = (
    "You are not connected to {label!r}. Run `agnes mcp connect {sid}` to sign in with your own account."
)


class PerUserCredentialMissing(Exception):
    """Raised when a ``scope='per_user'`` source is invoked by an identified
    caller who has not stored their own credential.

    ``source_label`` is the human-facing source name for the sentence;
    ``source_id`` is the opaque primary key used to build the deep link
    (``/settings/connections?source=<id>``) — never the name, which would break the
    id-based page lookup and leak into browser history / referrers.
    """

    def __init__(self, source_label: str, source_id: str, *, oauth: bool = False):
        self.source_label = source_label
        self.source_id = source_id
        base = get_public_url()
        if base:
            template = _REMEDY_WEB_OAUTH if oauth else _REMEDY_WEB
            msg = template.format(label=source_label, base=base, sid=source_id, path=reconnect_href(source_id))
        else:
            template = _REMEDY_CLI_OAUTH if oauth else _REMEDY_CLI
            msg = template.format(label=source_label, sid=source_id)
        super().__init__(msg)


class OwnerLoginNotLent(PerUserCredentialMissing):
    def __init__(self, source_label: str, source_id: str):
        self.source_label = source_label
        self.source_id = source_id
        Exception.__init__(
            self,
            f"{source_label} signs in with the agent owner's personal login, "
            "which is not available to people the agent is shared with.",
        )


def _is_scoring(authority: CallerAuthority) -> bool:
    from app.auth.scoring_identity import SCORING_VIA

    return authority.read_via == SCORING_VIA


def _attested_read_only(tool: Dict[str, Any]) -> bool:
    from app.auth.scoring_identity import passthrough_attested_read_only

    return passthrough_attested_read_only(tool)


def uses_personal_login(source: Dict[str, Any]) -> bool:
    return (source.get("scope") or "shared").lower() == "per_user" or (
        source.get("auth_method") or ""
    ).lower() == "oauth"


def lends_owner_login(source: Dict[str, Any], agent_id: Optional[str]) -> bool:
    if not uses_personal_login(source):
        return False
    if not agent_id or (source.get("auth_method") or "").lower() == "oauth":
        return True
    return not _agent_holds_mcp_credential(agent_id, source.get("id"))


def _agent_holds_mcp_credential(agent_id: str, source_id: Optional[str]) -> bool:
    from src.agent_credentials import agent_mcp_credential
    from src.request_memo import memoized

    return memoized(
        ("agent_mcp_credential_held", agent_id, source_id), lambda: bool(agent_mcp_credential(agent_id, source_id))
    )


def sign_in_plan(
    source: Dict[str, Any], authority: CallerAuthority, *, allow_agent_credential: bool = True
) -> Tuple[Optional[str], bool]:
    from src.repositories.agent_connection_sign_ins_pg import OWNER, OWNER_ONLY

    if (authority.channel_answer or _is_scoring(authority)) and uses_personal_login(source):
        return None, False
    if authority.action_mode:
        if not uses_personal_login(source):
            return None, False
        return authority.driver_user_id or authority.user_id, False
    if not authority.driven_by_non_owner or not uses_personal_login(source):
        return authority.user_id, False
    mode = authority.sign_in_mode(source.get("id"))
    if mode == OWNER:
        return authority.user_id, False
    if not lends_owner_login(source, authority.agent_id if allow_agent_credential else None):
        return authority.driver_user_id, False
    if mode == OWNER_ONLY:
        return None, False
    return authority.driver_user_id, True


def forwarding_user_id(authority: CallerAuthority, source: Dict[str, Any]) -> Optional[str]:
    user_id, _ = sign_in_plan(source, authority)
    if not user_id:
        raise OwnerLoginNotLent(source_label=source.get("name") or source["id"], source_id=source["id"])
    return user_id


def user_may_use_tool(tool: Dict[str, Any], user_id: Optional[str]) -> bool:
    if not user_id:
        return False
    from app.auth.access import tool_grant_group_ids
    from src.repositories import tool_registry_repo
    from src.request_memo import memoized

    group_ids = sorted(tool_grant_group_ids(user_id))
    tool_id = tool.get("tool_id")
    granted_ids = memoized(
        ("granted_tool_ids", tuple(group_ids)),
        lambda: tool_registry_repo().granted_tool_ids_for_groups(group_ids),
    )
    return tool_id in granted_ids and mcp_source_is_visible_to(user_id, tool.get("source_id"))


def driver_may_use_tool(tool: Dict[str, Any], authority: CallerAuthority) -> bool:
    return not authority.driven_by_non_owner or user_may_use_tool(tool, authority.driver_user_id)


def enforce_driver_grant(tool: Dict[str, Any], authority: CallerAuthority) -> None:
    if not authority.driven_by_non_owner:
        return
    if not driver_may_use_tool(tool, authority):
        raise GrantDenied(f"no grant on tool {tool.get('tool_id')!r} for your groups")
    from app.auth.access import tool_grant_group_ids

    check_mutating(tool, is_admin=False, group_ids=list(tool_grant_group_ids(str(authority.driver_user_id))))


class SlackPostPersonalSignInRequired(GrantDenied):
    def __init__(self) -> None:
        super().__init__("Sending a Slack message requires a Slack connection that signs in with your own account.")


class SignInUnavailable(GrantDenied):
    def __init__(self, source_label: str):
        super().__init__(
            f"Could not check how {source_label} signs in for this agent right now. Try again in a moment."
        )


def credential_read_refusal(source: dict[str, Any]) -> str:
    label = source.get("name") or source["id"]
    return f"Could not check how {label} signs in for you right now. Try again in a moment."


def enforce_personal_sign_in(tool: Dict[str, Any], source: Dict[str, Any], authority: CallerAuthority) -> Optional[str]:
    try:
        return _plan_personal_sign_in(tool, source, authority)
    except (OwnerLoginNotLent, ReaderSignInRequired, SignInUnavailable, GrantDenied, MutatingNotAllowed) as exc:
        note_denial(authority, tool, type(exc).__name__)
        raise


def _plan_personal_sign_in(tool: Dict[str, Any], source: Dict[str, Any], authority: CallerAuthority) -> Optional[str]:
    from app.chat.slack_post_approval import has_personal_post_credential, is_slack_post
    from src.agent_credentials import AgentCredentialUnavailable

    if _is_scoring(authority) and uses_personal_login(source):
        raise ScoringPersonalSignInRefused()
    slack_post = is_slack_post(source, tool)
    if slack_post and not has_personal_post_credential(source):
        raise SlackPostPersonalSignInRequired()
    if authority.action_mode:
        return enforce_action_sign_in(tool, source, authority)
    label = source.get("name") or source["id"]
    try:
        user_id, _ = sign_in_plan(source, authority, allow_agent_credential=not slack_post)
    except AgentCredentialUnavailable as exc:
        raise SignInUnavailable(label) from exc
    if slack_post and (not user_id or user_id != authority.rate_limit_user_id):
        raise SlackPostPersonalSignInRequired()
    if not user_id:
        raise OwnerLoginNotLent(source_label=label, source_id=source["id"])
    enforce_driver_grant(tool, authority)
    return user_id


def _read_or_refuse(source: dict[str, Any], read: Callable[[], Any]) -> Any:
    from connectors.mcp.client import PerUserCredentialUnavailable
    from src.repositories import RequiresPostgresBackend

    try:
        return read()
    except RequiresPostgresBackend:
        raise
    except Exception as exc:
        logger.warning(
            "per-user credential check failed for source %s — refusing the forward", source["id"], exc_info=True
        )
        raise PerUserCredentialUnavailable(source["id"]) from exc


def oauth_token_for_request(source_id: str, caller_user_id: str) -> dict[str, Any] | None:
    from src.repositories import mcp_user_oauth_tokens_repo
    from src.request_memo import memoized

    return memoized(
        ("mcp_user_oauth_token", source_id, caller_user_id),
        lambda: mcp_user_oauth_tokens_repo().get(source_id, caller_user_id),
    )


def _oauth_credential_missing(source_id: str, caller_user_id: str) -> bool:
    """True iff the caller's ``mcp_user_oauth_tokens`` row is absent, OR
    present but expired with no refresh token to renew it at call time
    (2026-07-30 outbound MCP OAuth sources spec §4).

    A present-but-expired row that STILL carries a refresh token is not
    "missing" — ``connectors.mcp.client`` refreshes it transparently on the
    next forward. Only the unrefreshable case (dead end, forces re-connect)
    counts as missing, same bar as ``invalid_grant`` deleting the row
    outright in the client's refresh path.
    """
    row = oauth_token_for_request(source_id, caller_user_id)
    if row is None or row.get("rejected_at"):
        return True
    expires_at = row.get("expires_at")
    if expires_at is None:
        return False  # non-expiring / unknown expiry — treat as present
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at > datetime.now(timezone.utc):
        return False  # not expired yet
    if not row.get("refresh_token"):
        return True
    # Expired WITH a refresh token — renewable only if the source still has
    # an OAuth client registration to refresh against. Without one the client
    # would forward the stale token and surface an opaque upstream 401
    # instead of this remedy (Devin Review on #1124).
    from src.repositories import mcp_source_oauth_clients_repo

    return mcp_source_oauth_clients_repo().get(source_id) is None


def oauth_connection_usable(source_id: str, caller_user_id: str) -> bool:
    """Status-surface twin of :func:`_oauth_credential_missing`: True iff the
    caller's OAuth connection would pass ``enforce_per_user_credential`` right
    now. The /settings/connections page, the admin "Your connection" card, and
    ``GET …/my-secret`` must use THIS — not bare row existence — so a lapsed,
    unrenewable connection never shows a green "Connected" badge while every
    actual call 403s (Devin Review on #1130)."""
    return not _oauth_credential_missing(source_id, caller_user_id)


def enforce_per_user_credential(
    source: Dict[str, Any],
    caller_user_id: Optional[str],
    agent_id: Optional[str] = None,
    *,
    driven_by_non_owner: bool = False,
) -> None:
    """Fail closed when a ``per_user`` source lacks the caller's own credential.

    For a ``scope='per_user'`` source an identified caller (admin included —
    data scoping is per identity) must have their own stored credential;
    otherwise the forward would connect with no token (see
    ``connectors.mcp.client._lookup_secret_for_source``, which returns ``None``
    for a per_user source with an identified caller and no row — it does NOT
    borrow the shared credential). Refuse here with an actionable message
    instead of letting it degrade to an opaque upstream auth error.

    ``auth_method='oauth'`` sources (always ``scope='per_user'`` — enforced
    at ``MCPSourceRepository.upsert()``) route through
    :func:`_oauth_credential_missing` instead of the secret-vault lookup —
    same ``PerUserCredentialMissing`` exception, same remedy string, so
    every caller-facing 403 reads identically regardless of credential kind.

    Shared by the REST endpoint and the SSE / Streamable-HTTP transport
    closures so the pre-forward guard can't drift. No-op for shared sources and
    for the caller-less (materialize) path, which legitimately rides the shared
    vault. Raises ``PerUserCredentialMissing``.

    ``agent_id`` (see :func:`credential_agent_id`): when the forward runs for
    an agent that holds its OWN credential for this source
    (``agent_credentials``), that credential satisfies the gate — it is what
    ``connectors.mcp.client`` will forward. Never for an ``oauth`` source: the
    client resolves those only through the caller's OAuth token, so an agent
    credential there would pass the gate and then not be sent.
    """
    if driven_by_non_owner and lends_owner_login(source, agent_id):
        raise OwnerLoginNotLent(source_label=source.get("name") or source["id"], source_id=source["id"])
    if (source.get("scope") or "shared").lower() != "per_user":
        return
    if not caller_user_id:
        # Caller-less materialize path — shared vault is the intended source.
        return
    is_oauth = (source.get("auth_method") or "").lower() == "oauth"
    if agent_id and not is_oauth:
        if _agent_holds_mcp_credential(agent_id, source.get("id")):
            return
    if is_oauth:
        if _read_or_refuse(source, lambda: _oauth_credential_missing(source["id"], caller_user_id)):
            raise PerUserCredentialMissing(
                source_label=source.get("name") or source["id"],
                source_id=source["id"],
                oauth=True,
            )
        return

    from src.repositories import per_user_secrets_repo
    from src.request_memo import memoized

    if not _read_or_refuse(
        source,
        lambda: memoized(
            ("per_user_secret_held", source["id"], caller_user_id),
            lambda: bool(per_user_secrets_repo().get(source["id"], caller_user_id)),
        ),
    ):
        raise PerUserCredentialMissing(
            source_label=source.get("name") or source["id"],
            source_id=source["id"],
        )


# ---------------------------------------------------------------------------
# Source url policy — runtime enforcement (#1216 part 2)
# ---------------------------------------------------------------------------


class SourceUrlRefused(Exception):
    def __init__(self, source: Dict[str, Any], reason: str):
        self.source_id = source.get("id")
        self.source_name = source.get("name") or self.source_id
        self.reason = reason
        self.admin_report_hint = (
            "GET /api/admin/mcp-sources (or `agnes admin mcp source list`) flags this "
            "source's url_policy_verdict as 'would_refuse'"
        )
        super().__init__(
            f"MCP source {self.source_name!r} url refused by the current url policy "
            f"({reason}); {self.admin_report_hint}. Fix the source's url."
        )


def enforce_source_url_runtime_policy(source: Dict[str, Any]) -> None:
    verdict = source_url_policy_verdict(source)
    if verdict is None or verdict.ok:
        return
    raise SourceUrlRefused(source, verdict.reason)


def source_url_policy_verdict(source: dict[str, Any]) -> UrlVerdict | None:
    if (source.get("transport") or "").lower() not in ("http", "sse"):
        return None
    from app.instance_config import get_mcp_source_url_strict, get_ssrf_allowed_hosts
    from src.net.mcp_source_url import check_source_url_dns_free

    return check_source_url_dns_free(
        source.get("url") or "",
        strict=get_mcp_source_url_strict(),
        allowed_hosts=get_ssrf_allowed_hosts(),
    )


@dataclass(frozen=True)
class Refusal:
    code: str
    error: Exception


def passthrough_access_verdict(
    tool: Dict[str, Any], authority: CallerAuthority, *, include_mutating: bool = True
) -> Optional[Refusal]:
    try:
        with discovery_only():
            _enforce_access_gates(tool, authority, include_mutating=include_mutating)
    except ConnectionNotInScope as exc:
        return Refusal("not_in_scope", exc)
    except SourceNotGranted as exc:
        return Refusal(_source_refusal_code(tool), exc)
    except GrantDenied as exc:
        return Refusal("no_grant", exc)
    except MutatingNotAllowed as exc:
        return Refusal("mutating_not_allowed", exc)
    return None


def _source_refusal_code(tool: Dict[str, Any]) -> str:
    from src.wallet.access_classify import SourceClassificationUnavailable, is_purchased_source

    try:
        return "purchased_access" if is_purchased_source(tool.get("source_id")) else "source_not_granted"
    except SourceClassificationUnavailable:
        return "source_not_granted"


def passthrough_forward_verdict(
    tool: Dict[str, Any],
    source: Optional[Dict[str, Any]],
    authority: CallerAuthority,
    agent_id: Optional[str],
) -> Optional[Refusal]:
    from app.chat.slack_post_approval import is_slack_post
    from connectors.mcp.client import PerUserCredentialUnavailable
    from src.agent_credentials import AgentCredentialUnavailable

    if source is None:
        return Refusal("source_missing", LookupError("source_missing"))
    if not source.get("enabled", True):
        return Refusal("source_disabled", LookupError("source_disabled"))
    try:
        enforce_source_url_runtime_policy(source)
    except SourceUrlRefused as exc:
        return Refusal("source_url_refused", exc)
    try:
        with discovery_only():
            forward_user_id = enforce_personal_sign_in(tool, source, authority)
    except OwnerLoginNotLent as exc:
        return Refusal("owner_only", exc)
    except SlackPostPersonalSignInRequired as exc:
        return Refusal("personal_sign_in_required", exc)
    except SignInUnavailable as exc:
        return Refusal("sign_in_unavailable", exc)
    except MutatingNotAllowed as exc:
        return Refusal("mutating_not_allowed_for_you", exc)
    except GrantDenied as exc:
        return Refusal("no_grant_for_you", exc)
    try:
        enforce_per_user_credential(source, forward_user_id, agent_id=None if is_slack_post(source, tool) else agent_id)
    except PerUserCredentialMissing as exc:
        person = authority.driver_user_id if authority.driven_by_non_owner else None
        if person and forward_user_id != person:
            return Refusal("owner_credential_missing", exc)
        return Refusal("credential_missing", exc)
    except (AgentCredentialUnavailable, PerUserCredentialUnavailable) as exc:
        return Refusal("sign_in_unavailable", exc)
    return None


def report_refused_mcp_source_urls() -> int:
    try:
        from src.repositories import mcp_sources_repo

        rows = mcp_sources_repo().list_all(enabled_only=True)
        refused = 0
        for row in rows:
            verdict = source_url_policy_verdict(row)
            if verdict is None or verdict.ok:
                continue
            refused += 1
            logger.warning(
                "mcp source %s (%s) url fails the source url policy (%s), so calls to it are refused until its url is fixed",
                row.get("id"),
                row.get("name") or row.get("id"),
                verdict.reason,
            )
    except Exception:
        logger.exception("mcp source url policy report skipped: sources could not be read")
        return 0
    logger.info(
        "mcp source url policy report: %d enabled source(s) checked, %d refused",
        len(rows),
        refused,
    )
    return refused


# ---------------------------------------------------------------------------
# PII redaction
# ---------------------------------------------------------------------------

REDACTED_TOKEN = "[REDACTED]"


def redact_pii(value: Any, pii_keys: Iterable[str]) -> Any:
    """Return ``value`` with every entry whose *key* is in ``pii_keys`` masked.

    Recurses through nested dicts and lists. Non-container values pass
    through unchanged — redaction is keyed off the parent's key, not the
    value's content. The match is case-sensitive and exact, mirroring
    how analysts spell column names when they fill ``pii_fields`` on the
    registry row.

    A shallow copy is returned for containers so the caller can keep a
    pristine copy of the upstream payload (useful when the result also
    feeds the audit log on a future iteration).
    """
    keys = set(pii_keys or [])
    if not keys:
        return value
    return _redact_recursive(value, keys)


def _redact_recursive(value: Any, keys: set) -> Any:
    if isinstance(value, dict):
        return {k: (REDACTED_TOKEN if k in keys else _redact_recursive(v, keys)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_recursive(v, keys) for v in value]
    return value


def redact_response(
    *,
    text: str,
    data: Optional[Any],
    pii_fields: Optional[List[str]],
) -> Tuple[str, Optional[Any]]:
    """Apply PII redaction to both ``data`` and ``text`` consistently.

    When the upstream returned valid JSON, ``text`` is the serialized form
    of ``data`` — so we redact ``data`` and re-serialize for ``text``,
    keeping the two in sync. When ``data`` is None (non-JSON text), we
    leave ``text`` unchanged since key-based redaction has no meaning on
    a flat string. A future iteration can layer regex-based redaction
    for free-form text.
    """
    if not pii_fields:
        return text, data
    if data is None:
        return text, data
    redacted = redact_pii(data, pii_fields)
    return json.dumps(redacted), redacted


EMBEDDED_FILE_WITHHELD = (
    "[An embedded file was left out: this tool has masked fields, and fields inside a file cannot be masked.]"
)


_TERMINAL_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def bounded_file_text(embedded: str) -> str:
    from src.mcp_tooling import passthrough_max_chars

    cap = passthrough_max_chars()
    if len(embedded) <= cap:
        return _TERMINAL_CONTROL.sub("", embedded)
    note = f"\n[The embedded file was shortened from {len(embedded):,} to {cap:,} characters.]"
    return _TERMINAL_CONTROL.sub("", embedded[: max(0, cap - len(note))]) + note


def passthrough_text(result: Any, pii_fields: Optional[List[str]]) -> Tuple[str, Optional[Any]]:
    text, data = redact_response(text=result.text, data=result.data, pii_fields=pii_fields)
    embedded = getattr(result, "resource_text", "")
    if not isinstance(embedded, str) or not embedded:
        return text, data
    addition = EMBEDDED_FILE_WITHHELD if pii_fields else bounded_file_text(embedded)
    return (f"{text}\n{addition}" if text else addition), data


def _quoted(value: str) -> str:
    return '"' + value + '"'


def source_label(source: dict[str, Any] | None, fallback: str | None = None) -> str:
    source = source or {}
    return str(source.get("name") or source.get("id") or fallback or "unknown")


def _hide_source_address(text: str, source: dict[str, Any], label: str) -> str:
    for literal in _source_address_literals(str(source.get("url") or "")):
        text = re.sub(
            rf"(?<![\w.-]){re.escape(literal)}(?![\w-])",
            lambda _match: label,
            text,
            flags=re.IGNORECASE,
        )
    return text


def _agent_credential_named(owner_view: bool) -> str:
    return "the agent's own credential" if owner_view else "the credential the agent uses"


def _agent_credential_remedy(source: dict[str, Any], owner_view: bool) -> str:
    if not owner_view:
        return "Reconnecting your sign-in will not fix it. Ask the agent's owner to check how the agent connects to it."
    source_id = str(source.get("id") or "")
    remove = f"`agnes agent credential remove <agent> --mcp-source {source_id}`"
    return (
        "The agent sends it instead of the usual sign-in for this source, so reconnecting will not fix it. "
        f"Remove it with {remove}, after which the agent's calls use the source's usual credential, "
        f"or replace it with `agnes agent credential set <agent> --mcp-source {source_id}`."
    )


def _agent_credential_sent(source: dict[str, Any], agent_id: str | None) -> bool:
    if not agent_id or not source.get("id") or (source.get("auth_method") or "").lower() == "oauth":
        return False
    try:
        return _agent_holds_mcp_credential(agent_id, source["id"])
    except Exception:  # noqa: BLE001
        return False


async def agent_credential_refused(source: dict[str, Any], agent_id: str | None, is_error: bool) -> bool:
    from app.services.slack_mcp import is_slack_source

    if not is_error or not agent_id or not is_slack_source(source):
        return False
    return await asyncio.to_thread(_agent_credential_sent, source, agent_id)


def _brand() -> str:
    from app.instance_config import get_instance_brand_short

    return get_instance_brand_short()


def _brand_article() -> str:
    from app.instance_config import with_brand

    return with_brand("an {brand}")


def _failure_reason(diag: Any, source: dict[str, Any], owner_view: bool = True) -> str:
    detail = f": {diag.message}" if diag.message else ""
    outcome = diag.outcome
    if diag.credential_unavailable:
        brand = _brand()
        return (
            f"{brand} could not load the credential for this source right now ({diag.error_class}). "
            f"This is a temporary problem in {brand}, not with your sign-in; try again shortly."
        )
    if diag.agent_credential:
        return (
            f"{_agent_credential_named(owner_view)} for this source was rejected (HTTP {diag.http_status}). "
            f"{_agent_credential_remedy(source, owner_view)}"
        )
    if diag.personal_credential and diag.fresh_credential_refused:
        return (
            f"the source refused a sign-in it issued moments ago (HTTP {diag.http_status}), "
            f"so reconnecting will not fix it. Ask {_brand_article()} admin to check this source."
        )
    if diag.personal_credential:
        return (
            f"your sign-in for this source was rejected (HTTP {diag.http_status}). "
            f"Reconnect it at {reconnect_href(str(source.get('id') or ''))}."
        )
    if outcome == "unreachable":
        return f"could not connect ({diag.error_class}{detail})."
    if outcome == "timeout":
        return f"connected, but no answer within the time limit ({diag.error_class})."
    if outcome == "auth_rejected":
        return f"the source rejected the shared credential (HTTP {diag.http_status})."
    if outcome == "endpoint_error":
        if diag.http_status is not None:
            answer = f"HTTP {diag.http_status}"
        elif diag.mcp_code is not None:
            answer = f"MCP error {diag.mcp_code}{detail}"
        else:
            answer = f"{diag.error_class}{detail}"
        return f"the source answered with an error ({answer})."
    if outcome == "reachable":
        return f"the source answered, but its reply could not be processed ({diag.error_class}{detail})."
    return f"the call could not be made ({diag.error_class}{detail})."


def connection_error_text(
    source: dict[str, Any],
    diag: Any,
    last_ok: tuple[bool, datetime | None],
    *,
    is_admin: bool,
    owner_view: bool = True,
) -> str:
    label = source_label(source)
    quoted = _quoted(label)
    text = f"Connection to MCP source {quoted} failed: {_failure_reason(diag, source, owner_view)}"
    if not diag.personal_credential and not diag.credential_unavailable:
        text += (
            f" This is a problem with the {quoted} connection in {_brand()}, not with the service its tools work with."
        )
        known, ok_at = last_ok
        if known:
            text += f" Last successful call: {ok_at.astimezone(timezone.utc).isoformat() if ok_at else 'never'}."
        text += " An admin can check it at /admin/mcp-sources."
    if not is_admin:
        text = _hide_source_address(text, source, label)
    return text


def _slack_connection_remedy(
    source: dict[str, Any], error: str, *, agent_credential: bool = False, owner_view: bool = True
) -> str | None:
    from app.services.slack_mcp import is_slack_source

    if not is_slack_source(source):
        return None
    codes = set(re.findall(r"[a-z][a-z_]+", error))
    if "missing_scope" in codes:
        return (
            "The Slack connection lacks permission for this action. Ask your administrator to check its Slack scopes."
        )
    if codes & {"channel_not_found", "not_in_channel", "no_permission", "team_access_not_granted"}:
        return "Slack could not open that conversation. Check the link and your access in Slack."
    if codes & {"invalid_auth", "missing_authorization_header", "not_authed", "token_expired", "token_revoked"}:
        if agent_credential:
            named = _agent_credential_named(owner_view)
            return f"Slack rejected {named}. {_agent_credential_remedy(source, owner_view)}"
        if uses_personal_login(source):
            return f"Slack rejected your sign-in. Reconnect Slack at {reconnect_href(source['id'])}."
        return "Slack rejected the connection's credential. Ask your administrator to check the Slack connection."
    return None


def upstream_failure_text(
    exc: BaseException, source: dict[str, Any], *, is_admin: bool, owner_view: bool = True
) -> str:
    from src import mcp_source_health

    diag = getattr(exc, "mcp_diagnosis", None) or mcp_source_health.diagnose(exc)
    if diag is None:
        diag = mcp_source_health.Diag(outcome=None, phase="call", error_class="Other")
    remedy = None if diag.agent_credential else _slack_connection_remedy(source, diag.message or "")
    return remedy or connection_error_text(
        source, diag, mcp_source_health.last_ok_at(source.get("id")), is_admin=is_admin, owner_view=owner_view
    )


def tool_error_text(
    source: dict[str, Any],
    tool_name: str,
    text: str,
    *,
    is_admin: bool,
    scrubbed: str | None = None,
    agent_credential: bool = False,
    owner_view: bool = True,
) -> str:
    from connectors.mcp.client import TOOL_ERROR_TEXT_LIMIT
    from src.redaction import scrub

    label = source_label(source)
    detail = scrub(scrubbed if scrubbed is not None else text, (), limit=TOOL_ERROR_TEXT_LIMIT)
    remedy = _slack_connection_remedy(source, detail, agent_credential=agent_credential, owner_view=owner_view)
    if remedy:
        return remedy
    if not is_admin:
        detail = _hide_source_address(detail, source, label)
    return f"Tool {_quoted(tool_name)} on MCP source {_quoted(label)} returned an error: {detail}"


def source_unavailable_text(source: dict[str, Any] | None, tool_name: str, fallback: str | None = None) -> str:
    return f"MCP source {_quoted(source_label(source, fallback))} behind tool {_quoted(tool_name)} is disabled or was removed."


def _source_address_literals(url: str) -> list[str]:
    literals = {url, url.rstrip("/")}
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return sorted((literal for literal in literals if literal), key=len, reverse=True)
    host = parts.hostname or ""
    for name in {host, _idna(host)} - {""}:
        netloc = f"[{name}]" if ":" in name else name
        if port is not None:
            netloc = f"{netloc}:{port}"
        origin = f"{parts.scheme}://{netloc}"
        literals |= {origin, f"{origin}{parts.path}"}
        if port is not None:
            literals.add(netloc)
        if "." in name or ":" in name:
            literals |= {name, netloc}
    return sorted((literal for literal in literals if literal), key=len, reverse=True)


def _idna(host: str) -> str:
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError:
        return host


# ---------------------------------------------------------------------------
# Per-(tool, user) rate limit — in-memory token bucket
# ---------------------------------------------------------------------------

_RATE_BUCKETS: Dict[Tuple[str, str], deque] = {}
_RATE_LOCK = threading.Lock()
_WINDOW_SECONDS = 60.0


class RateLimited(Exception):
    """Raised by ``check_rate_limit`` when the caller has hit the per-minute cap.

    ``retry_after_seconds`` is set on the instance so the HTTP layer can
    surface it in a Retry-After header — RFC 6585 §4 (Status 429).
    """

    def __init__(self, retry_after_seconds: float):
        super().__init__(f"rate limit exceeded; retry after {retry_after_seconds:.1f}s")
        self.retry_after_seconds = retry_after_seconds


def check_rate_limit(
    tool_id: str,
    user_id: str,
    cap_per_minute: Optional[int],
    *,
    now: Optional[float] = None,
) -> None:
    """Raise ``RateLimited`` if the caller has used ``cap_per_minute`` slots
    in the past 60 seconds. Records this call as a fresh slot on success.

    ``cap_per_minute`` of ``None`` or ``<=0`` disables the gate. The bucket
    is keyed on ``(tool_id, user_id)`` so two different tools share no
    quota, and two different callers don't fight for the same slot pool.
    """
    if not cap_per_minute or cap_per_minute <= 0:
        return
    now = now if now is not None else time.monotonic()
    key = (tool_id, user_id)
    cutoff = now - _WINDOW_SECONDS
    with _RATE_LOCK:
        bucket = _RATE_BUCKETS.setdefault(key, deque())
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= cap_per_minute:
            # The next free slot opens when the oldest timestamp ages out.
            retry_after = (bucket[0] + _WINDOW_SECONDS) - now
            raise RateLimited(max(retry_after, 0.0))
        bucket.append(now)


def reset_rate_buckets_for_tests() -> None:
    """Test-only: clear the module-level state between tests."""
    with _RATE_LOCK:
        _RATE_BUCKETS.clear()
