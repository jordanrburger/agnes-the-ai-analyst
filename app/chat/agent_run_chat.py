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

- **A chat run is born acknowledged when it ends badly.** ``needs_attention``
  means "this run is waiting for a person"; a chat turn had one, watching
  it fail in their own window. Leaving it unacknowledged would light the
  owner's rail badge for an error they already saw and can already retry,
  on every transient sandbox hiccup — which is how an attention badge stops
  being worth clicking. A scheduled run keeps the badge precisely because
  nobody was there.

Every write here is best-effort, for the same reason the rest of the
``agent_runs`` write path is: the table is Postgres-only under the A3
ratchet (``CLAUDE.md`` -> "Dual-backend discipline"), so the factory raises
on a DuckDB-backed instance — and recording a run must never be able to
cost the turn it describes.
"""

from __future__ import annotations

import logging
import uuid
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


@dataclass(frozen=True)
class ChatRun:
    """The open ``agent_runs`` row a chat turn is being recorded as."""

    run_id: str
    #: Who the run counts as already seen by when it ends badly: the person
    #: who typed the message, falling back to the agent's owner when that
    #: address has no ``users`` row (a Slack-only participant, say). Never
    #: ``None`` — ``owner_user_id`` is the column's NOT NULL guarantee — so
    #: an acknowledgement never has to be written with a missing author.
    actor_user_id: str


def chat_run_outcome(
    frame: dict[str, Any],
    *,
    error_kind: str | None,
    turn_outcome: str | None,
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
    2. **An assistant frame is a success.** This is the ordinary case and
       the only one that produces a summary.
    3. **A cancel is ``cancelled``, not ``failed``** — the agent did not
       fail, the person stopped it. It deliberately does not raise
       attention (``ATTENTION_STATUSES``), same as the responses path's
       refusals.
    4. **Anything else ended without an answer.** A tool-call-budget stall
       is named as such because it is recoverable and common; everything
       else (a killed session, a co-driver's message landing mid-turn, a
       delivery that never reached the runner) is ``no_answer``. Both are
       terminal on purpose: nothing else will ever write this row, and a
       run parked ``running`` forever is worse than one that says plainly
       it produced nothing.
    """
    if error_kind:
        return "failed", str(error_kind)[:120], None
    # Not spelled as an `if frame.get("type") == "assistant_message":`
    # branch anywhere in `app/chat/manager.py` — see the note beside the
    # cost derivation there. Here it is free of that constraint.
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
    and ``triggered_by_user_id``.
    """
    from src.repositories import RequiresPostgresBackend, agent_runs_repo, agents_repo, use_pg

    if not use_pg():
        # Postgres-only by construction (A3). Checked FIRST so a DuckDB
        # app-state instance spends nothing per turn and stays silent —
        # that is a supported configuration, not a fault to warn about on
        # every single message.
        return None
    try:
        agent = agents_repo().get_by_id(agent_id)
        owner_user_id = str((agent or {}).get("owner_user_id") or "")
        if not owner_user_id:
            # No owner means no row we could write honestly: the column is
            # NOT NULL and inventing a value would misattribute the run.
            logger.debug("chat run: agent %s has no owner row — not recording this turn", agent_id)
            return None
        run_id = f"run_{uuid.uuid4().hex[:16]}"
        agent_runs_repo().open_run(
            id=run_id,
            agent_id=agent_id,
            owner_user_id=owner_user_id,
            trigger_kind=CHAT_TRIGGER_KIND,
            prompt=prompt,
            # Straight to a live sandbox — see the module docstring.
            status="running",
            triggered_by_user_id=triggered_by_user_id,
            session_id=session_id,
            started_at=datetime.now(UTC),
        )
        return ChatRun(run_id=run_id, actor_user_id=triggered_by_user_id or owner_user_id)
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

    A run that ends in an attention status is acknowledged in the same
    breath: the person who typed the message watched it happen (module
    docstring). Acknowledging is a separate statement because it is a
    separate decision — ``close_run`` is about what the run did, and the
    repository guards it on ``acknowledged_at IS NULL`` so this can never
    overwrite a real acknowledgement.
    """
    from src.agent_runs import ATTENTION_STATUSES
    from src.repositories import RequiresPostgresBackend, agent_runs_repo

    counts = usage or {}
    try:
        repo = agent_runs_repo()
        repo.close_run(
            run.run_id,
            status,
            summary=summary,
            error_code=error_code,
            error_message=(str(error_message)[:ERROR_MESSAGE_MAX_CHARS] if error_message else None),
            tokens_input=counts.get("input_tokens"),
            tokens_output=counts.get("output_tokens"),
            tokens_cache_read=counts.get("cache_read_tokens"),
            tokens_cache_creation=counts.get("cache_creation_tokens"),
            cost_usd=cost_usd,
        )
        if status in ATTENTION_STATUSES:
            repo.acknowledge(run.run_id, run.actor_user_id)
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.warning("chat run: could not close agent_runs row %s (non-fatal)", run.run_id, exc_info=True)
