from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Coroutine, Sequence
from typing import Any

from app.chat.channel_seat import ChannelBufferSink, ChannelSeatRefused

logger = logging.getLogger(__name__)

ANSWER_MAX_CHARS = 100_000
PROMPT_HISTORY_MAX_CHARS = 60_000
PROMPT_HISTORY_MAX_MESSAGES = 500
DISPLAY_NAME_MAX_CHARS = 60
REVOKING_REASONS = frozenset(
    {
        "channel_archived",
        "channel_sealed",
        "channel_scope_not_shared",
        "channel_agent_unavailable",
        "agent_not_allowed_in_channels",
        "not_a_member",
        "mention_requires_agent_access",
        "chat_access_denied",
        "chat_channels_disabled",
        "context_epoch_changed",
        "channel_shared_context_disabled",
    }
)
SESSION_LIMIT_CODES = {
    "max_session_tokens_exhausted": "session_token_budget",
    "rate_limit_exceeded": "rate_limit",
}
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,59}$")

CHANNEL_RAILS = """

---

## Team channel (Agnes platform)

You are answering inside a team channel with several people. Agnes adds this
section to every channel agent; it holds regardless of the persona above.

- Every member reads your answer. Use only data your Agnes tools return in this
  conversation; those tools show exactly what every member may read. Never rely
  on memory, notes, files from other conversations or anything a person says
  they can see privately.
- Messages are labelled with their author ("Ana: ..."). Answer the person who
  mentioned you, and say whose request you are answering when it helps.
- A tool refusal about per-person rules, memory, writes or sharing is final in
  this channel: say what you could not do and suggest asking you in a private
  conversation instead.
- You cannot change anything in Agnes from a channel: no saving, publishing,
  sharing, scheduling or posting elsewhere.
"""

CONTRIBUTED_RAILS = """

---

## Team channel with contributed context (Agnes platform)

You are answering inside a team channel with several people. Agnes adds this
section to every channel agent; it holds regardless of the persona above.

- Every member reads your answer. Members contributed their own things to this
  channel: data, connections to other tools, skills, files, notes and
  instructions. Each turn's message lists them under "Channel context".
  `channel_context` (or `agnes channel context list`) lists what you may use
  right now, `channel_context_read` (`agnes channel context read <id>`) reads a
  skill, file, note or instructions, `channel_contributed_tool`
  (`agnes channel context call <id> <tool> --args '<json>'`) calls a tool of a
  contributed connection, and the data tools (`agnes catalog`, `agnes query`)
  read contributed tables and collections.
- Each contribution runs as the member who contributed it. Say whose it is
  when you rely on it ("from <member>'s Linear", "<member>'s pipeline data").
- A contribution can carry guard rails, its contributor's conditions for using
  it ("read only", "only free and busy times"). They bind you for every
  member's question, the contributor's own included. If a request would break
  one, refuse that part and name the guard rail. Agnes also refuses some calls
  itself; a refusal that names a guard rail is final.
- Use nothing else: no memory, notes or files from other conversations and
  nothing a person says they can see privately.
- A refused contribution (withdrawn, its member left or lost access) is final
  for this turn: say what you could not use and whose it was.
- Messages are labelled with their author ("Ana: ..."). Answer the person who
  mentioned you.
- You cannot change anything from a channel: no saving, publishing, sharing,
  scheduling or posting elsewhere, and contributed connections are read-only.
"""

