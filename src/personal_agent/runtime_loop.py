from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from copy import copy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic_ai import (
    Agent,
    FunctionToolset,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelRequestContext,
    ModelRequestPart,
    ModelResponse,
    RunContext,
    Tool,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.capabilities import AbstractCapability, WrapModelRequestHandler

from connectors.llm.runtime import ModelSpec, ledger_usage, opened_model, run_coroutine
from src.personal_agent import prompt as wake_prompt
from src.personal_agent import spend
from src.personal_agent.batches import BUDGET_RETRY, Deferral, RunSummary, live_reason
from src.personal_agent.settings import setting
from src.personal_agent.wake import FIT_ROUNDS, _as_json, _Context, _dispatch, _Stop, shrunk

log = logging.getLogger(__name__)

MODEL_ERROR_RETRY = timedelta(minutes=10)


class WakeHalt(Exception):
    def __init__(self, stop: _Stop) -> None:
        super().__init__("personal agent wake halted")
        self.stop = stop


def _model_error(summary: RunSummary) -> _Stop:
    summary.error = "model_error"
    return _Stop(Deferral("model_error", datetime.now(UTC) + MODEL_ERROR_RETRY))


def _settled(usage: dict[str, int]) -> dict[str, int]:
    return {
        "input_tokens": usage["input_tokens"],
        "output_tokens": usage["output_tokens"],
        "cache_read_input_tokens": usage["cache_read_tokens"],
        "cache_creation_input_tokens": usage["cache_creation_tokens"],
    }


async def _input_bound(request_context: ModelRequestContext, system: str) -> int:
    try:
        counted = await request_context.model.count_tokens(
            request_context.messages, request_context.model_settings, request_context.model_request_parameters
        )
        tokens = int(counted.input_tokens or 0)
        if tokens > 0:
            return tokens
    except NotImplementedError:
        log.debug("personal agent: the model cannot count tokens, bounding by characters")
    except Exception:
        log.warning("personal agent: token count unavailable, bounding by characters", exc_info=True)
    messages = ModelMessagesTypeAdapter.dump_json(request_context.messages)
    return len(system) + len(messages) + len(json.dumps(wake_prompt.TOOLS))


def _returns_tools(message: ModelMessage) -> bool:
    return isinstance(message, ModelRequest) and any(isinstance(part, ToolReturnPart) for part in message.parts)


def _shrunk_part(part: ModelRequestPart, rounds: int) -> ModelRequestPart:
    if not isinstance(part, ToolReturnPart) or not isinstance(part.content, str):
        return part
    cut = copy(part)
    cut.content = shrunk(part.content, rounds)
    return cut


def _shrunk_request(message: ModelRequest, rounds: int) -> ModelRequest:
    return replace(message, parts=[_shrunk_part(part, rounds) for part in message.parts])


class WakeGuard(AbstractCapability[None]):
    def __init__(
        self,
        ctx: _Context,
        *,
        agent_id: str,
        model: str,
        spec: ModelSpec,
        system: str,
        summary: RunSummary,
        deadline: float,
    ) -> None:
        super().__init__()
        self.ctx = ctx
        self.agent_id = agent_id
        self.model = model
        self.spec = spec
        self.system = system
        self.summary = summary
        self.deadline = deadline
        self.max_calls = int(setting("max_model_calls"))
        self.max_tools = int(setting("max_tool_calls"))
        self.max_in = int(setting("max_input_tokens"))
        self.max_out = int(setting("max_output_tokens"))
        self.last_tools: list[str] = []

    def _check_before_call(self) -> None:
        from src.repositories import personal_agent_batches_repo

        if self.summary.model_calls >= self.max_calls:
            only_intents = bool(self.last_tools) and all(
                name in wake_prompt.INTENT_TOOL_NAMES for name in self.last_tools
            )
            raise WakeHalt(_Stop(None, complete=only_intents and self.ctx.tool_calls < self.max_tools))
        reason = live_reason(self.ctx.user_id)
        if reason is not None:
            raise WakeHalt(_Stop(Deferral(reason)))
        if self.ctx.stop is not None:
            raise WakeHalt(_Stop(self.ctx.stop))
        if not personal_agent_batches_repo().still_holds(self.ctx.batch_id, self.ctx.token):
            raise WakeHalt(_Stop(Deferral("claim_lost")))
        if self.deadline - time.monotonic() <= 1:
            raise WakeHalt(_Stop(None))

    async def wrap_model_request(
        self,
        ctx: RunContext[None],
        *,
        request_context: ModelRequestContext,
        handler: WrapModelRequestHandler,
    ) -> ModelResponse:
        from src.observability import llm_context, trace_generation

        self._check_before_call()
        bound = await _input_bound(request_context, self.system)
        latest = request_context.messages[-1] if request_context.messages else None
        rounds = 0
        while (
            bound > self.max_in and isinstance(latest, ModelRequest) and _returns_tools(latest) and rounds < FIT_ROUNDS
        ):
            rounds += 1
            request_context.messages[-1] = _shrunk_request(latest, rounds)
            bound = await _input_bound(request_context, self.system)
        if bound > self.max_in:
            raise WakeHalt(_Stop(None))
        attempt = spend.reserve(self.ctx.user_id, self.ctx.batch_id, self.model, bound, self.max_out)
        if attempt is None:
            moment = datetime.now(UTC)
            spend.notify_exhausted(self.ctx.user_id, moment)
            raise WakeHalt(_Stop(Deferral("budget", moment + BUDGET_RETRY)))
        try:
            with (
                llm_context(
                    workload="personal_agent",
                    agent_id=self.agent_id,
                    user_id=self.ctx.user_id,
                    subject_id=self.ctx.batch_id,
                ),
                trace_generation(
                    provider=self.spec.trace_provider,
                    model=self.spec.wire_model,
                    purpose="personal_agent_wake",
                    external_rates=True,
                ) as cap,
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
        except Exception:
            log.warning("personal agent: model call failed", exc_info=True)
            spend.mark_unknown(attempt)
            raise WakeHalt(_model_error(self.summary)) from None
        settled = _settled(usage)
        spend.settle(attempt, settled)
        self.summary.model_calls += 1
        self.summary.tokens_input += usage["input_tokens"]
        self.summary.tokens_output += usage["output_tokens"]
        self.summary.tokens_cache_read += usage["cache_read_tokens"]
        self.summary.tokens_cache_creation += usage["cache_creation_tokens"]
        self.summary.cost_usd += float(spend.actual_usd(self.model, settled))
        self.last_tools = [part.tool_name for part in response.parts if isinstance(part, ToolCallPart)]
        return response


def _tool(ctx: _Context, guard: WakeGuard, name: str) -> Callable[..., str]:
    def call(**arguments: Any) -> str:
        if ctx.tool_calls >= guard.max_tools:
            return _as_json({"error": "tool_budget_exhausted"})
        ctx.tool_calls += 1
        guard.summary.tool_calls += 1
        return _dispatch(ctx, name, arguments)

    return call


def _toolset(ctx: _Context, guard: WakeGuard) -> FunctionToolset[None]:
    tools = [
        Tool.from_schema(
            _tool(ctx, guard, spec["name"]),
            name=spec["name"],
            description=spec.get("description"),
            json_schema=spec["input_schema"],
            sequential=True,
        )
        for spec in wake_prompt.TOOLS
    ]
    return FunctionToolset(tools, sequential=True)


async def _run(guard: WakeGuard, ctx: _Context, first_message: str) -> None:
    remaining = max(1.0, guard.deadline - time.monotonic())
    async with opened_model(guard.spec, timeout=remaining) as model:
        wake_agent: Agent[None, str] = Agent(
            model,
            instructions=guard.system,
            toolsets=[_toolset(ctx, guard)],
            capabilities=[guard],
        )
        await wake_agent.run(first_message, model_settings={"max_tokens": guard.max_out}, timeout=remaining)


def run_wake_loop(
    ctx: _Context,
    *,
    agent: dict[str, Any],
    model: str,
    system: str,
    first_message: str,
    summary: RunSummary,
    deadline: float,
) -> _Stop:
    from src.personal_agent.model_client import runtime_spec

    try:
        spec = runtime_spec(model)
    except Exception:
        log.warning("personal agent: model client unavailable", exc_info=True)
        return _model_error(summary)
    guard = WakeGuard(
        ctx,
        agent_id=str(agent.get("id") or ""),
        model=model,
        spec=spec,
        system=system,
        summary=summary,
        deadline=deadline,
    )
    try:
        run_coroutine(lambda: _run(guard, ctx, first_message))
    except WakeHalt as halt:
        return halt.stop
    except Exception:
        log.warning("personal agent: the wake run failed", exc_info=True)
        return _model_error(summary)
    return _Stop(None, complete=True)
