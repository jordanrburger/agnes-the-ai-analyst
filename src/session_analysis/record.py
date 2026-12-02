"""The input contract for facet extraction — one conversation, one record.

Both corpora normalize into this shape before anything else happens. The
record carries RAW signals (messages, counts, recorded error status, explicit
feedback); every derived facet is computed downstream in ``deterministic.py``
so the derivation is written and tested exactly once rather than per driver.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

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

OUTCOME_TYPE_DEFINITIONS = {
    "query-result": "the user got data back: a number, table, list or chart answering their question",
    "code-snippet": "the user got code, SQL or a script to run or adapt themselves",
    "explanation": "the user got an explanation of a concept, a result, a document or how something works",
    "configuration": "a setting, connector, agent, schedule or other configuration was created or changed",
    "plan-outline": "the user got a plan, design, outline or written draft rather than finished work",
    "error-resolution": "an error or broken behaviour the user brought was diagnosed or fixed",
    "data-app": "a data app, dashboard or other hosted artifact was built or changed",
    "other": "none of the above, or nothing was produced",
}
OUTCOME_TYPES = tuple(OUTCOME_TYPE_DEFINITIONS)

FAILURE_TYPE_DEFINITIONS = {
    "capability_gap": "the assistant lacked the data, access, tool or skill the request needed",
    "tool_error": "a tool or query the assistant ran failed and the assistant did not recover",
    "misunderstanding": "the assistant answered a different question from the one the user asked",
    "incomplete_response": "the assistant addressed only part of the request, or stopped before finishing",
    "user_abandoned": "the user stopped replying before the task was done, with no sign it was resolved",
    "abrupt_termination": "the conversation ended mid-task, on a tool result or a cut-off reply",
    "quality_issue": "the assistant finished but the answer was wrong, unsupported or poor",
    "context_overflow": "the conversation grew too long for the model to continue",
    "rate_limit_error": "the run hit a rate or usage limit",
    "technical_error": "the platform itself failed: authentication, a crash, a timeout",
    "other": "a failure none of the above describes",
}
FAILURE_TYPES = tuple(FAILURE_TYPE_DEFINITIONS)

SENTIMENT_DEFINITIONS = {
    "no_reaction": (
        "the user sent nothing after their request, or nothing that shows how they took the answers. "
        "This is the default and is never the same as neutral"
    ),
    "positive": "thanks, praise, acceptance, or building on an answer approvingly",
    "neutral": "further engaged turns, such as follow-up questions, that show no feeling either way",
    "negative": "the user says an answer is wrong, unhelpful or not what they asked, or corrects it once",
    "frustrated": "repeated correction, restating the same request, an escalating tone, or giving up",
}
SENTIMENTS = tuple(SENTIMENT_DEFINITIONS)

NO_REACTION = "no_reaction"

MULTI_TURN_MIN_TURNS = 2

#: Which reconciliation rule decided ``task_succeeded``. Stored on the row so
#: a surprising verdict is always traceable to the rule that produced it.
SUCCESS_SIGNAL_SOURCES = (
    "explicit_feedback",
    "external_outcome",
    "recorded_error",
    "run_end",
    "abrupt_termination",
    "long_engaged",
    "llm_verdict",
    "probe",
)

#: Bump ONLY for a deliberate prompt change — it invalidates every cached
#: facet row and reprocesses the whole backlog at real LLM cost.
PROMPT_VERSION = 2
SIGNALS_PROMPT_VERSION = 5
PERSONAL_SIGNALS_PROMPT_VERSION = 7


def facets_prompt_version(*, knowledge_signals: bool, personal_signals: bool = False) -> int:
    if not knowledge_signals:
        return PROMPT_VERSION
    return PERSONAL_SIGNALS_PROMPT_VERSION if personal_signals else SIGNALS_PROMPT_VERSION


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

STOPPED_RUN_TO_FAILURE = {
    "timed_out": "abrupt_termination",
    "budget_exhausted": "rate_limit_error",
    "max_turns": "abrupt_termination",
    "context_exhausted": "context_overflow",
    "error": "technical_error",
    "interrupted": "abrupt_termination",
    "output_truncated": "abrupt_termination",
}

_SPEAKER_ROLES = frozenset({"user", "assistant"})


@dataclass(frozen=True)
class Message:
    """One turn of the conversation, already flattened to text."""

    role: str
    content: str
    by_other_person: bool = False
    by_agent: bool = False
    author_user_id: str | None = None
    turn_id: str = ""


@dataclass(frozen=True)
class ToolResult:
    tool_name: str
    output: str
    input: str = ""
    turn_id: str = ""
    is_error: bool = False


def tool_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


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
    unattended: bool = False
    last_turn_tool_names: tuple[str, ...] = ()
    run_end_reason: str | None = None
    delivered_result: str | None = None
    delivery_readiness: str | None = None
    tool_results: tuple[ToolResult, ...] = ()
    public_host: str | None = None
    reattributed_prompts: int = 0

    @property
    def has_error(self) -> bool:
        """True when the instance RECORDED an error, not when one was inferred.

        This is the signal the reconciliation trusts as a hard override —
        see ``reconcile.py``.
        """
        return bool(self.error_types) or self.last_run_status == "error"

    @property
    def run_stopped(self) -> bool:
        return self.run_end_reason in STOPPED_RUN_TO_FAILURE

    @property
    def has_conversation(self) -> bool:
        return any(m.role in _SPEAKER_ROLES and m.content.strip() for m in self.messages)
