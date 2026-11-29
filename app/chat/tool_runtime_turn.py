from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import time
import uuid
from collections.abc import Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Self

import httpx2
from mcp import types as mcp_types
from mcp.client.streamable_http import streamable_http_client
from pydantic_ai import Agent, ModelRequestContext, ModelResponse, RunContext
from pydantic_ai.capabilities import AbstractCapability, WrapModelRequestHandler
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import BinaryContent, ModelMessage, TextPart, ToolCallPart, ToolReturn
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, WrapperToolset
from pydantic_ai.toolsets.abstract import ToolsetTool
from pydantic_core import SchemaValidator, core_schema

from connectors.llm.runtime import ModelSpec, as_llm_error, ledger_usage, opened_model, run_coroutine
from connectors.mcp.bounded_session import BoundedClientSession

if TYPE_CHECKING:
    from app.chat.run_review import Meter, ReviewResult

logger = logging.getLogger(__name__)

ENGINE = "agnes-tools"
MCP_PATH = "/api/mcp/http/"
MAX_OUTPUT_TOKENS = 16_000
DEFAULT_MODEL = "claude-sonnet-5-5"
TOOL_NAME_SERVER = "host"
TOOL_PREFIX = f"mcp__{TOOL_NAME_SERVER}__"
DEFER_TOOLS_ABOVE = 24
CORE_TOOLS = frozenset({"catalog", "schema", "describe", "query", "metrics_list", "metric_get", "knowledge_search"})
_ARGS_VALIDATOR = SchemaValidator(core_schema.dict_schema(core_schema.str_schema(), core_schema.any_schema()))
_MCP_TIMEOUT = httpx2.Timeout(connect=10.0, read=600.0, write=60.0, pool=10.0)


@dataclass(frozen=True)
class TurnLimits:
    max_requests: int
    max_tool_calls: int
    tool_timeout_s: float
    deadline_s: float


@dataclass(frozen=True)
class ToolTurn:
    agent: dict[str, Any]
    session_id: str
    turn_id: str
    prompt: str
    caller_id: str
    caller_email: str
    run_id: str | None = None
    job_id: str | None = None
    background: bool = False
    monitoring_evaluation_id: str | None = None
    monitoring_attempt_token: str | None = None
    monitoring_input: dict[str, Any] | None = None


@dataclass
class TurnOutcome:
    answer: str
    parts: list[dict] | None
    model: str
    tokens: dict[str, int]
    llm_calls: int
    llm_duration_ms: int
    spend_usd: float | None = None
    error_kind: str | None = None
    error_message: str | None = None
    unattended_denials: int = 0
    unattended_denied_tool: str | None = None
    end_facts: dict[str, Any] = field(default_factory=dict)
    final_text: str = ""
    messages: list[Any] = field(default_factory=list)
    tool_calls: int = 0
    write_attempts: int = 0
    instructions: str = ""
    limits: TurnLimits | None = None
    duration_ms: int = 0
    review: dict[str, Any] | None = None


