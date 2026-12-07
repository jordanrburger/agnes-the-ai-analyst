"""Slack interactivity (Block Kit button clicks) parsing + routing.

Signature verification lives in app/api/slack.py; by the time a payload
reaches parse_interaction it is trusted. Handlers deliver async via the
Slack Web API / response_url and never raise (each dispatch runs under
events._run_logged, so an exception becomes a logged best-effort failure,
never a Slack retry).
"""

from __future__ import annotations

from app.instance_config import with_brand
import asyncio
import logging
import secrets
import time as _time
from dataclasses import dataclass, field
from typing import Any

from app.chat.audit import write_audit
from services.slack_bot import blocks, sender
from services.slack_bot.binding import is_channel_allowlisted, lookup_user_email
from services.slack_bot.commands import _soft_archive_dm_for_button as _soft_archive_dm

logger = logging.getLogger(__name__)

# Share-to-channel answer store. A /agnes answer can exceed the 2000-char
# Slack button `value` cap, so only a token rides in the button; the body
# lives here keyed by token with a short TTL.
#
# WARNING — PROCESS-LOCAL, NOT MULTI-REPLICA SAFE. The old justification
# ("chat is disabled under multiple uvicorn workers") is no longer true:
# the multi-worker/replica chat gate is lifted for coordination.backend=
# redis (wave-2F task 7), so a share-button click can land on a replica
# that never stored the token and would miss. This dict is currently
# DORMANT — no production code path calls store_share_answer (the Share
# button producer was never wired) — so nothing is broken today.
# TODO(multi-replica): before wiring any producer to store_share_answer,
# move this store to the coordination backend (kv_set/kv_get with the same
# TTL), like the other cross-replica chat state. Do NOT ship a producer on
# top of this process-local dict.
_SHARE_TTL_SECONDS = 30 * 60
_SHARE_ANSWERS: dict[str, tuple[float, str]] = {}


def store_share_answer(text: str) -> str:
    """Stash a shareable answer body, returning its lookup token."""
    token = secrets.token_urlsafe(12)
    _SHARE_ANSWERS[token] = (_time.monotonic(), text)
    return token


def get_share_answer(token: str) -> str | None:
    """Return the stored body, or None if missing/expired (and evict it)."""
    entry = _SHARE_ANSWERS.get(token)
    if entry is None:
        return None
    stored_at, text = entry
    if (_time.monotonic() - stored_at) > _SHARE_TTL_SECONDS:
        _SHARE_ANSWERS.pop(token, None)
        return None
    return text


@dataclass(frozen=True)
class Interaction:
    action_id: str
    slack_user_id: str
    channel_id: str
    response_url: str
    value: dict[str, Any] = field(default_factory=dict)
    action_ts: str = ""
    message_ts: str = ""
    thread_ts: str = ""
    message_text: str = ""
    message_blocks: list[dict[str, Any]] = field(default_factory=list)


def parse_interaction(payload: dict[str, Any]) -> Interaction:
    """Normalize a Slack block_actions payload into an Interaction.

    Only the first clicked action is considered (Agnes never bundles two
    interactive elements into one block that fire together)."""
    actions = payload.get("actions") or []
    first = actions[0] if actions else {}
    raw_message = payload.get("message")
    message: dict[str, Any] = raw_message if isinstance(raw_message, dict) else {}
    raw_blocks = message.get("blocks")
    message_blocks: list[Any] = raw_blocks if isinstance(raw_blocks, list) else []
    return Interaction(
        action_id=first.get("action_id", ""),
        slack_user_id=(payload.get("user") or {}).get("id", ""),
        channel_id=(payload.get("channel") or {}).get("id", ""),
        response_url=payload.get("response_url", ""),
        value=blocks.decode_value(first.get("value", "")),
        action_ts=str(first.get("action_ts") or ""),
        message_ts=str(message.get("ts") or ""),
        thread_ts=str(message.get("thread_ts") or ""),
        message_text=str(message.get("text") or ""),
        message_blocks=[b for b in message_blocks if isinstance(b, dict)],
    )


async def _notify(it: Interaction, text: str) -> None:
    if (
        it.channel_id
        and it.slack_user_id
        and await sender.send_ephemeral_to_user(it.channel_id, it.slack_user_id, text, thread_ts=it.thread_ts)
    ):
        return
    await sender.send_ephemeral(it.response_url, text)


async def dispatch_interaction(app, interaction: Interaction) -> None:
    if interaction.action_id == blocks.ACTION_STOP:
        await _on_stop(app, interaction)
    elif interaction.action_id == blocks.ACTION_SHARE_CHANNEL:
        await _on_share(app, interaction)
    elif interaction.action_id == blocks.ACTION_NEW_SESSION:
        await _on_new_session(app, interaction)
    elif interaction.action_id.startswith(f"{blocks.ACTION_PROMPT}:"):
        await _on_prompt(app, interaction)
    else:
        # Link buttons (Continue-on-web) never POST; anything else is unknown.
        logger.info("ignoring unrouted interaction action_id=%s", interaction.action_id)


