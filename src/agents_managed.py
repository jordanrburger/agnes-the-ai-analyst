from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

MANAGED_PREFIX = "bw-"
MANAGED_SLUG_PREFIX = "borrowed-"

_writes_allowed: ContextVar[bool] = ContextVar("managed_agent_writes", default=False)
_reads_allowed: ContextVar[bool] = ContextVar("managed_agent_reads", default=False)


class ManagedAgentError(Exception):
    def __init__(self, agent_id: str):
        super().__init__("this agent is a copy made for a workflow and is managed by Agnes")
        self.agent_id = agent_id


def is_managed(agent_id: object) -> bool:
    return isinstance(agent_id, str) and agent_id.startswith(MANAGED_PREFIX)


def assert_unmanaged(agent_id: object) -> None:
    if is_managed(agent_id) and not _writes_allowed.get():
        raise ManagedAgentError(str(agent_id))


def hidden(agent_id: object, include_managed: bool) -> bool:
    return is_managed(agent_id) and not include_managed and not _reads_allowed.get()


@contextmanager
def allow_reads() -> Iterator[None]:
    token = _reads_allowed.set(True)
    try:
        yield
    finally:
        _reads_allowed.reset(token)


@contextmanager
def allow_writes() -> Iterator[None]:
    token = _writes_allowed.set(True)
    try:
        yield
    finally:
        _writes_allowed.reset(token)
