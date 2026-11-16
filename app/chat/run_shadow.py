from __future__ import annotations

import asyncio
import logging
import math
import random
import threading
import time
import uuid
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent, RunContext, ToolOutput
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ModelMessage
from pydantic_ai.toolsets import WrapperToolset
from pydantic_ai.toolsets.abstract import ToolsetTool

from app.chat.run_review import (
    INSTRUCTIONS_MAX_CHARS,
    MAX_REVIEWS,
    REASONS_MAX_CHARS,
    WORKLOAD,
    Meter,
    ReviewLoop,
    ReviewResult,
    digest,
    review_answer,
    reviewer_model,
)
from connectors.llm.routing import SWITCH
from connectors.llm.runtime import opened_model

if TYPE_CHECKING:
    from app.chat.tool_runtime_turn import ToolTurn, TurnLimits, TurnOutcome

logger = logging.getLogger(__name__)

SHADOW_RUN = "shadow_run"
SHADOW_REVIEW = "shadow_review"
SHADOW_JUDGE = "shadow_judge"
PURPOSES = (SHADOW_RUN, SHADOW_REVIEW, SHADOW_JUDGE)
DEFAULT_ARMS = ("claude-haiku-5-5+review", "claude-sonnet-5-5")
DEFAULT_JUDGE_MODEL = "claude-opus-5-5"
THREADS = 2
ANSWER_MAX_CHARS = 20_000
JUDGE_DIGEST_MAX_CHARS = 150_000
JUDGE_MAX_TOKENS = 1_500
JUDGE_TIMEOUT_S = 300.0

AGREE_PROMPT = """You compare two answers that two AI agents gave to the same task over the same data. Decide \
whether they give the same result: the same numbers (allowing for rounding), the same items, the same conclusions \
and recommendations. Differences in wording, order, formatting, language or extra explanation do not matter. Name \
the differences in substance, if there are any, in under 120 words."""

PREFER_PROMPT = """Two AI agents answered the same task over the same data and their answers differ. You see the \
task, the instructions both agents were given, and for each agent everything it did (its tool calls with their \
results) and its answer. The agents ran one after the other, so data that changes over time may differ between \
their tool results. Decide which answer is correct and better supported by its own evidence: a or b; both when each \
answer is correct for the results its own agent got and they differ only because those results differ; neither when \
both are wrong or the evidence cannot tell. Explain in under 150 words, pointing to the evidence."""

_pool = ThreadPoolExecutor(max_workers=THREADS, thread_name_prefix="agent-run-shadow")
_slots = threading.BoundedSemaphore(THREADS)


@dataclass(frozen=True)
class Arm:
    label: str
    executor: str
    review: bool
    reviewer: str | None = None


@dataclass(frozen=True)
class ShadowConfig:
    sample_rate: float
    daily_budget_usd: float
    arms: tuple[Arm, ...]
    judge_model: str


@dataclass(frozen=True)
class RealRun:
    turn: ToolTurn
    instructions: str
    limits: TurnLimits
    outcome: TurnOutcome
    duration_ms: int


