from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from app.chat.reply_cards import (
    Chart,
    Code,
    Divider,
    Element,
    Fields,
    Heading,
    ReplyCard,
    Table,
    Text,
    build_reply_card,
    visible_reply,
)
from app.chat.reply_text import chart_text, table_text
from services.teams_bot import cards, sender

logger = logging.getLogger(__name__)

MESSAGE_CHUNK_LIMIT = 4000
TYPING_INTERVAL_SECONDS = 3.0
TYPING_MAX_SECONDS = 600.0
AWAITING_TURN_TYPING_SECONDS = 45.0
_ERROR_DETAIL_LIMIT = 300
_CHANNEL_THREAD_MARKER = ";messageid="
_RUNNER_GONE_KINDS = frozenset({"server_restarting", "subprocess_crashed"})
_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
_BACKTICK_RUN = re.compile(r"`+")


def _code_block(body: str, language: str = "") -> str:
    longest = max((len(run) for run in _BACKTICK_RUN.findall(body)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{body}\n{fence}"


def _fence_step(line: str, opener: str | None) -> str | None:
    match = _FENCE.match(line)
    if match is None:
        return opener
    marker, rest = match.group(1), match.group(2)
    if opener is None:
        return marker
    if marker[0] == opener[0] and len(marker) >= len(opener) and not rest.strip():
        return None
    return opener


def _chart_markdown(chart: Chart) -> str:
    head = [f"**{chart.title}**"] if chart.title else []
    if chart.subtitle:
        head.append(chart.subtitle)
    return "\n".join([*head, _code_block(chart_text(chart))])


def after_narration(content: str, narration: str) -> str:
    target = "".join(narration.split())
    if not target:
        return content
    matched = 0
    for index, char in enumerate(content):
        if char.isspace():
            continue
        if char != target[matched]:
            return content
        matched += 1
        if matched == len(target):
            rest = content[index + 1 :].strip()
            return rest or content
    return content


def render_elements(elements: tuple[Element, ...]) -> str:
    parts: list[str] = []
    for element in elements:
        if isinstance(element, Heading):
            parts.append(f"**{element.text}**")
        elif isinstance(element, Text):
            parts.append(element.markdown)
        elif isinstance(element, Fields):
            parts.append("\n".join(f"- **{label}**: {value}" for label, value in element.items))
        elif isinstance(element, Table):
            parts.append(_code_block(table_text(element)))
        elif isinstance(element, Chart):
            parts.append(_chart_markdown(element))
        elif isinstance(element, Code):
            parts.append(_code_block(element.text, element.language))
        elif isinstance(element, Divider):
            parts.append("---")
    return "\n\n".join(part for part in parts if part.strip())


def _segments(text: str) -> list[str]:
    segments: list[str] = []
    current: list[str] = []
    opener: str | None = None
    for line in text.split("\n"):
        opener = _fence_step(line, opener)
        if not line.strip() and opener is None:
            if current:
                segments.append("\n".join(current))
                current = []
            continue
        current.append(line)
    if current:
        segments.append("\n".join(current))
    return segments


def _split_segment(segment: str, limit: int) -> list[str]:
    pieces: list[str] = []
    current: list[str] = []
    size = 0
    opener: str | None = None
    opener_line = ""

    def flush() -> None:
        nonlocal current, size
        if not current:
            return
        body = "\n".join(current)
        pieces.append(f"{body}\n{opener}" if opener else body)
        current = [opener_line] if opener else []
        size = len(opener_line) + 1 if opener else 0

    for raw in segment.split("\n"):
        room = limit - 8
        lines = [raw[i : i + room] for i in range(0, len(raw), room)] or [""]
        for line in lines:
            if current and size + len(line) + 1 > room:
                flush()
            current.append(line)
            size += len(line) + 1
            stepped = _fence_step(line, opener)
            if opener is None and stepped is not None:
                opener_line = line.strip()
            opener = stepped
    if current and not (opener and current == [opener_line]):
        pieces.append("\n".join(current))
    return pieces


def split_message(text: str, limit: int = MESSAGE_CHUNK_LIMIT) -> list[str]:
    chunks: list[str] = []
    current = ""
    for segment in _segments(text):
        parts = [segment] if len(segment) <= limit else _split_segment(segment, limit)
        for part in parts:
            if not current:
                current = part
            elif len(current) + 2 + len(part) <= limit:
                current = f"{current}\n\n{part}"
            else:
                chunks.append(current)
                current = part
    if current:
        chunks.append(current)
    return chunks


class TeamsSinkBridge:
    def __init__(
        self,
        *,
        service_url: str,
        conversation_id: str,
        chat_id: str = "",
        owner: str = "",
        web_base: str = "",
        brand: str = "Agnes",
    ) -> None:
        self._service_url = service_url
        self._conversation_id = conversation_id
        self._chat_id = chat_id
        self._owner = owner
        self._web_base = web_base.rstrip("/")
        self._brand = brand
        self.reply_origin: dict[str, Any] = {
            "kind": "teams",
            "service_url": service_url,
            "conversation_id": conversation_id,
        }
        self._closed = asyncio.Event()
        self._typing_task: asyncio.Task[None] | None = None
        self._typing_until = 0.0
        self._threaded = _CHANNEL_THREAD_MARKER in conversation_id
        self._working: asyncio.Task[str | None] | None = None
        self._notified_turn_id: str | None = None
        self._ended_turn_id: str | None = None
        self._announced: set[str] = set()
        self._turn_text = ""
        self._answer_start = 0

    @property
    def conversation_id(self) -> str:
        return self._conversation_id

    async def _say(self, text: str) -> None:
        if not await self._replace_working(sender.text_activity(text)):
            await sender.send_text(self._service_url, self._conversation_id, text)

    async def _post_working(self) -> str | None:
        note = sender.text_activity(f"_{self._brand} is working on it…_")
        return await sender.post_activity(self._service_url, self._conversation_id, note)

    async def _take_working(self) -> str | None:
        task, self._working = self._working, None
        if task is None:
            return None
        try:
            return await task
        except Exception:
            logger.warning("Teams working note could not be posted for %s", self._chat_id, exc_info=True)
            return None

    async def _replace_working(self, activity: dict[str, Any]) -> bool:
        working_id = await self._take_working()
        if working_id is None:
            return False
        if await sender.update_activity(self._service_url, self._conversation_id, working_id, activity):
            return True
        await sender.delete_activity(self._service_url, self._conversation_id, working_id)
        return False

    async def withdraw_working(self) -> None:
        working_id = await self._take_working()
        if working_id is not None:
            await sender.delete_activity(self._service_url, self._conversation_id, working_id)

    async def _say_markdown(self, content: str) -> None:
        for chunk in split_message(content) if content else []:
            await self._say(chunk)

    def _card_messages(self, card: ReplyCard, raw: str) -> list[cards.CardMessage]:
        return cards.card_messages(
            card,
            summary=cards.summary_text(visible_reply(raw)),
            web_link=self._web_link(),
            images=cards.chart_images(card),
        )

    async def _send_cards(self, card: ReplyCard, raw: str) -> bool:
        try:
            messages = await asyncio.to_thread(self._card_messages, card, raw)
        except Exception:
            logger.warning("Teams answer card could not be built for %s; sending text", self._chat_id, exc_info=True)
            return False
        for message in messages:
            if await self._replace_working(message.activity) or await sender.send_activity(
                self._service_url, self._conversation_id, message.activity
            ):
                continue
            logger.warning("Teams refused an answer card for %s; sending the rest as text", self._chat_id)
            await self._say_markdown(render_elements(message.rest))
            return True
        return True

    async def _typing_loop(self) -> None:
        try:
            while not self._closed.is_set() and time.monotonic() < self._typing_until:
                if not self._threaded:
                    await sender.send_typing(self._service_url, self._conversation_id)
                await asyncio.sleep(TYPING_INTERVAL_SECONDS)
            await self.withdraw_working()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Teams typing indicator stopped for %s", self._chat_id, exc_info=True)

    def start_typing(self, *, for_seconds: float = TYPING_MAX_SECONDS) -> None:
        if self._closed.is_set():
            return
        until = time.monotonic() + for_seconds
        if self._typing_task is None or self._typing_task.done() or until > self._typing_until:
            self._typing_until = until
        if self._threaded and self._working is None:
            self._working = asyncio.get_running_loop().create_task(self._post_working())
        if self._typing_task is None or self._typing_task.done():
            self._typing_task = asyncio.get_running_loop().create_task(self._typing_loop())

    async def stop_typing(self) -> None:
        task, self._typing_task = self._typing_task, None
        if task is None or task.done():
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    def _web_link(self) -> str | None:
        if not (self._web_base and self._chat_id):
            return None
        return f"{self._web_base}/chat?session={self._chat_id}"

    async def _nudge(self, lead: str, no_web: str, tail: str) -> None:
        link = self._web_link()
        if link is None:
            await self._say(f"{lead}\n\n{no_web}")
            return
        await self._say(f"{lead}\n\n[Continue on the web]({link}) {tail}")

    async def send_json(self, data: dict) -> None:
        kind = data.get("type")
        if kind in ("token", "tool_call"):
            self._notified_turn_id = None
            if kind == "token":
                self._turn_text += str(data.get("text") or "")
            else:
                self._answer_start = len(self._turn_text)
            self.start_typing()
            return
        if kind == "assistant_message":
            self._notified_turn_id = None
            await self.stop_typing()
            raw = str(data.get("content") or "")
            if self._answer_start:
                raw = after_narration(raw, self._turn_text[: self._answer_start])
            self._turn_text, self._answer_start = "", 0
            card = build_reply_card(raw)
            if cards.wants_card(card) and await self._send_cards(card, raw):
                return
            await self._say_markdown(render_elements(card.elements))
        elif kind == "error":
            await self.stop_typing()
            await self._on_error(data)
        elif kind == "cancelled":
            self._ended_turn_id = data.get("turn_id") or self._ended_turn_id
            await self.stop_typing()
            await self._say("(stopped)")
        elif kind == "approval_request":
            await self._on_request(
                data,
                f"{self._brand} needs your approval before it can continue.",
                "This deployment has no public web URL configured, so there is nowhere to answer it. "
                "It will be denied when it times out.",
                "to allow or deny it. It expires on its own if nobody answers.",
            )
        elif kind == "question_request":
            await self._on_request(
                data,
                f"{self._brand} is asking you a question.",
                "This deployment has no public web URL configured, so there is nowhere to answer it. "
                f"{self._brand} will continue without an answer when it times out.",
                "to answer it. It expires on its own if nobody answers.",
            )
        elif kind == "confirmation_required":
            await self._on_confirmation(data)
        elif kind == "approval_resolved":
            await self._on_resolved(data, "(approval closed)")
        elif kind == "question_resolved":
            await self._on_resolved(data, "(question closed)")
        elif kind == "done":
            self._ended_turn_id = data.get("turn_id") or self._ended_turn_id
            self._turn_text, self._answer_start = "", 0
            await self.stop_typing()
            await self.withdraw_working()

    async def _on_error(self, data: dict) -> None:
        err_kind = str(data.get("kind") or "")
        if err_kind in _RUNNER_GONE_KINDS:
            turn_id = data.get("turn_id")
            if not turn_id or turn_id in (self._ended_turn_id, self._notified_turn_id):
                return
            self._notified_turn_id = turn_id
            await self._say(self._runner_retry_text() if data.get("auto_respawn") is True else self._runner_gone_text())
            return
        detail = ": ".join(p for p in (err_kind, str(data.get("message") or "")[:_ERROR_DETAIL_LIMIT]) if p)
        await self._say(f"Warning: {detail}" if detail else "Warning: something went wrong.")

    def _runner_gone_text(self) -> str:
        return f"{self._brand} restarted while answering, so this reply stopped here. Send your message again."

    def _runner_retry_text(self) -> str:
        return f"{self._brand} restarted while answering and is trying again. If no answer follows, send your message again."

    async def _on_request(self, data: dict, lead: str, no_web: str, tail: str) -> None:
        if data.get("attended"):
            return
        self._announced.add(str(data.get("request_id", "")))
        await self._nudge(lead, no_web, tail)

    async def _on_confirmation(self, data: dict) -> None:
        if data.get("attended"):
            return
        budget = data.get("budget")
        suffix = f" ({budget})" if budget else ""
        lead = (
            f"This task needs more tool calls than the default per-turn budget{suffix}. Reply `continue` to keep going."
        )
        link = self._web_link()
        await self._say(lead if link is None else f"{lead}\n\n[Or continue on the web]({link})")

    async def _on_resolved(self, data: dict, text: str) -> None:
        request_id = str(data.get("request_id", ""))
        if request_id not in self._announced:
            return
        self._announced.discard(request_id)
        await self._say(text)

    async def receive_json(self) -> dict:
        await self._closed.wait()
        return {"type": "_closed"}

    async def close(self) -> None:
        self._closed.set()
        await self.stop_typing()
        await self.withdraw_working()


def sink_for_origin(origin: dict, *, chat_id: str, owner_email: str) -> TeamsSinkBridge | None:
    from app.instance_config import get_instance_brand, get_public_url

    service_url = origin.get("service_url")
    conversation_id = origin.get("conversation_id")
    if not (isinstance(service_url, str) and isinstance(conversation_id, str) and conversation_id):
        return None
    if not sender.allowed_service_url(service_url):
        logger.warning("Teams reply origin with a service URL outside the Teams connector hosts was ignored")
        return None
    return TeamsSinkBridge(
        service_url=service_url,
        conversation_id=conversation_id,
        chat_id=chat_id,
        owner=owner_email,
        web_base=get_public_url() or "",
        brand=get_instance_brand(),
    )