class TurnStopped(Exception):
    def __init__(
        self,
        kind: str,
        message: str,
        *,
        local_cause: str | None = None,
        result_subtype: str = "error_during_execution",
        terminal_reason: str | None = None,
        keeps_answer: bool = False,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.local_cause = local_cause
        self.result_subtype = result_subtype
        self.terminal_reason = terminal_reason
        self.keeps_answer = keeps_answer


def tool_label(name: str) -> str:
    return f"{TOOL_PREFIX}{name}"


def unattended_refusal(name: str) -> str:
    return (
        f"{name} needs approval and nobody is present to give it, so it was not run. "
        "The agent's owner can approve it for unattended runs in the agent's settings."
    )


def unattended_denials(parts: list[dict] | None) -> tuple[int, str | None]:
    denied = [
        str(part.get("tool") or "")
        for part in parts or ()
        if part.get("type") == "tool" and part.get("approval") == "unattended"
    ]
    return len(denied), (denied[0].removeprefix(TOOL_PREFIX) if denied else None)


def turn_limits(agent: dict[str, Any], *, timeout_s: float | None = None) -> TurnLimits:
    from app.agent_execution_policy import load_effective_profile
    from app.chat.config import load_chat_config
    from app.secrets import _state_dir

    config = load_chat_config(_state_dir() / "instance.yaml")
    profile = load_effective_profile(agent.get("id")) or {}
    tool_calls = max(1, int(config.tool_calls_per_turn_budget))
    tool_timeout = float(profile.get("tool_timeout_s") or config.per_tool_call_seconds)
    deadline = tool_timeout * tool_calls
    if timeout_s is not None:
        deadline = min(deadline, float(timeout_s))
    return TurnLimits(
        max_requests=int(profile.get("max_turns") or tool_calls + 1),
        max_tool_calls=tool_calls,
        tool_timeout_s=tool_timeout,
        deadline_s=max(1.0, deadline),
    )


def model_for(agent: dict[str, Any]) -> str:
    from app.chat.manager import runner_model

    return runner_model(agent.get("id")) or DEFAULT_MODEL


def _result_text(result: mcp_types.CallToolResult) -> str:
    texts = [block.text for block in result.content if isinstance(block, mcp_types.TextContent)]
    if texts:
        return "\n".join(texts)
    if result.structured_content is not None:
        return json.dumps(result.structured_content, default=str)
    return ""


def _result_images(result: mcp_types.CallToolResult) -> list[BinaryContent]:
    images: list[BinaryContent] = []
    for block in result.content:
        if not isinstance(block, mcp_types.ImageContent):
            continue
        try:
            images.append(BinaryContent(data=base64.b64decode(block.data, validate=True), media_type=block.mime_type))
        except (binascii.Error, ValueError):
            continue
    return images


class SessionTokenAuth(httpx2.Auth):
    def __init__(self, session_id: str) -> None:
        self._session_id = session_id

    async def async_auth_flow(self, request: httpx2.Request) -> Any:
        from app.api.sandbox_foundation import _mint_mcp_access_token

        token = await asyncio.to_thread(_mint_mcp_access_token, self._session_id)
        request.headers["Authorization"] = f"Bearer {token}"
        yield request


class AgnesToolset(AbstractToolset[None]):
    def __init__(self, url: str, session_id: str) -> None:
        self._url = url
        self._session_id = session_id
        self._stack: AsyncExitStack | None = None
        self._session: BoundedClientSession | None = None
        self._entered = 0
        self._tools: list[mcp_types.Tool] | None = None

    @property
    def id(self) -> str:
        return "agnes"

    async def __aenter__(self) -> Self:
        self._entered += 1
        if self._entered > 1:
            return self
        stack = AsyncExitStack()
        try:
            http = await stack.enter_async_context(
                httpx2.AsyncClient(auth=SessionTokenAuth(self._session_id), timeout=_MCP_TIMEOUT)
            )
            read, write = await stack.enter_async_context(
                streamable_http_client(self._url, http_client=http, max_sse_event_size=None)
            )
            session = await stack.enter_async_context(BoundedClientSession(read, write))
            await session.initialize()
        except BaseException:
            self._entered -= 1
            await stack.aclose()
            raise
        self._stack, self._session = stack, session
        return self

    async def __aexit__(self, *args: object) -> bool | None:
        self._entered -= 1
        if self._entered == 0 and self._stack is not None:
            stack, self._stack, self._session = self._stack, None, None
            await stack.aclose()
        return None

    async def _list(self) -> list[mcp_types.Tool]:
        if self._tools is None:
            assert self._session is not None
            tools: list[mcp_types.Tool] = []
            cursor: str | None = None
            while True:
                page = await self._session.list_tools(
                    params=mcp_types.PaginatedRequestParams(cursor=cursor) if cursor else None
                )
                tools.extend(page.tools)
                cursor = page.next_cursor
                if not cursor:
                    break
            self._tools = tools
        return self._tools

    async def get_tools(self, ctx: RunContext[None]) -> dict[str, ToolsetTool[None]]:
        listed = await self._list()
        defer = len(listed) > DEFER_TOOLS_ABOVE and any(tool.name in CORE_TOOLS for tool in listed)
        out: dict[str, ToolsetTool[None]] = {}
        for tool in listed:
            read_only = bool(tool.annotations and tool.annotations.read_only_hint)
            definition = ToolDefinition(
                name=tool.name,
                description=tool.description,
                parameters_json_schema=tool.input_schema or {"type": "object", "properties": {}},
                metadata={"read_only": read_only},
                sequential=not read_only,
                defer_loading=defer and tool.name not in CORE_TOOLS,
            )
            out[tool.name] = ToolsetTool(
                toolset=self, tool_def=definition, max_retries=1, args_validator=_ARGS_VALIDATOR
            )
        return out

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[None], tool: ToolsetTool[None]
    ) -> Any:
        assert self._session is not None
        try:
            result = await self._session.call_tool(name, tool_args)
        except Exception as exc:
            raise ToolFailed(f"{name} could not be called: {exc}") from exc
        if not isinstance(result, mcp_types.CallToolResult):
            raise ToolFailed(f"{name} asked for input, which a run nobody is watching cannot give.")
        text = _result_text(result)
        if result.is_error:
            raise ToolFailed(text or f"{name} returned an error.")
        images = _result_images(result)
        return ToolReturn(return_value=text, content=images) if images else text