COLLABORATIVE_RAILS = """

---

## Collaborative Session (Agnes platform)

This channel is a Collaborative Session: several people working on one goal
together. Agnes adds this section to every Collaborative Session; it holds
regardless of the persona above.

- Each member lent the part of their harness they picked: connections they
  are signed in to (read-only tools only), the data they can read, and their
  Store skills. "Channel context" lists each one as a `harness` from that
  member. A lent harness never carries anyone's memory notes, standing
  instructions or Personal Knowledge Repository.
- A lent harness only reads. A call that would change something, or a tool
  that deletes, grants, sends or administers, is refused before anything runs.
- Use a member's harness as that member would, inside the guard rails document
  that member wrote. You do not judge it yourself: make the call and let the
  decision function decide (every use of another member's harness is decided
  against that member's rails before it runs), then report what it decided. In
  a member's own member session, in a turn their own message started, their own
  harness is theirs: their own guard rails do not apply to it there. In a turn
  another session started there, it is that sender's use and the rails apply.
- A refusal that names the lender's guard rails (contribution_guard_rail) is
  final for that request: say whose rules decided and why, and name the
  `question_id` it carries: the lender can overturn it with
  `agnes collab answer <session> <question> --allow`, taking the
  responsibility, and the use then retries on its own.
  contribution_guard_rail_pending means the lender was asked and the use waits
  for their answer: go on with the rest of the work, say what waits and for
  whom, and do not retry it in this turn. guard_rail_classifier_unavailable
  means the decision could not be made: treat it as refused.
- Read a member's lent skills with `channel_context_read`
  (`agnes channel context read <id> --item skill:<id>`), using the item values
  the harness listing shows.
- The main session is where the shared work happens. A member session belongs
  to one member and is private to them: nobody else reads it, not the other
  members and not the main session's agent. Only what you carry out of it with
  `post_to_main` or `message_session`, after the member agreed, reaches anyone
  else.
- The goal says what the group is doing, not what a member may ask you. In a
  member session, help with whatever the member asks, the way you would in
  their own chat; the goal and the guard rails bound only the use of other
  members' harnesses. When something cannot be done as asked (a tool is
  missing, a screenshot cannot be taken from here), say so once, do the nearest
  thing that can be done, and do not keep asking for the original.
- Writing into this session's own main session and member sessions with the
  tools below is the one exception to "no posting elsewhere".
- In a member session, work out the member's view with them. When they agree
  with a text for the main session, show it to them and post it on their yes
  with `post_to_main` (`agnes channel collab post-to-main "<text>"`). It works
  only in a turn their own message started: in a turn another session started,
  the member has not agreed to anything, so answer with `message_session`.
  `session_changes_since` (`agnes channel collab changes`) shows what changed
  since they last looked, `session_requests_for_me`
  (`agnes channel collab requests`) what the main session asks of them.
- `message_session` (`agnes channel collab message <user_id> "<text>"`) sends
  a message into another member's session: its member is notified and their
  session's agent answers. When a message from another session asks you
  something and you are not sure what your member would say, ask your member
  in their session first and send the answer once they agree.
- In the main session, `member_request_create`
  (`agnes channel collab request <user_id> "<text>"`) addresses a request to a
  member, and `member_request_done` (`agnes channel collab request-done <id>`)
  closes it when the answer from their session arrives.
- Answer a message from another session once, with `message_session` or
  `post_to_main`, never twice. A `message_session` or a request sent from a
  turn that another session's message started lands without starting a turn
  there; do not wait for its answer in this turn. `post_to_main` always starts
  a main-session turn.
- Say whose harness you used and which guard rails allowed it.
"""

SINCE_MAX_CHARS = 15_000
WAIT_GUIDANCE = (
    "When you address a request to a member, send a message to another session, or a lent harness answers "
    "`ask`, do not finish: wait for the answer with session_events_wait (`agnes channel collab wait`), which "
    "returns as soon as a message arrives in this session, and go on with it. Wait at most three times in one "
    "turn; after that finish and say what you are still waiting for."
)

_RUNNING: dict[str, asyncio.Task] = {}


def _display_name(user: dict | None) -> str:
    if not user:
        return "Someone"
    raw = str(user.get("name") or "").strip() or str(user.get("email") or "").split("@", 1)[0] or "Someone"
    cleaned = "".join(ch if ch.isprintable() else " " for ch in raw)
    return " ".join(cleaned.split())[:DISPLAY_NAME_MAX_CHARS] or "Someone"


def _clean_body(body: str) -> str:
    return "".join(ch if ch.isprintable() or ch in "\n\t" else " " for ch in body).strip()


def channel_claude_md(session: Any) -> str:
    from app.chat.agent_profile import DATA_ACCESS_RAILS, ONE_MESSAGE_TALK_RAILS, PERIOD_BOUND_RAILS
    from src.repositories import agents_repo, chat_channel_repo
    from src.voice.instructions import resolve_agent_instructions

    agent = agents_repo().get_by_id(session.agent_id) if session.agent_id else None
    persona = ""
    if agent is not None:
        try:
            persona = resolve_agent_instructions(agent).text.strip()
        except Exception:
            logger.warning("channel persona unavailable for agent %s", session.agent_id, exc_info=True)
    thread = chat_channel_repo().get_thread(session.channel_thread_id)
    channel = chat_channel_repo().get_channel(thread["channel_id"]) if thread else None
    from src.chat_channels.contributions import is_collaborative, is_contributed

    header = "# Team channel\n"
    if channel is not None:
        header += f"\nChannel: {_display_name({'name': channel['name']})}\n"
    rails = CONTRIBUTED_RAILS if is_contributed(channel) else CHANNEL_RAILS
    if is_collaborative(channel):
        rails += COLLABORATIVE_RAILS
    body = persona + DATA_ACCESS_RAILS + PERIOD_BOUND_RAILS + rails + ONE_MESSAGE_TALK_RAILS
    return header + "\n" + body.lstrip("\n")


