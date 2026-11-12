from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from src.voice.lifecycle import (
    LEASE_RENEW_SECONDS,
    LEASE_TTL_SECONDS,
    append_transcript,
    finalize_call,
    mark_connected,
    renew_lease,
    take_stop_request,
)
from src.voice.outbound_prompt import opening_facts_turn, silence_goodbye_turn, silence_repeat_turn
from src.voice.prompt import (
    apology_text,
    compose_voice_instruction,
    goodbye_turn,
    opening_turn,
    warning_turn,
)
from src.voice.provider import (
    END_CALL_TOOL,
    AudioOut,
    FunctionCall,
    GoAway,
    InputTranscript,
    Interrupted,
    OutputTranscript,
    ProviderClosed,
    ProviderEvent,
    ProviderSession,
    ProviderSessionConfig,
    ResumptionHandle,
    ToolCall,
    TurnComplete,
    Usage,
    VoiceProvider,
)

logger = logging.getLogger(__name__)

UPLINK_QUEUE_MAX = 50
OPENING_HEARD_MARK = "(said before the call was connected)"
OPENING_ANSWER_MARK = "(answer to the opening question, said before the call was connected)"
DEFAULT_CONNECT_TIMEOUT_S = 5.0


class Transport(Protocol):
    async def receive_audio(self) -> bytes | None: ...

    async def play(self, pcm24k: bytes, mark: int) -> None: ...

    async def end_turn(self) -> None: ...

    async def flush(self) -> None: ...

    def played_marks(self) -> set[int]: ...

    async def send_state(self, state: str, reason: str | None = None) -> None: ...

    def end_reason(self) -> str: ...

    async def say_and_close(self, text: str) -> None: ...

    async def close(self) -> None: ...


def call_clock() -> float:
    return time.monotonic()


def make_provider() -> VoiceProvider:
    from src.voice.config import voice_config
    from src.voice.gemini_live import GeminiLiveProvider

    timeout = float(voice_config().connect_timeout_s or DEFAULT_CONNECT_TIMEOUT_S)
    return GeminiLiveProvider(connect_timeout_s=timeout)


_COURTESY_TAIL = (
    r"(?:[\s,.!]+(?:thanks|thank you|díky|děkuju|děkuji|zatím|hezký den|have a (?:nice|good|great) day"
    r"|měj(?:te)? se|ahoj|bye|goodbye|na shledanou|čus|čau|dík))*[\s.!]*$"
)
CALLER_FAREWELL = re.compile(
    r"\b(?:ahoj|čau|čus|stačí|nashle|na shledanou|měj(?:te)? se|to je (?:všechno|vše)|bye|goodbye|that's all|that is all)"
    + _COURTESY_TAIL,
    re.IGNORECASE,
)
AGENT_FAREWELL = re.compile(
    r"\b(?:ahoj|čau|čus|nashle|na shledanou|měj(?:te)? se|hezký den|bye|goodbye|take care)" + _COURTESY_TAIL,
    re.IGNORECASE,
)
FAREWELL_REPLY_MAX_WORDS = 20
SPOKEN_HANGUP = re.compile(r"[\s,]*\bend[_ ]call\b[.!]?\s*$", re.IGNORECASE)
SPOKEN_HANGUP_CALL = re.compile(
    r"[\s,]*\bend[_ ]call\s*[{(]\s*(?:\{\s*)?[\"']?reason[\"']?\s*[:=].*", re.IGNORECASE | re.DOTALL
)


