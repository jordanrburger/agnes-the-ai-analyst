"""Recording a CHAT turn against an agent as an ``agent_runs`` row (#2594).

Wave 1 opened a run from exactly two places — ``POST /responses`` and the
scheduler — so ``GET /api/v1/agents/{slug}/runs`` was systematically blind
to the surface most people actually use. Asking an agent a question in web
chat left ``/runs`` empty while ``/usage`` counted the tokens for the same
turn: one metering surface said the agent had spent money, the other that
it had never run, and an agent used daily in chat read as an unused agent
to anyone reviewing cost or misuse.

Four rules carry this module, each of them a decision rather than an
implementation detail:

- **One run per TURN, not per conversation.** A chat session is long-lived
  and its turns are separately dispatched, separately priced and separately
  interruptible, so a row per session could carry neither a usage figure
  nor an outcome that meant anything. ``session_id`` is on every row, so a
  reader can still group a conversation back together — and it is the same
  id ``chat_messages``/``usage_turns`` use.

- **The ``api`` surface is excluded.** That surface IS the responses and
  delegation path, which opens its own row at dispatch
  (``app/api/agent_runtime.py``); recording again here would file every API
  run twice and double its cost in any roll-up. Stated rather than implied,
  because ``Surface.API`` covers one more thing: the multi-turn session API
  (``POST /api/v1/agents/{slug}/sessions``, what ``agnes chat <slug>``
  drives). Its turns go through neither ``/responses`` nor this module, so
  they are still unrecorded — a narrower version of the same gap, left as it
  was rather than fixed by a surface test that cannot tell the two apart.
  TODO: give the responses path a way to say "this session's runs are mine",
  and record the rest here.

- **``running``, not ``queued``, at open.** A chat turn goes straight to a
  live sandbox — there is no job, no queue, and nothing that would ever
  move it off ``queued``. Claiming a queue it never entered would make the
  status column a lie on the one surface where it is easiest to check.

- **Whether the OWNER is the one chatting decides two things.** A run row
  is readable by everyone who may run the agent — its owner and every
  ``ResourceType.AGENT`` grantee — while a chat session is readable only by
  its own participants. So for an agent shared with a group, writing a
  grantee's message into ``prompt`` would publish a private conversation to
  their colleagues through a surface that never showed it before. Hence:

  * **The text is stored only when the owner is the one chatting.**
    Otherwise ``prompt`` is :data:`WITHHELD_PROMPT` and no ``summary`` is
    written. The row still carries the outcome, the tokens, the cost and
    ``session_id``, so cost and misuse review work exactly as before — the
    transcript is one click away for anyone the SESSION lets in, which is
    the boundary that should decide this, not the agent grant.
  * **A run that ends badly is born acknowledged only when the owner was
    watching.** ``needs_attention`` means "waiting for a person", and the
    badge belongs to the owner. When they are chatting, leaving a failure
    unacknowledged would light their own rail for an error they just
    watched and can already retry, on every transient sandbox hiccup —
    which is how an attention badge stops being worth clicking. When a
    grantee is chatting the owner saw nothing, so the run stays
    unacknowledged and the badge is exactly the signal it exists to be.
    Getting this backwards would have been worse than not recording the run
    at all: a grantee's failed turn marked seen under the grantee's id,
    silently kept out of the one feed a misuse review reads. A scheduled
    run keeps the badge for the same reason: nobody was there.

Every write here is best-effort, for the same reason the rest of the
``agent_runs`` write path is: the table is Postgres-only under the A3
ratchet (``CLAUDE.md`` -> "Dual-backend discipline"), so the factory raises
on a DuckDB-backed instance — and recording a run must never be able to
cost the turn it describes.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

#: ``agent_runs.trigger_kind`` for a turn typed at the agent in a
#: conversation. Its own kind rather than ``manual`` — see
#: ``src/agent_runs.py``'s ``TRIGGER_KINDS`` for why.
CHAT_TRIGGER_KIND = "chat"

#: Same bound the responses path puts on a stored error message. The column
#: is unbounded TEXT; a runner traceback is not a thing to keep in full on
#: every failed turn.
ERROR_MESSAGE_MAX_CHARS = 2000

#: Stored in place of the message when the person chatting is not the
#: agent's owner. ``prompt`` is NOT NULL, so the row says plainly that the
#: text was withheld rather than pretending the turn had none — and names
#: where a permitted reader finds it.
WITHHELD_PROMPT = "(withheld — a chat turn by a user this agent is shared with; see the session)"


@dataclass(frozen=True)
class ChatRun:
    """The open ``agent_runs`` row a chat turn is being recorded as."""

    run_id: str
    #: Whether the person driving this turn IS the agent's owner. Both
    #: owner-conditioned rules in the module docstring hang off this one
    #: field, because both turn on the same question: is the audience of
    #: this row the person who was in the conversation? False therefore
    #: covers a grantee's turn AND a participant with no ``users`` row at
    #: all (a Slack-only address) — neither is provably the owner, and an
    #: unprovable identity must fall to the careful side.
    owner_is_chatting: bool
    #: The agent's owner, carried so a self-acknowledgement has an author
    #: without a second lookup at close.
    owner_user_id: str


#: How a turn ended when it ended for a reason OUTSIDE its own frame stream
#: — the session was parked, the sandbox died, another gateway took over.
#: Each maps to ``(status, error_code, error_message)``.
#:
#: The two handover cases are ``cancelled``, not ``failed``, for two reasons:
#: the agent did not fail (an operator or a takeover stopped it), and a
#: deployment that pauses every live session must not light every owner's
#: attention badge at once. Both messages say the turn MAY have continued
#: where this process could no longer watch it — the same honesty
#: ``app/chat/agent_run_close.py`` applies to an exhausted wait, rather than
#: asserting an ending nobody observed. ``session_ended`` — a kill, which
#: destroys the sandbox — makes no such claim: nothing is continuing, but the
#: agent did not fail either, so it is a ``cancelled`` that points at the
#: partial answer ``_partial_save`` has just written. A sandbox that crashed
#: for good is the one real ``failed``: that turn is not continuing anywhere
#: and nothing chose to end it.
CLOSE_REASONS: dict[str, tuple[str, str, str]] = {
    "session_paused": (
        "cancelled",
        "session_paused",
        "the session was paused with this turn in flight; it may have continued in the sandbox — "
        "open the session to see what arrived",
    ),
    "gateway_handover": (
        "cancelled",
        "gateway_handover",
        "another gateway took this session over mid-turn; the turn may have continued there — "
        "open the session to see what arrived",
    ),
    "session_ended": (
        "cancelled",
        "session_ended",
        "the session was torn down with this turn in flight; whatever had arrived is saved in the "
        "transcript, marked interrupted",
    ),
    "server_restarting": (
        "cancelled",
        "server_restarting",
        "the server restarted with this turn in flight; whatever had arrived is saved in the transcript, "
        "marked interrupted",
    ),
    "runner_gone": (
        "failed",
        "subprocess_crashed",
        "the sandbox crashed and was not respawned, so this turn ended without an answer",
    ),
    "runner_respawned": (
        "failed",
        "subprocess_crashed",
        "the sandbox crashed mid-turn and was restarted, but this turn could not continue, so it ended without an answer",
    ),
}


def chat_run_outcome(
    frame: dict[str, Any],
    *,
    error_kind: str | None,
    turn_outcome: str | None,
    reason: str | None = None,
) -> tuple[str, str | None, str | None]:
    """``(status, error_code, error_message)`` for a turn that just ended.

    Reads the same two pieces of state the turn span's status is derived
    from (``LiveSession.turn_error_kind`` and ``last_turn_outcome``) plus
    the closing frame, so the trace and the run row can never disagree
    about how a turn went.

    The order is the interesting part:

    1. **An error frame wins over everything**, including a late assistant
       message — the span already treats it that way, and a turn that
       reported an error is not a success just because some text arrived
       afterwards.
    2. **An explicit ``reason`` beats what the frames imply.** It is the
       caller saying why the turn is being closed from OUTSIDE its own
       frame stream (:data:`CLOSE_REASONS`), which the frames cannot
       express: a `done` synthesized by a pause looks exactly like a turn
       that produced nothing, and the two deserve different words.
    3. **An assistant frame is a success.** This is the ordinary case and
       the only one that produces a summary.
    4. **A cancel is ``cancelled``, not ``failed``** — the agent did not
       fail, the person stopped it. It deliberately does not raise
       attention (``ATTENTION_STATUSES``), same as the responses path's
       refusals.
    5. **Anything else ended without an answer.** A tool-call-budget stall
       is named as such because it is recoverable and common; everything
       else (a killed session, a co-driver's message landing mid-turn, a
       delivery that never reached the runner) is ``no_answer``. Both are
       terminal on purpose: nothing else will ever write this row, and a
       run parked ``running`` forever is worse than one that says plainly
       it produced nothing.
    """
    if error_kind:
        return "failed", str(error_kind)[:120], None
    if reason and reason in CLOSE_REASONS:
        return CLOSE_REASONS[reason]
    # Not spelled as an `if frame.get("type") == "assistant_message":`
    # branch anywhere in `app/chat/manager.py` — see the note beside the
    # cost derivation there. Here it is free of that constraint.
    if turn_outcome == "cancelled" or (frame or {}).get("interrupted_reason") == "stopped_by_user":
        return "cancelled", "cancelled", "the turn was stopped by the user"
    if (frame or {}).get("type") == "assistant_message":
        return "succeeded", None, None
    if turn_outcome == "cancelled":
        return "cancelled", "cancelled", "the turn was stopped before it produced an answer"
    if turn_outcome == "budget":
        return (
            "failed",
            "tool_budget_stalled",
            "the turn stopped at its tool-call budget; continuing it starts a new run",
        )
    return "failed", "no_answer", "the turn ended without producing an answer"


def open_chat_run(
    *,
    agent_id: str,
    session_id: str,
    prompt: str,
    triggered_by_user_id: str | None,
    turn_id: str | None = None,
) -> ChatRun | None:
    from app.chat.agent_use import AgentUnavailable, using_agent

    with ExitStack() as stack:
        try:
            stack.enter_context(using_agent(agent_id))
        except AgentUnavailable:
            return None
        except Exception:
            logger.warning("chat run: could not fence agent %s for its run (non-fatal)", agent_id, exc_info=True)
            return None
        return _open_chat_run(
            agent_id=agent_id,
            session_id=session_id,
            prompt=prompt,
            triggered_by_user_id=triggered_by_user_id,
            turn_id=turn_id,
        )
    return None


def _open_chat_run(
    *,
    agent_id: str,
    session_id: str,
    prompt: str,
    triggered_by_user_id: str | None,
    turn_id: str | None = None,
) -> ChatRun | None:
    """Open an ``agent_runs`` row for one chat turn; ``None`` if it cannot be.

    ``None`` is the "no run to record" answer, never an error, and the
    caller treats it as such: on a DuckDB-backed instance the repository
    factory raises by design, and an agent row that has gone missing under
    a live session is not worth failing a turn over. The row is opened
    before the message reaches the runner, so a turn that never comes back
    is still a visible run rather than a gap.

    The owner is read from the AGENT, not from the session: ``owner_user_id``
    is "whose authority the run held", and a chat session started by a
    grantee of a shared agent still runs under that agent's owner — the same
    distinction ``migrations/versions/0121_agent_runs.py`` draws between it
    and ``triggered_by_user_id``. Comparing the two is also what decides
    whether ``prompt`` holds the message or :data:`WITHHELD_PROMPT` (module
    docstring).
    """
    from src.repositories import RequiresPostgresBackend, agent_runs_repo, agents_repo, use_pg

    if not use_pg():
        # Postgres-only by construction (A3). Checked FIRST so a DuckDB
        # app-state instance spends nothing per turn and stays silent —
        # that is a supported configuration, not a fault to warn about on
        # every single message.
        return None
    try:
        agent = agents_repo().get_by_id(agent_id, include_managed=True)
        owner_user_id = str((agent or {}).get("owner_user_id") or "")
        if not owner_user_id:
            # No owner means no row we could write honestly: the column is
            # NOT NULL and inventing a value would misattribute the run.
            logger.debug("chat run: agent %s has no owner row — not recording this turn", agent_id)
            return None
        # Equality against a NON-EMPTY id, not a fallback: `triggered_by_
        # user_id or owner_user_id` would hand an unattributable turn the
        # owner's identity — publishing its text to every grantee and
        # letting it acknowledge a failure the owner never saw.
        owner_is_chatting = bool(triggered_by_user_id) and triggered_by_user_id == owner_user_id
        run_id = f"run_{uuid.uuid4().hex[:16]}"
        agent_runs_repo().open_run(
            id=run_id,
            agent_id=agent_id,
            owner_user_id=owner_user_id,
            trigger_kind=CHAT_TRIGGER_KIND,
            prompt=prompt if owner_is_chatting else WITHHELD_PROMPT,
            # Straight to a live sandbox — see the module docstring.
            status="running",
            triggered_by_user_id=triggered_by_user_id,
            session_id=session_id,
            started_at=datetime.now(UTC),
            turn_id=turn_id,
        )
        return ChatRun(run_id=run_id, owner_is_chatting=owner_is_chatting, owner_user_id=owner_user_id)
    except RequiresPostgresBackend:
        # `use_pg()` above normally keeps us out of here; a backend declared
        # mid-process can still land on it. Expected, not a fault.
        return None
    except Exception:
        logger.warning("chat run: could not open an agent_runs row for agent %s (non-fatal)", agent_id, exc_info=True)
        return None


def close_chat_run(
    run: ChatRun,
    *,
    status: str,
    summary: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    usage: dict[str, Any] | None = None,
    cost_usd: float | None = None,
) -> None:
    """Record how a chat turn's run ended. Never raises.

    ``usage`` is the frame-shaped dict the turn span is closed with
    (``input_tokens``/``output_tokens``/``cache_read_tokens``/
    ``cache_creation_tokens``), and ``cost_usd`` the figure derived from it
    through ``src/llm_pricing.py`` — the same numbers, from the same seam,
    that the turn's span and its ``usage_turns`` row carry. Deliberately NOT
    ``measured_cost_usd``, which the responses path uses: that sums an
    entire session's ``llm_usage`` rows, which is one turn there and the
    whole conversation here — it would charge every turn of a long chat for
    everything said before it.

    ``summary`` (an excerpt of the agent's own answer) is dropped unless the
    owner is the one chatting, for the same reason ``prompt`` is withheld at
    open: it is one side of a conversation the run row's audience is wider
    than. Enforced HERE rather than at the call site so both halves of that
    rule live in one module and cannot drift apart.

    A run that ends in an attention status is acknowledged in the same
    breath, but ONLY when the owner was the one watching it happen (module
    docstring) — a grantee's failed turn on a shared agent stays
    unacknowledged, so it reaches the owner's attention feed. Acknowledging
    is a separate statement because it is a separate decision — ``close_run``
    is about what the run did, and the repository guards it on
    ``acknowledged_at IS NULL`` so this can never overwrite a real
    acknowledgement.
    """
    from src.agent_runs import ATTENTION_STATUSES, failure_attention_reason
    from src.repositories import RequiresPostgresBackend, agent_runs_repo

    counts = usage or {}
    try:
        repo = agent_runs_repo()
        repo.close_run(
            run.run_id,
            status,
            summary=summary if run.owner_is_chatting else None,
            error_code=error_code,
            error_message=(str(error_message)[:ERROR_MESSAGE_MAX_CHARS] if error_message else None),
            attention_reason=failure_attention_reason(error_code) if status == "failed" else None,
            tokens_input=counts.get("input_tokens"),
            tokens_output=counts.get("output_tokens"),
            tokens_cache_read=counts.get("cache_read_tokens"),
            tokens_cache_creation=counts.get("cache_creation_tokens"),
            cost_usd=cost_usd,
        )
        if status in ATTENTION_STATUSES and run.owner_is_chatting:
            repo.acknowledge(run.run_id, run.owner_user_id)
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.warning("chat run: could not close agent_runs row %s (non-fatal)", run.run_id, exc_info=True)


def record_turn_end_frame(session_id: str, run_id: str | None, frame: dict[str, Any]) -> str | None:
    from src.agent_runs import coerce_end_detail
    from src.repositories import RequiresPostgresBackend, agent_runs_repo, use_pg

    turn_id = frame.get("turn_id")
    seq = frame.get("seq")
    if not isinstance(turn_id, str) or not turn_id or isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        return None
    if not use_pg():
        return None
    final = frame.get("type") == "run_end"
    raw_facts = frame.get("facts")
    facts: dict[str, Any] = raw_facts if final and isinstance(raw_facts, dict) else {}
    detail = coerce_end_detail(
        {
            **facts,
            "engine": frame.get("engine"),
            "turn_id": turn_id,
            "seq": seq,
            "final": final,
            "sandbox_restarts": frame.get("sandbox_restarts"),
        }
    )
    count = frame.get("compactions")
    compactions = max(0, min(100_000, count)) if isinstance(count, int) and not isinstance(count, bool) else None
    try:
        outcome = agent_runs_repo().record_end_facts(
            session_id=session_id,
            turn_id=turn_id,
            run_id=run_id,
            compactions=compactions,
            end_detail=detail or {},
        )
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.warning("chat run: could not record end facts for session %s (non-fatal)", session_id, exc_info=True)
        return None
    if outcome in ("ambiguous", "mismatch"):
        logger.warning("chat run: end facts for session %s turn %s refused: %s", session_id, turn_id, outcome)
    return outcome
