"""Slack ↔ ChatManager pump bridge.

ChatManager.attach() reads frames off the runner subprocess and writes
them to a WebSocket via `ws.send_json({type: ...})`. For Slack DMs there
is no WebSocket — we want assistant_message frames forwarded to
`chat.postMessage` in the originating thread instead.

`SlackSinkBridge` is a duck-typed "WebSocket" that satisfies the manager's
contract (`.send_json`, `.receive_json`, `.close`) but routes frames to
`send_thread_reply`. Token / tool_call / housekeeping frames are dropped
(too chatty for Slack); only assistant_message, error, cancelled, and the
approval round-trip become visible chat posts.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.chat import session_file_delivery
from app.chat.chart_image import chart_png
from app.chat.reply_cards import (
    Chart,
    ReplyCard,
    answer_after_tools,
    build_reply_card,
    parse_elements,
    streaming_safe,
    visible_reply,
    with_answer_card,
)
from app.chat.sources import strip_block, strip_next_actions_block, strip_run_report_block
from services.slack_bot.blocks import (
    ACTION_STOP,
    _slack_text,
    continue_on_web_block,
    file_link_blocks,
    files_note_blocks,
    files_unavailable_blocks,
    new_session_block,
    stop_actions_block,
    stop_button_blocks,
)
from services.slack_bot.cards import card_blocks, fallback_text, plain_blocks, to_mrkdwn
from services.slack_bot.sender import (
    post_thread_reply_with_blocks,
    send_ephemeral,
    send_thread_reply,
    update_message,
    upload_image,
)

logger = logging.getLogger(__name__)

_RUNNER_GONE_KINDS = frozenset({"server_restarting", "subprocess_crashed"})
_RUNNER_GONE_TEXT = ":warning: Agnes restarted while answering, so this reply stopped here. Send your message again."
_RUNNER_RETRY_TEXT = (
    ":warning: Agnes restarted while answering and is trying again. If no answer follows, send your message again."
)


class SlackSinkBridge:
    """Duck-typed WebSocket adapter for the ChatManager pump.

    Forwards `assistant_message` frames to Slack as a single
    `chat.postMessage` in the originating thread. Discards token / ready /
    runner_ready / tool_call / tool_result frames (too chatty for Slack);
    `error` and `cancelled` post visible thread messages so the user knows
    something happened, and `approval_request` posts the Continue-on-web
    nudge for a tool call waiting on a human (Slack renders no approve/deny
    card of its own — the decision comes back over the web WebSocket).

    Note the absence of ``supports_approvals``: this bridge is push-only
    for approvals, so ``ChatManager`` never counts it as a client that can
    answer one.
    """

    def __init__(
        self,
        *,
        channel: str,
        thread_ts: str,
        chat_id: str = "",
        owner: str = "",
        web_base: str = "",
        is_dm: bool = True,
    ) -> None:
        self._channel = channel
        self._thread_ts = thread_ts
        self._chat_id = chat_id
        self._owner = owner
        self._web_base = web_base
        # A plain-text reply only reaches the runner from a DM
        # (`services.slack_bot.events.dispatch_event` routes a bare
        # "message" event to `_handle_dm`, which requires `channel_type ==
        # "im"`); a public channel thread needs an `app_mention` instead
        # (`_handle_mention`). `_post_confirmation_required`'s "reply
        # `continue`" instruction is only actionable when this bridge is
        # backing a DM session — a channel-thread session needs the
        # mention-based instruction instead (review on #2460).
        # Defaults True (a DM) rather than raising on a missing kwarg:
        # every pre-#2460 caller of this constructor is in fact a DM path,
        # so the default preserves their behavior unchanged.
        self._is_dm = is_dm
        self._closed = asyncio.Event()
        # ts of the current turn's button-bearing post, if any. Set on the
        # first assistant_message of a turn; cleared when the button is
        # stripped on cancelled / error / done (turn end).
        self._stop_msg_ts: str | None = None
        self._stop_msg_text: str = ""
        # request_ids this bridge posted an approval nudge for, so the
        # matching approval_resolved closes the loop (and an approval
        # answered on the web without a nudge stays silent here).
        self._pending_approvals: set[str] = set()
        #: Of those, the ones that were PLAN exits. The resolution frame
        #: carries no plan of its own, so without this the thread would
        #: close a plan card with "(denied)" — true but useless, where
        #: "still planning" tells the reader what happens next.
        self._plan_approvals: set[str] = set()
        self._change_approvals: set[str] = set()
        self._announced_files: set[tuple[str, str, int]] = set()
        self._file_tasks: set[asyncio.Task] = set()
        self._file_lock = asyncio.Lock()
        self._stop_msg_blocks: list[dict] = []
        self._rich_turn: bool | None = None
        self._live_text = ""
        self._live_segment_start = 0
        self._live_closed = False
        self._live_flushed_at = 0.0
        self._live_task: asyncio.Task | None = None
        self._live_waiting = False
        self._post_lock = asyncio.Lock()
        self._ended_turn_id: str | None = None
        self._notified_turn_id: str | None = None

    def _turn_blocks(self, content: str) -> list[dict]:
        """Reply section + Stop + Continue-on-web (if web_base) + New-session.

        This is the producer that emits the interactive buttons onto every
        DM bot reply (spec §4 "everywhere a bot reply appears")."""
        blks = stop_button_blocks(text=content, chat_id=self._chat_id, owner=self._owner)
        link = continue_on_web_block(web_base=self._web_base, chat_id=self._chat_id)
        if link is not None:
            blks.append(link)
        blks.append(new_session_block(channel_id=self._channel, owner=self._owner))
        return blks

    def _rich(self) -> bool:
        if self._rich_turn is None:
            self._rich_turn = _rich_replies_on()
        return self._rich_turn

    def _turn_extras(self) -> list[dict]:
        extras = [stop_actions_block(chat_id=self._chat_id, owner=self._owner)]
        link = continue_on_web_block(web_base=self._web_base, chat_id=self._chat_id)
        if link is not None:
            extras.append(link)
        extras.append(new_session_block(channel_id=self._channel, owner=self._owner))
        return extras

    def _card_body(self, card: ReplyCard, *, reserve: int, images: dict[int, str] | None = None) -> list[dict]:
        return card_blocks(
            card, chat_id=self._chat_id, owner=self._owner, is_dm=self._is_dm, reserve=reserve, images=images
        )

    async def _on_token(self, text: str) -> None:
        if not text or self._live_closed or not self._chat_id or not self._rich():
            return
        self._live_text += text
        if self._live_task is not None and not self._live_task.done():
            return
        interval = _LIVE_FIRST_POST_SECONDS if self._stop_msg_ts is None else _LIVE_UPDATE_SECONDS
        delay = max(0.0, interval - (time.monotonic() - self._live_flushed_at))
        self._live_waiting = delay > 0
        self._live_task = asyncio.get_running_loop().create_task(self._flush_live(delay))

    async def _flush_live(self, delay: float = 0.0) -> None:
        try:
            if delay > 0:
                await asyncio.sleep(delay)
        finally:
            self._live_waiting = False
        async with self._post_lock:
            if self._live_closed:
                return
            visible = streaming_safe(self._live_text[self._live_segment_start :])
            if not visible:
                return
            self._live_flushed_at = time.monotonic()
            extras = self._turn_extras()
            body = self._card_body(ReplyCard(elements=tuple(parse_elements(visible))), reserve=len(extras) + 1)
            body.append({"type": "context", "elements": [{"type": "mrkdwn", "text": _WRITING_NOTE}]})
            text = fallback_text(visible)
            try:
                if self._stop_msg_ts is None:
                    ts = await post_thread_reply_with_blocks(self._channel, self._thread_ts, text, body + extras)
                    if ts is None:
                        self._live_closed = True
                        return
                    self._stop_msg_ts = ts
                else:
                    await update_message(self._channel, self._stop_msg_ts, text, body + extras)
                self._stop_msg_text = text
                self._stop_msg_blocks = body[:-1]
            except Exception:
                logger.warning("live Slack reply update failed for %s", self._chat_id, exc_info=True)

    async def _settle_live(self) -> None:
        task = self._live_task
        self._live_task = None
        if task is None or task.done():
            return
        if self._live_waiting:
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _chart_images(self, card: ReplyCard) -> dict[int, str]:
        if not self._chat_id:
            return {}
        charts = [(i, e) for i, e in enumerate(card.elements) if isinstance(e, Chart)][:_IMAGE_MAX_CHARTS]
        if not charts:
            return {}

        async def one(index: int, chart: Chart) -> tuple[int, str | None]:
            png = await asyncio.to_thread(chart_png, chart)
            if png is None:
                return index, None
            return index, await upload_image(png, filename=f"chart-{index + 1}.png", title=chart.title or "Chart")

        results = await asyncio.gather(*(one(i, c) for i, c in charts), return_exceptions=True)
        images: dict[int, str] = {}
        for result in results:
            if isinstance(result, BaseException):
                logger.warning("chart image failed for %s", self._chat_id, exc_info=result)
            elif result[1]:
                images[result[0]] = result[1]
        return images

    async def _send_card(self, live_ts: str | None, text: str, blocks: list[dict], *, wait: bool) -> str | None:
        attempts = _IMAGE_READY_ATTEMPTS if wait else 1
        for attempt in range(attempts):
            if attempt:
                await asyncio.sleep(_IMAGE_READY_SECONDS)
            if live_ts is not None:
                if await update_message(self._channel, live_ts, text, blocks):
                    return live_ts
            else:
                ts = await post_thread_reply_with_blocks(self._channel, self._thread_ts, text, blocks)
                if ts is not None:
                    return ts
        return None

    async def _post_rich_answer(self, raw: str, sources: Any = None) -> bool:
        await self._settle_live()
        async with self._post_lock:
            live_ts = self._stop_msg_ts if not self._live_closed and self._live_text else None
            streamed = live_ts is not None
            self._live_closed = True
            if self._live_segment_start:
                raw = answer_after_tools(raw, self._live_text[self._live_segment_start :])
            card = with_answer_card(
                build_reply_card(raw, with_prompts=bool(self._chat_id)),
                sources,
                web_base=self._web_base,
            )
            if card.empty:
                return True
            text = fallback_text(visible_reply(raw))
            first = bool(self._chat_id) and (self._stop_msg_ts is None or streamed)
            extras = self._turn_extras() if first else []
            images = await self._chart_images(card)
            body = self._card_body(card, reserve=len(extras), images=images)
            ts = await self._send_card(live_ts, text, body + extras, wait=bool(images))
            if ts is None and images:
                body = self._card_body(card, reserve=len(extras))
                ts = await self._send_card(live_ts, text, body + extras, wait=False)
            if ts is None and live_ts is not None:
                body = plain_blocks(visible_reply(raw))
                ts = await self._send_card(live_ts, text, body + extras, wait=False)
                if ts is None:
                    navigation = [b for b in extras if b.get("elements", [{}])[0].get("action_id") != ACTION_STOP]
                    if (
                        await post_thread_reply_with_blocks(self._channel, self._thread_ts, text, body + navigation)
                        is None
                    ):
                        return False
                    self._stop_msg_text = _ANSWER_BELOW_NOTE
                    self._stop_msg_blocks = [
                        {"type": "context", "elements": [{"type": "mrkdwn", "text": _ANSWER_BELOW_NOTE}]}
                    ]
                    return True
            if ts is None:
                return False
            if first:
                self._stop_msg_ts = ts
                self._stop_msg_text = text
                self._stop_msg_blocks = body
            return True

    def _end_live_turn(self) -> None:
        self._rich_turn = None
        self._live_text = ""
        self._live_segment_start = 0
        self._live_closed = False
        self._live_flushed_at = 0.0
        task = self._live_task
        self._live_task = None
        if task is not None and not task.done():
            task.cancel()

    async def _close_live(self) -> None:
        await self._settle_live()
        self._live_closed = True

    async def send_json(self, data: dict) -> None:
        t = data.get("type")
        if t in ("token", "tool_call", "assistant_message"):
            self._notified_turn_id = None
        if t == "token":
            await self._on_token(str(data.get("text") or ""))
            return
        if t == "tool_call":
            self._live_segment_start = len(self._live_text)
            return
        if t == "assistant_message" and self._rich():
            raw = str(data.get("content") or "")
            try:
                if await self._post_rich_answer(raw, data.get("sources")):
                    return
            except Exception:
                logger.warning("rich Slack reply failed for %s; posting plain text", self._chat_id, exc_info=True)
            self._stop_msg_blocks = []
            content = visible_reply(raw)
            if content:
                await send_thread_reply(self._channel, self._thread_ts, to_mrkdwn(content))
            return
        if t == "assistant_message":
            # Slack has no chips to draw the verdict into and no buttons wired
            # to the follow-up trailer, so both machine-readable fences would
            # just be code blocks of machinery under every answer. See
            # `app.chat.sources.strip_block` / `strip_next_actions_block`.
            content = strip_run_report_block(strip_next_actions_block(strip_block(data.get("content", ""))))
            if not content:
                return
            # With a chat_id we emit the interactive buttons on the streaming
            # reply and strip the Stop button at turn end. Without one, keep
            # the plain path (back-compat for callers that don't wire buttons).
            if self._chat_id and self._stop_msg_ts is None:
                ts = await post_thread_reply_with_blocks(
                    self._channel,
                    self._thread_ts,
                    content,
                    self._turn_blocks(content),
                )
                self._stop_msg_ts = ts
                self._stop_msg_text = content
            else:
                await send_thread_reply(self._channel, self._thread_ts, content)
        elif t == "error" and data.get("kind") in _RUNNER_GONE_KINDS:
            turn_id = data.get("turn_id")
            if not turn_id or turn_id in (self._ended_turn_id, self._notified_turn_id):
                return
            self._notified_turn_id = turn_id
            text = _RUNNER_RETRY_TEXT if data.get("auto_respawn") is True else _RUNNER_GONE_TEXT
            await self._close_live()
            await send_thread_reply(self._channel, self._thread_ts, text)
            await self._strip_stop_button()
            self._end_live_turn()
        elif t == "error":
            kind = data.get("kind", "")
            msg = data.get("message", "")
            parts = [p for p in (kind, msg) if p]
            detail = ": ".join(parts)
            text = f":warning: {detail}" if detail else ":warning:"
            await self._close_live()
            await send_thread_reply(self._channel, self._thread_ts, text)
            await self._strip_stop_button()
            self._end_live_turn()
        elif t == "cancelled":
            self._ended_turn_id = data.get("turn_id") or self._ended_turn_id
            await self._close_live()
            await send_thread_reply(self._channel, self._thread_ts, "_(stopped)_")
            await self._strip_stop_button()
            self._end_live_turn()
        elif t == "approval_request":
            await self._post_approval_request(data)
        elif t == "approval_resolved":
            await self._post_approval_resolved(data)
        elif t == "question_request":
            await self._post_question_request(data)
        elif t == "question_resolved":
            await self._post_question_resolved(data)
        elif t == "confirmation_required":
            await self._post_confirmation_required(data)
        elif t == "done":
            self._ended_turn_id = data.get("turn_id") or self._ended_turn_id
            await self._close_live()
            await self._strip_stop_button()
            self._end_live_turn()
            self._schedule_session_files()

    async def _post_approval_request(self, data: dict) -> None:
        """Tell the thread a tool call is waiting on a human, with the
        Continue-on-web button to go answer it.

        Slack has no approve/deny card of its own, so without this the turn
        would just stall silently until the gate times out. The manager
        stamps ``attended`` (see ``ChatManager._pump_subprocess_to_ws``):
        when a web client is already showing the card, stay quiet rather
        than nagging a user who is looking at the buttons.

        A plan exit carries a ``plan`` and gets its own copy: "this command
        needs your approval" in front of a plan is simply wrong about what
        is being decided. The branch is on the FIELD, not the tool name.
        """
        if data.get("attended"):
            return
        request_id = str(data.get("request_id", ""))
        self._pending_approvals.add(request_id)
        plan = str(data.get("plan", "")).strip()
        command = str(data.get("command", "")).strip()
        reason = str(data.get("reason", "")).strip()
        # Fenced, and bounded well under Slack's per-block text cap — the
        # runner already bounds both (a command is cut at 2 000 characters,
        # a plan over `_PLAN_MAX_CHARS` never reaches a card at all), but
        # either is still far more than belongs in a thread reply. Backticks
        # are stripped first: this is agent-authored text, and text
        # containing ``` would otherwise close the fence and render the
        # rest as live mrkdwn (crafted content could forge link text in the
        # nudge the user is about to act on).
        question = _approval_question(data.get("preview"))
        if plan:
            self._plan_approvals.add(request_id)
            lines = [":clipboard: *Agnes has a plan that needs your approval*"]
            lines.append("```{}```".format(plan[:400].replace("`", "'")))
        elif question:
            self._change_approvals.add(request_id)
            preview = data["preview"]
            lines = [":raised_hand: *Agnes needs your OK*", _slack_safe(question)]
            lines += [":no_entry: " + _slack_safe(r) for r in _strings(preview.get("refusals"))]
            lines += [":warning: " + _slack_safe(w) for w in _strings(preview.get("warnings"))]
            facts = preview.get("facts") if isinstance(preview.get("facts"), list) else []
            lines += [
                "• {}: {}".format(_slack_safe(f["label"]), _slack_safe(f["value"]))
                for f in facts[:_SLACK_FACTS_MAX]
                if isinstance(f, dict) and isinstance(f.get("label"), str) and isinstance(f.get("value"), str)
            ]
            reason = ""
        else:
            lines = [":lock: *This command needs your approval*"]
            if command:
                lines.append("```{}```".format(command[:400].replace("`", "'")))
        if reason:
            lines.append(reason)
        # Only promise a web hand-off when there IS one. Without a configured
        # public URL `continue_on_web_block` returns None, and telling someone
        # to "open the chat on the web" with no link is an instruction they
        # cannot act on — they then wait out the full approval timeout. Say
        # what will actually happen instead (Devin Review on #1157).
        if self._web_base:
            lines.append("Open the chat on the web to allow or deny it; it expires on its own if nobody answers.")
        else:
            lines.append(
                "This deployment has no public web URL configured, so there is nowhere to answer it — "
                "it will be denied when it times out. Ask an operator to set PUBLIC_URL "
                "(or server.public_url in instance.yaml)."
            )
        text = "\n".join(lines)
        link = continue_on_web_block(web_base=self._web_base, chat_id=self._chat_id)
        if link is None:
            await send_thread_reply(self._channel, self._thread_ts, text)
        else:
            await post_thread_reply_with_blocks(
                self._channel,
                self._thread_ts,
                text,
                [{"type": "section", "text": {"type": "mrkdwn", "text": text}}, link],
            )

    async def _post_approval_resolved(self, data: dict) -> None:
        """Close the loop on a request this bridge announced. Silent for
        requests it never posted about (answered on the web while a client
        was attached), so the thread gains nothing it did not ask for."""
        request_id = str(data.get("request_id", ""))
        if request_id not in self._pending_approvals:
            return
        self._pending_approvals.discard(request_id)
        is_plan = request_id in self._plan_approvals
        self._plan_approvals.discard(request_id)
        is_change = request_id in self._change_approvals
        self._change_approvals.discard(request_id)
        decision = str(data.get("decision", ""))
        outcomes = (
            {
                "allow": "_(plan approved)_",
                # The runner never remembers a plan for the session, so this
                # can only be a forged decision degrading to a plain allow.
                "allow_session": "_(plan approved)_",
                "deny": "_(plan denied — still planning)_",
                "timeout": "_(plan approval expired — nothing was implemented)_",
                "unattended": "_(nobody could approve the plan — nothing was implemented)_",
            }
            if is_plan
            else {
                "allow": "_(approved)_",
                "allow_session": "_(approved)_",
                "deny": "_(denied — nothing changed)_",
                "timeout": "_(approval expired — nothing changed)_",
                "unattended": "_(nobody could approve it — nothing changed)_",
            }
            if is_change
            else {
                "allow": "_(approved)_",
                "allow_session": "_(approved for this session)_",
                "deny": "_(denied)_",
                "timeout": "_(approval expired — the command was not run)_",
                "unattended": "_(nobody could approve it — the command was not run)_",
            }
        )
        text = outcomes.get(decision, "_(approval closed)_")
        await send_thread_reply(self._channel, self._thread_ts, text)

    async def _post_question_request(self, data: dict) -> None:
        """Nudge the thread that the agent is waiting on an AskUserQuestion
        answer, with the Continue-on-web button — the exact posture of
        ``_post_approval_request``: Slack renders no question card of its
        own, the answer comes back over the web WebSocket."""
        if data.get("attended"):
            return
        self._pending_approvals.add(str(data.get("request_id", "")))
        lines = [":question: *Agnes is asking you a question*"]
        for q in data.get("questions") or []:
            text = str((q or {}).get("question", "")).strip() if isinstance(q, dict) else ""
            if text:
                # Agent-authored text bound for mrkdwn: same backtick-stripping
                # posture as the approval nudge's command fence.
                lines.append("• {}".format(text[:400].replace("`", "'")))
        if self._web_base:
            lines.append("Open the chat on the web to answer; it expires on its own if nobody answers.")
        else:
            lines.append(
                "This deployment has no public web URL configured, so there is nowhere to answer it — "
                "the agent will continue without an answer when it times out. Ask an operator to set "
                "PUBLIC_URL (or server.public_url in instance.yaml)."
            )
        text = "\n".join(lines)
        link = continue_on_web_block(web_base=self._web_base, chat_id=self._chat_id)
        if link is None:
            await send_thread_reply(self._channel, self._thread_ts, text)
        else:
            await post_thread_reply_with_blocks(
                self._channel,
                self._thread_ts,
                text,
                [{"type": "section", "text": {"type": "mrkdwn", "text": text}}, link],
            )

    async def _post_question_resolved(self, data: dict) -> None:
        """Close the loop on a question this bridge announced — same
        silence rule as ``_post_approval_resolved``."""
        request_id = str(data.get("request_id", ""))
        if request_id not in self._pending_approvals:
            return
        self._pending_approvals.discard(request_id)
        decision = str(data.get("decision", ""))
        text = {
            "answered": "_(answered on the web)_",
            "dismissed": "_(dismissed without an answer)_",
            "timeout": "_(question expired — the agent continued without an answer)_",
            "unattended": "_(nobody could answer — the agent continued without an answer)_",
        }.get(decision, "_(question closed)_")
        await send_thread_reply(self._channel, self._thread_ts, text)

    async def _post_confirmation_required(self, data: dict) -> None:
        """The runner stopped the turn at its per-turn tool-call budget.

        A web client renders a visible system note asking the user to send a
        message to resume (see `app/web/static/js/chat.js`); a Slack-only
        thread has no such note, so without this the turn would just park
        forever waiting on a "continue" nobody knew to send — the silent
        stall a heavy multi-tool-call task can hit well before anyone
        notices anything is wrong. Silent when a live web sink is already
        showing it (`attended`), the same posture as the approval/question
        nudges above.

        The plain-text instruction only works for a DM (review on
        #2460): `services.slack_bot.events.dispatch_event` only forwards a
        bare "message" event to a session-resuming handler when
        `channel_type == "im"` — a public channel thread's session only
        ever hears from a user via an `app_mention`, so telling one to
        "reply `continue`" describes an instruction that silently does
        nothing there. `self._is_dm` (set at construction — see
        `services.slack_bot.events._handle_dm` vs `_handle_mention`)
        branches the wording; the "Continue on web" link, when configured,
        works either way and is offered on both.
        """
        if data.get("attended"):
            return
        budget = data.get("budget")
        suffix = f" ({budget})" if budget else ""
        lines = [f"This task needs more tool calls than the default per-turn budget{suffix}."]
        if self._is_dm:
            lines.append("Reply `continue` to keep going.")
        else:
            lines.append("A plain reply here won't reach me — mention me in this thread with `continue` instead.")
        link = continue_on_web_block(web_base=self._web_base, chat_id=self._chat_id)
        if link is None:
            await send_thread_reply(self._channel, self._thread_ts, "\n".join(lines))
        else:
            lines.append("Or continue on the web.")
            text = "\n".join(lines)
            await post_thread_reply_with_blocks(
                self._channel,
                self._thread_ts,
                text,
                [{"type": "section", "text": {"type": "mrkdwn", "text": text}}, link],
            )

    def _schedule_session_files(self) -> None:
        if not self._chat_id or not self._owner:
            return
        task = asyncio.get_running_loop().create_task(self._post_session_files())
        self._file_tasks.add(task)
        task.add_done_callback(self._file_tasks.discard)

    async def drain_file_delivery(self) -> None:
        while self._file_tasks:
            await asyncio.gather(*list(self._file_tasks), return_exceptions=True)

    async def _post_session_files(self) -> None:
        async with self._file_lock:
            try:
                if self._closed.is_set():
                    return
                files = await session_file_delivery.deliverable_files(self._chat_id, self._owner)
                fresh = [f for f in files if f.key not in self._announced_files]
                if not fresh or self._closed.is_set():
                    return
                announced = fresh
                if not self._is_dm:
                    text, blocks = files_note_blocks(len(fresh), web_base=self._web_base, chat_id=self._chat_id)
                else:
                    links = session_file_delivery.mint_links(self._owner, fresh, surface="slack")
                    if links is None:
                        text, blocks = files_unavailable_blocks(len(fresh))
                    else:
                        text, blocks = file_link_blocks(links)
                        announced = [entry.file for entry in links.linked]
                await post_thread_reply_with_blocks(self._channel, self._thread_ts, text, blocks)
                self._announced_files.update(f.key for f in announced)
            except Exception:
                logger.warning("could not post session files for %s", self._chat_id, exc_info=True)

    async def _strip_stop_button(self) -> None:
        """Edit the turn's button-bearing post to remove the Stop button.

        Idempotent: a no-op once already stripped or if no button was posted.
        """
        if self._stop_msg_ts is None:
            return
        ts, text, blocks = self._stop_msg_ts, self._stop_msg_text, self._stop_msg_blocks
        self._stop_msg_ts = None
        self._stop_msg_text = ""
        self._stop_msg_blocks = []
        await update_message(self._channel, ts, text, blocks)

    async def receive_json(self) -> dict:
        """The Slack surface is push-only from the manager's POV.

        Block until `close()` is called; then return a sentinel that lets
        the reader loop exit cleanly. The ChatManager only consumes
        `receive_json` from inside `app/api/chat.py::ws_stream`, not in
        `attach()`, so this is rarely exercised — but we implement it for
        API completeness.
        """
        await self._closed.wait()
        return {"type": "_closed"}

    async def close(self) -> None:
        self._closed.set()
        tasks = list(self._file_tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class EphemeralCommandSink:
    """One-shot sink for slash commands.

    Posts the FIRST assistant_message of the turn to the caller's
    response_url, then ignores further frames. error/cancelled are also
    surfaced once — except a sender-limit refusal, which the command handler
    explains itself (see ``send_json``). Never stays attached — the session's
    permanent sink (web/DM) keeps streaming.
    """

    def __init__(self, *, response_url: str) -> None:
        self._response_url = response_url
        self._delivered = False
        self._closed = asyncio.Event()

    async def send_json(self, data: dict) -> None:
        if self._delivered:
            return
        t = data.get("type")
        if t == "assistant_message":
            content = strip_run_report_block(strip_next_actions_block(strip_block(data.get("content", ""))))
            if content:
                self._delivered = True
                if _rich_replies_on():
                    card = build_reply_card(content, with_prompts=False)
                    await send_ephemeral(self._response_url, fallback_text(content), card_blocks(card))
                else:
                    await send_ephemeral(self._response_url, content)
        elif t == "error":
            from app.chat.manager import SENDER_LIMIT_FRAME_KINDS

            kind = data.get("kind", "")
            msg = data.get("message", "")
            self._delivered = True
            if kind in SENDER_LIMIT_FRAME_KINDS:
                # A sender-limit refusal (daily spend, conversation token
                # budget, message rate) reaches the slash-command user twice
                # otherwise: once here as the raw frame and once from the
                # handler's ``_send_or_explain_limit_ephemeral``, which catches
                # the same refusal's RuntimeError and posts the tailored
                # ``_SENDER_LIMIT_MESSAGES`` copy to this response_url. The
                # handler's copy wins; the turn is still over for this sink.
                return
            parts = [p for p in (kind, msg) if p]
            detail = ": ".join(parts)
            text = f":warning: {detail}" if detail else ":warning:"
            await send_ephemeral(self._response_url, text)
        elif t == "cancelled":
            self._delivered = True
            await send_ephemeral(self._response_url, "_(stopped)_")
        # ready / runner_ready / token / tool_call / tool_result / done: ignored

    async def receive_json(self) -> dict:
        await self._closed.wait()
        return {"type": "_closed"}

    async def close(self) -> None:
        self._closed.set()


def _rich_replies_on() -> bool:
    from app.switches import switch_value

    try:
        return bool(switch_value("slack_rich_replies"))
    except Exception:
        logger.warning("slack_rich_replies could not be read; posting plain text", exc_info=True)
        return False


_SLACK_FACTS_MAX = 8
_LIVE_FIRST_POST_SECONDS = 1.0
_LIVE_UPDATE_SECONDS = 2.0
_WRITING_NOTE = "_Writing…_"
_IMAGE_MAX_CHARTS = 4
_IMAGE_READY_ATTEMPTS = 6
_IMAGE_READY_SECONDS = 1.0
_ANSWER_BELOW_NOTE = "_The full answer is in the next message._"
_ZWSP = "\u200b"


def _slack_safe(text: str) -> str:
    plain = _slack_text(text[:400].replace("`", "'"))
    for mark in "*_~":
        plain = plain.replace(mark, f"{_ZWSP}{mark}{_ZWSP}")
    return plain


def _strings(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str) and v.strip()] if isinstance(value, list) else []


def _approval_question(preview: object) -> str | None:
    if not isinstance(preview, dict):
        return None
    kind = preview.get("kind")
    title = preview.get("artifact_title") if preview.get("readable") else None
    target = f"“{title}”" if isinstance(title, str) and title else "an artifact you cannot open"
    if kind == "action":
        sentence = preview.get("sentence")
        parts = (
            [p for p in sentence if isinstance(p, dict) and isinstance(p.get("text"), str)]
            if isinstance(sentence, list)
            else []
        )
        text = "".join(f"“{p['text']}”" if p.get("em") else p["text"] for p in parts)
    elif kind == "comment":
        text = f"post a comment on {target}"
    elif kind == "reply":
        text = f"reply to a comment on {target}"
    elif kind == "version":
        text = f"publish a new version of {target}"
    else:
        return None
    text = " ".join(text.split()).rstrip(".")
    return f"{text[:1].upper()}{text[1:]}?" if text else None