class Transcript:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []
        self._calls: dict[str, dict[str, Any]] = {}

    def response(self, response: ModelResponse) -> None:
        from app.chat.approval_actions import mask_secret_arguments

        for part in response.parts:
            if isinstance(part, TextPart) and part.content:
                self.frames.append({"type": "token", "text": part.content})
            elif type(part) is ToolCallPart:
                frame = {
                    "type": "tool_call",
                    "tool_use_id": part.tool_call_id,
                    "tool": tool_label(part.tool_name),
                    "args": part.args_as_dict(),
                }
                mask_secret_arguments(frame, part.tool_name)
                self._calls[part.tool_call_id] = frame
                self.frames.append(frame)

    def approval(self, tool_call_id: str, decision: str) -> None:
        frame = self._calls.get(tool_call_id)
        if frame is not None:
            frame["approval"] = decision

    def result(self, tool_call_id: str, result: Any, is_error: bool) -> None:
        if isinstance(result, ToolReturn):
            result = result.return_value
        if tool_call_id in self._calls:
            self.frames.append(
                {"type": "tool_result", "tool_use_id": tool_call_id, "result": result, "is_error": is_error}
            )

    def set_aside_text(self) -> list[dict[str, Any]]:
        start = len(self.frames)
        while start > 0 and self.frames[start - 1].get("type") == "token":
            start -= 1
        aside = self.frames[start:]
        del self.frames[start:]
        return aside

    def restore(self, mark: int, aside: list[dict[str, Any]]) -> None:
        del self.frames[mark:]
        self.frames.extend(aside)

    def parts(self) -> list[dict] | None:
        from app.chat.message_parts import build_message_parts

        return build_message_parts(self.frames)