async def _on_stop(app, it: Interaction) -> None:
    repo = app.state.chat_repo
    mgr = app.state.chat_manager
    clicker_email = lookup_user_email(repo, it.slack_user_id)
    chat_id = it.value.get("chat_id", "")
    owner = it.value.get("owner", "")
    if not clicker_email:
        await _notify(it, with_brand("Bind your Slack identity first (DM {brand} to start)."))
        return
    if clicker_email != owner:
        await _notify(it, "Only the session owner can stop it.")
        return
    if mgr is None:
        # api-role replica (no ChatManager — only Role.GATEWAY builds one):
        # mirror ChatManager.cancel's non-owner branch and publish a
        # control:cancel for the owning gateway's consumer to execute
        # (wave-2F final review F1). No owner -> idempotent no-op, same as
        # cancel() with no live session.
        from app.chat import inbound, routing

        lease_owner = await asyncio.to_thread(routing.owner_of, chat_id)
        if lease_owner is not None and lease_owner != routing.this_gateway_id():
            try:
                await inbound.publish_control(chat_id, "cancel")
            except inbound.InboundPublishFailed:
                logger.warning("cross-gateway cancel for %s could not be published", chat_id)
        return
    await mgr.cancel(chat_id)  # idempotent; sink strips the button on `cancelled`


async def _on_share(app, it: Interaction) -> None:
    repo = app.state.chat_repo
    conn = repo._conn
    clicker_email = lookup_user_email(repo, it.slack_user_id)
    if not clicker_email:
        await _notify(it, with_brand("Bind your Slack identity first (DM {brand} to start)."))
        return
    channel_id = it.value.get("channel_id", "")
    # SECURITY: re-check the allowlist at click time against the
    # signature-verified channel — never trust a stale grant or the payload's
    # display channel. is_channel_allowlisted does a direct Everyone-scoped
    # grant lookup (no admin short-circuit).
    if not is_channel_allowlisted(conn, channel_id):
        await _notify(it, with_brand("{brand} can't post in this channel."))
        return
    body = get_share_answer(it.value.get("token", ""))
    if body is None:
        await _notify(it, "That answer expired — re-run /agnes to share again.")
        return
    await sender.post_channel_message(channel_id, body)
    # Clear the ephemeral; the public post already landed, so a response_url
    # expiry here is non-fatal.
    try:
        await sender.respond_via_response_url(it.response_url, {"delete_original": True})
    except Exception:
        logger.warning("response_url clear failed after share (post already public)")
    write_audit(
        user_email=clicker_email,
        action="slack_share",
        details={"channel_id": channel_id},
    )


async def _on_new_session(app, it: Interaction) -> None:
    repo = app.state.chat_repo
    clicker_email = lookup_user_email(repo, it.slack_user_id)
    owner = it.value.get("owner", "")
    channel_id = it.value.get("channel_id", "")
    if not clicker_email or clicker_email != owner:
        await _notify(it, "This session belongs to someone else; only its owner can reset it.")
        return
    await _soft_archive_dm(app, owner, channel_id)
    await _notify(it, "Started a fresh session — your next message begins anew.")


def _prompt_session_is_active(app, it: Interaction, owner: str, thread_ts: str) -> bool:
    chat_id = str(it.value.get("chat_id") or "")
    if not chat_id:
        return False
    repo = app.state.chat_repo
    if it.value.get("dm"):
        session = repo.get_slack_dm_session(it.channel_id)
    else:
        session = repo.get_slack_thread_session(it.channel_id, thread_ts, owner) if thread_ts else None
    return session is not None and session.id == chat_id


async def _on_prompt(app, it: Interaction) -> None:
    clicker_email = lookup_user_email(app.state.chat_repo, it.slack_user_id)
    owner = str(it.value.get("owner") or "")
    text = str(it.value.get("text") or "").strip()
    if not clicker_email:
        await _notify(it, with_brand("Bind your Slack identity first (DM {brand} to start)."))
        return
    if clicker_email != owner:
        await _notify(
            it,
            with_brand(
                "These suggestions continue someone else's conversation. Mention {brand} to ask your own question."
            ),
        )
        return
    if not text or not it.channel_id:
        return
    thread_ts = it.thread_ts or it.message_ts
    if not _prompt_session_is_active(app, it, owner, thread_ts):
        await _notify(
            it, "That suggestion belongs to a conversation that has ended. Send your question as a new message."
        )
        return
    if it.message_ts and it.message_blocks:
        kept = [b for b in it.message_blocks if b.get("block_id") != blocks.PROMPTS_BLOCK_ID]
        kept.append(
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": f"<@{it.slack_user_id}> asked: {blocks._slack_text(text)}"}],
            }
        )
        await sender.update_message(it.channel_id, it.message_ts, it.message_text or text, kept)
    message_ts = it.action_ts or f"{_time.time():.6f}"
    from services.slack_bot.events import dispatch_event

    if it.value.get("dm"):
        event = {
            "type": "message",
            "channel_type": "im",
            "channel": it.channel_id,
            "user": it.slack_user_id,
            "text": text,
            "ts": message_ts,
            "thread_ts": thread_ts or message_ts,
        }
    else:
        event = {
            "type": "app_mention",
            "channel": it.channel_id,
            "user": it.slack_user_id,
            "text": text,
            "ts": message_ts,
            "thread_ts": thread_ts or message_ts,
        }
    await dispatch_event(app, event)
