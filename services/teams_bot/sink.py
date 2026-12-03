from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import re
import time
from collections.abc import Iterator
from typing import Any

from app.chat import session_file_delivery
from app.chat.answer_views import shows_figures
from app.chat.reply_cards import (
    Chart,
    Code,
    Divider,
    Element,
    Fields,
    Heading,
    Metric,
    Note,
    ReplyCard,
    Table,
    Text,
    build_reply_card,
    visible_reply,
    with_answer_card,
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
_PERSONAL_PREFIX = "a:"
_AGENT_TEXT_LIMIT = 400
_COMMAND_CUT_NOTE = "Only the beginning of this command is shown here."
_FACTS_MAX = 8
FILE_RECEIPT_TTL_SECONDS = 30 * 86400
_MARKDOWN_SPECIALS = re.compile(r"([\\`*_\[\]<>#|~])")
_PLAN_OUTCOMES = {
    "allow": "(plan approved)",
    "allow_session": "(plan approved)",
    "deny": "(plan denied, still planning)",
    "timeout": "(plan approval expired, nothing was implemented)",
    "unattended": "(nobody could approve the plan, nothing was implemented)",
}
_CHANGE_OUTCOMES = {
    "allow": "(approved)",
    "allow_session": "(approved)",
    "deny": "(denied, nothing changed)",
    "timeout": "(approval expired, nothing changed)",
    "unattended": "(nobody could approve it, nothing changed)",
}
_COMMAND_OUTCOMES = {
    "allow": "(approved)",
    "allow_session": "(approved for this session)",
    "deny": "(denied)",
    "timeout": "(approval expired, the command was not run)",
    "unattended": "(nobody could approve it, the command was not run)",
}
_QUESTION_OUTCOMES = {
    "answered": "(answered on the web)",
    "dismissed": "(dismissed without an answer)",
    "timeout": "(question expired, the agent continued without an answer)",
    "unattended": "(nobody could answer, the agent continued without an answer)",
}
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
        elif isinstance(element, Metric):
            caption = " · ".join(p for p in (element.label, element.period) if p)
            change = f" ({' · '.join(element.changes)})" if element.changes else ""
            parts.append(f"**{caption}: {element.value}**{change}")
        elif isinstance(element, Note):
            parts.append(element.text)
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


def _plain(text: str) -> str:
    return _MARKDOWN_SPECIALS.sub(r"\\\1", " ".join(text[:_AGENT_TEXT_LIMIT].split()))


def _strings(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str) and v.strip()] if isinstance(value, list) else []


def approval_question(preview: object) -> str | None:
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