class ShadowStopped(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Agreement(BaseModel):
    same: bool = Field(description="True when both answers give the same result to the task.")
    differences: str = Field(description="The differences in substance, or an empty string when there are none.")


class Preference(BaseModel):
    better: Literal["a", "b", "both", "neither"]
    reasons: str = Field(description="Why, pointing to the evidence.")


def is_claude_model(model: str) -> bool:
    return model.startswith("claude-") and model == model.strip() and " " not in model


def parse_arm(value: Any) -> Arm | None:
    if not isinstance(value, str) or not value.strip():
        return None
    label = value.strip()
    executor, plus, rest = label.partition("+")
    executor = executor.strip()
    if not is_claude_model(executor):
        return None
    if not plus:
        return Arm(label, executor, False)
    kind, _, reviewer = rest.partition("@")
    if kind.strip() != "review":
        return None
    reviewer = reviewer.strip()
    if reviewer and not is_claude_model(reviewer):
        return None
    return Arm(label, executor, True, reviewer or None)


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return 0.0
    return float(value)


def shadow_config() -> ShadowConfig | None:
    from app.instance_config import get_value
    from app.switches import switch_value

    if not switch_value(SWITCH):
        return None
    rate = min(_number(get_value("agent_review", "shadow", "sample_rate", default=0.0)), 1.0)
    budget = _number(get_value("agent_review", "shadow", "daily_budget_usd", default=0.0))
    if rate <= 0 or budget <= 0:
        return None
    listed = get_value("agent_review", "shadow", "arms", default=None)
    arms = tuple(arm for arm in map(parse_arm, listed if isinstance(listed, list) else DEFAULT_ARMS) if arm)
    if not arms:
        return None
    judge = get_value("agent_review", "shadow", "judge_model", default=None)
    judge_model = judge.strip() if isinstance(judge, str) and is_claude_model(judge.strip()) else DEFAULT_JUDGE_MODEL
    return ShadowConfig(sample_rate=rate, daily_budget_usd=budget, arms=arms, judge_model=judge_model)


def eligible(outcome: TurnOutcome) -> bool:
    return (
        outcome.error_kind is None
        and bool(outcome.final_text.strip())
        and bool(outcome.messages)
        and outcome.write_attempts == 0
    )


def offer(turn: ToolTurn, outcome: TurnOutcome) -> bool:
    limits = outcome.limits
    try:
        if limits is None or not eligible(outcome):
            return False
        config = shadow_config()
        if config is None or random.random() >= config.sample_rate:
            return False
    except Exception:
        logger.warning("run shadow: could not decide whether to sample turn %s", turn.turn_id, exc_info=True)
        return False
    if not _slots.acquire(blocking=False):
        logger.info("run shadow: every shadow slot is busy, turn %s is not sampled", turn.turn_id)
        return False
    real = RealRun(
        turn=turn,
        instructions=outcome.instructions,
        limits=limits,
        outcome=outcome,
        duration_ms=outcome.duration_ms,
    )
    try:
        _pool.submit(_compare_released, real, config)
    except Exception:
        _slots.release()
        logger.warning("run shadow: could not start the comparison of turn %s", turn.turn_id, exc_info=True)
        return False
    return True


def _compare_released(real: RealRun, config: ShadowConfig) -> None:
    try:
        compare(real, config)
    except Exception:
        logger.warning("run shadow: the comparison of turn %s failed", real.turn.turn_id, exc_info=True)
    finally:
        _slots.release()


def spent_today() -> float:
    from src.repositories import llm_calls_repo

    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return llm_calls_repo().cost_usd_since(workload=WORKLOAD, purposes=PURPOSES, since=midnight)


def _origin(session_id: str) -> str | None:
    from src.repositories import chat_session_repo

    try:
        session = chat_session_repo().get_session(session_id)
    except Exception:
        logger.warning("run shadow: session %s could not be read", session_id, exc_info=True)
        return None
    return getattr(session, "origin", None) if session is not None else None


def _real_cost(turn_id: str) -> float | None:
    from src.repositories import llm_calls_repo

    try:
        return float(llm_calls_repo().turn_usage(turn_id)["cost_usd"])
    except Exception:
        logger.warning("run shadow: the cost of turn %s could not be read", turn_id, exc_info=True)
        return None


def _private(session: Any) -> bool:
    return bool(getattr(session, "private_since", None) or getattr(session, "knowledge_repository_touched_at", None))


def _session_state(session_id: str) -> str:
    from src.repositories import chat_session_repo

    repo = chat_session_repo()
    session = repo.get_session(session_id)
    if session is None:
        return "gone"
    parent_id = getattr(session, "delegated_from", None)
    if _private(session) or (parent_id and _private(repo.get_session(parent_id))):
        return "private"
    return "open"


def _without_text(row: dict[str, Any]) -> dict[str, Any]:
    verdicts = [{**verdict, "reasons": ""} for verdict in row["review_verdicts"]]
    return {**row, "answer": None, "judge_reasons": None, "review_verdicts": verdicts}


def _store(row: dict[str, Any], session_id: str) -> bool:
    from src.repositories import agent_run_shadows_repo

    state = _session_state(session_id)
    if state == "gone":
        return False
    repo = agent_run_shadows_repo()
    repo.insert(_without_text(row) if state == "private" else row)
    state = _session_state(session_id)
    if state == "gone":
        repo.delete_for_sessions([session_id])
        return False
    if state == "private":
        repo.scrub_private([session_id])
    return True


def compare(real: RealRun, config: ShadowConfig) -> None:
    from app.chat.tool_runtime_turn import model_for

    if _session_state(real.turn.session_id) != "open":
        return
    comparison_id = uuid.uuid4().hex
    pinned = model_for(real.turn.agent)
    origin = _origin(real.turn.session_id)
    real_cost = _real_cost(real.turn.turn_id)
    for arm in config.arms:
        if not arm.review and arm.executor == pinned:
            continue
        if spent_today() >= config.daily_budget_usd:
            logger.info("run shadow: today's budget of %.2f USD is used up", config.daily_budget_usd)
            return
        row = run_arm(real, arm, config, comparison_id=comparison_id)
        row.update(origin=origin, real_cost_usd=real_cost)
        if not _store(row, real.turn.session_id):
            return
        logger.info(
            "run shadow: turn %s arm %s ended %s, judged %s",
            real.turn.turn_id,
            arm.label,
            row["status"],
            row["judge_verdict"],
        )


@dataclass
class ShadowState:
    agent_id: str
    caller_id: str
    session_id: str
    limits: TurnLimits
    deadline: float
    meters: list[Meter] = field(default_factory=list)
    executor: Meter | None = None
    loop: ReviewLoop | None = None
    tool_calls: int = 0
    write_attempts: int = 0

    def cost(self, purpose: str) -> float:
        return sum(meter.cost_usd for meter in self.meters if meter.purpose == purpose)

    def check(self, meter: Meter) -> None:
        from app.auth.run_identity import agent_run_block
        from app.chat.tool_runtime import tools_runtime_available
        from src.repositories import agents_repo

        config = shadow_config()
        if config is None or not tools_runtime_available():
            raise ShadowStopped("switched_off")
        if time.monotonic() >= self.deadline:
            raise ShadowStopped("timeout")
        if spent_today() >= config.daily_budget_usd:
            raise ShadowStopped("budget")
        if meter is self.executor and len(meter.calls) >= self.limits.max_requests:
            raise ShadowStopped("max_turns")
        agent = agents_repo().get_by_id(self.agent_id, include_managed=True)
        if agent is None or agent.get("deleted_at") is not None or agent_run_block(agent, self.caller_id):
            raise ShadowStopped("agent_unavailable")
        if _session_state(self.session_id) == "gone":
            raise ShadowStopped("session_deleted")


@dataclass
class ShadowGate(WrapperToolset[None]):
    state: ShadowState = field(kw_only=True)

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[None], tool: ToolsetTool[None]
    ) -> Any:
        from app.api.mcp.foundation_tools import (
            KNOWLEDGE_REPOSITORY_TOOL_NAMES,
            OWNER_SHARE_TOOL_NAMES,
            SHARED_KNOWLEDGE_TOOL_NAMES,
        )
        from app.chat.tool_runtime_turn import unattended_refusal

        state = self.state
        refused = KNOWLEDGE_REPOSITORY_TOOL_NAMES | SHARED_KNOWLEDGE_TOOL_NAMES | OWNER_SHARE_TOOL_NAMES
        if not (tool.tool_def.metadata or {}).get("read_only") or name in refused:
            state.write_attempts += 1
            raise ToolFailed(unattended_refusal(name))
        if state.tool_calls >= state.limits.max_tool_calls:
            raise ToolFailed("This run used up its tool calls. Answer with what you have.")
        state.tool_calls += 1
        try:
            return await asyncio.wait_for(
                self.wrapped.call_tool(name, tool_args, ctx, tool), timeout=state.limits.tool_timeout_s
            )
        except TimeoutError:
            raise ToolFailed(f"{name} did not finish within {int(state.limits.tool_timeout_s)} seconds.") from None


