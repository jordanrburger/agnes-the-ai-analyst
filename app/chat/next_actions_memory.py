"""Which memory follow-up, if any, to offer under a finished chat turn
(spec 2026-09-16 §2.3). Pure over its injected collaborators so the rule is
testable without Postgres; the endpoint in app/api/chat.py wires the real
ones."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from app.api.knowledge_search import _resolve_knowledge_grants
from app.chat.sources import extract_block, parse_claims
from app.resource_types import ResourceType
from src.agent_scope_intersection import resolve_agent_authority
from src.next_actions import claims_to_refs, extract_next_actions, normalize_suggestion, parse_ref
from src.repositories import agents_repo

logger = logging.getLogger(__name__)

ScopeResolver = Callable[[dict, Any], "tuple[list[str] | None, list[str] | None] | None"]
ReachResolver = Callable[[dict, Any], "set[str] | None"]

#: Page size of the ranked candidate walk, and how far it goes at most. The
#: repository ranks on confidence and overlap; reach and repeats are known only
#: here, so the walk continues past rejected leaders until ``limit`` survivors
#: are found, the ranking ends, or ``_CANDIDATE_MAX`` rows have been looked at.
_CANDIDATE_LIMIT = 10
_CANDIDATE_MAX = 50


def default_scope_resolver(user: dict, session: Any) -> tuple[list[str] | None, list[str] | None] | None:
    """``(user_groups, granted_domains)`` for the memory read — the bundle's
    own predicate, narrowed to the agent's memory scope when the session runs
    an agent with ``memory_mode == "selected"``. ``None`` = could not resolve
    → the caller offers nothing (fail closed)."""
    groups, domains = _resolve_knowledge_grants(user)
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return groups, domains
    agent = agents_repo().get_by_id(agent_id)
    if not agent or agent.get("deleted_at") is not None:
        return None
    if (agent.get("memory_mode") or "all") != "selected":
        return groups, domains
    # The agent's OWN resolved authority — every scope row checked against
    # its granter's current access (src/agent_scope_intersection.py, the
    # D-C2 seam a live agent turn enforces) — never the raw scope rows. A
    # session may run someone else's SHARED agent, so the agent's reach is
    # the agent's, not the caller's; the caller's own grants are still ANDed
    # on top, so the result can never exceed what they could see anyway.
    authority = resolve_agent_authority(agent_id)
    scoped = sorted(authority.get(ResourceType.MEMORY_DOMAIN.value, frozenset()))
    if domains is None:
        # An admin owner is not god-mode inside the agent: audience visibility
        # collapses to "everyone" and the domains are the agent's, no more.
        return [], scoped
    return groups, sorted(set(domains) & set(scoped))


def default_reach_resolver(user: dict, conn: Any) -> set[str] | None:
    from app.services.chat_reach import queryable_tables

    return queryable_tables(user=user, conn=conn)


def default_agent_tables_resolver(session: Any) -> frozenset[str] | None:
    """The tables the session's AGENT may query (its resolved authority), or
    None when the session runs no agent. A ``selected``-scoped agent's next
    turn runs with this narrower set, not the reader's own stack, so a chip
    naming a table outside it would promise work the turn cannot do."""
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return None
    return resolve_agent_authority(agent_id).get(ResourceType.TABLE.value, frozenset())


def follow_ups_for_turn(
    *,
    message: Any,
    session: Any,
    user: dict,
    conn: Any,
    repo: Any,
    limit: int = 1,
    scope_resolver: ScopeResolver | None = None,
    reach_resolver: ReachResolver | None = None,
    agent_tables_resolver: Callable[[Any], frozenset[str] | None] | None = None,
) -> list[dict]:
    """At most ``limit`` follow-ups memory offers under ``message``'s turn:
    applies (a ``sources`` ref overlaps), served (the bundle's visibility
    predicate, agent scope), completable (every ``table:`` ref is queryable
    now), and not a repeat of the model's own chips."""
    content = getattr(message, "content", None) or ""
    body = extract_block(content)
    if body is None:
        return []
    refs = claims_to_refs(parse_claims(body))
    if not refs:
        return []
    try:
        scope = (scope_resolver or default_scope_resolver)(user, session)
    except Exception:
        logger.exception("memory follow-up: scope resolution failed; offering nothing")
        return []
    if scope is None:
        return []
    user_groups, granted_domains = scope
    model_chips = {normalize_suggestion(t) for t in extract_next_actions(content)}
    reach: set[str] | None = None
    reach_known = False
    out: list[dict] = []
    offset = 0
    while len(out) < limit and offset < _CANDIDATE_MAX:
        try:
            page = repo.match(
                refs, user_groups=user_groups, granted_domains=granted_domains, limit=_CANDIDATE_LIMIT, offset=offset
            )
        except Exception:
            logger.exception("memory follow-up: match failed; offering nothing")
            return []
        if not page:
            break
        for c in page:
            if normalize_suggestion(c["text"]) in model_chips:
                continue
            tables = []
            for ref in c.get("applies_to") or []:
                try:
                    kind, value = parse_ref(ref)
                except ValueError:
                    continue
                if kind == "table":
                    tables.append(value)
            if tables:
                if not reach_known:
                    reach = (reach_resolver or default_reach_resolver)(user, conn)
                    try:
                        agent_tables = (agent_tables_resolver or default_agent_tables_resolver)(session)
                    except Exception:
                        logger.exception("memory follow-up: agent authority failed; withholding table follow-ups")
                        agent_tables = frozenset()
                    if agent_tables is not None:
                        # The turn runs with the agent's authority: the reach
                        # is the reader's AND the agent's, and an unknown
                        # reader reach collapses to the agent's alone.
                        reach = set(agent_tables) if reach is None else reach & set(agent_tables)
                    reach_known = True
                if reach is not None and not set(tables) <= reach:
                    continue
            out.append(
                {
                    "text": c["text"],
                    "item_id": c["item_id"],
                    "item_title": c.get("item_title") or "",
                    "domains": list(c.get("domains") or []),
                    "applies_to": list(c.get("applies_to") or []),
                }
            )
            if len(out) >= limit:
                break
        if len(page) < _CANDIDATE_LIMIT:
            break
        offset += len(page)
    return out
