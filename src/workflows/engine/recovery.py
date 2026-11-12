from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class Recovered:
    provider_ref: str


@dataclass(frozen=True)
class NothingSent:
    pass


@dataclass(frozen=True)
class Irreconcilable:
    reason: str


Verdict = Recovered | NothingSent | Irreconcilable


@runtime_checkable
class RecoverableExecutor(Protocol):
    def recover(self, root_run_id: str, invocation_key: str) -> Verdict: ...


def recovered_result(executor: Any, root_run_id: str, attempt: dict[str, Any]) -> tuple[str, str | None, str] | None:
    if not isinstance(executor, RecoverableExecutor):
        return None
    verdict = executor.recover(root_run_id, str(attempt["invocation_key"]))
    if isinstance(verdict, Recovered):
        return "accepted", verdict.provider_ref, "recovered through the stored link after the worker was lost"
    if isinstance(verdict, NothingSent):
        return "rejected", None, "the worker that held this attempt was lost before it started anything"
    return "rejected", None, verdict.reason