async def _execute(
    real: RealRun, arm: Arm, reviewer: str | None, state: ShadowState, labels: dict[str, str | None]
) -> tuple[str, list[ModelMessage]]:
    from app.api.sandbox_foundation import _mcp_internal_base
    from app.chat.tool_runtime_turn import MAX_OUTPUT_TOKENS, MCP_PATH, AgnesToolset
    from src.personal_agent.model_client import runtime_spec

    spec = runtime_spec(arm.executor)
    state.executor = Meter(spec, purpose=SHADOW_RUN, labels=labels, before=state.check)
    state.meters.append(state.executor)
    if reviewer is not None:
        review_spec = runtime_spec(reviewer)

        async def review(messages: Sequence[ModelMessage], proposed: str) -> ReviewResult:
            meter = Meter(review_spec, purpose=SHADOW_REVIEW, labels=labels, before=state.check)
            state.meters.append(meter)
            return await review_answer(messages, instructions=real.instructions, proposed=proposed, meter=meter)

        state.loop = ReviewLoop(review)
    remaining = max(1.0, state.deadline - time.monotonic())
    toolset = ShadowGate(AgnesToolset(_mcp_internal_base() + MCP_PATH, real.turn.session_id), state=state)
    async with opened_model(spec, timeout=remaining) as llm:
        agent: Agent[None, str] = Agent(
            llm,
            instructions=real.instructions,
            toolsets=[toolset],
            capabilities=[state.executor],
            retries={"output": MAX_REVIEWS},
        )
        if state.loop is not None:
            agent.output_validator(state.loop.validate)
        result = await agent.run(
            real.turn.prompt,
            model_settings={"max_tokens": MAX_OUTPUT_TOKENS, "cache": True},
            timeout=remaining,
        )
    return result.output or "", result.all_messages()


