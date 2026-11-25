"""Per-user chat session status — derivation, pub/sub fan-out, KV snapshot.

The browser holds ONE chat WebSocket, to the conversation it has open
(``/api/chat/sessions/{id}/stream``), and closes it the moment the user
switches rows. A session left behind keeps running server-side, and an
approval or question card raised on it stays pending for the gate's whole
timeout — actionable, but until now nothing told the browser about it.

This module is the small, side-effect-light core of the per-USER status
channel that closes that gap:

- :func:`derive_state` turns a :class:`~app.chat.manager.LiveSession` into
  one of four coarse states. Pure, no I/O — it reads three attributes.
- :func:`build_status` wraps that into the wire payload every consumer
  (the WS frame, the KV snapshot, the sessions list) shares.
- :func:`publish_session_status` fans it out on the coordination pub/sub
  channel AND writes the latest payload to a TTL'd KV key, so a browser
  that was not connected when the change happened still paints the right
  icon on its first render.
- :func:`read_session_status` reads that snapshot back.

Nothing here touches the database or HTTP — the manager owns the session
state, `app/api/chat.py` owns the transport, and this module is the one
place that knows what a status IS.

Fail-soft, deliberately: every coordination call is wrapped and logged
rather than raised. A lost status frame degrades a decorative rail icon;
it must never break the turn that produced it (same posture and the same
shape as :func:`app.notifications.publish_notification`).
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination

logger = logging.getLogger(__name__)

#: Pub/sub channel prefix AND KV key prefix. The channel is keyed by the
#: session OWNER's email (one channel per user, so an idle user generates
#: no fan-out anywhere), the KV key by chat id (one snapshot per session).
STATUS_CHANNEL_PREFIX = "chat-status:"
STATUS_KV_PREFIX = "chat-status:"

#: How long a snapshot outlives its last change. Long enough that a row the
#: user has not touched in a week still paints correctly on first load;
#: short enough that the coordination store does not accumulate forever.
STATUS_KV_TTL_S = 7 * 24 * 3600
EXEC_TURN_KV_PREFIX = "chat-exec-turn:"
EXEC_TURN_KV_TTL_S = 6 * 3600

#: The envelope type the WS forwards verbatim to the browser.
STATUS_FRAME_TYPE = "session_status"


def status_channel(user_email: str) -> str:
    """Return the coordination pub/sub channel for ``user_email``."""
    return f"{STATUS_CHANNEL_PREFIX}{user_email}"


def derive_state(live: Any) -> str:
    """Return the coarse state of ``live``: what is this conversation doing?

    Priority is deliberate and ordered by what the user must DO about it:
    a pending approval blocks a tool and outranks everything; a pending
    question blocks the answer; a turn merely in flight needs nothing from
    anyone; otherwise the session is idle.

    Reads three attributes (``pending_approvals``, ``pending_questions``,
    ``turn_in_flight``) and nothing else, so any object with them — a real
    ``LiveSession`` or a test double — derives identically.
    """
    if live.pending_approvals:
        return "awaiting_approval"
    if live.pending_questions:
        return "awaiting_answer"
    if live.turn_in_flight:
        return "running"
    return "idle"


#: Which `derive_state()` results a conversation must be in to hold a
#: per-user concurrency-cap slot (TEAG-214 / #2833). Only `awaiting_answer`
#: and `idle` are excluded here, on purpose: they are the two cases the
#: ticket named — a question card can wait `chat.question_timeout_seconds`
#: (30 min) for an answer, and a finished conversation can sit open in a tab
#: indefinitely, and neither is "doing" anything for that whole span.
#: `awaiting_approval` (a write-tool approval card, ~5 min wait) is left
#: counting deliberately: the ticket does not ask for it, and treating it the
#: same is a separate call for a later change, not this one.
_CAP_EXEMPT_STATES = frozenset({"idle", "awaiting_answer"})


def counts_toward_cap(state: str | None) -> bool:
    """Whether a conversation in `derive_state()` state `state` should hold a
    concurrency-cap slot. See `_CAP_EXEMPT_STATES` for which states do not."""
    return state is None or state not in _CAP_EXEMPT_STATES


def session_counts_toward_cap(chat_id: str, live: Any | None) -> bool:
    """Whether `chat_id` currently holds real work that needs a
    concurrency-cap slot — the per-session answer the cap filters `is this
    session live at all` (`ChatManager._open_session_ids`,
    `foreign_lease_session_ids`) down to.

    `live` is the local `LiveSession` when this process hosts `chat_id`, else
    `None` (it is live on another gateway, or the caller has no local
    registry at all — the Slack-producer path). A session that has never had
    a turn (`live.turn_id is None`) always counts: it is indistinguishable
    from `idle` by `derive_state()` alone (no turn ever ran, so nothing is
    pending and no turn is in flight either), and excluding it would stop a
    freshly opened, unanswered tab from holding its slot — a bigger, untested
    behavior change than "a finished or waiting conversation should not",
    which is what this ticket actually asks for.

    For a foreign session, the answer comes from the cross-replica status
    snapshot (`read_session_status`) that every state change already
    publishes for the sidebar badge — not a second channel invented for this.
    A session with NO snapshot (never published, expired past its 7-day TTL,
    or an unreadable coordination read) counts, matching the local branch's
    own "never turned" rule above: a session that has had a turn publishes at
    least one snapshot and keeps it for a week, easily outliving any lease
    that is still actively held, so "nothing published" is in practice the
    SAME case as `turn_id is None` — not a distinct kind of uncertainty to
    resolve differently. Undercounting a lease-derived foreign session is not
    the safe default here: `test_concurrency_cap_counts_sessions_across_gateways`
    (`tests/test_chat_inbound.py`) pins that a gateway with no local sessions
    at all must still see, and enforce the cap on, sessions live on another
    one — treating "no snapshot" as "does not count" silently broke that for
    every never-turned session, not just a rare coordination hiccup.
    """
    return counts_toward_cap(session_cap_state(chat_id, live))


def waits_only_on_parked_cards(live: Any) -> bool:
    approvals = getattr(live, "pending_approvals", None) or {}
    return (
        bool(approvals)
        and not live.pending_questions
        and not live.turn_in_flight
        and all(isinstance(card, dict) and card.get("parked") for card in approvals.values())
    )


def session_cap_state(chat_id: str, live: Any | None) -> str | None:
    if live is not None:
        if live.turn_id is None:
            return None
        return "idle" if waits_only_on_parked_cards(live) else derive_state(live)
    status = read_session_status(chat_id)
    state = status.get("state") if status else None
    if status and status.get("parked") is True:
        return "idle"
    return state if isinstance(state, str) else None


def build_status(live: Any, *, outcome: str | None, state: str | None = None) -> dict:
    """Build the wire payload for ``live``'s current state.

    ``outcome`` names what ended the last turn (``completed`` | ``error`` |
    ``cancelled`` | ``budget``) and is only meaningful at rest: a session
    that is running, or waiting on the user, has no ended turn to report,
    so the field is forced to ``None`` for every non-idle state rather
    than left to each caller to remember.

    ``state`` overrides the derivation for the one case it cannot express:
    a runner that died with a turn in flight or a card still pending. The
    flags that would derive ``running``/``awaiting_approval`` there stay
    set on purpose (the manager's interrupted-answer save keys on them),
    so the caller says outright that this session is at rest.
    """
    if state is None:
        state = derive_state(live)
    return {
        "chat_id": live.chat_id,
        "state": state,
        "outcome": outcome if state == "idle" else None,
        "turn_id": live.turn_id,
        "parked": waits_only_on_parked_cards(live),
        "at": datetime.now(UTC).isoformat(),
    }


def publish_session_status(user_email: str, payload: dict) -> bool:
    """Fan ``payload`` out to ``user_email``'s status channel + KV snapshot.

    Two writes, one meaning: the pub/sub message reaches whatever browsers
    the user has open RIGHT NOW (across replicas, under the redis
    backend), the KV key answers the same question for a browser that
    connects later. The subscriber side sends the message on verbatim, so
    the envelope type is stamped here, once; the snapshot deliberately
    stores the payload WITHOUT it (the sessions list embeds it as data,
    not as a frame).

    Both calls are wrapped: a coordination outage costs a rail icon, never
    the turn that produced the change. Returns ``True`` only when BOTH writes
    landed — the caller's change detection must not treat a dropped update as
    delivered, or the next frame carrying the same ``(state, outcome)`` (a
    ``done`` right behind an ``assistant_message``) would be suppressed and
    the stale snapshot would stand for its whole TTL (review finding on #2564).

    The snapshot is written FIRST. A pub/sub delivery cannot be taken back, so
    if it went out and only the snapshot then failed, a retry would hand every
    connected browser the same transition twice. With the snapshot ahead of
    the fan-out the only partial outcome is "stored but not delivered", which
    a retry completes without a duplicate; the caller also retries the SAME
    payload (same ``at``), so even a re-delivered frame is byte-identical and
    a client that dedups on ``(state, at)`` is unmoved.
    """
    chat_id = payload.get("chat_id")
    if chat_id:
        try:
            coordination().kv_set(f"{STATUS_KV_PREFIX}{chat_id}", json.dumps(payload), ttl_s=STATUS_KV_TTL_S)
        except CoordinationUnavailable:
            logger.warning(
                "session status snapshot not stored for %s: coordination backend unavailable",
                chat_id,
            )
            return False
    message = json.dumps({"type": STATUS_FRAME_TYPE, **payload})
    try:
        coordination().publish(status_channel(user_email), message)
    except CoordinationUnavailable:
        logger.warning(
            "session status dropped for %s: coordination backend unavailable",
            user_email,
        )
        return False
    return True


def read_session_status(chat_id: str) -> dict | None:
    """Return the last published status for ``chat_id``, or ``None``.

    ``None`` covers every "we cannot say": never published, expired past
    the TTL, unreadable (a truncated or non-dict value), or a coordination
    backend that is down right now. The caller renders no indicator in all
    four cases, which is the correct answer for each of them.
    """
    try:
        raw = coordination().kv_get(f"{STATUS_KV_PREFIX}{chat_id}")
    except CoordinationUnavailable:
        logger.warning("session status snapshot unreadable for %s: coordination backend unavailable", chat_id)
        return None
    return _decoded_status(raw, chat_id)


def _decoded_status(raw: str | None, chat_id: str) -> dict | None:
    if raw is None:
        return None
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        logger.warning("session status snapshot for %s is not valid JSON", chat_id)
        return None
    return payload if isinstance(payload, dict) else None


def read_session_statuses(chat_ids: list[str]) -> dict[str, dict | None]:
    ids = list(dict.fromkeys(chat_ids))
    if not ids:
        return {}
    try:
        values = coordination().kv_get_many([f"{STATUS_KV_PREFIX}{chat_id}" for chat_id in ids])
    except CoordinationUnavailable:
        logger.warning("session status snapshots unreadable: coordination backend unavailable")
        return {}
    return {chat_id: _decoded_status(raw, chat_id) for chat_id, raw in zip(ids, values, strict=True)}


def publish_executing_turn(chat_id: str, turn_id: str | None) -> None:
    key = f"{EXEC_TURN_KV_PREFIX}{chat_id}"
    try:
        if turn_id:
            coordination().kv_set(key, turn_id, ttl_s=EXEC_TURN_KV_TTL_S)
        else:
            coordination().kv_delete(key)
    except CoordinationUnavailable:
        logger.warning("executing turn not published for %s: coordination backend unavailable", chat_id)


def read_executing_turn(chat_id: str) -> str | None:
    try:
        return coordination().kv_get(f"{EXEC_TURN_KV_PREFIX}{chat_id}") or None
    except CoordinationUnavailable:
        return None
