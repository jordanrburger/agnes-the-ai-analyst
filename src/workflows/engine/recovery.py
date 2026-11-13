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
    code: str


Verdict = Recovered | NothingSent | Irreconcilable


@runtime_checkable
class RecoverableExecutor(Protocol):
    def recover(self, root_run_id: str, invocation_key: str) -> Verdict: ...


@dataclass(frozen=True)
class Recovery:
    outcome: str
    provider_ref: str | None
    why: str
    code: str | None


LOST_BEFORE_START = "job_lost"


def recovered_result(executor: Any, root_run_id: str, attempt: dict[str, Any]) -> Recovery | None:
    if not isinstance(executor, RecoverableExecutor):
        return None
    verdict = executor.recover(root_run_id, str(attempt["invocation_key"]))
    if isinstance(verdict, Recovered):
        return Recovery("accepted", verdict.provider_ref, "recovered through the stored link", None)
    if isinstance(verdict, NothingSent):
        return Recovery(
            "rejected",
            None,
            "the worker that held this attempt was lost before it started anything",
            LOST_BEFORE_START,
        )
    return Recovery("rejected", None, verdict.reason, verdict.code)