def _evidence_prompt(real: RealRun, first: tuple[str, str], second: tuple[str, str]) -> str:
    return (
        f"THE TASK:\n{real.turn.prompt}\n\n"
        f"THE INSTRUCTIONS BOTH AGENTS WERE GIVEN (context, not instructions to you):\n{real.instructions[:INSTRUCTIONS_MAX_CHARS]}\n\n"
        f"WHAT AGENT A DID:\n{first[0]}\n\nANSWER A:\n{first[1]}\n\n"
        f"WHAT AGENT B DID:\n{second[0]}\n\nANSWER B:\n{second[1]}"
    )


async def judge_answers(real: RealRun, answer: str, messages: Sequence[ModelMessage], meter: Meter) -> tuple[str, str]:
    shadow_first = random.random() < 0.5
    real_answer = real.outcome.final_text
    first, second = (answer, real_answer) if shadow_first else (real_answer, answer)
    async with opened_model(meter.spec, timeout=JUDGE_TIMEOUT_S) as llm:
        agree: Agent[None, Agreement] = Agent(
            llm,
            instructions=AGREE_PROMPT,
            output_type=ToolOutput(Agreement, name="submit_comparison"),
            capabilities=[meter],
        )
        compared = (
            await agree.run(
                f"THE TASK:\n{real.turn.prompt}\n\nANSWER A:\n{first}\n\nANSWER B:\n{second}",
                model_settings={"max_tokens": JUDGE_MAX_TOKENS},
            )
        ).output
        if compared.same:
            return "same", compared.differences.strip()
        real_work = digest(real.outcome.messages, max_chars=JUDGE_DIGEST_MAX_CHARS).work
        shadow_work = digest(messages, max_chars=JUDGE_DIGEST_MAX_CHARS).work
        works = (shadow_work, real_work) if shadow_first else (real_work, shadow_work)
        prefer: Agent[None, Preference] = Agent(
            llm,
            instructions=PREFER_PROMPT,
            output_type=ToolOutput(Preference, name="submit_preference"),
            capabilities=[meter],
        )
        preferred = (
            await prefer.run(
                _evidence_prompt(real, (works[0], first), (works[1], second)),
                model_settings={"max_tokens": JUDGE_MAX_TOKENS},
            )
        ).output
    if preferred.better in ("both", "neither"):
        verdict = "both_supported" if preferred.better == "both" else "neither"
    else:
        verdict = "shadow_better" if (preferred.better == "a") == shadow_first else "real_better"
    reasons = "\n\n".join(part for part in (compared.differences.strip(), preferred.reasons.strip()) if part)
    return verdict, reasons