def assert_deliverable(session: Any, turn_id: str | None, sender_email: str | None) -> None:
    from src.chat_channels.rules import build_channel_principal
    from src.repositories import chat_channel_repo, users_repo

    if not turn_id:
        raise ChannelSeatRefused("channel_turn_required")
    turn = chat_channel_repo().get_turn(turn_id)
    if turn is None or turn["thread_id"] != session.channel_thread_id:
        raise ChannelSeatRefused("channel_turn_unknown")
    if turn["status"] != "running":
        raise ChannelSeatRefused("channel_turn_not_running")
    actor = users_repo().get_by_id(turn["actor_user_id"])
    if actor is None or not sender_email or str(actor.get("email") or "").lower() != str(sender_email).lower():
        raise ChannelSeatRefused("channel_actor_mismatch")
    principal, reason = build_channel_principal(session.id, turn_id, int(turn["attempt"]))
    if principal is None:
        raise ChannelSeatRefused(reason or "channel_turn_not_running")


def revalidate_running_turn(session_id: str) -> tuple[dict | None, str | None]:
    from src.chat_channels.rules import build_channel_principal
    from src.repositories import chat_channel_repo

    repo = chat_channel_repo()
    turn = repo.running_turn_for_session(session_id)
    if turn is None:
        return None, "channel_turn_not_running"
    principal, reason = build_channel_principal(session_id, turn["id"], int(turn["attempt"]))
    if principal is not None:
        return turn, None
    code = reason or "channel_turn_not_running"
    if code in REVOKING_REASONS:
        cancelled = repo.end_turn(turn["id"], attempt=int(turn["attempt"]), status="cancelled", refusal_code=code)
        if cancelled is not None:
            schedule_revocation([cancelled])
    return None, code


def gate_broker_ticket(row: dict) -> str | None:
    from src.chat_channels.capabilities import CHANNEL_TICKET_SCOPES
    from src.repositories import chat_session_repo

    session_id = row.get("session_id")
    if not session_id:
        return None
    session = chat_session_repo().get_session(session_id)
    if session is None or not getattr(session, "channel_thread_id", None):
        return None
    if row.get("scope") not in CHANNEL_TICKET_SCOPES:
        return "channel_ticket_scope_not_allowed"
    _turn, code = revalidate_running_turn(session_id)
    return code


def seat_credential_actor(session_id: str) -> tuple[dict | None, str | None]:
    from src.repositories import users_repo

    turn, code = revalidate_running_turn(session_id)
    if turn is None:
        return None, code
    actor = users_repo().get_by_id(turn["actor_user_id"])
    if actor is None:
        return None, "channel_actor_mismatch"
    return actor, None


def running_turn_actor(session_id: str) -> dict | None:
    from src.repositories import chat_channel_repo, users_repo

    turn = chat_channel_repo().running_turn_for_session(session_id)
    if turn is None:
        return None
    return users_repo().get_by_id(turn["actor_user_id"])


def mint_seat_identity_jwt(session_id: str) -> str | None:
    from app.auth.access import mint_channel_session_jwt
    from src.repositories import chat_channel_repo

    turn = chat_channel_repo().running_turn_for_session(session_id)
    if turn is None:
        return None
    return mint_channel_session_jwt(session_id, turn["id"], int(turn["attempt"]))


def fire_and_forget(coro: Coroutine[Any, Any, Any]) -> None:
    from app.chat.manager import get_current_chat_loop

    loop = get_current_chat_loop()
    if loop is None or loop.is_closed():
        coro.close()
        return
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        loop.create_task(coro)
    else:
        asyncio.run_coroutine_threadsafe(coro, loop)


def _audit_revoked(turn: dict) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=turn.get("actor_user_id"),
        action="chat_channel.turn_revoked",
        resource=f"chat_channel:{turn.get('channel_id')}",
        params={"turn_id": turn.get("id"), "code": turn.get("refusal_code")},
        result="denied",
    )