@dataclass
class TurnState:
    turn: ToolTurn
    limits: TurnLimits
    deadline: float
    transcript: Transcript = field(default_factory=Transcript)
    tool_calls: int = 0
    llm_calls: int = 0
    llm_duration_ms: int = 0
    spend_usd: float = 0.0
    tokens: dict[str, int] = field(
        default_factory=lambda: {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
        }
    )
    model_response: str | None = None
    stop_reason: str | None = None
    write_attempts: int = 0
    final_text: str = ""
    messages: list[Any] = field(default_factory=list)
    instructions: str = ""
    started: float = field(default_factory=time.monotonic)
    review: TurnReview | None = None
    outside_text: bool | None = None

    def is_outside_text(self) -> bool:
        if self.outside_text is None:
            from src.source_access.outside_text import session_id_is_outside_text

            self.outside_text = session_id_is_outside_text(self.turn.session_id)
        return self.outside_text

    @property
    def agent_id(self) -> str:
        return str(self.turn.agent["id"])

    def stop_now(self) -> TurnStopped | None:
        from app.chat.agent_run_cancel import cancel_requested
        from app.chat.tool_runtime import tools_runtime_available

        if self.turn.monitoring_evaluation_id:
            from src.monitoring.runtime import assert_evaluation_current
            from src.monitoring.schemas import MonitoringRefused

            try:
                assert_evaluation_current(self.turn.monitoring_evaluation_id, self.turn.monitoring_attempt_token or "")
            except MonitoringRefused as exc:
                return TurnStopped(exc.code, exc.message)

        if self.turn.run_id and cancel_requested(self.turn.run_id):
            return TurnStopped("cancelled", "The run was cancelled.", local_cause="cancel_requested")
        if not self.turn.monitoring_evaluation_id and not tools_runtime_available():
            return TurnStopped("tools_runtime_off", "The tools runtime was turned off while the run was going.")
        return None

    def approval(self, name: str) -> str:
        from app.chat.audit import write_audit
        from app.chat.tool_approvals import approved_grant_key_for_frame

        request_id = uuid.uuid4().hex
        grant_key = None
        if not self.is_outside_text():
            grant_key = approved_grant_key_for_frame(tool_label(name), self.agent_id, engine=True)
        if grant_key:
            write_audit(
                user_email=self.turn.caller_email,
                action="chat.approval_auto_allowed",
                details={
                    "session_id": self.turn.session_id,
                    "request_id": request_id,
                    "agent_id": self.agent_id,
                    "tool": tool_label(name),
                    "grant_key": grant_key,
                },
            )
            return "allow"
        write_audit(
            user_email=self.turn.caller_email,
            action="chat.approval_decision",
            details={"session_id": self.turn.session_id, "request_id": request_id, "decision": "unattended"},
        )
        return "unattended"

    def audit_call(self, name: str, arguments: dict[str, Any], started: float, ok: bool) -> None:
        from app.chat.audit import hash_args, write_audit
        from src.artifacts.recent_opens import is_private_history_tool

        details: dict[str, Any] = {"session_id": self.turn.session_id, "tool": tool_label(name)}
        if not is_private_history_tool(name):
            details["args_hash"] = hash_args(arguments)
        write_audit(
            user_email=self.turn.caller_email,
            action="chat.tool_call",
            details=details,
            duration_ms=int((time.monotonic() - started) * 1000),
            result="success" if ok else "error",
        )