def _human_size(size_bytes: int) -> str:
    size = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size_bytes} B"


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
        self._shared = not conversation_id.startswith(_PERSONAL_PREFIX)
        self._working: asyncio.Task[str | None] | None = None
        self._notified_turn_id: str | None = None
        self._ended_turn_id: str | None = None
        self._announced: dict[str, dict[str, str]] = {}
        self._turn_text = ""
        self._answer_start = 0
        self._turn_linked = False
        self._explaining_limits = 0
        self._announced_files: set[tuple[str, str, int]] = set()
        self._file_lock = asyncio.Lock()
        self._file_tasks: set[asyncio.Task[None]] = set()

    @property
    def conversation_id(self) -> str:
        return self._conversation_id

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    async def _say(self, text: str) -> None:
        if not await self._replace_working(sender.text_activity(text)):
            await sender.send_text(self._service_url, self._conversation_id, text)

    def adopt_working(self, task: asyncio.Task[str | None]) -> bool:
        if self._closed.is_set() or self._working is not None:
            return False
        self._working = task
        return True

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
            chat_id=self._chat_id,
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
            await self._say_markdown(self._with_turn_link(render_elements(message.rest)))
            return True
        self._turn_linked = self._turn_linked or self._web_link() is not None
        return True

    async def _typing_loop(self) -> None:
        try:
            while not self._closed.is_set() and time.monotonic() < self._typing_until:
                if not self._threaded:
                    await sender.send_typing(self._service_url, self._conversation_id)
                await asyncio.sleep(TYPING_INTERVAL_SECONDS)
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

    async def _nudge(self, lines: list[str], no_web: str, tail: str) -> None:
        link = self._web_link()
        closing = no_web if link is None else f"[Continue on the web]({link}) {tail}"
        await self._say("\n\n".join([*lines, closing]))

    @contextlib.contextmanager
    def explaining_limits(self) -> Iterator[None]:
        self._explaining_limits += 1
        try:
            yield
        finally:
            self._explaining_limits -= 1

    def _with_turn_link(self, text: str) -> str:
        link = self._web_link()
        if link is None or self._turn_linked:
            return text
        self._turn_linked = True
        return f"{text}\n\n[Open in web chat]({link})"

    async def send_json(self, data: dict) -> None:
        if self._closed.is_set():
            return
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
            if data.get("interrupted_reason") == "stopped_by_user":
                self._turn_text, self._answer_start = "", 0
                return
            raw = str(data.get("content") or "")
            if self._answer_start:
                raw = after_narration(raw, self._turn_text[: self._answer_start])
            self._turn_text, self._answer_start = "", 0
            card = with_answer_card(
                build_reply_card(raw),
                data.get("sources"),
                chooser=self._brand,
                web_base=self._web_base,
                with_metric=not shows_figures(raw),
            )
            if cards.wants_card(card) and await self._send_cards(card, raw):
                return
            text = render_elements(card.elements)
            if text.strip():
                await self._say_markdown(self._with_turn_link(text))
        elif kind == "error":
            await self.stop_typing()
            await self._on_error(data)
        elif kind == "cancelled":
            self._ended_turn_id = data.get("turn_id") or self._ended_turn_id
            await self.stop_typing()
            await self._say(self._with_turn_link("(stopped)"))
        elif kind == "approval_request":
            await self._on_approval_request(data)
        elif kind == "question_request":
            await self._on_question_request(data)
        elif kind == "confirmation_required":
            await self._on_confirmation(data)
        elif kind == "approval_resolved":
            await self._on_resolved(data, "(approval closed)")
        elif kind == "question_resolved":
            await self._on_resolved(data, "(question closed)")
        elif kind == "done":
            self._ended_turn_id = data.get("turn_id") or self._ended_turn_id
            self._turn_text, self._answer_start = "", 0
            self._turn_linked = False
            await self.stop_typing()
            await self.withdraw_working()
            self._schedule_session_files()

    async def _on_error(self, data: dict) -> None:
        from app.chat.manager import SENDER_LIMIT_FRAME_KINDS

        err_kind = str(data.get("kind") or "")
        if err_kind in SENDER_LIMIT_FRAME_KINDS and self._explaining_limits:
            return
        if err_kind in _RUNNER_GONE_KINDS:
            turn_id = data.get("turn_id")
            if not turn_id or turn_id in (self._ended_turn_id, self._notified_turn_id):
                return
            self._notified_turn_id = turn_id
            await self._say(self._runner_retry_text() if data.get("auto_respawn") is True else self._runner_gone_text())
            return
        if data.get("actions"):
            text = f"Warning: {data.get('message') or err_kind}"
            link = self._web_link()
            await self._say(f"{text}\n\n[Open in web chat]({link})" if link else text)
            return
        detail = ": ".join(p for p in (err_kind, str(data.get("message") or "")[:_ERROR_DETAIL_LIMIT]) if p)
        await self._say(f"Warning: {detail}" if detail else "Warning: something went wrong.")

    def _runner_gone_text(self) -> str:
        return f"{self._brand} restarted while answering, so this reply stopped here. Send your message again."

    def _runner_retry_text(self) -> str:
        return f"{self._brand} restarted while answering and is trying again. If no answer follows, send your message again."

    async def _on_approval_request(self, data: dict) -> None:
        if data.get("attended"):
            return
        plan = str(data.get("plan") or "").strip()
        command = str(data.get("command") or "").strip()
        reason = str(data.get("reason") or "").strip()
        preview = data.get("preview")
        question = approval_question(preview)
        if plan:
            outcomes = _PLAN_OUTCOMES
            lines = [f"**{self._brand} has a plan that needs your approval.**", _plain(plan)]
        elif question and isinstance(preview, dict):
            outcomes = _CHANGE_OUTCOMES
            lines = [f"**{self._brand} needs your OK.**", _plain(question)]
            lines += [f"Refused: {_plain(r)}" for r in _strings(preview.get("refusals"))]
            lines += [f"Warning: {_plain(w)}" for w in _strings(preview.get("warnings"))]
            raw_facts = preview.get("facts")
            facts: list[Any] = raw_facts if isinstance(raw_facts, list) else []
            lines += [
                f"- {_plain(f['label'])}: {_plain(f['value'])}"
                for f in facts[:_FACTS_MAX]
                if isinstance(f, dict) and isinstance(f.get("label"), str) and isinstance(f.get("value"), str)
            ]
            reason = ""
        else:
            outcomes = _COMMAND_OUTCOMES
            lines = ["**This command needs your approval.**"]
            if command:
                lines.append(_plain(command))
                if data.get("command_cut") or len(command) > _AGENT_TEXT_LIMIT:
                    lines.append(_COMMAND_CUT_NOTE)
        if reason:
            lines.append(_plain(reason))
        self._announced[str(data.get("request_id", ""))] = outcomes
        await self._nudge(
            lines,
            "This deployment has no public web URL configured, so there is nowhere to answer it. "
            "It will be denied when it times out.",
            "to allow or deny it. It expires on its own if nobody answers.",
        )

    async def _on_question_request(self, data: dict) -> None:
        if data.get("attended"):
            return
        lines = [f"**{self._brand} is asking you a question.**"]
        for item in data.get("questions") or []:
            text = str(item.get("question") or "").strip() if isinstance(item, dict) else ""
            if text:
                lines.append(f"- {_plain(text)}")
        self._announced[str(data.get("request_id", ""))] = _QUESTION_OUTCOMES
        await self._nudge(
            lines,
            "This deployment has no public web URL configured, so there is nowhere to answer it. "
            f"{self._brand} will continue without an answer when it times out.",
            "to answer it. It expires on its own if nobody answers.",
        )

    async def _on_confirmation(self, data: dict) -> None:
        if data.get("attended"):
            return
        budget = data.get("budget")
        suffix = f" ({budget})" if budget else ""
        lead = f"This task needs more tool calls than the default per-turn budget{suffix}."
        if self._shared:
            lead += " A plain reply here won't reach me, so mention me with `continue` to keep going."
        else:
            lead += " Reply `continue` to keep going."
        link = self._web_link()
        await self._say(lead if link is None else f"{lead}\n\n[Or continue on the web]({link})")

    async def _on_resolved(self, data: dict, fallback: str) -> None:
        outcomes = self._announced.pop(str(data.get("request_id", "")), None)
        if outcomes is None:
            return
        await self._say(outcomes.get(str(data.get("decision") or ""), fallback))

    def _schedule_session_files(self) -> None:
        if not (self._chat_id and self._owner):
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
                batch = len(fresh) if self._shared else session_file_delivery.MAX_LINKS
                for start in range(0, len(fresh), batch or 1):
                    if not await self._announce_files(fresh[start : start + batch]):
                        return
            except Exception:
                logger.warning("could not post session files for %s", self._chat_id, exc_info=True)

    async def _announce_files(self, files: list[Any]) -> bool:
        claimed = [f for f in files if await self._claim_file(f.key)]
        if not claimed:
            return True
        text = self._files_text(claimed)
        if not self._shared:
            links = await asyncio.to_thread(session_file_delivery.mint_links, self._owner, claimed, surface="teams")
            if links is not None:
                text = self._file_links_text(links)
        sent = not self._closed.is_set() and await sender.send_text(self._service_url, self._conversation_id, text)
        if not sent:
            for f in claimed:
                await self._release_file(f.key)
            return False
        self._announced_files.update(f.key for f in claimed)
        return True

    def _file_receipt(self, key: tuple[str, str, int]) -> str:
        digest = hashlib.sha256(repr(key).encode()).hexdigest()[:32]
        return f"teams:file:{self._conversation_id}:{digest}"

    async def _claim_file(self, key: tuple[str, str, int]) -> bool:
        from app.coordination.factory import coordination

        try:
            return await asyncio.to_thread(
                coordination().lease_acquire, self._file_receipt(key), self._chat_id, ttl_s=FILE_RECEIPT_TTL_SECONDS
            )
        except Exception:
            logger.warning(
                "Teams file receipt for %s could not be checked; announcing it", self._chat_id, exc_info=True
            )
            return True

    async def _release_file(self, key: tuple[str, str, int]) -> None:
        from app.coordination.factory import coordination

        try:
            await asyncio.to_thread(coordination().lease_release, self._file_receipt(key), self._chat_id)
        except Exception:
            logger.warning("Teams file receipt for %s could not be released", self._chat_id, exc_info=True)

    def _files_text(self, files: list[Any]) -> str:
        count = len(files)
        noun = f"{count} file{'s' if count != 1 else ''}"
        link = self._web_link()
        if self._shared:
            text = f"{self._brand} produced {noun}. Download links are not posted here; open this conversation on the web to get them."
        else:
            text = f"{self._brand} produced {noun}, but this instance has no public URL configured, so a download link cannot be built."
        return text if link is None else f"{text}\n\n[Open in web chat]({link})"

    def _file_links_text(self, links: Any) -> str:
        count = len(links.linked) + links.omitted
        lines = [f"**{count} file{'s' if count != 1 else ''} from this run**"]
        lines += [
            f"- [{_plain(item.file.name)}]({item.url}) ({_human_size(item.file.size_bytes)})" for item in links.linked
        ]
        if links.omitted:
            lines.append(f"+{links.omitted} more in the web chat")
        minutes = max(1, links.expires_in_s // 60)
        lines.append(f"The links expire in {minutes} minutes.")
        return "\n\n".join(lines)

    async def receive_json(self) -> dict:
        await self._closed.wait()
        return {"type": "_closed"}

    async def close(self) -> None:
        self._closed.set()
        await self.stop_typing()
        await self.withdraw_working()
        for task in list(self._file_tasks):
            task.cancel()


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
