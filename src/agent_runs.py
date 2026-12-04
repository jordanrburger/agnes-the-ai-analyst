"""Vocabulary and helpers for ``agent_runs`` — the record of an agent run.

One row per agent execution, whatever triggered it. Wave 1 wrote the rows
for the two paths that dispatch through the ``agent_response`` job queue —
``POST /responses`` (manual or API) and a due ``agent_schedules`` row —
and #2594 added the third: a turn taken in CHAT against an agent-bound
session (``app/chat/agent_run_chat.py``). That one was the surface most
people actually use, and it left no row at all while ``GET
/api/v1/agents/{slug}/usage`` happily counted its tokens, so the two
metering surfaces disagreed and an agent used daily read as an agent that
had never run. A ``delegation`` still gets NO row and is not claimed to:
a child session in another agent's conversation is created directly rather
than through that queue, so it has neither a dispatch nor a close seam to
hook. The trigger kind is reserved below and every read surface already
accepts it, so wiring it later adds rows without changing any contract. Wave
1 of
``docs/superpowers/specs/2026-09-09-agent-operations-surface-design.md``:
the row is the thing every later surface (the rail's attention badge, the
per-agent runs table, the CLI/MCP run tools) is a projection of.

This module holds the two closed vocabularies and the derived predicates so
the repository, the write path (``app/api/agent_schedules.py``,
``app/api/agent_runtime.py``, ``app/worker/runtime.py``) and the read
endpoints share ONE definition rather than three copies of a status string.

Storage is Postgres-only (A3 PG-first ratchet, ``CLAUDE.md`` -> "Dual-backend
discipline"): ``src/repositories/agent_runs_pg.py`` with no DuckDB sibling.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import timedelta
from typing import Any
from urllib.parse import quote

#: What started the run. Closed set — the read surfaces label rows from it,
#: so a new kind is a deliberate addition, never an ad-hoc string.
TRIGGER_KINDS = frozenset(
    {
        "manual",  # the owner (or a user the agent is shared with) asked
        # A turn typed at the agent in a conversation — web chat, Slack,
        # Telegram. Deliberately its OWN kind rather than folded into
        # `manual`: both are "a person asked", but only one of them had a
        # person watching the answer arrive, and that difference decides
        # whether a bad outcome is worth interrupting someone over (see
        # `app/chat/agent_run_chat.py`). Keeping them apart also keeps
        # `?trigger_kind=` a useful filter — "what did the API do last
        # night" stops being drowned by every chat message.
        "chat",
        "schedule",  # an `agent_schedules` row came due
        "webhook",  # an inbound trigger fired (reserved, wave 4)
        # Reserved: delegation does not go through the `agent_response` job
        # queue, so wave 1 writes no row for it (module docstring above).
        "delegation",  # another agent delegated one sub-request to this one
        "api",  # a PAT-authenticated `POST /responses` from outside
        "event",
        "task",
    }
)

#: The kinds where NOBODY was watching the answer arrive — a schedule came
#: due, a webhook fired, another agent delegated. A failure of one of these is
#: what the rail's attention badge exists to carry: it happened at 3am and
#: nothing else on any screen will ever mention it. The other kinds — `manual`,
#: `chat`, `api` — all had a person (or a caller) in front of the result, and
#: counting their failures in the same badge sent the reader to /agents/
#: activity to find a run that has no schedule row to be found under.
#: `app.chat.agent_display` labels conversations from these same kinds
#: "Automated"; one definition, two uses.
UNATTENDED_TRIGGER_KINDS = frozenset({"schedule", "webhook", "delegation", "event", "task"})

#: The kinds the rail's attention badge counts: the unattended kinds that
#: have a SURFACE — a row on /agents/schedules a reader can open, pause, edit
#: or dismiss from. Today that is `schedule` alone. `webhook` and `delegation`
#: are reserved and record no run yet; when they do, they join here together
#: with the row that shows them, never before it. A badge that counts a run
#: the page cannot show is a number pointing at nothing, which is the one
#: thing a badge must never do — and the only verb such a row could offer was
#: Dismiss, which is not a reason to interrupt anyone.
ATTENTION_TRIGGER_KINDS = frozenset({"schedule"})

#: Lifecycle of one run.
#:
#: ``queued``           opened at dispatch, no worker has claimed it yet
#: ``running``          a worker claimed it
#: ``succeeded``        finished and produced an answer
#: ``failed``           finished with an error
#: ``needs_input``      the agent asked its owner something (wave 3)
#: ``needs_attention``  finished (an answer WAS produced), but an unattended
#:   turn's approval gate auto-denied at least one tool call nobody could
#:   answer for — see the module docstring's "unattended denial" note. A
#:   run in this state is honest that the agent's owner never got to weigh
#:   in on a refusal that may have changed what it did, which a bare
#:   ``succeeded`` would hide entirely.
#: ``cancelled``        stopped on request
#: ``expired``          parked on a question nobody answered in time (wave 3)
RUN_STATUSES = frozenset(
    {
        "queued",
        "running",
        "succeeded",
        "failed",
        "needs_input",
        "needs_attention",
        "cancelled",
        "expired",
    }
)

#: Statuses that no longer move on their own.
TERMINAL_STATUSES = frozenset({"succeeded", "failed", "needs_attention", "cancelled", "expired"})

#: Statuses that put a run in front of its owner. ``needs_input`` is a
#: question waiting for an answer; ``failed`` is a problem waiting to be
#: looked at; ``needs_attention`` is a run that finished but auto-denied a
#: tool call nobody was there to approve. They are deliberately DIFFERENT
#: states rather than one flag — each carries its own glyph and copy on
#: every surface (design note §4.2), and collapsing them loses the
#: distinction that makes the signal worth acting on.
ATTENTION_STATUSES = frozenset({"needs_input", "failed", "needs_attention"})

ACTIVE_STATUSES = frozenset({"queued", "running"})

STUCK_AFTER = timedelta(hours=1)

COMPLETION_EXECUTOR_END = "executor_end"
COMPLETION_NOT_SUBMITTED = "not_submitted"
COMPLETION_UNVERIFIED = "unverified"
COMPLETIONS = frozenset({COMPLETION_EXECUTOR_END, COMPLETION_NOT_SUBMITTED, COMPLETION_UNVERIFIED})
VERIFIED_COMPLETIONS = frozenset({COMPLETION_EXECUTOR_END, COMPLETION_NOT_SUBMITTED})


def completion_verified(completion: object) -> bool:
    return completion in VERIFIED_COMPLETIONS


#: The ``acknowledged_by`` a run gets when a LATER run of the same schedule
#: succeeded — nobody dismissed it, the problem answered itself. Stored in the
#: same column a person's dismissal uses, so every reader that already honours
#: ``acknowledged_at`` (the badge, the rows, the list, the API) agrees without
#: learning a second rule. Not a user id: it can never match one.
SUPERSEDED_BY = "system:superseded"


def asks_owner(row: Mapping[str, Any]) -> bool:
    """Whether this run is one of those asking its OWNER — the per-row form of
    the badge's own predicate (`agent_runs_pg._ATTENTION_SQL`).

    `needs_attention` answers "is this run unresolved"; this answers "is it
    in the set the rail badge, the Needs-you panel and every Dismiss count".
    They differ on purpose for runs someone was present for — a chat turn, an
    API call, a schedule run a person started with Run now — which are failed
    and unacknowledged yet not news to anyone. Every surface that shows a
    "needs you" mark or a Dismiss keys off THIS, so no page can mark a run the
    badge is not counting. The one clause SQL has and this cannot — "its
    schedule still exists" — is a join; a caller showing a deleted schedule's
    run has no row for it anyway. `tests/db_pg/test_agent_runs_pg.py` pins
    the two definitions to the same answer on the same runs.
    """
    if not needs_attention(row) or row.get("trigger_kind") not in ATTENTION_TRIGGER_KINDS:
        return False
    return not (row.get("trigger_kind") == "schedule" and row.get("triggered_by_user_id"))


_FIX_REQUESTS = {
    "approvals": "Allow the tool {tool} for your unattended runs. Your last run stopped because it needed it.",
    "approvals_any": "Which tools do you need me to allow for your unattended runs?",
    "execution": "Raise your run budget. Your last run stopped because it used it up.",
}
_MONTHLY_CAP_REQUEST = (
    "Raise the monthly token cap of my agent with the id {agent}. "
    "It used up this month's budget and cannot answer until the cap is higher."
)


#: What fixes a failed or waiting run, by the code it ended with — the "Fix →"
#: beside every failure on the Schedules tab. Each entry is
#: ``(kind, label, section)``:
#:
#: - ``retry``: usually temporary — the way out is to try again, via Run now;
#: - ``admin``: not the owner's to fix — say who can, with no link.
#:
#: The codes are the ones `app/chat/agent_run_close.py` records: its own
#: (`schema_validation_failed`, `wait_exhausted`, `job_failed`) and the chat
#: engine's error kinds it passes through. Anything not listed falls back to
#: the conversation (when there is one) or the agent — see `fix_for`. Causes
#: that reach a run only as free text (a refused data scope, an expired
#: sign-in) are deliberately NOT guessed from the message.
FIX_ACTIONS: dict[str, tuple[str, str, str | None, str | None]] = {
    "run_budget_exhausted": ("section", "Raise budget", "execution", "It hit its per-run budget"),
    "budget_exhausted": ("section", "Raise budget", "boundaries", "It used up its monthly budget"),
    "engine_approval_failed": ("retry", "Try again", None, "Your approval didn't reach it"),
    "daily_budget": ("admin", "Ask an admin", None, "The workspace's daily AI budget is used up"),
    "max_session_tokens": ("retry", "Try again", None, "The conversation got too long"),
    "rate_limit": ("retry", "Try again", None, "The model was busy"),
    "server_restarting": ("retry", "Try again", None, "Agnes was restarting"),
    "subprocess_crashed": ("retry", "Try again", None, "Its sandbox stopped"),
    "runner_exception": ("retry", "Try again", None, None),
    "engine_session_unusable": ("retry", "Try again", None, None),
    "engine_error": ("retry", "Try again", None, None),
    "turn_idle_timeout": ("retry", "Try again", None, "The agent stopped responding"),
    "wait_exhausted": ("retry", "Open conversation", None, "It may have finished"),
    "human_input_timeout": ("retry", "Try again", None, "Nobody answered in time"),
    "start_deadline_passed": ("retry", "Try again", None, "It waited too long to start"),
    "tool_budget_stalled": ("retry", "Continue in chat", None, "It hit its tool-call limit"),
}


def fix_for(row: Mapping[str, Any], agent_id: str | None = None) -> dict[str, Any] | None:
    """The one next step for a run that failed or is waiting, or None.

    ``{"kind": "section"|"retry"|"admin"|"conversation"|"agent", "label", "href", "reason"}``
    — ``href`` is null for ``retry`` (the client offers Run now) and ``admin``;
    ``label`` is the verb on the button and ``reason`` the short why, or null.
    A question (`needs_input`) is answered in its conversation; a flagged run
    (`needs_attention`: a tool call refused while nobody could approve it) is
    fixed by allowing that tool. Everything else goes through `FIX_ACTIONS`,
    then falls back to the conversation, then to the agent — so a failure
    always has somewhere to go, even for a code nobody has mapped yet.
    """
    status = row.get("status")
    if status not in ATTENTION_STATUSES:
        return None
    agent = agent_id or row.get("agent_id")
    session = row.get("session_id")

    def agent_link(section: str | None, tool: str | None = None) -> str | None:
        if not agent:
            return None
        href = f"/agents?open={quote(str(agent), safe='')}"
        if not section:
            return href
        if section == "boundaries":
            return "/chat?q=" + quote(_MONTHLY_CAP_REQUEST.format(agent=agent), safe="")
        href += f"&section={section}"
        if tool:
            href += "&tool=" + quote(tool, safe="")
        request = _FIX_REQUESTS.get("approvals_any" if section == "approvals" and not tool else section)
        return href + "&ask=" + quote(request.format(tool=tool), safe="") if request else href

    if status == "needs_input" and session:
        return {
            "kind": "conversation",
            "label": "Answer",
            "href": f"/chat?session={quote(str(session), safe='')}",
            "reason": None,
        }
    if status == "needs_attention":
        tool = row.get("attention_tool")
        name = tool_parts(tool)[1] if tool else None
        return {
            "kind": "section",
            "label": f"Allow {name}" if name else "Allow the tool",
            "href": agent_link("approvals", str(tool) if tool else None),
            "reason": denial_reason(tool),
        }
    action = FIX_ACTIONS.get(str(row.get("error_code") or ""))
    if action is not None:
        kind, label, section, reason = action
        href = agent_link(section) if kind == "section" else None
        if kind == "retry" and row.get("error_code") in ("wait_exhausted", "tool_budget_stalled") and session:
            return {
                "kind": "conversation",
                "label": label,
                "href": f"/chat?session={quote(str(session), safe='')}",
                "reason": reason,
            }
        return {"kind": kind, "label": label, "href": href, "reason": reason}
    if session:
        return {
            "kind": "conversation",
            "label": "Open conversation",
            "href": f"/chat?session={quote(str(session), safe='')}",
            "reason": None,
        }
    return {"kind": "agent", "label": "Open agent", "href": agent_link(None), "reason": None}


def cleared_by(row: Mapping[str, Any]) -> str | None:
    """Who stopped this run asking: ``"person"``, ``"later_success"``, or
    ``None`` while it still asks (or never did). The wire form of
    ``acknowledged_by`` — the raw user id stays off it."""
    if row.get("acknowledged_at") is None:
        return None
    return "later_success" if row.get("acknowledged_by") == SUPERSEDED_BY else "person"


def needs_attention(row: Mapping[str, Any]) -> bool:
    """Whether this run is asking for its owner.

    DERIVED on every read, never stored. A boolean column would be a second
    source of truth for something ``status`` plus ``acknowledged_at`` already
    determine exactly, and the two would eventually disagree.
    """
    if row.get("status") not in ATTENTION_STATUSES:
        return False
    return row.get("acknowledged_at") is None


def unattended_denied_tool(result: Mapping[str, Any], status: str) -> str | None:
    """The first tool a run's turn auto-denied, when that flagged the run —
    stored as ``attention_tool`` so "Allow <tool>" can open the
    approvals list on it. ``status`` is the one ``unattended_denial_outcome``
    returned; any other run records none."""
    if status != "needs_attention":
        return None
    tool = result.get("unattended_denied_tool")
    return str(tool) if tool and tool != "unknown_tool" else None


_UNKNOWN_TOOL = "unknown_tool"
_LEGACY_DENIAL_PREFIX = "this run auto-denied"


def tool_parts(tool: str | None) -> tuple[str | None, str]:
    name = str(tool or "").strip()
    if name.startswith("mcp__"):
        _, _, name = name[len("mcp__") :].partition("__")
    service, dot, rest = name.partition(".")
    if not dot or not service or not rest:
        return None, name
    if service.islower():
        service = service[0].upper() + service[1:]
    lead = f"{service}_"
    if rest.lower().startswith(lead.lower()) and len(rest) > len(lead):
        rest = rest[len(lead) :]
    return service, rest


def denied_tool_phrase(tool: str | None) -> str:
    if not tool or tool == _UNKNOWN_TOOL:
        return "a tool"
    service, name = tool_parts(tool)
    if not name:
        return "a tool"
    return f"{service}'s {name} tool" if service else f"the {name} tool"


def denial_reason(tool: str | None, count: int = 1) -> str:
    more = f" and {count - 1} more" if count > 1 else ""
    who = "They" if count > 1 else "It"
    return f"Couldn't use {denied_tool_phrase(tool)}{more}. {who} needed your approval and nobody was there."


def attention_text(row: Mapping[str, Any]) -> str | None:
    reason = row.get("attention_reason")
    if row.get("scrubbed_at") is not None:
        return reason
    if row.get("status") == "needs_attention" and (
        not reason or str(reason).startswith(_LEGACY_DENIAL_PREFIX)
    ):
        return denial_reason(row.get("attention_tool"))
    return reason


def denied_tool(row: Mapping[str, Any]) -> str | None:
    if row.get("status") != "needs_attention" or row.get("scrubbed_at") is not None:
        return None
    return denied_tool_phrase(row.get("attention_tool"))


FAILURE_ATTENTION_REASONS: dict[str, str] = {
    "budget_exhausted": "It used up its monthly budget. Raise the monthly token cap in the agent's boundaries.",
    "run_budget_exhausted": "It hit its per-run budget. Raise the run budget in the agent's execution settings.",
}


def failure_attention_reason(error_code: str | None) -> str | None:
    return FAILURE_ATTENTION_REASONS.get(str(error_code or ""))


def unattended_denial_outcome(result: Mapping[str, Any], status: str) -> tuple[str, str | None]:
    """Demote a run about to close ``succeeded`` to ``needs_attention`` when
    its turn auto-denied a tool call nobody could approve.

    ``result`` is whatever shape the two closers already carry —
    ``app/chat/agent_run_close.py``'s job result and
    ``app/api/agent_runtime.py``'s synchronous ``run_one_shot`` result both
    thread ``unattended_denials``/``unattended_denied_tool`` through from
    ``app/chat/headless.py`` (itself reading them off the ``LiveSession``
    ``ChatManager._resolve_if_unattended`` stamped them on — see that
    method's docstring). Only ``succeeded`` is ever demoted: a run already
    ``failed`` already has its owner's attention through that status, and
    demoting it would erase the actual failure reason.

    Returns ``(status, attention_reason)`` — the second unchanged (``None``)
    unless a demotion happened, since ``close_run``/``close_by_job_id`` only
    ever overwrite ``attention_reason`` via ``COALESCE`` and must not clobber
    a reason a different code path already wrote (e.g. a question's text).
    """
    denials = result.get("unattended_denials") or 0
    if status != "succeeded" or not denials:
        return status, None
    return "needs_attention", denial_reason(result.get("unattended_denied_tool"), int(denials))


#: Cap on the stored one-line summary. Long enough for a real sentence,
#: short enough that a runs table row stays a row.
SUMMARY_MAX_CHARS = 280

_SENTENCE_ENDS = (". ", "! ", "? ")


def summarize_answer(answer: str | None) -> str | None:
    """A one-line "what it did" derived from the agent's own answer.

    Wave 1 takes the answer's first sentence (design note §11, decision 1:
    the leaning is an in-turn summary the agent writes itself, "falling back
    to the answer's first sentence" — this is that fallback, and it is what
    ships until the prompt scaffold asks for the better version). Deliberately
    NOT a second model call: a per-run summarization charge on every nightly
    run is a real cost, and a truncated first sentence is honest about being
    an excerpt.

    Plain string scanning, no regex: this runs over model output on every
    run close, and a linear-time scan cannot be made to backtrack
    (``.claude/skills/agnes-conventions/references/security.md``).
    """
    if not answer:
        return None
    # The first LINE, before any whitespace normalization. Order matters:
    # collapsing whitespace first would erase the newline and run a summary
    # line into the detail beneath it — which is the shape an agent's answer
    # most often has.
    lines = [candidate for candidate in answer.splitlines() if candidate.strip()]
    outside: list[str] = []
    fenced = False
    for candidate in lines:
        if candidate.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            outside.append(candidate)
    prose = [candidate for candidate in outside if not candidate.lstrip().startswith("|")]
    line = (prose or outside or lines or [""])[0]
    text = " ".join(line.split())
    if not text:
        return None
    cut = len(text)
    for end in _SENTENCE_ENDS:
        idx = text.find(end)
        if idx != -1:
            cut = min(cut, idx + 1)
    first = text[:cut].strip()
    if len(first) > SUMMARY_MAX_CHARS:
        return first[: SUMMARY_MAX_CHARS - 1].rstrip() + "…"
    return first or None


REPORT_KINDS = ("none", "findings", "question", "problem")
HEADLINE_MAX_CHARS = 140

RUN_REPORT_DIRECTIVE = (
    "Nobody is watching this run. Everything you write in it is shown to the person afterwards as its result, so "
    "write only the result: no notes to yourself about what you will do next or how you will word something. "
    "Close the run with a report of what it found, as a fenced block "
    "labelled run_report holding ONE JSON object: ```run_report\n"
    '{"kind": "none|findings|question|problem", "headline": "<one plain sentence, at most 140 characters>"}\n'
    "```\n"
    'Use "none" when there is nothing new or noteworthy (the person is not shown a result), "findings" when '
    'you found or produced something worth reading, "question" when you need the person to decide or answer '
    'something, and "problem" when you could not do what was asked. The headline says what happened, in the '
    "words of the person who reads it. This block is the one exception to any rule above about code fences or "
    "about what must come last: if you were also asked for a JSON outcome block, put run_report immediately "
    "before it; otherwise write it as the last thing."
)

_FAILED_KIND_BY_STATUS = {
    "failed": "problem",
    "needs_input": "question",
    "needs_attention": "question",
    "expired": "question",
    "cancelled": "none",
}


def clean_headline(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    line = " ".join(text.split())
    if not line:
        return None
    if len(line) > HEADLINE_MAX_CHARS:
        return line[: HEADLINE_MAX_CHARS - 1].rstrip() + "…"
    return line


def run_report(row: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """The stored report of a run, or the status-derived one for a row closed
    before reports were recorded."""
    kind, headline = row.get("report_kind"), row.get("headline")
    if kind is not None:
        return kind, headline
    derived_kind, derived_headline = report_for(row.get("status"), row.get("summary"))
    if derived_kind == "findings":
        derived_kind = None
    return derived_kind, headline or derived_headline


def report_for(
    status: str | None, summary: str | None, reported: Mapping[str, Any] | None = None
) -> tuple[str | None, str | None]:
    """``(report_kind, headline)`` of a closed run. The status decides every kind
    but a success: a run that failed or is waiting on a person is a problem or a
    question whatever it wrote about itself; a success reports its own kind, or
    ``findings`` when it wrote a summary and ``none`` when it wrote nothing."""
    if status is None or status in ACTIVE_STATUSES:
        return None, None
    reported = reported or {}
    headline = clean_headline(reported.get("headline")) or clean_headline(summarize_answer(summary))
    kind = _FAILED_KIND_BY_STATUS.get(status)
    if kind is None:
        asked = reported.get("kind")
        kind = asked if asked in REPORT_KINDS else ("findings" if summary else "none")
    return kind, headline


END_DETAIL_ENGINES = frozenset({"claude-code", "copilot", "kai-agent", "agnes-tools"})
END_DETAIL_LOCAL_CAUSES = frozenset(
    {
        "human_input_timeout",
        "cancel_requested",
        "budget_exhausted",
        "run_budget_exhausted",
        "turn_crashed",
        "turn_spend_fuse",
        "idle_timeout",
        "tool_call_budget",
        "max_turns",
        "model_policy_violation",
        "follow_up_merged",
        "awaiting_approval",
    }
)
END_DETAIL_RESULT_SUBTYPES = frozenset(
    {
        "success",
        "error_max_turns",
        "error_during_execution",
        "error_max_budget_usd",
        "error_max_structured_output_retries",
    }
)
END_DETAIL_STOP_REASONS = frozenset(
    {
        "end_turn",
        "max_tokens",
        "stop_sequence",
        "tool_use",
        "pause_turn",
        "refusal",
        "model_context_window_exceeded",
    }
)
END_DETAIL_TERMINAL_REASONS = frozenset({"completed", "max_turns", "aborted_streaming", "aborted_tools"})

END_REASONS = (
    "not_started",
    "waiting_for_input",
    "cancelled",
    "timed_out",
    "budget_exhausted",
    "max_turns",
    "context_exhausted",
    "error",
    "output_truncated",
    "refused",
    "interrupted",
    "background_wait",
    "task_waiting",
    "task_waited",
    "completed",
    "unknown",
)

WAIT_YIELD_KEY = "_agnes_yield"
WAIT_YIELD = "wait"


TASK_STILL_WAITING = "task_still_waiting"

TASK_YIELD = "task_yield"

_TASK_YIELD_END_REASONS = {"deliver": "completed", "ask": "waiting_for_input"}


def yielded_to_wait(row: Mapping[str, Any]) -> bool:
    outcome = row.get("outcome_json")
    return isinstance(outcome, dict) and outcome.get(WAIT_YIELD_KEY) == WAIT_YIELD


def with_wait_marker(outcome: Any) -> Any:
    if outcome is None:
        return {WAIT_YIELD_KEY: WAIT_YIELD}
    if isinstance(outcome, dict):
        return {**outcome, WAIT_YIELD_KEY: WAIT_YIELD}
    return {"value": outcome, WAIT_YIELD_KEY: WAIT_YIELD}


_END_DETAIL_PUBLIC_KEYS = (
    "engine",
    "local_cause",
    "result_subtype",
    "stop_reason",
    "terminal_reason",
    "num_turns",
    "is_error",
    "api_error_status",
    "context_exhausted",
    "background_tasks_pending",
    "compactions_complete",
    "sandbox_restarts",
)

_REVIEW_STATUSES = frozenset({"reviewed", "failed", "skipped"})
_ANSWERLESS_STATUSES = frozenset({"failed", "cancelled"})
_REVIEW_VERDICTS = frozenset({"approve", "revise"})


def _enum_or_other(value: Any, allowed: frozenset[str]) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) and value in allowed else "other"


def _bounded_int(value: Any, low: int, high: int) -> int | None:
    if value is None or isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return max(low, min(high, int(value)))


def coerce_copilot_diagnostics(raw: Any) -> dict[str, int | float] | None:
    if not isinstance(raw, Mapping):
        return None
    limits = {
        "runner_origin_ns": 2**63 - 1,
        "runner_pid": 2**31 - 1,
        "session_resumed": 1,
        "mcp_agnes_tools_count": 100_000,
        "mcp_foundation_tools_count": 100_000,
        "maintenance_failures": 100_000,
        "maintenance_cancellations": 100_000,
        "maintenance_uncertainties": 100_000,
        "executor_retired": 1,
        "unpaired_tool_calls": 100_000,
        "tool_denials": 100_000,
    }
    durations = (
        "wheel_wait_ms",
        "wheel_install_ms",
        "relay_start_ms",
        "workspace_wait_ms",
        "runner_ready_ms",
        "native_loop_started_ms",
        "sdk_start_ms",
        "session_list_ms",
        "session_options_ms",
        "session_open_started_ms",
        "session_open_ms",
        "first_model_request_ms",
        "mcp_agnes_connected_ms",
        "mcp_agnes_tools_loaded_ms",
        "mcp_foundation_connected_ms",
        "mcp_foundation_tools_loaded_ms",
    )
    out: dict[str, int | float] = {}
    for key, limit in {**dict.fromkeys(durations, 86_400_000), **limits}.items():
        value = raw.get(key)
        if (
            not isinstance(value, bool)
            and isinstance(value, int | float)
            and 0 <= value <= limit
            and math.isfinite(value)
            and (key in durations or isinstance(value, int))
        ):
            out[key] = value
    return out or None


def coerce_end_detail(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    out: dict[str, Any] = {"v": 1}
    engine = raw.get("engine")
    out["engine"] = engine if engine in END_DETAIL_ENGINES else None
    turn_id = raw.get("turn_id")
    if isinstance(turn_id, str) and turn_id:
        out["turn_id"] = turn_id[:64]
    seq = _bounded_int(raw.get("seq"), 1, 1_000_000)
    if seq is not None:
        out["seq"] = seq
    out["final"] = raw.get("final") is True
    out["terminal_observed"] = raw.get("terminal_observed") is True
    out["local_cause"] = _enum_or_other(raw.get("local_cause"), END_DETAIL_LOCAL_CAUSES)
    out["result_subtype"] = _enum_or_other(raw.get("result_subtype"), END_DETAIL_RESULT_SUBTYPES)
    out["stop_reason"] = _enum_or_other(raw.get("stop_reason"), END_DETAIL_STOP_REASONS)
    out["terminal_reason"] = _enum_or_other(raw.get("terminal_reason"), END_DETAIL_TERMINAL_REASONS)
    out["num_turns"] = _bounded_int(raw.get("num_turns"), 0, 100_000)
    is_error = raw.get("is_error")
    out["is_error"] = is_error if isinstance(is_error, bool) else None
    out["api_error_status"] = _bounded_int(raw.get("api_error_status"), 100, 599)
    out["context_exhausted"] = raw.get("context_exhausted") is True
    out["result_attributed"] = raw.get("result_attributed") is not False
    out["background_tasks_pending"] = _bounded_int(raw.get("background_tasks_pending"), 0, 1000)
    out["compactions_complete"] = raw.get("compactions_complete") is True
    out["sandbox_restarts"] = _bounded_int(raw.get("sandbox_restarts"), 0, 1000)
    if engine == "copilot":
        diagnostics = coerce_copilot_diagnostics(raw.get("copilot_diagnostics"))
        if diagnostics is not None:
            out["copilot_diagnostics"] = diagnostics
    review = _review_detail(raw.get("review"))
    if review is not None:
        out["review"] = review
    return out


def _short_text(value: Any, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) else None


def _review_detail(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or raw.get("status") not in _REVIEW_STATUSES:
        return None
    verdicts = raw.get("verdicts") if isinstance(raw.get("verdicts"), list) else []
    cost = raw.get("cost_usd")
    return {
        "status": raw["status"],
        "reviewer": _short_text(raw.get("reviewer"), 200),
        "verdicts": [
            {"verdict": item["verdict"], "reasons": _short_text(item.get("reasons"), 4_000) or ""}
            for item in verdicts[:2]
            if isinstance(item, Mapping) and item.get("verdict") in _REVIEW_VERDICTS
        ],
        "revised": raw.get("revised") is True,
        "reason": _short_text(raw.get("reason"), 200),
        "cost_usd": float(cost)
        if isinstance(cost, int | float) and not isinstance(cost, bool) and math.isfinite(cost)
        else 0.0,
        "duration_ms": _bounded_int(raw.get("duration_ms"), 0, 86_400_000) or 0,
    }


def turn_review(session_id: str, turn_id: str) -> dict[str, Any] | None:
    from src.repositories import RequiresPostgresBackend, agent_runs_repo

    try:
        raw = agent_runs_repo().end_detail_for_turn(session_id, turn_id)
    except RequiresPostgresBackend:
        return None
    return (coerce_end_detail(raw) or {}).get("review")


def public_review(row: Mapping[str, Any]) -> dict[str, Any] | None:
    if row.get("status") in _ANSWERLESS_STATUSES:
        return None
    review = (coerce_end_detail(row.get("end_detail")) or {}).get("review")
    if review is None:
        return None
    return {
        "status": review["status"],
        "verdicts": [item["verdict"] for item in review["verdicts"]],
        "revised": review["revised"],
        "reviewer": review["reviewer"],
        "cost_usd": review["cost_usd"],
        "duration_ms": review["duration_ms"],
    }


def public_end_detail(raw: Any) -> dict[str, Any] | None:
    detail = coerce_end_detail(raw)
    if detail is None:
        return None
    return {key: detail.get(key) for key in _END_DETAIL_PUBLIC_KEYS}


def _ended_cleanly(detail: Mapping[str, Any]) -> bool:
    if detail.get("terminal_observed") is not True or detail.get("is_error") is True:
        return False
    if detail.get("result_subtype") not in (None, "success"):
        return False
    stop = detail.get("stop_reason")
    terminal = detail.get("terminal_reason")
    if stop not in (None, "end_turn", "stop_sequence") or terminal not in (None, "completed"):
        return False
    return stop is not None or terminal == "completed" or detail.get("result_subtype") == "success"


def end_reason(row: Mapping[str, Any]) -> str | None:
    status = row.get("status")
    if status in ("queued", "running"):
        return None
    if status == "succeeded" and yielded_to_wait(row):
        return "task_waited" if row.get(TASK_STILL_WAITING) is False else "task_waiting"
    if status == "succeeded" and row.get(TASK_YIELD) in _TASK_YIELD_END_REASONS:
        return _TASK_YIELD_END_REASONS[row[TASK_YIELD]]
    error_code = row.get("error_code")
    detail = coerce_end_detail(row.get("end_detail")) or {}
    cause = detail.get("local_cause")
    if error_code == "start_deadline_passed":
        return "not_started"
    if status in ("needs_input", "expired") or error_code == "human_input_timeout" or cause == "human_input_timeout":
        return "waiting_for_input"
    if status == "cancelled" or cause in ("cancel_requested", "follow_up_merged"):
        return "cancelled"
    if error_code == "wait_exhausted" or cause == "idle_timeout":
        return "timed_out"
    outcome = row.get("outcome_json")
    if (
        error_code in ("budget_exhausted", "run_budget_exhausted")
        or cause in ("budget_exhausted", "run_budget_exhausted", "turn_spend_fuse", "tool_call_budget")
        or detail.get("result_subtype") == "error_max_budget_usd"
        or (isinstance(outcome, dict) and "_agnes_budget_stop" in outcome)
    ):
        return "budget_exhausted"
    if (
        cause == "max_turns"
        or detail.get("result_subtype") == "error_max_turns"
        or detail.get("terminal_reason") == "max_turns"
    ):
        return "max_turns"
    if detail.get("context_exhausted") is True:
        return "context_exhausted"
    if cause == "model_policy_violation":
        return "refused"
    if (
        status == "failed"
        or detail.get("is_error") is True
        or detail.get("result_subtype") == "error_during_execution"
        or cause == "turn_crashed"
    ):
        return "error"
    if detail.get("stop_reason") == "max_tokens" and detail.get("terminal_observed") is True:
        return "output_truncated"
    if detail.get("stop_reason") == "refusal" and detail.get("terminal_observed") is True:
        return "refused"
    if detail.get("terminal_reason") in ("aborted_streaming", "aborted_tools"):
        return "interrupted"
    if not detail or detail.get("final") is not True or detail.get("result_attributed") is False:
        return "unknown"
    if not _ended_cleanly(detail):
        return "unknown"
    if (detail.get("background_tasks_pending") or 0) > 0:
        return "background_wait"
    return "completed"