@dataclass
class _Turn:
    segments: list[list[str]] = field(default_factory=list)
    marks: set[int] = field(default_factory=set)

    def is_farewell_exchange(self) -> bool:
        caller = " ".join(text for speaker, text in self.segments if speaker == "caller").strip()
        agent = " ".join(text for speaker, text in self.segments if speaker == "agent").strip()
        if not caller or not agent or "?" in agent or len(agent.split()) > FAREWELL_REPLY_MAX_WORDS:
            return False
        return bool(CALLER_FAREWELL.search(caller) and AGENT_FAREWELL.search(agent))

    def agent_text(self) -> str:
        return " ".join(text for speaker, text in self.segments if speaker == "agent").strip()

    def caller_spoke_last(self) -> bool:
        return bool(self.segments) and self.segments[-1][0] == "caller" and bool(self.segments[-1][1].strip())

    def is_agent_goodbye(self) -> bool:
        agent = self.agent_text()
        if not agent or "?" in agent or len(agent.split()) >= FAREWELL_REPLY_MAX_WORDS:
            return False
        return bool(AGENT_FAREWELL.search(agent))

    def strip_spoken_hangup_call(self) -> bool:
        agent_positions = [index for index, segment in enumerate(self.segments) if segment[0] == "agent"]
        if not agent_positions:
            return False
        last = self.segments[agent_positions[-1]]
        if not SPOKEN_HANGUP_CALL.search(last[1]):
            return False
        last[1] = SPOKEN_HANGUP_CALL.sub("", last[1]).strip()
        return True

    def strip_spoken_hangup(self) -> bool:
        if self.strip_spoken_hangup_call():
            return True
        agent_positions = [index for index, segment in enumerate(self.segments) if segment[0] == "agent"]
        if not agent_positions:
            return False
        last = self.segments[agent_positions[-1]]
        if not SPOKEN_HANGUP.search(last[1]):
            return False
        last[1] = SPOKEN_HANGUP.sub("", last[1]).strip()
        return True

    def add(self, speaker: str, text: str) -> None:
        if self.segments and self.segments[-1][0] == speaker:
            self.segments[-1][1] += text
        else:
            self.segments.append([speaker, text])


@dataclass(frozen=True)
class _Prepared:
    api_key: str
    system_instruction: str
    voice_name: str
    connect_timeout_s: float