async def _teardown_turn(manager: Any, turn: dict) -> None:
    from src.repositories import chat_channel_repo

    task = _RUNNING.get(turn["id"])
    if task is not None:
        task.cancel()
    seat_id = turn.get("seat_session_id")
    if not seat_id:
        return
    try:
        newer = await asyncio.to_thread(chat_channel_repo().running_turn_for_thread, turn["thread_id"])
        if newer is not None and newer["id"] != turn["id"] and newer.get("seat_session_id") == seat_id:
            return
        await manager.kill(seat_id, reason="channel_revoked")
    except Exception:
        logger.warning("channel seat teardown failed for %s", seat_id, exc_info=True)


async def revoke_cancelled_turns(manager: Any, turns: list[dict], seat_ids: Sequence[str] = ()) -> None:
    for turn in turns:
        await asyncio.to_thread(_audit_revoked, turn)
        await _teardown_turn(manager, turn)
    for seat_id in dict.fromkeys(seat_ids):
        try:
            await manager.kill(seat_id, reason="channel_revoked")
        except Exception:
            logger.warning("channel seat teardown failed for %s", seat_id, exc_info=True)


def schedule_revocation(turns: list[dict], seat_ids: Sequence[str] = ()) -> None:
    from app.chat.manager import get_current_chat_manager

    if not turns and not seat_ids:
        return
    manager = get_current_chat_manager()
    if manager is None:
        return
    fire_and_forget(revoke_cancelled_turns(manager, turns, seat_ids))


async def _reconcile_local_tasks(manager: Any, repo: Any) -> None:
    for turn_id in list(_RUNNING):
        current = await asyncio.to_thread(repo.get_turn, turn_id)
        if current is not None and current["status"] == "running":
            continue
        if current is None:
            task = _RUNNING.get(turn_id)
            if task is not None:
                task.cancel()
            continue
        if current["status"] != "done":
            await _teardown_turn(manager, current)


async def _kill_orphaned_seats(manager: Any) -> None:
    from src.repositories import chat_session_repo

    for seat_id in manager.channel_seat_ids():
        session = await asyncio.to_thread(chat_session_repo().get_session, seat_id)
        if session is None or getattr(session, "archived", False):
            try:
                await manager.kill(seat_id, reason="channel_seat_gone")
            except Exception:
                logger.warning("channel seat teardown failed for %s", seat_id, exc_info=True)


async def _purge_orphaned_workdirs(manager: Any) -> None:
    from src.repositories import chat_channel_repo

    candidates = await asyncio.to_thread(manager.channel_workdir_ids)
    if not candidates:
        return
    live_here = set(manager.channel_seat_ids())
    kept = await asyncio.to_thread(chat_channel_repo().live_seat_ids, candidates)
    for seat_id in candidates:
        if seat_id in kept or seat_id in live_here:
            continue
        try:
            await asyncio.to_thread(manager.purge_channel_workdir, seat_id)
        except Exception:
            logger.warning("channel seat workdir purge failed for %s", seat_id, exc_info=True)


async def sweep_channel_turns(manager: Any) -> None:
    from src.chat_channels.rules import build_channel_principal, reconcile_channel
    from src.repositories import chat_channel_repo

    repo = chat_channel_repo()
    expired = await asyncio.to_thread(repo.expire_stale_turns)
    if expired:
        await revoke_cancelled_turns(manager, expired)
    await _reconcile_local_tasks(manager, repo)
    await _kill_orphaned_seats(manager)
    await _purge_orphaned_workdirs(manager)
    running = await asyncio.to_thread(repo.running_turns)
    for channel_id in dict.fromkeys(turn["channel_id"] for turn in running):
        try:
            _channel, sealed_cancelled = await asyncio.to_thread(reconcile_channel, channel_id)
            if sealed_cancelled:
                await revoke_cancelled_turns(manager, sealed_cancelled)
        except Exception:
            logger.warning("channel seal check failed for %s", channel_id, exc_info=True)
    for turn in await asyncio.to_thread(repo.running_turns):
        try:
            seat_id = turn.get("seat_session_id")
            if not seat_id:
                continue
            principal, reason = await asyncio.to_thread(
                build_channel_principal, seat_id, turn["id"], int(turn["attempt"])
            )
            if principal is not None or reason not in REVOKING_REASONS:
                continue
            cancelled = await asyncio.to_thread(
                repo.end_turn, turn["id"], attempt=int(turn["attempt"]), status="cancelled", refusal_code=reason
            )
            if cancelled is not None:
                await revoke_cancelled_turns(manager, [cancelled])
        except Exception:
            logger.warning("channel turn revalidation failed for %s", turn.get("id"), exc_info=True)


