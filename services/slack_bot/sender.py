"""Outbound Slack API calls (chat.postMessage in a thread)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import httpx

from services.slack_bot.secrets import slack_secret

logger = logging.getLogger(__name__)

SENT = "sent"
REJECTED = "rejected"
AMBIGUOUS = "ambiguous"
_ERROR_CODE = re.compile(r"[a-z0-9_]{1,60}")
_NOTHING_SENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


@dataclass(frozen=True)
class SlackSendResult:
    outcome: str
    ref: str | None = None
    error: str | None = None


def _slack_error(data: object, status: int) -> str:
    code = data.get("error") if isinstance(data, dict) else None
    if isinstance(code, str) and _ERROR_CODE.fullmatch(code):
        return code
    return f"http_{status}"


def _json(resp: httpx.Response) -> object:
    try:
        return resp.json()
    except ValueError:
        return None


async def send_dm_checked(slack_user_id: str, text: str) -> SlackSendResult:
    """Direct-message one person, never unfurling links, and report what Slack
    actually answered: ``sent`` (with the message ts), ``rejected`` (Slack or
    the network refused before anything was delivered) or ``ambiguous`` (the
    request may have been delivered but the answer was lost)."""
    token = slack_secret("SLACK_BOT_TOKEN")
    if not token:
        return SlackSendResult(REJECTED, error="token_missing")
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            opened = await client.post(
                "https://slack.com/api/conversations.open", headers=headers, json={"users": slack_user_id}
            )
        except httpx.HTTPError as exc:
            return SlackSendResult(REJECTED, error=type(exc).__name__.lower())
        data = _json(opened)
        channel = data.get("channel", {}).get("id") if isinstance(data, dict) else None
        if opened.status_code != 200 or not isinstance(data, dict) or not data.get("ok") or not channel:
            return SlackSendResult(REJECTED, error=_slack_error(data, opened.status_code))
        try:
            posted = await client.post(
                "https://slack.com/api/chat.postMessage",
                headers=headers,
                json={"channel": channel, "text": text, "unfurl_links": False, "unfurl_media": False},
            )
        except _NOTHING_SENT_ERRORS as exc:
            return SlackSendResult(REJECTED, error=type(exc).__name__.lower())
        except httpx.HTTPError as exc:
            return SlackSendResult(AMBIGUOUS, error=type(exc).__name__.lower())
    data = _json(posted)
    if posted.status_code == 200 and isinstance(data, dict) and data.get("ok"):
        return SlackSendResult(SENT, ref=f"{channel}:{data.get('ts') or ''}")
    return SlackSendResult(REJECTED, error=_slack_error(data, posted.status_code))


async def send_ephemeral(
    response_url: str,
    text: str,
    blocks: list | None = None,
) -> None:
    """Deliver an ephemeral message to a slash command's response_url.

    response_url is limited to ~30 min / 5 posts — single-shot use only.
    No bot token needed: the URL itself authorizes the post.
    """
    payload: dict = {"response_type": "ephemeral", "replace_original": False, "text": text}
    if blocks is not None:
        payload["blocks"] = blocks
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(response_url, json=payload)
    if resp.status_code != 200:
        logger.warning("response_url ephemeral rejected: %s %s", resp.status_code, resp.text[:200])


async def open_im(slack_user_id: str) -> str | None:
    """Resolve a user's DM channel id via conversations.open.

    A slash command fired in a public channel carries that channel's id,
    not the DM channel — keying a SLACK_DM session on it would break
    dedup. Returns the IM channel id, or None on missing token / error.
    """
    token = slack_secret("SLACK_BOT_TOKEN")
    if not token:
        logger.error("SLACK_BOT_TOKEN missing — cannot open IM")
        return None
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(
            "https://slack.com/api/conversations.open",
            headers={"Authorization": f"Bearer {token}"},
            json={"users": slack_user_id},
        )
    try:
        data = resp.json()
    except Exception:
        logger.exception("conversations.open returned non-JSON")
        return None
    if not data.get("ok"):
        logger.error("conversations.open failed: %s", data.get("error"))
        return None
    return data.get("channel", {}).get("id")


async def send_ephemeral_to_user(channel: str, slack_user_id: str, text: str, *, thread_ts: str = "") -> bool:
    """Post an ephemeral message visible only to ``slack_user_id`` in
    ``channel`` via chat.postEphemeral. Used for all mention denials so we
    never leak channel-enablement or thread ownership into the channel.

    Distinct from the Phase-2 ``send_ephemeral(response_url, ...)`` helper —
    that one POSTs to a slash-command response_url, this one calls the Web API.
    """
    token = slack_secret("SLACK_BOT_TOKEN")
    if not token:
        logger.error("SLACK_BOT_TOKEN missing — cannot post ephemeral")
        return False
    payload: dict = {"channel": channel, "user": slack_user_id, "text": text}
    if thread_ts:
        payload["thread_ts"] = thread_ts
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                "https://slack.com/api/chat.postEphemeral",
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            )
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        logger.warning("chat.postEphemeral failed for channel %s", channel, exc_info=True)
        return False
    if not data.get("ok"):
        logger.warning("chat.postEphemeral rejected in channel %s: %s", channel, data.get("error"))
        return False
    return True


async def post_thread_reply_with_blocks(
    channel: str,
    thread_ts: str,
    text: str,
    blocks: list[dict],
) -> str | None:
    """Post a threaded reply with Block Kit blocks; return the message ts
    (so the caller can later chat.update it to strip the buttons), or None
    on failure."""
    token = slack_secret("SLACK_BOT_TOKEN")
    if not token:
        logger.error("SLACK_BOT_TOKEN missing — cannot reply")
        return None
    # Empty thread_ts (e.g. a SlackSinkBridge re-established by the owner
    # from a forwarded /agnes command, which has no message ts) → post a
    # top-level message; Slack rejects an empty-string thread_ts.
    payload: dict = {"channel": channel, "text": text, "blocks": blocks}
    if thread_ts:
        payload["thread_ts"] = thread_ts
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(
            "https://slack.com/api/chat.postMessage",
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
        )
    data = resp.json()
    if not data.get("ok"):
        logger.error("chat.postMessage failed: %s", data.get("error"))
        return None
    return data.get("ts")


async def update_message(channel: str, ts: str, text: str, blocks: list[dict]) -> bool:
    """Edit an existing message (used to strip the Stop button at turn end)."""
    token = slack_secret("SLACK_BOT_TOKEN")
    if not token:
        logger.error("SLACK_BOT_TOKEN missing — cannot update")
        return False
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(
            "https://slack.com/api/chat.update",
            headers={"Authorization": f"Bearer {token}"},
            json={"channel": channel, "ts": ts, "text": text, "blocks": blocks},
        )
    data = resp.json()
    if data.get("ok") is False:
        logger.warning("chat.update failed: %s", data.get("error"))
        return False
    return True


async def post_channel_message(
    channel: str, text: str, *, unfurl_links: bool | None = None, unfurl_media: bool | None = None
) -> None:
    """Public, non-threaded channel post (Share-to-channel promotion)."""
    token = slack_secret("SLACK_BOT_TOKEN")
    if not token:
        logger.error("SLACK_BOT_TOKEN missing — cannot post")
        return
    payload: dict = {"channel": channel, "text": text}
    if unfurl_links is not None:
        payload["unfurl_links"] = unfurl_links
    if unfurl_media is not None:
        payload["unfurl_media"] = unfurl_media
    async with httpx.AsyncClient(timeout=10) as client:
        await client.post(
            "https://slack.com/api/chat.postMessage",
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
        )


async def post_channel_message_checked(channel: str, text: str) -> SlackSendResult:
    token = slack_secret("SLACK_BOT_TOKEN")
    if not token:
        return SlackSendResult(REJECTED, error="token_missing")
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            posted = await client.post(
                "https://slack.com/api/chat.postMessage",
                headers={"Authorization": f"Bearer {token}"},
                json={"channel": channel, "text": text, "unfurl_links": False, "unfurl_media": False},
            )
        except _NOTHING_SENT_ERRORS as exc:
            return SlackSendResult(REJECTED, error=type(exc).__name__.lower())
        except httpx.HTTPError as exc:
            return SlackSendResult(AMBIGUOUS, error=type(exc).__name__.lower())
    data = _json(posted)
    if posted.status_code == 200 and isinstance(data, dict) and data.get("ok"):
        return SlackSendResult(SENT, ref=f"{channel}:{data.get('ts') or ''}")
    return SlackSendResult(REJECTED, error=_slack_error(data, posted.status_code))


async def respond_via_response_url(response_url: str, body: dict) -> None:
    """POST a raw body to a Slack response_url (clear-ephemeral, ephemeral
    fallback). 30-min / 5-post limited — single-shot use only."""
    async with httpx.AsyncClient(timeout=10) as client:
        await client.post(response_url, json=body)


async def add_reaction(channel: str, ts: str, emoji: str) -> None:
    """Best-effort emoji reaction on a message (reactions.add).

    Used as the instant acknowledgement when a mention routes to a bound
    agent profile — the session spawn takes seconds, the reaction must not.
    Failures (missing `reactions:write` scope, already_reacted, deleted
    message) are logged and swallowed: an ack must never block or fail the
    session path it decorates.
    """
    token = slack_secret("SLACK_BOT_TOKEN")
    if not token:
        logger.error("SLACK_BOT_TOKEN missing — cannot react")
        return
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                "https://slack.com/api/reactions.add",
                headers={"Authorization": f"Bearer {token}"},
                json={"channel": channel, "timestamp": ts, "name": emoji},
            )
        body = resp.json()
        if not body.get("ok") and body.get("error") != "already_reacted":
            logger.warning("reactions.add failed for %s/%s: %s", channel, ts, body.get("error"))
    except Exception:
        logger.warning("reactions.add errored for %s/%s", channel, ts, exc_info=True)


async def send_thread_reply(channel: str, thread_ts: str, text: str) -> None:
    token = slack_secret("SLACK_BOT_TOKEN")
    if not token:
        logger.error("SLACK_BOT_TOKEN missing — cannot reply")
        return
    # Empty thread_ts → top-level message (see post_thread_reply_with_blocks).
    payload: dict = {"channel": channel, "text": text}
    if thread_ts:
        payload["thread_ts"] = thread_ts
    async with httpx.AsyncClient(timeout=10) as client:
        await client.post(
            "https://slack.com/api/chat.postMessage",
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
        )


async def upload_image(data: bytes, *, filename: str, title: str) -> str | None:
    token = slack_secret("SLACK_BOT_TOKEN")
    if not token or not data:
        return None
    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            ticket = _json(
                await client.post(
                    "https://slack.com/api/files.getUploadURLExternal",
                    headers=headers,
                    data={"filename": filename, "length": str(len(data))},
                )
            )
            if not isinstance(ticket, dict) or not ticket.get("ok"):
                logger.warning("files.getUploadURLExternal failed: %s", _slack_error(ticket, 200))
                return None
            upload = await client.post(str(ticket["upload_url"]), content=data)
            upload.raise_for_status()
            done = _json(
                await client.post(
                    "https://slack.com/api/files.completeUploadExternal",
                    headers=headers,
                    json={"files": [{"id": ticket["file_id"], "title": title}]},
                )
            )
    except httpx.HTTPError:
        logger.warning("Slack image upload failed for %s", filename, exc_info=True)
        return None
    if not isinstance(done, dict) or not done.get("ok"):
        logger.warning("files.completeUploadExternal failed: %s", _slack_error(done, 200))
        return None
    return str(ticket["file_id"])