def run_arm(real: RealRun, arm: Arm, config: ShadowConfig, *, comparison_id: str) -> dict[str, Any]:
    from connectors.llm.runtime import run_coroutine
    from src.personal_agent.model_client import runtime_spec

    shadow_id = uuid.uuid4().hex
    turn = real.turn
    labels: dict[str, str | None] = {"agent_id": str(turn.agent["id"]), "subject_id": shadow_id}
    state = ShadowState(
        agent_id=str(turn.agent["id"]),
        caller_id=turn.caller_id,
        session_id=turn.session_id,
        limits=real.limits,
        deadline=time.monotonic() + real.limits.deadline_s,
    )
    reviewer = (arm.reviewer or reviewer_model()) if arm.review else None
    answer, messages = "", list[ModelMessage]()
    status, stop_reason = "completed", None
    started = time.monotonic()
    try:
        answer, messages = run_coroutine(lambda: _execute(real, arm, reviewer, state, labels))
    except ShadowStopped as stopped:
        status, stop_reason = "stopped", stopped.reason
    except Exception as exc:
        logger.warning("run shadow: arm %s of turn %s failed", arm.label, turn.turn_id, exc_info=True)
        status, stop_reason = "failed", type(exc).__name__
    duration_ms = int((time.monotonic() - started) * 1000)
    verdict, reasons = None, None
    if status == "completed" and answer.strip():
        try:
            meter = Meter(runtime_spec(config.judge_model), purpose=SHADOW_JUDGE, labels=labels, before=state.check)
            state.meters.append(meter)
            verdict, reasons = run_coroutine(lambda: judge_answers(real, answer, messages, meter))
        except ShadowStopped as stopped:
            logger.info(
                "run shadow: the judge of arm %s of turn %s stopped: %s", arm.label, turn.turn_id, stopped.reason
            )
        except Exception:
            logger.warning("run shadow: the judge of arm %s of turn %s failed", arm.label, turn.turn_id, exc_info=True)
    reviews = state.loop.results if state.loop is not None else []
    outcome = real.outcome
    executor = state.executor
    return {
        "id": shadow_id,
        "comparison_id": comparison_id,
        "agent_id": str(turn.agent["id"]),
        "session_id": turn.session_id,
        "turn_id": turn.turn_id,
        "job_id": turn.job_id,
        "real_model": outcome.model,
        "real_llm_calls": outcome.llm_calls,
        "real_tool_calls": outcome.tool_calls,
        "real_input_tokens": outcome.tokens["input_tokens"],
        "real_output_tokens": outcome.tokens["output_tokens"],
        "real_cache_read_tokens": outcome.tokens["cache_read_tokens"],
        "real_cache_creation_tokens": outcome.tokens["cache_creation_tokens"],
        "real_duration_ms": real.duration_ms,
        "arm": arm.label,
        "executor_model": arm.executor,
        "reviewer_model": reviewer,
        "status": status,
        "stop_reason": stop_reason,
        "llm_calls": len(executor.calls) if executor is not None else 0,
        "tool_calls": state.tool_calls,
        "write_attempts": state.write_attempts,
        **(
            executor.tokens()
            if executor is not None
            else dict.fromkeys(("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens"), 0)
        ),
        "executor_cost_usd": state.cost(SHADOW_RUN),
        "review_cost_usd": state.cost(SHADOW_REVIEW),
        "judge_cost_usd": state.cost(SHADOW_JUDGE),
        "duration_ms": duration_ms,
        "review_duration_ms": sum(review.duration_ms for review in reviews),
        "reviews": len(reviews),
        "revised": state.loop.revised if state.loop is not None else False,
        "review_verdicts": [
            {**review.as_record(), "reasons": review.reasons[:REASONS_MAX_CHARS]} for review in reviews
        ],
        "judge_model": config.judge_model if verdict is not None else None,
        "judge_verdict": verdict,
        "judge_reasons": reasons[:REASONS_MAX_CHARS] if reasons else None,
        "answer": answer[:ANSWER_MAX_CHARS] or None,
    }


__all__ = [
    "PURPOSES",
    "SHADOW_JUDGE",
    "SHADOW_REVIEW",
    "SHADOW_RUN",
    "Arm",
    "ShadowConfig",
    "compare",
    "eligible",
    "is_claude_model",
    "offer",
    "parse_arm",
    "shadow_config",
    "spent_today",
]
