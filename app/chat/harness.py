from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    import asyncio

    from app.chat.runner import ApprovalGate, QuestionGate, TurnStopSignal

#: Harness ids an operator may configure. Order is cosmetic; membership
#: is the contract.
APPROVED_HARNESSES: tuple[str, ...] = ("claude-code", "openai-agents")

DEFAULT_HARNESS = "claude-code"

#: Env var the manager sets at spawn to select the runner-side loop.
HARNESS_ENV = "AGNES_HARNESS"


@runtime_checkable
class AgentHarnessLoop(Protocol):
    """One full runner session: consume inbound frames, emit outbound."""

    async def __call__(
        self,
        queue: asyncio.Queue[dict],
        workdir: Path,
        *,
        tool_calls_per_turn: int = 50,
        gate: ApprovalGate | None = None,
        question_gate: QuestionGate | None = None,
        stop_signal: TurnStopSignal | None = None,
    ) -> None: ...