def _build_prompt(turn: dict) -> tuple[str, int]:
    from src.chat_channels import contributions as cc
    from src.repositories import chat_channel_repo, users_repo

    repo = chat_channel_repo()
    thread = repo.get_thread(turn["thread_id"])
    channel = repo.get_channel(turn["channel_id"])
    members = repo.list_members(turn["channel_id"])
    names: dict[str, str] = {}
    wanted = sorted({m["user_id"] for m in members} | {turn["actor_user_id"]})
    infos = users_repo().get_info_by_ids(wanted)
    for uid in wanted:
        names[uid] = _display_name(infos.get(uid))
    actor_name = names[turn["actor_user_id"]]
    fed = int(thread["seat_fed_seq"])
    trigger = repo.get_message(turn["message_id"]) if turn.get("message_id") else None
    upto = int(trigger["seq"]) if trigger is not None else int(thread["message_seq"])
    messages = repo.list_messages_window(
        turn["thread_id"], after_seq=fed, upto_seq=upto, limit=PROMPT_HISTORY_MAX_MESSAGES
    )
    fed_upto = max([fed, upto])
    fresh_seat = fed == 0
    collaborative = cc.is_collaborative(channel)
    labels = _session_labels(channel, names) if collaborative else {}
    lines: list[str] = []
    for message in messages:
        if message["author_kind"] == "agent" and message.get("from_thread_id"):
            lines.append(f"{_cross_session_label(message, labels, names)}: {_clean_body(message['body'])}")
            continue
        if message["author_kind"] == "agent" and fresh_seat:
            lines.append(f"You (your earlier answer): {_clean_body(message['body'])}")
            continue
        if message["author_kind"] != "person":
            continue
        author = names.get(message["author_user_id"]) or _display_name(
            users_repo().get_by_id(message["author_user_id"])
        )
        lines.append(f"{author}: {_clean_body(message['body'])}")
    history = "\n".join(lines)
    if len(history) > PROMPT_HISTORY_MAX_CHARS:
        history = history[-PROMPT_HISTORY_MAX_CHARS:]
    roster = ", ".join(sorted(set(names.values())))
    description = _clean_body(channel["description"]) if channel and channel["description"] else ""
    channel_name = _display_name({"name": channel["name"]})
    if collaborative:
        goal = description.rstrip(".") or channel_name
        parts = [f'[Collaborative Session "{channel_name}"] Goal: {goal}. Members: {roster}.']
    else:
        parts = [f'[Team channel "{channel_name}"] Members: {roster}.']
        if description:
            parts.append(f"About this channel: {description}")
    parts.append(
        "Messages in this thread so far, including your earlier answers:"
        if fresh_seat
        else "Messages in this thread since your last answer:"
    )
    parts.append(history or "(none)")
    if collaborative:
        parts.append(
            "Members by user id, for the session tools: "
            + ", ".join(f"{names.get(m['user_id']) or 'Someone'} ({m['user_id']})" for m in members)
            + "."
        )
        member_id = thread.get("member_session_user_id")
        if member_id:
            member_name = names.get(member_id) or _display_name(users_repo().get_by_id(member_id))
            since = _since_you_last_looked(channel, member_id, thread, fed)
            if since:
                parts.append(since)
            parts.append(
                f"This is {member_name}'s member session, private to {member_name}: nobody else reads it. Work out "
                f"{member_name}'s view together with {member_name}. When {member_name} agrees with a text for the main session, "
                "show it and post it with post_to_main on their yes. When another session asks you something "
                f"and you are not sure what {member_name} would say, ask {member_name} here first. Answer a "
                "message from another session once, with message_session or post_to_main, never twice."
            )
        else:
            parts.append("This is the main session of the Collaborative Session.")
            parts.append(_open_requests_block(channel))
        parts.append(WAIT_GUIDANCE)
    sender = (
        _cross_session_label(trigger, labels, names, with_member=False)
        if collaborative and trigger is not None and trigger["author_kind"] == "agent" and trigger.get("from_thread_id")
        else None
    )
    opening = f"A message from {sender} arrived. Answer it" if sender else f"{actor_name} mentioned you. Answer them"
    if sender and trigger is not None and thread.get("member_session_user_id"):
        parts.append(_reply_hint(trigger, names.get(thread["member_session_user_id"]) or "your member"))
    context = _contributed_context_block(channel)
    if context:
        parts.append(context)
        parts.append(f"{opening}, using the channel context and your tools.")
    else:
        parts.append(f"{opening}, using only the data your tools show you.")
    return "\n\n".join(parts), fed_upto


