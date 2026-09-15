"""Who a conversation ran as, resolved for display.

ONE implementation, because two surfaces render the same fact and had
already drifted apart: ``GET /api/chat/sessions`` (the rail's list and the
/chat sidebar) and the ``/chats`` page. Both answer the same three questions
about a session's ``agent_id`` — what is it called, is it the caller's own
default, and is it still there — and the third is why this is not a one-line
``agents_repo().get_by_id(...)["name"]``.

**A deleted agent keeps its name.** Agents are SOFT-deleted (``deleted_at``),
so the row and the name its owner chose survive the delete. Resolving through
``list_for_user`` alone — which filters tombstones out — made every
conversation with a deleted agent relabel itself as the DEFAULT agent's,
which is a false claim about who answered, assembled out of information the
database still holds. ``/chats`` shipped that bug; this module is where it
stops being possible to write twice.

**A scratch agent is not shown at all.** ``status='scratch'`` is the throwaway
identity a /skills Preview runs as — ``app/api/entity_builder.py`` calls it "a
single invisible row" and ``AgentsRepository.list_for_user`` filters it out of
every list. Its SESSIONS leaked into the conversation list anyway, where they
appeared as ordinary chats nobody could explain; :func:`is_hidden_session` is
what keeps them out. Resolving one still returns ``None``, so a surface that
does not filter degrades to "say nothing" rather than to a wrong name.

**A session with NO agent is the default agent's.** Before ``chat_sessions.
agent_id`` existed there was one chat and it was this one, so "no agent
recorded" and "the default agent" are the same fact about the same
conversation — which is what the ``/chats`` page said before this module
existed, deliberately. A stricter reading ("we do not know") is true of the
COLUMN and false about the world, and it cost every pre-agents conversation
its mark and put a "Not recorded" bucket in the agent filter.
"""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from src.repositories import agents_repo

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentDisplay:
    """What a surface needs to name the agent behind one conversation.

    Deliberately not the agent row: a caller that gets the whole row reaches
    for ``system_prompt`` or ``knowledge`` sooner or later, and neither
    belongs on a list endpoint.
    """

    name: str
    is_default: bool
    deleted: bool
    #: Monogram for the 20px mark — see :func:`initials`. Empty when the name
    #: yields nothing renderable, which every surface shows as the neutral
    #: glyph rather than as an empty tile.
    initials: str


def initials(name: str) -> str:
    """Up to two characters standing in for an agent's name.

    Derived on the SERVER so the rule has one implementation. Three surfaces
    draw this mark — the rail's list, the /chat sidebar, and the /chats table —
    and the first two are JavaScript while the third is Jinja, so deriving it
    at the call site would mean the same rule written twice in two languages,
    diverging on exactly the inputs nobody tests.

    Agent names are free text, so the rule has to survive one-word names,
    emoji and non-Latin scripts:

    >>> initials("Delivery Health"), initials("Scout"), initials("売上分析")
    ('DH', 'SC', '売')
    >>> initials("📊 Revenue"), initials("📊")
    ('RE', '')

    Plain string scanning, no regex: this runs over user-authored text on every
    conversation list, and a linear-time scan cannot be made to backtrack
    (``.claude/skills/agnes-conventions/references/security.md``).
    """
    words = [[c for c in word if c.isalnum()] for word in name.split()]
    words = [w for w in words if w]
    if not words:
        # Nothing that carries identity — an emoji-only name, or punctuation.
        # The caller shows the neutral glyph; an empty tile would read as a
        # rendering failure.
        return ""
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    first = words[0]
    # One word. An ideographic script already says a whole word in a single
    # character, so taking two would be a syllable rather than an initial.
    if unicodedata.east_asian_width(first[0]) in ("W", "F"):
        return first[0]
    return "".join(first[:2]).upper()


def _display(row: dict[str, Any], owner_user_id: str) -> AgentDisplay | None:
    """One agent row → what to show for it, or ``None`` to show nothing."""
    if (row.get("status") or "") == "scratch":
        return None
    # `is_default` is only meaningful about the CALLER's own stack. An agent
    # shared in from another owner carries THEIR default flag, and honouring it
    # here would label their agent with this instance's brand name — naming the
    # product where the answer is "someone else's agent".
    is_default = bool(row.get("is_default")) and row.get("owner_user_id") == owner_user_id
    name = (row.get("name") or "").strip() or "Untitled agent"
    return AgentDisplay(
        name=name,
        is_default=is_default,
        deleted=row.get("deleted_at") is not None,
        # The default agent has NO monogram, deliberately. Its row is named
        # "Default", so deriving one produces a confident "DE" standing for a
        # word no surface shows — and empty already means "draw the neutral
        # glyph" everywhere, which is exactly what the default agent wears.
        # Leaving the derived value on the wire would be leaving a trap for the
        # next client that renders `agent_initials` without checking the flag.
        initials="" if is_default else initials(name),
    )


def is_hidden_session(agent_id: str | None) -> bool:
    """Whether a conversation with this agent should be listed at all.

    True only for a /skills Preview's scratch identity. That agent row is
    deliberately invisible everywhere else — the builder calls it "a single
    invisible row" and every agent listing filters it — but its conversations
    were not, so a Preview left an ordinary-looking chat in the caller's
    history with no agent beside it and no way to explain what it was.

    Deliberately narrow: this hides the caller's OWN machinery, never a
    conversation they had. Anything it cannot resolve is not hidden, because
    hiding a real conversation is a far worse failure than showing an odd one.
    """
    if not agent_id:
        return False
    try:
        row = agents_repo().get_by_id(agent_id)
    except Exception:
        logger.exception("agent display: resolving %s for visibility failed", agent_id)
        return False
    return bool(row) and (row.get("status") or "") == "scratch"


def resolve_agent_display(owner_user_id: str, agent_ids: Iterable[str | None]) -> dict[str, AgentDisplay]:
    """Display facts for every agent a set of conversations references.

    One ``list_for_user`` read covers the common case — the caller's own live
    agents, which is what almost every conversation runs as. Only the leftovers
    (a soft-deleted agent, or one shared in from another owner) cost a
    fetch-by-id each, and the caller's distinct-agent count is small by
    construction, so this stays a handful of queries rather than one per row.

    Never raises: a conversation list that cannot resolve a name is a list
    missing its marks, not a 500. Every unresolved id is simply absent from the
    map, which every caller already has to handle for a legacy session that has
    no ``agent_id`` at all.
    """
    wanted = {a for a in agent_ids if a}
    if not wanted:
        return {}

    repo = agents_repo()
    out: dict[str, AgentDisplay] = {}

    try:
        for row in repo.list_for_user(owner_user_id):
            if row.get("id") in wanted:
                shown = _display(row, owner_user_id)
                if shown is not None:
                    out[row["id"]] = shown
    except Exception:
        logger.exception("agent display: listing %s's agents failed", owner_user_id)

    # Whatever the list did not cover: tombstones (`get_by_id` spans them on
    # both backends) and agents shared in from another owner.
    for agent_id in wanted - set(out):
        try:
            row = repo.get_by_id(agent_id)
        except Exception:
            logger.exception("agent display: resolving agent %s failed", agent_id)
            continue
        if row is not None:
            shown = _display(row, owner_user_id)
            if shown is not None:
                out[agent_id] = shown

    return out
