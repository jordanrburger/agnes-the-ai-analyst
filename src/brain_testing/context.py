from __future__ import annotations

import contextvars
import re
from collections.abc import Iterator
from contextlib import contextmanager

EVERY_RUN = "*"
RUN_ID_PATTERN = re.compile(r"^bsr_[0-9a-f]{16}$")

_BOUND: contextvars.ContextVar[str | None] = contextvars.ContextVar("brain_test_run", default=None)


class InvalidTestRunId(ValueError):
    pass


def _checked(run_id: str) -> str:
    if not RUN_ID_PATTERN.match(run_id):
        raise InvalidTestRunId(f"not a Brain Score run id: {run_id!r}")
    return run_id


def current_test_run() -> str | None:
    bound = _BOUND.get()
    return None if bound == EVERY_RUN else bound


def sees_every_run() -> bool:
    return _BOUND.get() == EVERY_RUN


def read_mode() -> str | None:
    return _BOUND.get()


@contextmanager
def bind_test_run(run_id: str) -> Iterator[str]:
    token = _BOUND.set(_checked(run_id))
    try:
        yield run_id
    finally:
        _BOUND.reset(token)


@contextmanager
def every_test_run() -> Iterator[None]:
    token = _BOUND.set(EVERY_RUN)
    try:
        yield
    finally:
        _BOUND.reset(token)


@contextmanager
def real_data_only() -> Iterator[None]:
    token = _BOUND.set(None)
    try:
        yield
    finally:
        _BOUND.reset(token)


def stamp_value() -> str | None:
    return current_test_run()