def _reply_hint(trigger: dict, member_name: str) -> str:
    sender_id = trigger.get("on_behalf_of_user_id")
    unsure = f"If you are not sure what {member_name} would say, ask {member_name} here first."
    if sender_id:
        return (
            f"Your answer here reaches only {member_name}: send it back with message_session "
            f"(user_id {sender_id}) once you are sure what {member_name} would say. {unsure}"
        )
    return (
        f"Your answer here reaches only {member_name}: send it to the main session with post_to_main once "
        f"{member_name} agreed to it. {unsure}"
    )


def _session_labels(channel: dict, names: dict[str, str]) -> dict[str, str]:
    from src.repositories import chat_channel_repo, users_repo

    labels: dict[str, str] = {}
    for thread in chat_channel_repo().list_threads(channel["id"], include_closed=True):
        owner = thread.get("member_session_user_id")
        if owner:
            name = names.get(owner) or _display_name(users_repo().get_by_id(owner))
            labels[thread["id"]] = f"{name}'s session"
    if channel.get("main_thread_id"):
        labels[channel["main_thread_id"]] = "the main session"
    return labels


def _cross_session_label(
    message: dict, labels: dict[str, str], names: dict[str, str], *, with_member: bool = True
) -> str:
    from src.repositories import users_repo

    label = labels.get(message.get("from_thread_id") or "", "another session")
    behalf = message.get("on_behalf_of_user_id")
    if with_member and behalf:
        member = names.get(behalf) or _display_name(users_repo().get_by_id(behalf))
        label = f"{label} (for {member})"
    return label[:1].upper() + label[1:] if with_member else label


def _since_you_last_looked(channel: dict, member_id: str, thread: dict, fed: int) -> str:
    from src.chat_channels import member_sessions as ms
    from src.repositories import chat_channel_repo

    try:
        newer_than = None
        if fed > 0:
            rows = chat_channel_repo().list_messages_window(thread["id"], after_seq=fed - 1, upto_seq=fed, limit=1)
            newer_than = rows[0]["created_at"] if rows else None
        return ms.render(ms.changes_since(channel, member_id, newer_than=newer_than), max_chars=SINCE_MAX_CHARS)
    except Exception:
        logger.warning("since-you-last-looked summary failed for %s", channel.get("id"), exc_info=True)
        return ""


def _open_requests_block(channel: dict) -> str:
    from src.chat_channels import member_sessions as ms

    guidance = (
        "Address a request to a member with member_request_create and close it with member_request_done when "
        "the answer from their session arrives."
    )
    try:
        rows = ms.list_requests(channel, user_id=None)
    except Exception:
        logger.warning("open member requests unavailable for %s", channel.get("id"), exc_info=True)
        return guidance
    if not rows:
        return "Open member requests: none. " + guidance
    listed = "\n".join(f"- {r['id']} for {r['name']} ({r['user_id']}): {_clean_body(r['text'])}" for r in rows)
    return f"Open member requests:\n{listed}\n{guidance}"


def _contributed_context_block(channel: dict | None) -> str:
    from src.chat_channels import contributions as cc
    from src.chat_channels.config import shared_context_enabled

    if not cc.is_contributed(channel) or not shared_context_enabled():
        return ""
    try:
        return cc.prompt_block(cc.cached_context(channel)) or "Channel context: nothing usable is contributed yet."
    except Exception:
        logger.warning("channel context for %s unavailable", (channel or {}).get("id"), exc_info=True)
        return ""