class VoiceSession:
    GOODBYE_TIMEOUT_S = 10.0
    PLAYBACK_DRAIN_S = 5.0
    TICK_S = 0.5
    RESUME_MIN_INTERVAL_S = 60.0
    SILENCE_REPEAT_S = 6.0
    OPENING_FACTS_ATTEMPTS = 2
    SILENCE_GOODBYE_S = 8.0
    AGENT_HANGUP_GRACE_S = 2.5
    UNCONFIRMED_QUIET_S = 4.0
    MAX_HANGUP_REARMS = 2
    CALLER_SPEECH_RMS = 500
    CALLER_SPEECH_CHUNKS = 3

    def __init__(
        self,
        call: dict,
        transport: Transport,
        provider: VoiceProvider,
        *,
        process_id: str,
        heard: str = "",
        answer: str = "",
        silent: bool = False,
    ) -> None:
        self.call = call
        self._heard = heard
        self._answer = answer
        self._silent = silent
        self.call_id = str(call["id"])
        self.transport = transport
        self.provider = provider
        self.process_id = process_id
        snapshot = dict(call.get("config_snapshot") or {})
        self._snapshot = snapshot
        self.language = str(snapshot.get("language") or "en")
        self.model = str(snapshot.get("model") or "")
        self.allowance_s = int(snapshot.get("allowance_seconds") or call.get("allowance_seconds") or 0)
        warning = snapshot.get("warning_at_s")
        self.warning_at_s = int(warning) if warning is not None else None
        self._session: ProviderSession | None = None
        self._prepared: _Prepared | None = None
        self._lease_token: int | None = None
        self._uplink: asyncio.Queue[bytes] = asyncio.Queue(maxsize=UPLINK_QUEUE_MAX)
        self._done = asyncio.Event()
        self._turn_completed = asyncio.Event()
        self._completed_turns = 0
        self._outcome: tuple[str, str] | None = None
        self._turn = _Turn()
        self._seq = 0
        self._next_mark = 0
        self._pending_marks: set[int] = set()
        self._unplayed: dict[int, set[int]] = {}
        self._usage: dict[str, int] = {}
        self._handle: str | None = None
        self._resumptions = 0
        self._last_connect_at = 0.0
        self._connected_at: float | None = None
        self._ended = False
        self._saying_goodbye = False
        self._listens_first = False
        self._caller_heard = False
        self._opening_reply_pending = False
        self._hanging_up = False
        self._exchanges = 0
        self._agent_spoke = False
        self._hangup_task: asyncio.Task[None] | None = None
        self._loud_chunks = 0
        self._last_loud_at: float | None = None
        self._turn_started_at: float | None = None
        self._goodbye_armed = False
        self._unconfirmed_at: float | None = None
        self._rearms = 0
        self._agent_turn_open = False
        self._writes: set[asyncio.Future[None]] = set()
        if hasattr(transport, "on_mark"):
            transport.on_mark = self._poll_agent_hangup

    @property
    def outcome(self) -> tuple[str, str] | None:
        return self._outcome

    def stop(self, state: str, reason: str) -> None:
        if self._outcome is None:
            self._outcome = (state, reason)
        self._done.set()

    async def run(self) -> tuple[str, str]:
        registry = voice_registry()
        registry.register(self)
        state, reason = "failed", "gateway_error"
        try:
            state, reason = await self._drive()
        except asyncio.CancelledError:
            state, reason = self._outcome or ("failed", "gateway_shutdown")
            await asyncio.shield(self._end(state, reason))
            raise
        except Exception:
            logger.exception("voice call %s: the gateway failed", self.call_id)
            state, reason = self._outcome or ("failed", "gateway_error")
        await asyncio.shield(self._end(state, reason))
        return state, reason

    async def _drive(self) -> tuple[str, str]:
        tasks = [asyncio.create_task(self._guard(self._read_uplink))]
        try:
            return await self._converse(tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _converse(self, tasks: list[asyncio.Task[None]]) -> tuple[str, str]:
        token = await asyncio.to_thread(self._acquire_lease)
        if token is None:
            return "failed", "lease_lost"
        self._lease_token = token
        await self.transport.send_state("ringing")
        self._prepared = await asyncio.to_thread(self._prepare)
        if self._prepared is None:
            await self.transport.say_and_close(apology_text(self.language))
            return "failed", "voice_not_configured"
        try:
            self._session = await self._unless_done(self._connect(None), self._prepared.connect_timeout_s)
        except TimeoutError:
            await self.transport.say_and_close(apology_text(self.language))
            return "failed", "provider_connect_timeout"
        except Exception:
            logger.warning("voice call %s: provider connect failed", self.call_id, exc_info=True)
            await self.transport.say_and_close(apology_text(self.language))
            return "failed", "provider_connect_failed"
        if self._session is None or self._done.is_set():
            return self._outcome or ("failed", "gateway_error")
        self._last_connect_at = call_clock()
        if not await asyncio.to_thread(mark_connected, self.call_id):
            return "failed", "call_not_ringing"
        await asyncio.to_thread(self._mark_outbound_connected)
        self._connected_at = call_clock()
        await self.transport.send_state("connected")
        await self._persist_opening_heard()
        self._listens_first = await asyncio.to_thread(self._outbound_listens_first)
        if not self._listens_first:
            await self._session.send_text_turn(await asyncio.to_thread(self._opening_turn))
        elif not await self._announce_opening_facts():
            await self.transport.say_and_close(apology_text(self.language))
            return "failed", "opening_not_delivered"
        steps = [self._send_uplink, self._pump_events, self._keep_lease, self._watch_clock]
        if self._listens_first:
            steps.append(self._watch_silence)
        tasks.extend(asyncio.create_task(self._guard(step)) for step in steps)
        await self._done.wait()
        return self._outcome or ("failed", "gateway_error")

    async def _unless_done(self, connect: Awaitable[ProviderSession], timeout_s: float) -> ProviderSession | None:
        connecting = asyncio.ensure_future(asyncio.wait_for(connect, timeout=timeout_s))
        stopped = asyncio.ensure_future(self._done.wait())
        try:
            await asyncio.wait({connecting, stopped}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stopped.cancel()
            if not connecting.done():
                connecting.cancel()
                await asyncio.gather(connecting, return_exceptions=True)
        if connecting.cancelled():
            return None
        return connecting.result()

    async def _guard(self, step: Callable[[], Awaitable[None]]) -> None:
        try:
            await step()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("voice call %s: %s failed", self.call_id, getattr(step, "__name__", "step"))
            self.stop("failed", "gateway_error")

    def _acquire_lease(self) -> int | None:
        from src.repositories import voice_calls_repo

        return voice_calls_repo().acquire_lease(self.call_id, self.process_id, LEASE_TTL_SECONDS)

    def _conversation_context(self) -> str | None:
        from src.voice.lifecycle import conversation_context_block

        session_id = self._snapshot.get("attach_session_id")
        if not session_id:
            return None
        try:
            return conversation_context_block(str(session_id))
        except Exception:
            logger.warning("voice call %s: chat context unavailable", self.call_id, exc_info=True)
            return None

    def _outbound_instruction(self, agent_name: str) -> str | None:
        if not self._snapshot.get("outbound"):
            return None
        from src.voice.outbound import outbound_instruction

        instruction = outbound_instruction(
            self._snapshot, agent_name, self.language, heard=self._heard, silent=self._silent
        )
        if instruction is None:
            raise RuntimeError("the outbound call record is missing")
        return instruction

    def _outbound_listens_first(self) -> bool:
        if not self._snapshot.get("outbound"):
            return False
        from src.voice.outbound import outbound_listens_first

        return outbound_listens_first(self._snapshot)

    def _opening_turn(self) -> str:
        if self._snapshot.get("outbound"):
            from src.voice.outbound import outbound_opening_turn

            opening = outbound_opening_turn(self._snapshot, str(self._snapshot.get("agent_name") or ""), self.language)
            if not opening:
                raise RuntimeError("the outbound call record is missing")
            return opening
        return opening_turn(self.language)

    def _mark_outbound_connected(self) -> None:
        if not self._snapshot.get("outbound"):
            return
        from src.voice.outbound import on_session_connected

        try:
            on_session_connected(self.call_id)
        except Exception:
            logger.warning("voice call %s: the outbound call was not marked in progress", self.call_id, exc_info=True)

    def _prepare(self) -> _Prepared | None:
        from src.voice.config import voice_config, voice_credentials

        credentials = voice_credentials()
        if credentials is None:
            return None
        agent_name = str(self._snapshot.get("agent_name") or "the agent")
        instruction = self._outbound_instruction(agent_name) or compose_voice_instruction(
            resolved_text=str(self._snapshot.get("instruction_text") or ""),
            agent_name=agent_name,
            language=self.language,
            conversation_context=self._conversation_context(),
        )
        config = voice_config()
        return _Prepared(
            api_key=credentials.gemini_api_key,
            system_instruction=instruction,
            voice_name=str(self._snapshot.get("voice_name") or config.default_voice),
            connect_timeout_s=float(config.connect_timeout_s or DEFAULT_CONNECT_TIMEOUT_S),
        )

    async def _connect(self, resumption_handle: str | None) -> ProviderSession:
        prepared = self._prepared
        if prepared is None:
            raise RuntimeError("voice session is not prepared")
        cfg = ProviderSessionConfig(
            model=self.model,
            api_version=str(self._snapshot.get("api_version") or ""),
            api_key=prepared.api_key,
            system_instruction=prepared.system_instruction,
            voice_name=prepared.voice_name,
            language=self.language,
            resumption_handle=resumption_handle,
        )
        return await self.provider.connect(cfg)

    async def _read_uplink(self) -> None:
        while True:
            chunk = await self.transport.receive_audio()
            if chunk is None:
                self.stop("ended", self.transport.end_reason())
                return
            if not chunk:
                continue
            self._watch_caller_speech(chunk)
            self._poll_agent_hangup()
            if self._uplink.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    self._uplink.get_nowait()
            self._uplink.put_nowait(chunk)

    def _watch_caller_speech(self, chunk: bytes) -> None:
        samples = np.frombuffer(chunk[: len(chunk) // 2 * 2], dtype=np.int16)
        loud = samples.size > 0 and float(np.sqrt(np.mean(samples.astype(np.float64) ** 2))) >= self.CALLER_SPEECH_RMS
        self._loud_chunks = self._loud_chunks + 1 if loud else 0
        if self._loud_chunks >= self.CALLER_SPEECH_CHUNKS:
            self._last_loud_at = call_clock()
            self._pause_agent_hangup()

    async def _send_uplink(self) -> None:
        while True:
            chunk = await self._uplink.get()
            session = self._session
            if session is None:
                continue
            try:
                await session.send_audio(chunk)
            except Exception:
                logger.debug("voice call %s: uplink frame dropped", self.call_id, exc_info=True)

    async def _pump_events(self) -> None:
        while True:
            session = self._session
            if session is None:
                return
            await self._consume(session)
            if self._done.is_set():
                return
            if not await self._resume():
                await self.transport.say_and_close(apology_text(self.language))
                self.stop("failed", "provider_lost")
                return

    async def _consume(self, session: ProviderSession) -> None:
        async for event in session.events():
            if isinstance(event, (GoAway, ProviderClosed)):
                return
            await self._on_event(event)

    async def _on_event(self, event: ProviderEvent) -> None:
        if self._hanging_up and isinstance(event, (AudioOut, OutputTranscript)):
            return
        if self._done.is_set() and isinstance(event, (InputTranscript, OutputTranscript)):
            return
        if isinstance(event, AudioOut):
            mark = self._next_mark
            self._next_mark += 1
            self._turn.marks.add(mark)
            self._pending_marks.add(mark)
            self._open_agent_turn()
            self._cancel_agent_hangup()
            await self.transport.play(event.pcm24k, mark)
        elif isinstance(event, InputTranscript):
            if event.text.strip():
                self._caller_heard = True
                if self._agent_spoke:
                    self._exchanges += 1
                    self._agent_spoke = False
                self._cancel_agent_hangup()
            self._turn.add("caller", event.text)
        elif isinstance(event, OutputTranscript):
            self._open_agent_turn()
            self._turn.add("agent", event.text)
            if self._turn.strip_spoken_hangup_call():
                await self._hang_up_on_spoken_marker()
        elif isinstance(event, TurnComplete):
            spoken_hangup = self._turn.strip_spoken_hangup()
            self._agent_turn_open = False
            farewell = self._completed_turns > 0 and self._turn.is_farewell_exchange()
            agent_goodbye = (
                bool(self._snapshot.get("outbound"))
                and self._exchanges > 0
                and not (spoken_hangup or farewell)
                and not self._turn.caller_spoke_last()
                and self._turn.is_agent_goodbye()
            )
            spoke_during_goodbye = (
                self._last_loud_at is not None
                and self._turn_started_at is not None
                and self._last_loud_at >= self._turn_started_at
            )
            if self._turn.agent_text():
                self._agent_spoke = True
            self._completed_turns += 1
            await self.transport.end_turn()
            await self._persist(self._write_turn(interrupted=False))
            self._turn_completed.set()
            if spoken_hangup or farewell:
                await self._wait_played(self.PLAYBACK_DRAIN_S)
                self.stop("ended", "allowance_exhausted" if self._saying_goodbye else "agent_hangup")
            elif agent_goodbye and not self._done.is_set():
                self._cancel_agent_hangup()
                self._goodbye_armed = True
                self._rearms = 0
                self._unconfirmed_at = self._last_loud_at if spoke_during_goodbye else None
                self._poll_agent_hangup()
        elif isinstance(event, Interrupted):
            self._cancel_agent_hangup()
            await self.transport.flush()
            await self._persist(self._settle_interrupted())
            self._pending_marks.clear()
        elif isinstance(event, ResumptionHandle):
            self._handle = event.handle
        elif isinstance(event, Usage):
            for key, value in event.tokens.items():
                self._usage[key] = self._usage.get(key, 0) + int(value)
        elif isinstance(event, ToolCall):
            await self._on_tool_call(event)

    def _open_agent_turn(self) -> None:
        if not self._agent_turn_open:
            self._agent_turn_open = True
            self._turn_started_at = call_clock()

    def _stop_hangup_task(self) -> None:
        task = self._hangup_task
        self._hangup_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    def _cancel_agent_hangup(self) -> None:
        self._goodbye_armed = False
        self._unconfirmed_at = None
        self._stop_hangup_task()

    def _pause_agent_hangup(self) -> None:
        if self._goodbye_armed:
            self._unconfirmed_at = call_clock()
            self._stop_hangup_task()

    def _poll_agent_hangup(self) -> None:
        if not self._goodbye_armed or self._hangup_task is not None or self._done.is_set():
            return
        if self._unconfirmed_at is not None:
            if self._loud_chunks > 0 or call_clock() - self._unconfirmed_at < self.UNCONFIRMED_QUIET_S:
                return
            if self._rearms >= self.MAX_HANGUP_REARMS:
                self._cancel_agent_hangup()
                return
            self._rearms += 1
            self._unconfirmed_at = None
        if self._pending_marks - self.transport.played_marks():
            return
        self._hangup_task = asyncio.create_task(self._hang_up_after_goodbye())

    async def _hang_up_after_goodbye(self) -> None:
        await asyncio.sleep(self.AGENT_HANGUP_GRACE_S)
        if self._done.is_set():
            return
        self.stop("ended", "allowance_exhausted" if self._saying_goodbye else "agent_hangup")

    async def _hang_up_on_spoken_marker(self) -> None:
        self._hanging_up = True
        self._completed_turns += 1
        await self.transport.end_turn()
        await self._persist(self._write_turn(interrupted=False))
        self._turn_completed.set()
        await self._wait_played(self.PLAYBACK_DRAIN_S)
        self.stop("ended", "allowance_exhausted" if self._saying_goodbye else "agent_hangup")

    async def _on_tool_call(self, event: ToolCall) -> None:
        hang_up = False
        for call in event.calls:
            if call.name == END_CALL_TOOL:
                hang_up = True
                await self._answer_tool(call, {"result": "ok"})
            else:
                await self._answer_tool(call, {"error": "unknown_function"})
        if hang_up:
            self._cancel_agent_hangup()
            await self.transport.end_turn()
            await self._wait_played(self.PLAYBACK_DRAIN_S)
            if self._done.is_set():
                return
            self.stop("ended", "allowance_exhausted" if self._saying_goodbye else "agent_hangup")

    async def _answer_tool(self, call: FunctionCall, response: dict) -> None:
        session = self._session
        if session is None:
            return
        try:
            await session.send_tool_response(call, response)
        except Exception:
            logger.warning("voice call %s: tool response not delivered", self.call_id, exc_info=True)

    async def _resume(self) -> bool:
        if self._handle is None or self._prepared is None:
            return False
        if self._resumptions and call_clock() - self._last_connect_at < self.RESUME_MIN_INTERVAL_S:
            return False
        old = self._session
        try:
            new = await asyncio.wait_for(self._connect(self._handle), timeout=self._prepared.connect_timeout_s)
        except Exception:
            logger.warning("voice call %s: provider resumption failed", self.call_id, exc_info=True)
            return False
        self._session = new
        self._resumptions += 1
        self._last_connect_at = call_clock()
        if old is not None:
            with contextlib.suppress(Exception):
                await old.close()
        return True

    async def _persist(self, write: Awaitable[None]) -> None:
        task = asyncio.ensure_future(write)
        self._writes.add(task)
        task.add_done_callback(self._writes.discard)
        await asyncio.shield(task)

    async def _settle_interrupted(self) -> None:
        await self._write_turn(interrupted=True)
        await self._mark_unplayed_interrupted()

    async def _write_turn(self, *, interrupted: bool) -> None:
        turn, self._turn = self._turn, _Turn()
        played = self.transport.played_marks()
        unplayed = turn.marks - played
        for speaker, raw in turn.segments:
            text = raw.strip()
            if not text:
                continue
            seq = self._seq
            self._seq += 1
            is_agent = speaker == "agent"
            flagged = is_agent and interrupted and bool(unplayed)
            await asyncio.to_thread(append_transcript, self.call_id, seq, speaker, text, interrupted=flagged)
            if is_agent and not interrupted and unplayed:
                self._unplayed[seq] = set(unplayed)
        self._unplayed = {seq: marks - played for seq, marks in self._unplayed.items() if marks - played}

    async def _mark_unplayed_interrupted(self) -> None:
        played = self.transport.played_marks()
        seqs = sorted(seq for seq, marks in self._unplayed.items() if marks - played)
        self._unplayed.clear()
        if not seqs:
            return
        from src.repositories import voice_calls_repo

        await asyncio.to_thread(voice_calls_repo().mark_interrupted, self.call_id, seqs)

    async def _keep_lease(self) -> None:
        while True:
            await asyncio.sleep(LEASE_RENEW_SECONDS)
            if self._lease_token is None:
                return
            try:
                requested = await asyncio.to_thread(take_stop_request, self.call_id)
            except Exception:
                logger.warning("voice call %s: stop request check failed", self.call_id, exc_info=True)
                requested = None
            if requested is not None:
                self.stop(*requested)
                return
            try:
                renewed = await asyncio.to_thread(
                    renew_lease, self.call_id, self._lease_token, model=self.model, provider_usage=dict(self._usage)
                )
            except Exception:
                logger.warning("voice call %s: lease renewal failed; retrying", self.call_id, exc_info=True)
                continue
            if not renewed:
                self.stop("failed", "lease_lost")
                return

    async def _watch_clock(self) -> None:
        warned = False
        started = self._connected_at if self._connected_at is not None else call_clock()
        while True:
            elapsed = call_clock() - started
            if elapsed >= self.allowance_s:
                await self._goodbye()
                return
            if not warned and self.warning_at_s is not None and elapsed >= self.warning_at_s:
                warned = True
                minutes_left = max(1, math.ceil((self.allowance_s - elapsed) / 60))
                await self._text_turn(warning_turn(self.language, minutes_left))
            await asyncio.sleep(self.TICK_S)

    async def _persist_opening_heard(self) -> None:
        for mark, text in ((OPENING_HEARD_MARK, self._heard), (OPENING_ANSWER_MARK, self._answer)):
            words = text.strip()
            if not words:
                continue
            seq = self._seq
            self._seq += 1
            try:
                await asyncio.to_thread(append_transcript, self.call_id, seq, "caller", f"{mark} {words}")
            except Exception:
                logger.warning(
                    "voice call %s: the words heard before the stream were not stored", self.call_id, exc_info=True
                )

    async def _announce_opening_facts(self) -> bool:
        facts_turn = opening_facts_turn(self.language, self._heard, self._answer)
        if facts_turn is None:
            return True
        session = self._session
        if session is None:
            return False
        self._turn_completed.clear()
        for attempt in range(self.OPENING_FACTS_ATTEMPTS):
            try:
                await session.send_text_turn(facts_turn)
            except Exception:
                logger.warning(
                    "voice call %s: opening facts not delivered (attempt %d)", self.call_id, attempt + 1, exc_info=True
                )
                continue
            self._opening_reply_pending = True
            if self._answer.strip():
                self._caller_heard = True
            return True
        return False

    def _silence_over(self) -> bool:
        return self._caller_heard or self._done.is_set()

    async def _wait_window(self, seconds: float) -> bool:
        started = call_clock()
        while not self._silence_over():
            if call_clock() - started >= seconds:
                return True
            await asyncio.sleep(self.TICK_S)
        return False

    async def _await_agent_turn(self) -> None:
        deadline = call_clock() + self.GOODBYE_TIMEOUT_S
        while not self._turn_completed.is_set() and not self._silence_over() and call_clock() < deadline:
            await asyncio.sleep(self.TICK_S)
        await self._wait_played(self.PLAYBACK_DRAIN_S)

    async def _watch_silence(self) -> None:
        if self._opening_reply_pending:
            await self._await_agent_turn()
            if self._silence_over():
                return
        if not await self._wait_window(self.SILENCE_REPEAT_S):
            return
        self._turn_completed.clear()
        await self._text_turn(silence_repeat_turn(self.language))
        await self._await_agent_turn()
        if await self._wait_window(self.SILENCE_GOODBYE_S):
            await self._silence_goodbye()

    async def _silence_goodbye(self) -> None:
        if self._silence_over():
            return
        self._turn_completed.clear()
        await self._text_turn(silence_goodbye_turn(self.language))
        await self._await_agent_turn()
        if not self._silence_over():
            self.stop("ended", "silence")

    async def _text_turn(self, text: str) -> None:
        session = self._session
        if session is None:
            return
        try:
            await session.send_text_turn(text)
        except Exception:
            logger.warning("voice call %s: text turn not delivered", self.call_id, exc_info=True)

    async def _goodbye(self) -> None:
        self._cancel_agent_hangup()
        self._saying_goodbye = True
        self._turn_completed.clear()
        await self._text_turn(goodbye_turn(self.language))
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._turn_completed.wait(), timeout=self.GOODBYE_TIMEOUT_S)
        await self._wait_played(self.PLAYBACK_DRAIN_S)
        self.stop("ended", "allowance_exhausted")

    async def _wait_played(self, timeout_s: float) -> bool:
        deadline = call_clock() + timeout_s
        while self._pending_marks - self.transport.played_marks() and call_clock() < deadline:
            await asyncio.sleep(0.1)
        return not (self._pending_marks - self.transport.played_marks())

    async def _persist_usage(self) -> None:
        if self._lease_token is None or not self._usage:
            return
        try:
            await asyncio.to_thread(
                renew_lease, self.call_id, self._lease_token, model=self.model, provider_usage=dict(self._usage)
            )
        except Exception:
            logger.warning("voice call %s: the final usage was not stored", self.call_id, exc_info=True)

    async def _end(self, state: str, reason: str) -> None:
        if self._ended:
            return
        self._ended = True
        self._cancel_agent_hangup()
        await asyncio.gather(*self._writes, return_exceptions=True)
        try:
            await self._write_turn(interrupted=True)
        except Exception:
            logger.warning("voice call %s: the last transcript turn was not stored", self.call_id, exc_info=True)
        if self._session is not None:
            with contextlib.suppress(Exception):
                await self._session.close()
        await self._persist_usage()
        try:
            await asyncio.to_thread(finalize_call, self.call_id, state, reason)
        except Exception:
            logger.exception("voice call %s: finalize failed; the sweeper closes it after the lease", self.call_id)
        with contextlib.suppress(Exception):
            await self.transport.send_state(state, reason)
        with contextlib.suppress(Exception):
            await self.transport.close()
        voice_registry().unregister(self)


class VoiceRegistry:
    STOP_GRACE_S = 5.0

    def __init__(self) -> None:
        self._sessions: set[VoiceSession] = set()
        self.draining = False

    def register(self, session: VoiceSession) -> None:
        self._sessions.add(session)

    def unregister(self, session: VoiceSession) -> None:
        self._sessions.discard(session)

    def active(self) -> list[VoiceSession]:
        return list(self._sessions)

    async def drain(self, timeout_s: float) -> None:
        self.draining = True
        try:
            deadline = time.monotonic() + max(0.0, float(timeout_s))
            while self._sessions and time.monotonic() < deadline:
                await asyncio.sleep(0.2)
            for session in list(self._sessions):
                session.stop("failed", "gateway_shutdown")
            grace = time.monotonic() + self.STOP_GRACE_S
            while self._sessions and time.monotonic() < grace:
                await asyncio.sleep(0.1)
        finally:
            self.draining = False


_REGISTRY = VoiceRegistry()


def voice_registry() -> VoiceRegistry:
    return _REGISTRY
