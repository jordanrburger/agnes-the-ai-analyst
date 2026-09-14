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
    "recorded_error",
    "abrupt_termination",
    "long_engaged",
    "llm_verdict",
)

#: Bump ONLY for a deliberate prompt change — it invalidates every cached
#: facet row and reprocesses the whole backlog at real LLM cost.
PROMPT_VERSION = 1

#: Error categories that mean the run could not continue, as opposed to a
#: recoverable hiccup. Kept narrow on purpose.
TERMINAL_ERROR_TYPES = frozenset({"rate_limited", "context_overflow", "auth_error"})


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
    #: The analyst corpus has no equivalent and always passes None.
    explicit_feedback_rating: int | None
    total_tokens: int | None
    total_cost: float | None
    primary_model: str | None

    @property
    def has_error(self) -> bool:
        """True when the instance RECORDED an error, not when one was inferred.

        This is the signal the reconciliation trusts as a hard override —
        see ``reconcile.py``.
        """
        return bool(self.error_types) or self.last_run_status == "error"