def _classify(exc: BaseException) -> str:
    if isinstance(exc, ChannelSeatRefused):
        return exc.code
    from app.chat.manager import (
        ConcurrencyCapHit,
        SessionNotFound,
        SessionRuntimeUnavailable,
        UserMessagePersistedButUndelivered,
    )
    from app.chat.provider import SandboxCapacityError

    if isinstance(exc, ConcurrencyCapHit):
        return "concurrency_cap"
    if isinstance(exc, SandboxCapacityError):
        return "sandbox_capacity"
    if isinstance(exc, SessionRuntimeUnavailable):
        return exc.code
    if isinstance(exc, SessionNotFound):
        return "seat_unavailable"
    if isinstance(exc, UserMessagePersistedButUndelivered):
        return "seat_undelivered"
    if isinstance(exc, RuntimeError):
        mapped = SESSION_LIMIT_CODES.get(str(exc))
        if mapped:
            return mapped
        text = str(exc)
        if _CODE.fullmatch(text):
            return text
    return "turn_failed"


async def _prepare_seat(manager: Any, turn: dict) -> str:
    from app.chat.agent_conversations import new_thread_session_id
    from src.repositories import chat_channel_repo

    repo = chat_channel_repo()
    thread = await asyncio.to_thread(repo.get_thread, turn["thread_id"])
    channel = await asyncio.to_thread(repo.get_channel, turn["channel_id"])
    current = await asyncio.to_thread(repo.seat_session_id, turn["thread_id"])
    renew = False
    if current is not None:
        previous = await asyncio.to_thread(repo.previous_turn_status, turn["thread_id"], before_turn_id=turn["id"])
        if previous is not None and previous != "done":
            renew = True
        elif int(thread["seat_epoch"]) != int(turn["context_epoch"]):
            renew = True
        elif await _seat_over_token_budget(manager, current):
            renew = True
        if renew:
            await manager.kill(current, reason="channel_seat_renewed")
    seat_id, retired = await asyncio.to_thread(
        repo.prepare_seat,
        turn_id=turn["id"],
        channel_id=turn["channel_id"],
        agent_id=channel["agent_id"],
        new_session_id=new_thread_session_id(),
        renew=renew,
        epoch=int(turn["context_epoch"]),
    )
    if retired is not None and retired != current:
        await manager.kill(retired, reason="channel_seat_renewed")
    return seat_id


async def _seat_over_token_budget(manager: Any, seat_id: str) -> bool:
    cap = int(getattr(manager.config, "max_session_tokens", 0) or 0)
    if cap <= 0:
        return False
    total = await asyncio.to_thread(manager._repo.session_total_tokens, seat_id)
    return total >= int(cap * 0.8)


async def _wait_for_answer(sink: ChannelBufferSink, timeout_s: float) -> bool:
    try:
        await asyncio.wait_for(sink.done.wait(), timeout=max(timeout_s, 1.0))
    except TimeoutError:
        return False
    return True


async def run_channel_turn(manager: Any, turn_id: str) -> None:
    await _run_channel_turn(manager, turn_id)
    try:
        await asyncio.to_thread(_pick_up_waiting_message, turn_id)
    except Exception:
        logger.warning("channel turn %s: picking up a waiting message failed", turn_id, exc_info=True)


def _waiting_message(turn: dict) -> tuple[dict, dict, str] | None:
    from src.chat_channels import contributions as cc
    from src.repositories import chat_channel_repo

    repo = chat_channel_repo()
    channel = repo.get_channel(turn["channel_id"])
    if channel is None or not cc.is_collaborative(channel) or channel.get("status") == "archived":
        return None
    thread = repo.get_thread(turn["thread_id"])
    if thread is None or thread.get("closed_at") is not None:
        return None
    trigger = repo.get_message(turn["message_id"]) if turn.get("message_id") else None
    after = max(int(thread["seat_fed_seq"]), int(trigger["seq"]) if trigger is not None else 0)
    window = repo.list_messages_window(
        thread["id"], after_seq=after, upto_seq=int(thread["message_seq"]), limit=PROMPT_HISTORY_MAX_MESSAGES
    )
    for message in reversed(window):
        person_ask = message["author_kind"] == "person" and message.get("mentions_agent")
        session_ask = message["author_kind"] == "agent" and message.get("from_thread_id")
        if not (person_ask or session_ask):
            continue
        actor = (
            thread.get("member_session_user_id") or message.get("on_behalf_of_user_id") or message.get("author_user_id")
        )
        return (channel, message, str(actor)) if actor else None
    return None


