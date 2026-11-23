"""Principal dataclasses: the auth subjects of restricted (non-person) callers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Union


@dataclass(frozen=True)
class AgentPrincipal:
    """Auth subject of a live agent-scoped session (V1d).

    Effective authority = the agent's own resolved authority
    (``resolve_agent_authority``, C2.2) — a *restriction* of its owner's
    self-declared access, never an elevation of it, and never the Admin
    god-mode short-circuit: a self-declared item (including one an admin
    OWNER declared for their own agent) always narrows to that identity's
    CURRENT explicit grants. The one deliberate exception is an item a
    THIRD-PARTY admin explicitly granted to the agent (recorded via
    ``agent_scope.granted_by``, granter distinct from the owner) — that item
    is the agent's own authority in its own right and MAY exceed what the
    owner personally holds (D-C2). The
    intersection is rebuilt live per request (the token bakes in no
    grants), so revoking a grant or narrowing the agent takes effect on the
    next request with no stale-replay window.

    ``caller_user_id``/``caller_email`` (C2.3, shared-agent runtime) are the
    identity of whoever is actually DRIVING this turn — the agent's OWNER
    when they run their own agent, but a different user when the agent was
    shared to them via a ``ResourceType.AGENT`` grant. Kept ALONGSIDE
    ``owner_user_id``/``owner_email`` (never replacing them). Default ``None`` for callers that
    construct this dataclass without a distinct caller identity (tests, and
    any resolution path predating C2.3); ``src/access_policy.py`` falls back
    to the owner identity in that case, which reproduces the exact pre-C2.3
    behavior — every REAL production construction site
    (``app/auth/pat_resolver.py``) always supplies both, derived from the
    chat session's own stored ``user_email`` (server-side, set at session
    creation), never from a client-supplied claim, so this fallback is never
    exercised there.
    """

    internal_tables_reachable: ClassVar[bool] = True

    session_id: str
    agent_id: str
    owner_user_id: str
    owner_email: str
    intersection: dict[str, frozenset[str]]
    caller_user_id: str | None = None
    caller_email: str | None = None
    action_mode: bool = False


@dataclass(frozen=True)
class DataAppViewerPrincipal:
    """Auth subject of a hosted data app querying Agnes AS ITS VIEWER.

    Minted per proxied request by ``app.auth.data_app_viewer`` only for an
    app whose ``data_identity`` is ``'viewer'`` (``src.data_apps.identity``),
    and resolved by ``app.auth.pat_resolver`` from the short-lived
    ``X-Agnes-Viewer-Token`` the container forwards as its bearer.

    Effective authority = ``owner ∩ viewer`` (``src.grant_intersection.
    compute_viewer_intersection``), rebuilt live on every request and never
    the Admin god-mode short-circuit on either side:

    - the VIEWER never exceeds their own grants — the whole point of viewer
      mode versus the default "sharing is publication" owner mode;
    - the viewer never exceeds the OWNER's grants either — the app is
      owner-authored code that sees every response, so a better-privileged
      viewer would otherwise be a lens the owner could use to read tables the
      owner cannot.

    Row-level access policies (``src/access_policy.py``) bind ``$user_*`` to
    the ``viewer_*`` identity; audit attribution (``identity_for_audit``)
    names the viewer too. ``owner_*`` is kept alongside so a consumer can
    still say whose app ran the query. Same "restriction, never elevation"
    shape as :class:`AgentPrincipal`.
    """

    #: NO internal-table carve-out: this principal runs inside owner-authored
    #: code, so a table absent from both the owner's and the viewer's grants
    #: must stay unreadable — the intersection is the whole authority (Devin
    #: Review on #2383, "viewer tokens bypass internal-table grants").
    internal_tables_reachable: ClassVar[bool] = False

    slug: str
    app_id: str
    owner_user_id: str
    owner_email: str
    viewer_user_id: str
    viewer_email: str
    intersection: dict[str, frozenset[str]]
    chat_session_id: str | None = None


@dataclass(frozen=True)
class ChannelPrincipal:
    internal_tables_reachable: ClassVar[bool] = False

    session_id: str
    channel_id: str
    thread_id: str
    agent_id: str
    member_user_ids: tuple[str, ...]
    turn_id: str
    attempt: int
    actor_user_id: str
    intersection: dict[str, frozenset[str]]


@dataclass(frozen=True)
class MonitoringPrincipal:
    internal_tables_reachable: ClassVar[bool] = False

    evaluation_id: str
    set_id: str
    attempt_token: str
    agent_id: str
    member_user_ids: tuple[str, ...]
    intersection: dict[str, frozenset[str]]
    personal_user_id: str | None = None
    personal_email: str | None = None


Principal = Union[AgentPrincipal, DataAppViewerPrincipal, ChannelPrincipal, MonitoringPrincipal]

#: Runtime companion to :data:`Principal` for ``isinstance`` checks —
#: ``isinstance(x, Principal)`` is a TypeError on a ``typing.Union``. Every
#: seam that means "restricted principal" MUST test against this tuple, never
#: against a single member, so adding another principal kind cannot silently
#: leave a seam behind (``DataAppViewerPrincipal`` was the third; the one seam
#: that had hard-coded the original pair — ``can_access_session`` — denied it
#: everywhere until it was moved onto this tuple). Checks that are deliberately co-drive-specific (the
#: participant bookkeeping in ``app/api/chat_copresence.py``, the resolver's
#: construction site in ``app/auth/pat_resolver.py``) keep naming
#: ``SessionPrincipal`` directly — that is the signal they are NOT a
#: restricted-principal seam.
PRINCIPAL_TYPES: tuple[type, ...] = (
    AgentPrincipal,
    DataAppViewerPrincipal,
    ChannelPrincipal,
    MonitoringPrincipal,
)
