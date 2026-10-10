from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from app.auth.system_users import MEMORY_CHECK_RUNNER_USER_EMAIL
from app.chat.headless import run_one_shot

logger = logging.getLogger(__name__)

EXECUTOR_ERRORS = ("budget_exhausted", "concurrency_cap", "turn_failed", "timeout")
DAILY_BUDGET = "daily_budget"
WAIT_MARGIN_S = 60
CLOSE_TIMEOUT_S = 60


@dataclass(frozen=True)
class TurnOutcome:
    session_id: str | None
    answer: str
    messages: list[dict]
    timed_out: bool
    error: str | None
    cost_usd: float


class TurnExecutor(Protocol):
    def run(self, *, question: str, on_session_created: Callable[[str], None], timeout_s: int) -> TurnOutcome: ...

    def chat_cap_reached(self) -> bool: ...


def _as_dict(message: Any) -> dict:
    if isinstance(message, dict):
        return message
    if dataclasses.is_dataclass(message) and not isinstance(message, type):
        return dataclasses.asdict(message)
    return dict(vars(message))


def _error_code(exc: BaseException) -> str:
    from app.chat.manager import ConcurrencyCapHit

    if isinstance(exc, ConcurrencyCapHit):
        return "concurrency_cap"
    if DAILY_BUDGET in str(exc):
        return "budget_exhausted"
    return "turn_failed"


def _session_cost(chat_id: str) -> float:
    from src.repositories import llm_calls_repo

    try:
        return float(llm_calls_repo().session_cost_usd(chat_id))
    except Exception:
        logger.exception("memory check: reading the cost of session %s failed", chat_id)
        return 0.0


class ChatTurnExecutor:
    def __init__(self, manager: Any, loop: asyncio.AbstractEventLoop) -> None:
        self._manager = manager
        self._loop = loop

    async def _close(self, chat_id: str) -> None:
        try:
            await self._manager.kill(chat_id, reason="memory_check_done", revoke_preview_tokens=False)
        except Exception:
            logger.exception("memory check: closing session %s failed", chat_id)
        try:
            self._manager.archive_abandoned_session(chat_id)
        except Exception:
            logger.exception("memory check: archiving session %s failed", chat_id)

    async def _run(self, question: str, hook: Callable[[str], None], timeout_s: int, created: list[str]) -> TurnOutcome:
        def remember(chat_id: str) -> None:
            created.append(chat_id)
            hook(chat_id)

        result: dict = {}
        error: str | None = None
        messages: list[dict] = []
        try:
            try:
                result = await run_one_shot(
                    self._manager,
                    user_email=MEMORY_CHECK_RUNNER_USER_EMAIL,
                    agent_id=None,
                    prompt=question,
                    timeout_s=timeout_s,
                    memory_off=True,
                    on_session_created=remember,
                )
            except Exception as exc:  # noqa: BLE001
                error = _error_code(exc)
            if created:
                try:
                    messages = [_as_dict(m) for m in self._manager._repo.list_messages(created[0])]
                except Exception:
                    logger.exception("memory check: reading session %s failed", created[0])
                    error = error or "turn_failed"
        finally:
            if created:
                await asyncio.shield(self._close(created[0]))
        timed_out = bool(result.get("timed_out"))
        if error is None and result.get("error"):
            error = "budget_exhausted" if DAILY_BUDGET in str(result.get("error")) else "turn_failed"
        if error is None and timed_out:
            error = "timeout"
        return TurnOutcome(
            session_id=created[0] if created else None,
            answer=str(result.get("answer") or ""),
            messages=messages,
            timed_out=timed_out,
            error=error,
            cost_usd=_session_cost(created[0]) if created else 0.0,
        )

    def chat_cap_reached(self) -> bool:
        from app.chat.manager import daily_spend_usd

        cap = float(self._manager.config.daily_anthropic_spend_usd)
        if cap <= 0:
            return False
        return daily_spend_usd(self._manager._repo, MEMORY_CHECK_RUNNER_USER_EMAIL) >= cap

    def run(self, *, question: str, on_session_created: Callable[[str], None], timeout_s: int) -> TurnOutcome:
        created: list[str] = []
        future = asyncio.run_coroutine_threadsafe(
            self._run(question, on_session_created, timeout_s, created), self._loop
        )
        try:
            return future.result(timeout=timeout_s + WAIT_MARGIN_S)
        except Exception as exc:  # noqa: BLE001
            future.cancel()
            if created:
                closing = asyncio.run_coroutine_threadsafe(self._close(created[0]), self._loop)
                try:
                    closing.result(timeout=CLOSE_TIMEOUT_S)
                except Exception:
                    logger.exception("memory check: closing session %s after a timed-out wait failed", created[0])
            timed_out = isinstance(exc, TimeoutError)
            return TurnOutcome(
                session_id=created[0] if created else None,
                answer="",
                messages=[],
                timed_out=timed_out,
                error="timeout" if timed_out else _error_code(exc),
                cost_usd=0.0,
            )