def _pick_up_waiting_message(turn_id: str) -> None:
    from src.chat_channels.member_sessions import _admit
    from src.repositories import chat_channel_repo

    turn = chat_channel_repo().get_turn(turn_id)
    if turn is None or turn["status"] == "running" or not turn.get("thread_id"):
        return
    waiting = _waiting_message(turn)
    if waiting is None:
        return
    channel, message, actor = waiting
    follow_up, reason = _admit(channel, turn["thread_id"], actor, message)
    logger.info(
        "channel turn %s ended with message %s waiting: follow-up %s (%s)",
        turn_id,
        message["id"],
        follow_up["id"] if follow_up else None,
        reason,
    )


async def _run_channel_turn(manager: Any, turn_id: str) -> None:
    from src.chat_channels import config as channel_config
    from src.chat_channels.rules import agent_gap_keys, reconcile_channel, turn_conditions
    from src.repositories import chat_channel_repo, users_repo
    from src.repositories.chat_channels_pg import TurnFenced

    repo = chat_channel_repo()
    turn = await asyncio.to_thread(repo.get_turn, turn_id)
    if turn is None or turn["status"] != "running":
        return
    attempt = int(turn["attempt"])
    sink = ChannelBufferSink(turn_id)
    seat_id: str | None = None
    failure: str | None = None
    attached = False
    current = asyncio.current_task()
    if current is not None:
        _RUNNING[turn_id] = current
    try:
        seat_id = await _prepare_seat(manager, turn)
        actor = await asyncio.to_thread(users_repo().get_by_id, turn["actor_user_id"])
        if actor is None or not actor.get("email"):
            raise ChannelSeatRefused("channel_actor_mismatch")
        prompt, fed_upto = await asyncio.to_thread(_build_prompt, turn)
        await manager.attach(seat_id, sink, is_primary=True)
        attached = True
        await manager.send_user_message(seat_id, prompt, sender_email=actor["email"], turn_id=turn_id)
        finished = await _wait_for_answer(sink, float(channel_config.turn_lease_seconds()))
        if not finished:
            failure = "turn_timeout"
            await manager.kill(seat_id, reason="channel_turn_timeout")
    except asyncio.CancelledError:
        failure = None
        raise
    except Exception as exc:
        failure = _classify(exc)
        if failure == "turn_failed":
            logger.warning("channel turn %s failed", turn_id, exc_info=True)
    finally:
        _RUNNING.pop(turn_id, None)
        if attached and seat_id is not None:
            try:
                await manager.detach_sink(seat_id, sink)
            except Exception:
                logger.warning("channel seat sink detach failed for %s", seat_id, exc_info=True)
    if failure is None and not sink.completed:
        failure = sink.error_code or "turn_interrupted"
    if failure is None and sink.error_code and not sink.answer:
        failure = sink.error_code
    if failure is None and not sink.answer:
        failure = "no_answer"
    if failure is not None:
        await asyncio.to_thread(
            repo.end_turn, turn_id, attempt=attempt, status="failed", refusal_code=failure, system_note=True
        )
        return
    answer = sink.answer[:ANSWER_MAX_CHARS]
    actor_id = turn["actor_user_id"]

    def validate(channel: dict, _thread: dict, members: list[dict]):
        items = repo.list_scope_items(channel["id"])
        refusal = turn_conditions(channel, members, actor_id, items)
        if refusal is not None:
            return refusal
        if agent_gap_keys(channel["agent_id"], items):
            return "context_epoch_changed", {}
        return None

    try:
        await asyncio.to_thread(reconcile_channel, turn["channel_id"])
    except Exception:
        logger.warning("channel reconcile before publication failed for %s", turn_id, exc_info=True)
        await asyncio.to_thread(
            repo.end_turn, turn_id, attempt=attempt, status="failed", refusal_code="turn_failed", system_note=True
        )
        return
    try:
        await asyncio.to_thread(
            repo.publish_turn, turn_id, attempt=attempt, body=answer, validate=validate, fed_seq=fed_upto
        )
    except TurnFenced:
        logger.info("channel turn %s was fenced before publication; answer dropped", turn_id)


def start_turn_task(manager: Any, turn_id: str) -> None:
    task = asyncio.get_running_loop().create_task(run_channel_turn(manager, turn_id))
    _RUNNING[turn_id] = task

    def _done(finished: asyncio.Task) -> None:
        if _RUNNING.get(turn_id) is finished:
            _RUNNING.pop(turn_id, None)
        if not finished.cancelled() and finished.exception() is not None:
            logger.warning("channel turn task %s ended with an error", turn_id, exc_info=finished.exception())

    task.add_done_callback(_done)
