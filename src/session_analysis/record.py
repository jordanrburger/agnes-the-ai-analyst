"""The input contract for facet extraction — one conversation, one record.

Both corpora normalize into this shape before anything else happens. The
record carries RAW signals (messages, counts, recorded error status, explicit
feedback); every derived facet is computed downstream in ``deterministic.py``
so the derivation is written and tested exactly once rather than per driver.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

#: Corpus discriminator. Part of the primary key, so a chat thread and an
#: analyst session can never collide on id.
SOURCES = ("chat", "analyst")

TASK_CATEGORIES = (
    "data-analysis",
    "sql-authoring",
    "pipeline-ops",
    "semantic-modeling",
    "agent-config",
    "platform-admin",
    "docs-qa",
    "troubleshooting",
    "other",
)

OUTCOME_TYPES = (
    "query-result",
    "code-snippet",
    "explanation",
    "configuration",
    "plan-outline",
    "error-resolution",
    "data-app",
    "other",
)

FAILURE_TYPES = (
    "capability_gap",
    "tool_error",
    "misunderstanding",
    "incomplete_response",
    "user_abandoned",
    "abrupt_termination",
    "quality_issue",
    "context_overflow",
    "rate_limit_error",
    "technical_error",
    "other",
)

SENTIMENTS = ("positive", "neutral", "negative", "frustrated")

#: Which reconciliation rule decided ``task_succeeded``. Stored on the row so
#: a surprising verdict is always traceable to the rule that produced it.
SUCCESS_SIGNAL_SOURCES = (
    "explicit_feedback",
    "external_outcome",
    "recorded_error",
    "abrupt_termination",
    "long_engaged",
    "llm_verdict",
)

#: Bump ONLY for a deliberate prompt change — it invalidates every cached
#: facet row and reprocesses the whole backlog at real LLM cost.
PROMPT_VERSION = 1
SIGNALS_PROMPT_VERSION = 3


def facets_prompt_version(*, knowledge_signals: bool) -> int:
    return SIGNALS_PROMPT_VERSION if knowledge_signals else PROMPT_VERSION


def already_extracted(cached: tuple | None, conversation_end, version: int = PROMPT_VERSION) -> bool:
    """Does a stored facet row already cover this conversation state?

    A row has TWO freshness dimensions and both matter. ``conversation_end``
    orders the states of a conversation; ``prompt_version`` orders extraction
    generations OF one state. This is the shared answer for both corpora —
    the drivers differ in how they find conversations, never in what counts
    as already done.

    "Already covered" means the stored row is at this generation **or a newer
    one**. Comparing the pair for exact equality (what both drivers did
    before) treats a NEWER stored generation as stale and re-extracts it: an
    old worker still running during a prompt rollout would pay for a call,
    find its write refused by the repository's freshness guard, and repeat
    that every tick. A row extracted by a newer prompt than mine is not
    stale — it is ahead of me.
    """
    if cached is None:
        return False
    stored_end, stored_version = cached
    if stored_end != conversation_end:
        return False
    return stored_version is not None and stored_version >= version


#: Error categories that mean the run could not continue, as opposed to a
#: recoverable hiccup. Kept narrow on purpose.
TERMINAL_ERROR_TYPES = frozenset({"rate_limited", "context_overflow", "auth_error"})

_SPEAKER_ROLES = frozenset({"user", "assistant"})


@dataclass(frozen=True)
class Message:
    """One turn of the conversation, already flattened to text."""

    role: str
    content: str


@dataclass(frozen=True)
class ConversationRecord:
    """One conversation, normalized from either corpus.

    ``transcript`` is the readable, already-bounded text the LLM sees.
    Drivers are responsible for truncating it; ``prompt.py`` truncates again
    defensively, because a driver that forgets is a cost incident, not a
    formatting bug.
    """

    source: str
    thread_id: str
    conversation_start: datetime | None
    conversation_end: datetime | None
    transcript: str
    messages: tuple[Message, ...]
    turn_count: int
    message_count: int
    tool_call_count: int
    tool_names: tuple[str, ...]
    tool_error_count: int
    last_run_status: str | None
    error_types: tuple[str, ...]
    #: -1 / +1 from ``chat_message_feedback``; None when the user said nothing.
    #: Human rows only (``source='user'``) — an external outcome is a
    #: different signal with its own rung. The analyst corpus has no
    #: equivalent and always passes None.
    explicit_feedback_rating: int | None
    total_tokens: int | None
    total_cost: float | None
    primary_model: str | None
    #: -1 / +1 from the ``chat_message_feedback`` rows with
    #: ``source='external_outcome'`` — what happened to the work after the
    #: conversation (a pull request merged, closed, reverted), reported by
    #: ``POST /api/v1/agents/{slug}/runs/{run_id}/outcome``. Within one run the
    #: latest wins (a timeline: merged, then reverted, is a failure); across
    #: runs the merge is pessimistic (independent work). Defaults to None so
    #: a driver without the signal — the analyst corpus — need not know it.
    external_outcome_rating: int | None = None
    user_id: str | None = None
    agent_id: str | None = None
    tool_error_count_by_name: dict[str, int] | None = None

    @property
    def has_error(self) -> bool:
        """True when the instance RECORDED an error, not when one was inferred.

        This is the signal the reconciliation trusts as a hard override —
        see ``reconcile.py``.
        """
        return bool(self.error_types) or self.last_run_status == "error"

    @property
    def has_conversation(self) -> bool:
        return any(m.role in _SPEAKER_ROLES and m.content.strip() for m in self.messages)