@dataclass
class UnattendedGate(WrapperToolset[None]):
    state: TurnState = field(kw_only=True)

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[None], tool: ToolsetTool[None]
    ) -> Any:
        state = self.state
        call_id = ctx.tool_call_id or ""
        started = time.monotonic()
        read_only = bool((tool.tool_def.metadata or {}).get("read_only"))
        if not read_only:
            state.write_attempts += 1
        stop = await asyncio.to_thread(state.stop_now)
        if stop is not None:
            state.transcript.result(call_id, stop.message, True)
            raise ToolFailed(stop.message)
        if state.tool_calls >= state.limits.max_tool_calls:
            message = "This run used up its tool calls. Answer with what you have."
            state.transcript.result(call_id, message, True)
            raise ToolFailed(message)
        state.tool_calls += 1
        needs_card = not read_only
        if await asyncio.to_thread(state.is_outside_text):
            from src.source_access.outside_text import REFUSAL_MESSAGE, may_run_unasked, read_only_tool_allowed

            if not read_only_tool_allowed(name, read_only):
                message = f"{name} was refused: {REFUSAL_MESSAGE}"
                state.transcript.result(call_id, message, True)
                await asyncio.to_thread(state.audit_call, name, tool_args, started, False)
                raise ToolFailed(message)
            needs_card = needs_card and not may_run_unasked(name)
        if needs_card and name.rsplit("__", 1)[-1] == "message_agent":
            from app.chat.approval_policy import agent_message_needs_ok

            needs_card = await asyncio.to_thread(agent_message_needs_ok, state.turn.session_id, tool_args)
        if needs_card:
            decision = await asyncio.to_thread(state.approval, name)
            state.transcript.approval(call_id, decision)
            if decision == "unattended":
                message = unattended_refusal(name)
                state.transcript.result(call_id, message, True)
                await asyncio.to_thread(state.audit_call, name, tool_args, started, False)
                raise ToolFailed(message)
        try:
            result = await asyncio.wait_for(
                self.wrapped.call_tool(name, tool_args, ctx, tool), timeout=state.limits.tool_timeout_s
            )
        except TimeoutError:
            message = f"{name} did not finish within {int(state.limits.tool_timeout_s)} seconds."
            state.transcript.result(call_id, message, True)
            await asyncio.to_thread(state.audit_call, name, tool_args, started, False)
            raise ToolFailed(message) from None
        except ToolFailed as exc:
            state.transcript.result(call_id, exc.message, True)
            await asyncio.to_thread(state.audit_call, name, tool_args, started, False)
            raise
        state.transcript.result(call_id, result, False)
        await asyncio.to_thread(state.audit_call, name, tool_args, started, True)
        return result


class RunGuard(AbstractCapability[None]):
    def __init__(self, state: TurnState, *, spec: ModelSpec, model: str) -> None:
        super().__init__()
        self.state = state
        self.spec = spec
        self.model = model

    def _refusal(self) -> TurnStopped | None:
        from app.api.broker_agent_policy import cached_month_total, check_budget, check_run_budget, run_budget_state
        from app.auth.run_identity import agent_run_block
        from src.repositories import agents_repo

        state, turn = self.state, self.state.turn
        stop = state.stop_now()
        if stop is not None:
            return stop
        agent = agents_repo().get_by_id(state.agent_id, include_managed=True)
        if agent is None or agent.get("deleted_at") is not None:
            return TurnStopped("agent_not_found", "The agent was deleted while it ran.")
        block = agent_run_block(agent, turn.caller_id)
        if block:
            return TurnStopped(block, "The agent can no longer run: it was paused or its owner left.")
        if time.monotonic() >= state.deadline:
            return TurnStopped("turn_timeout", "The run took longer than it is allowed to and was stopped.")
        if state.llm_calls >= state.limits.max_requests:
            return TurnStopped(
                "max_turns",
                "The run reached its turn limit before it finished.",
                result_subtype="error_max_turns",
                terminal_reason="max_turns",
                keeps_answer=True,
            )
        if agent.get("token_budget_monthly") is not None and check_budget(agent, cached_month_total(state.agent_id)):
            return TurnStopped(
                "budget_exhausted",
                "This agent used up its monthly token budget.",
                local_cause="budget_exhausted",
            )
        if check_run_budget(run_budget_state(state.agent_id, turn.session_id)):
            return TurnStopped(
                "run_budget_exhausted",
                "This run reached its run budget and was stopped.",
                local_cause="run_budget_exhausted",
            )
        return None

    def _record_usage(self, model: str, usage: dict[str, int]) -> None:
        from app.api.broker_agent_policy import usage_accumulator
        from app.chat.manager import call_spend_usd, record_daily_spend

        turn = self.state.turn
        spend = call_spend_usd(model, usage)
        self.state.spend_usd += spend
        record_daily_spend(turn.caller_email, spend)
        usage_accumulator.add(
            {
                **usage,
                "model": model,
                "id": str(uuid.uuid4()),
                "agent_id": self.state.agent_id,
                "user_id": turn.agent.get("owner_user_id"),
                "caller_user_id": turn.caller_id,
                "session_id": turn.session_id,
            }
        )

    async def wrap_model_request(
        self,
        ctx: RunContext[None],
        *,
        request_context: ModelRequestContext,
        handler: WrapModelRequestHandler,
    ) -> ModelResponse:
        from src.observability import llm_context, trace_generation

        stop = await asyncio.to_thread(self._refusal)
        if stop is not None:
            raise stop
        state, turn = self.state, self.state.turn
        started = time.monotonic()
        with (
            llm_context(
                workload="agent_api",
                purpose="completion",
                session_id=turn.session_id,
                turn_id=turn.turn_id,
                user_id=turn.caller_id,
                agent_id=state.agent_id,
                job_id=turn.job_id,
            ),
            trace_generation(provider=self.spec.trace_provider, model=self.spec.wire_model, external_rates=True) as cap,
        ):
            response = await handler(request_context)
            usage = ledger_usage(response.usage)
            cap.set_tokens(
                usage["input_tokens"],
                usage["output_tokens"],
                cache_read_tokens=usage["cache_read_tokens"],
                cache_creation_tokens=usage["cache_creation_tokens"],
            )
            cap.model_response = response.model_name or None
            cap.stop_reason = response.finish_reason or None
        state.llm_calls += 1
        state.llm_duration_ms += int((time.monotonic() - started) * 1000)
        for key, value in usage.items():
            state.tokens[key] += value
        state.model_response = response.model_name or state.model_response
        state.stop_reason = response.finish_reason or state.stop_reason
        await asyncio.to_thread(self._record_usage, response.model_name or self.model, usage)
        state.transcript.response(response)
        return response


