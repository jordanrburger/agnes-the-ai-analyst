"""Chat-feature shared dataclasses and enums (referenced cross-module)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional

CHAT_SESSION_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def validate_chat_session_id(value: object) -> str:
    if not isinstance(value, str) or CHAT_SESSION_ID_RE.fullmatch(value) is None:
        raise ValueError("invalid chat session id")
    return value


# Relay protocol version the in-sandbox loopback relay speaks (chat sandbox
# secret broker, ticket_push stdin contract — see app.chat.manager). Bumped
# whenever that stdin frame contract changes. Persisted on
# ``ChatSession.relay_protocol_version`` (written by
# ``ChatRepository.set_sandbox_ref`` / ``_push_ticket_frame``) so
# ChatManager's resume-vs-respawn decision (``_resume_from_row`` /
# ``_resume_live``) survives a process restart: NULL/absent or a value below
# this constant means the session's last-known runner is unknown/legacy
# (pre-migration row, or refs never reconnected), so resume is refused and a
# fresh spawn is forced instead — that spawn always starts a current-protocol
# runner and pushes its own ticket. Lives here (not app.chat.manager) so
# lower-level modules (persistence, the PG repo) can reference it without an
# import cycle back into manager.py.
RELAY_PROTOCOL_VERSION = 1


class Surface(str, Enum):
    WEB = "web"
    SLACK_DM = "slack_dm"
    SLACK_THREAD = "slack_thread"
    TEAMS_DM = "teams_dm"
    API = "api"
    CHANNEL = "channel"


class SessionState(str, Enum):
    NEW = "NEW"
    ACTIVE = "ACTIVE"
    IDLE = "IDLE"
    PAUSED = "PAUSED"
    DEAD = "DEAD"


@dataclass
class ChatSession:
    id: str
    user_email: str
    surface: Surface
    slack_channel_id: Optional[str]
    slack_thread_ts: Optional[str]
    title: Optional[str]
    started_at: datetime
    last_message_at: Optional[datetime]
    message_count: int
    archived: bool
    is_co_session: bool = False
    ephemeral: bool = False
    # Sandbox lifecycle refs (pause/resume). Nullable; cleared on real kill.
    # NOTE: never index these columns — DuckDB 1.5.3 FK+index bug (src/db.py).
    sandbox_id: Optional[str] = None
    runner_pid: Optional[int] = None
    sandbox_paused_at: Optional[datetime] = None
    # Owning agent profile (v96 `agents` table). Nullable — pre-v96 rows and
    # any session created outside the default-agent attribution path (e.g.
    # co-session forks) have no agent_id. NOTE: never index this column —
    # same DuckDB 1.5.3 FK+index bug as the sandbox fields above.
    agent_id: Optional[str] = None
    # Relay protocol version of the runner these sandbox refs point at (Tier
    # 1 restart-invariant reuse). NULL means unknown/legacy — see
    # RELAY_PROTOCOL_VERSION's docstring above.
    relay_protocol_version: Optional[int] = None
    # When the user pinned this conversation in the history panel; None = not
    # pinned. A timestamp rather than a bool so pins order most-recent-first.
    # NOTE: never index this column — same DuckDB 1.5.3 FK+index bug as above,
    # and this one is UPDATEd on every pin/unpin (i.e. after messages exist).
    pinned_at: Optional[datetime] = None
    #: The authoring profile this session was created with (`app.chat.profiles`)
    #: and what it is authoring — today the `agents.id` the agent builder is
    #: editing. A builder conversation belongs to the thing it builds, not to
    #: the user's chat history: the rail hides these and the builder finds its
    #: own again by (owner, profile, subject). Postgres-only under the A3
    #: ratchet — both read back None on the frozen DuckDB app-state backend,
    #: which degrades to the pre-0145 behaviour rather than failing.
    profile: Optional[str] = None
    profile_subject_id: Optional[str] = None
    #: Track C7 delegation depth: 0 for an ordinary session, 1 for a session
    #: created as a delegate target (which may not delegate further). None
    #: means unknown — every row on the frozen DuckDB app-state backend (A3,
    #: no column) and a Postgres row that predates the column and could be a
    #: delegate child. ``ChatManager._delegation_depth_of`` treats unknown as
    #: "may not delegate" for an agent-API session, and as 0 otherwise.
    delegation_depth: Optional[int] = None
    memory_off: Optional[bool] = None
    #: The server-owned binding of an `artifact-companion` conversation
    #: (0171): `{"artifact_id": <ref as given>, "version": int, "agent_id":
    #: <pin or None>}` — what every turn, spawn and resume of that session is
    #: re-validated against (`app/chat/artifact_companion.py`). None for
    #: every other session. Postgres-only under the A3 ratchet: the frozen
    #: DuckDB app-state backend refuses to create a session carrying one and
    #: reads None back for every row.
    profile_context: Optional[dict] = None
    origin: Optional[str] = None
    private_since: datetime | None = None
    knowledge_repository_touched_at: datetime | None = None
    delegated_from: str | None = None
    agent_thread: str | None = None
    thread_agent_post_seq: int = 0
    thread_read_seq: int = 0
    thread_segment_started_at: datetime | None = None
    thread_segment_token_base: int = 0
    thread_closed_at: datetime | None = None
    thread_created_by: str | None = None
    channel_thread_id: str | None = None


@dataclass
class ChatMessage:
    id: str
    session_id: str
    role: str
    content: str
    tool_calls: Optional[list[dict]]
    tokens_in: Optional[int]
    tokens_out: Optional[int]
    model: Optional[str]
    created_at: datetime
    sender_email: Optional[str] = None
    #: The turn's ordered [{type:'text'|'tool', …}] shape — what keeps prose
    #: and tool calls interleaved across a reload, and what lets a replayed
    #: tool card show its real outcome (app/chat/message_parts.py). None on a
    #: row written before schema v123; `tool_calls` is its positionless
    #: projection and remains the fallback for those.
    parts: Optional[list[dict]] = None
    #: Prompt-cache halves of the turn's usage, recorded so a session's real
    #: cost can be MEASURED rather than modelled (src/llm_pricing.py prices
    #: all four token kinds). `tokens_in` counts UNCACHED input only, so
    #: without these two a long session's context volume is unknowable after
    #: the fact. Postgres app-state only — the frozen DuckDB backend has no
    #: column for them (A3) and leaves them None, which the cost readout
    #: reports as unavailable rather than as zero.
    cache_read_tokens: Optional[int] = None
    cache_creation_tokens: Optional[int] = None
    #: The chat turn that produced this row — the same id `usage_turns.
    #: turn_uuid` and `llm_calls.turn_id` carry (design 2026-09-08 §3.2,
    #: migration 0117). Postgres app-state only, same reasoning as the
    #: cache columns above: NULL on the frozen DuckDB backend, which drops
    #: the value on write.
    turn_id: Optional[str] = None
    #: The web client's own id for the submit this user row came from
    #: (``user_msg.client_msg_id``, migration 0133): what lets a tab that
    #: lost its socket mid-submit tell ITS row from another tab's identical
    #: prompt when it asks what landed (TEAG-126). Postgres app-state only,
    #: same reasoning as ``turn_id``; None for every row from a surface that
    #: has no such id (Slack, the agent API) and on the frozen DuckDB backend.
    client_msg_id: Optional[str] = None

    #: The turn's LLM latency, summed over its completions by the secret
    #: broker (app/chat/turn_usage.py): how many completions the turn made,
    #: their total wall time and their total time-to-first-byte. Postgres
    #: app-state only (migration 0117), same NULL-means-unrecorded rule as
    #: the prompt-cache columns above.
    llm_calls: Optional[int] = None
    llm_duration_ms: Optional[int] = None
    llm_ttfb_ms: Optional[int] = None


@dataclass
class ConversationHead:
    first_question: str
    questions: int
    last_speaker: str | None


@dataclass
class SessionParticipant:
    id: str
    session_id: str
    user_email: str
    user_id: str
    role: str  # 'owner' | 'collaborator'
    joined_at: Optional[datetime]
    left_at: Optional[datetime]  # None = active


@dataclass
class UserWorkdir:
    user_email: str
    last_init_at: Optional[datetime]
    marketplace_sha: Optional[str]
    initial_workspace_sha: Optional[str]
    agnes_version_at_init: Optional[str]


class DuplicateClientMessage(Exception):
    """A user row for this ``(session_id, client_msg_id)`` already exists —
    the partial unique index of migration 0133 refused a second one. Raised
    by the Postgres repository so the manager can drop the submit as the
    duplicate it is (the client is acknowledged with ``duplicate: true``)
    instead of failing the send; the frozen DuckDB backend has no such
    index and never raises it."""

    def __init__(self, session_id: str, client_msg_id: str) -> None:
        super().__init__(f"user message {client_msg_id!r} already persisted in session {session_id!r}")
        self.session_id = session_id
        self.client_msg_id = client_msg_id
