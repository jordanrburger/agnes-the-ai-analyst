from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from app.auth.scoring_identity import ScoringAuthorityLost, ScoringBinding
from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL
from app.chat.check_executor import _as_dict, _error_code, _result_error_code
from app.chat.headless import _finish_scoring_attempt, run_one_shot
from src.brain_score.runner import CANCELLED_ERROR, AttemptOutcome, session_cost_usd
from src.observability import llm_context

logger = logging.getLogger(__name__)

LOG_LABEL = "brain score"
UNSUPPORTED_RUNTIME = "unsupported_runtime"
RUNTIME_REFUSAL = "scoring_requires_sandbox"
WAIT_MARGIN_S = 60
CLOSE_TIMEOUT_S = 60


def _exception_message(exc: BaseException) -> str:
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def _result_message(error: object) -> str | None:
    if not isinstance(error, dict):
        return str(error) if error else None
    kind = str(error.get("kind") or "").strip()
    text = str(error.get("message") or "").strip()
    if kind and text and not text.startswith(kind):
        return f"{kind}: {text}"
    return text or kind or None


class ScoringExecutor:
    def __init__(self, manager: Any, loop: asyncio.AbstractEventLoop, *, poll_s: float = 5.0) -> None:
        self._manager = manager
        self._loop = loop
        self._poll_s = poll_s

    async def _answer(
        self,
        binding: ScoringBinding,
        agent_id: str,
        question: str,
        timeout_s: int,
        job_id: str,
        hook: Callable[[str], None],
        created: list[str],
    ) -> AttemptOutcome:
        def remember(chat_id: str) -> None:
            created.append(chat_id)
            hook(chat_id)

        result: dict = {}
        error: str | None = None
        message: str | None = None
        try:
            with llm_context(workload="brain_score", purpose="answer", job_id=job_id or None):
                result = await run_one_shot(
                    self._manager,
                    user_email=BRAIN_SCORE_RUNNER_USER_EMAIL,
                    agent_id=agent_id,
                    prompt=question,
                    timeout_s=timeout_s,
                    memory_off=True,
                    on_session_created=remember,
                    scoring=binding,
                )
        except ScoringAuthorityLost:
            raise
        except Exception as exc:  # noqa: BLE001
            refused = isinstance(exc, ValueError) and str(exc) == RUNTIME_REFUSAL
            error = UNSUPPORTED_RUNTIME if refused else _error_code(exc, LOG_LABEL)
            message = _exception_message(exc)
        messages: list[dict] = []
        if created:
            try:
                messages = [_as_dict(m) for m in await asyncio.to_thread(self._manager._repo.list_messages, created[0])]
            except Exception:
                logger.exception("brain score: reading session %s failed", created[0])
        if error is None and result.get("error"):
            error = _result_error_code(result.get("error"), LOG_LABEL)
            message = _result_message(result.get("error"))
        return AttemptOutcome(
            chat_id=created[0] if created else None,
            answer=str(result.get("answer") or ""),
            messages=messages,
            timed_out=bool(result.get("timed_out")),
            error=error,
            cost_usd=await asyncio.to_thread(session_cost_usd, created[0]) if created else Decimal(0),
            error_message=message,
        )

    def kill(self, chat_id: str) -> None:
        closing = asyncio.run_coroutine_threadsafe(_finish_scoring_attempt(self._manager, chat_id), self._loop)
        try:
            closing.result(timeout=CLOSE_TIMEOUT_S)
        except Exception:
            logger.exception("brain score: closing session %s failed", chat_id)

    def _abandoned(self, future: concurrent.futures.Future, created: list[str], **fields: Any) -> AttemptOutcome:
        future.cancel()
        chat_id = created[0] if created else None
        if chat_id:
            self.kill(chat_id)
        return AttemptOutcome(
            chat_id=chat_id,
            answer="",
            messages=[],
            timed_out=bool(fields.get("timed_out")),
            error=fields.get("error"),
            cost_usd=session_cost_usd(chat_id),
            error_message=fields.get("error_message"),
        )

    def run(
        self,
        *,
        binding: ScoringBinding,
        agent_id: str,
        question: str,
        timeout_s: int,
        job_id: str,
        on_session_created: Callable[[str], None],
        should_stop: Callable[[], bool],
    ) -> AttemptOutcome:
        created: list[str] = []
        future = asyncio.run_coroutine_threadsafe(
            self._answer(binding, agent_id, question, timeout_s, job_id, on_session_created, created), self._loop
        )
        deadline = time.monotonic() + timeout_s + WAIT_MARGIN_S
        while True:
            try:
                return future.result(timeout=self._poll_s)
            except concurrent.futures.TimeoutError:
                pass
            except ScoringAuthorityLost:
                raise
            except Exception as exc:  # noqa: BLE001
                return self._abandoned(
                    future, created, error=_error_code(exc, LOG_LABEL), error_message=_exception_message(exc)
                )
            if should_stop():
                return self._abandoned(future, created, error=CANCELLED_ERROR)
            if time.monotonic() > deadline:
                return self._abandoned(future, created, timed_out=True)