DRAFT_STOPS = frozenset({"max_turns", "turn_timeout", "budget_exhausted", "run_budget_exhausted"})


class ReviewSkipped(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class TurnReview:
    def __init__(self, state: TurnState, instructions: str) -> None:
        from app.chat.run_review import ReviewLoop

        self.state = state
        self.instructions = instructions
        self.guard: RunGuard | None = None
        self.model: str | None = None
        self.meter: Meter | None = None
        self.loop = ReviewLoop(self._review, fail_open=True)
        self.mark: int | None = None
        self.draft: list[dict[str, Any]] = []
        self.draft_text = ""
        self.restored: str | None = None

    async def _review(self, messages: Sequence[ModelMessage], proposed: str) -> ReviewResult:
        from app.chat.run_review import (
            REVIEW_MIN_SECONDS,
            REVIEW_PURPOSE,
            REVIEW_TIMEOUT_S,
            Meter,
            review_answer,
            reviewer_model,
        )
        from src.personal_agent.model_client import runtime_spec

        state, turn = self.state, self.state.turn
        stop = await asyncio.to_thread(self.guard._refusal) if self.guard is not None else None
        if stop is not None:
            raise ReviewSkipped(stop.kind)
        remaining = state.deadline - time.monotonic()
        if remaining < REVIEW_MIN_SECONDS:
            raise ReviewSkipped("turn_timeout")
        if self.meter is None:
            self.model = reviewer_model()
            self.meter = Meter(
                runtime_spec(self.model),
                purpose=REVIEW_PURPOSE,
                labels={
                    "session_id": turn.session_id,
                    "turn_id": turn.turn_id,
                    "user_id": turn.caller_id,
                    "agent_id": state.agent_id,
                    "job_id": turn.job_id,
                },
                after=self.guard._record_usage if self.guard is not None else None,
            )
        timeout = min(REVIEW_TIMEOUT_S, remaining - REVIEW_MIN_SECONDS / 2)
        return await asyncio.wait_for(
            review_answer(
                messages, instructions=self.instructions, proposed=proposed, meter=self.meter, timeout=timeout
            ),
            timeout=timeout,
        )

    async def validate(self, ctx: RunContext[None], output: str) -> str:
        from pydantic_ai import ModelRetry

        try:
            output = await self.loop.validate(ctx, output)
        except ModelRetry:
            self.draft = self.state.transcript.set_aside_text()
            self.draft_text = output
            self.mark = len(self.state.transcript.frames)
            raise
        self.mark = None
        return output

    def restore(self, kind: str) -> bool:
        if self.mark is None or self.restored is not None:
            return False
        self.state.transcript.restore(self.mark, self.draft)
        self.state.final_text = self.draft_text
        self.restored = kind
        return True

    def record(self) -> dict[str, Any] | None:
        from app.chat.run_review import REASONS_MAX_CHARS

        loop, failure = self.loop, self.loop.failure
        if not loop.results and failure is None:
            return None
        reason = None
        if self.restored is not None:
            reason = f"revision_stopped:{self.restored}"
        elif failure is not None:
            reason = failure.kind if isinstance(failure, ReviewSkipped) else type(failure).__name__
        unreviewed = failure is not None and self.restored is None
        status = ("skipped" if isinstance(failure, ReviewSkipped) else "failed") if unreviewed else "reviewed"
        return {
            "status": status,
            "reviewer": self.model,
            "verdicts": [
                {"verdict": result.verdict, "reasons": result.reasons[:REASONS_MAX_CHARS]} for result in loop.results
            ],
            "revised": loop.revised and self.restored is None,
            "reason": reason,
            "cost_usd": round(self.meter.cost_usd, 6) if self.meter is not None else 0.0,
            "duration_ms": sum(result.duration_ms for result in loop.results),
        }


def _facts(state: TurnState, *, subtype: str, stop: str | None, terminal: str | None, cause: str | None) -> dict:
    facts: dict[str, Any] = {
        "terminal_observed": True,
        "result_subtype": subtype,
        "num_turns": state.llm_calls,
        "is_error": subtype != "success",
    }
    if stop:
        facts["stop_reason"] = stop
    if terminal:
        facts["terminal_reason"] = terminal
    if cause:
        facts["local_cause"] = cause
    review = state.review.record() if state.review is not None else None
    if review is not None:
        facts["review"] = review
    return facts


def _outcome(state: TurnState, model: str, **extra: Any) -> TurnOutcome:
    from app.chat.message_parts import parts_to_content

    parts = state.transcript.parts()
    denials, denied_tool = unattended_denials(parts)
    return TurnOutcome(
        answer=parts_to_content(parts),
        parts=parts,
        model=state.model_response or model,
        tokens=dict(state.tokens),
        llm_calls=state.llm_calls,
        llm_duration_ms=state.llm_duration_ms,
        spend_usd=state.spend_usd,
        unattended_denials=denials,
        unattended_denied_tool=denied_tool,
        final_text=state.final_text,
        messages=state.messages,
        tool_calls=state.tool_calls,
        write_attempts=state.write_attempts,
        instructions=state.instructions,
        limits=state.limits,
        duration_ms=int((time.monotonic() - state.started) * 1000),
        review=state.review.record() if state.review is not None else None,
        **extra,
    )


_STOP_REASONS = {"stop": "end_turn", "length": "max_tokens", "content_filter": "refusal", "tool_call": "tool_use"}


async def _run(turn: ToolTurn, state: TurnState, spec: ModelSpec, model: str, instructions: str) -> None:
    remaining = max(1.0, state.deadline - time.monotonic())
    if turn.monitoring_evaluation_id:
        from src.monitoring.toolset import MonitoringToolset

        base_toolset = MonitoringToolset(turn)
    else:
        from app.api.sandbox_foundation import _mcp_internal_base

        base_toolset = AgnesToolset(_mcp_internal_base() + MCP_PATH, turn.session_id)
    toolset = UnattendedGate(base_toolset, state=state)
    from app.chat.run_review import MAX_REVIEWS

    guard = RunGuard(state, spec=spec, model=model)
    review = state.review
    async with opened_model(spec, timeout=remaining) as llm:
        agent: Agent[None, str] = Agent(
            llm,
            instructions=instructions,
            toolsets=[toolset],
            capabilities=[guard],
            retries={"output": MAX_REVIEWS} if review is not None else None,
        )
        if review is not None:
            review.guard = guard
            agent.output_validator(review.validate)
        result = await agent.run(
            turn.prompt,
            model_settings={"max_tokens": MAX_OUTPUT_TOKENS, "cache": True},
            timeout=remaining,
        )
    state.messages = result.all_messages()
    state.final_text = result.output or ""


def _draft_outcome(state: TurnState, model: str) -> TurnOutcome:
    return _outcome(
        state,
        model,
        end_facts=_facts(state, subtype="success", stop="end_turn", terminal="completed", cause=None),
    )


def run_turn(turn: ToolTurn, *, limits: TurnLimits, instructions: str) -> TurnOutcome:
    from src.personal_agent.model_client import runtime_spec

    model = model_for(turn.agent)
    state = TurnState(
        turn=turn, limits=limits, deadline=time.monotonic() + limits.deadline_s, instructions=instructions
    )
    if not model.strip().lower().startswith("claude"):
        return _outcome(
            state,
            model,
            error_kind="model_unavailable",
            error_message=f"{model} is not a Claude model, and an agent on the tools runtime runs Claude models only.",
            end_facts=_facts(state, subtype="error_during_execution", stop=None, terminal=None, cause=None),
        )
    try:
        spec = runtime_spec(model)
    except Exception as exc:
        logger.warning("tool runtime: no model client for %s", model, exc_info=True)
        return _outcome(
            state,
            model,
            error_kind="model_unavailable",
            error_message=f"The model {model} cannot be reached from this instance: {exc}",
            end_facts=_facts(state, subtype="error_during_execution", stop=None, terminal=None, cause=None),
        )
    from app.chat.tool_runtime import reviews_run

    if reviews_run(turn.agent, background=turn.background):
        state.review = TurnReview(state, instructions)
    try:
        run_coroutine(lambda: _run(turn, state, spec, model, instructions))
    except TurnStopped as stopped:
        if state.review is not None and stopped.kind in DRAFT_STOPS and state.review.restore(stopped.kind):
            return _draft_outcome(state, model)
        outcome = _outcome(
            state,
            model,
            end_facts=_facts(
                state,
                subtype=stopped.result_subtype,
                stop=None,
                terminal=stopped.terminal_reason,
                cause=stopped.local_cause,
            ),
        )
        if not (stopped.keeps_answer and outcome.answer):
            outcome.error_kind, outcome.error_message = stopped.kind, stopped.message
        return outcome
    except Exception as exc:
        error = as_llm_error(exc, model)
        if error is None:
            logger.warning("tool runtime: the run of agent %s failed", turn.agent.get("id"), exc_info=True)
        kind = "model_error" if error is not None else "turn_crashed"
        if state.review is not None and error is not None and state.review.restore(kind):
            return _draft_outcome(state, model)
        return _outcome(
            state,
            model,
            error_kind=kind,
            error_message=str(error or exc) or kind,
            end_facts=_facts(
                state,
                subtype="error_during_execution",
                stop=None,
                terminal=None,
                cause=None if error is not None else "turn_crashed",
            ),
        )
    stop_reason = _STOP_REASONS.get(state.stop_reason or "", state.stop_reason)
    return _outcome(
        state,
        model,
        end_facts=_facts(state, subtype="success", stop=stop_reason, terminal="completed", cause=None),
    )
