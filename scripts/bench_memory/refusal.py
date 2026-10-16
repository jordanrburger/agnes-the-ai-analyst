from __future__ import annotations

import importlib.util
import re
import threading
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

from connectors.llm.exceptions import LLMAuthError, LLMQuotaExhaustedError

T = TypeVar("T")
R = TypeVar("R")

JUDGE_DEPENDENCIES = ("nltk",)

_REFUSAL = re.compile(
    "|".join(
        (
            r"usage limits?",
            r"credit balance is too low",
            r"exceeded your current quota",
            r"budget_exhausted",
            r"authentication_error",
            r"permission_error",
            r"billing_error",
            r"-> 40[123]\b",
        )
    ),
    re.IGNORECASE,
)


class ProviderRefused(Exception):
    pass


def raise_if_refused(exc: BaseException) -> None:
    if isinstance(exc, ProviderRefused):
        raise exc
    if isinstance(exc, (LLMQuotaExhaustedError, LLMAuthError)) or _REFUSAL.search(str(exc)):
        raise ProviderRefused(f"{type(exc).__name__}: {str(exc)[:500]}") from exc


def map_until_refused(workers: int, fn: Callable[[T], R], work: Iterable[T]) -> Iterator[R]:
    refused = threading.Event()

    def guarded(item: T) -> R:
        if refused.is_set():
            raise ProviderRefused("skipped after an earlier refusal")
        try:
            return fn(item)
        except ProviderRefused:
            refused.set()
            raise

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(guarded, item) for item in work]
        try:
            for future in futures:
                yield future.result()
        except ProviderRefused:
            executor.shutdown(cancel_futures=True)
            raise


def missing_judge_dependencies() -> list[str]:
    return [name for name in JUDGE_DEPENDENCIES if importlib.util.find_spec(name) is None]
