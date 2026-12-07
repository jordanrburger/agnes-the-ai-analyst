from __future__ import annotations

import contextvars
import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Protocol, TypeVar


class Tape(Protocol):
    def call(self, request: dict[str, Any], live: Callable[[], dict]) -> dict: ...


_TAPE: contextvars.ContextVar[Tape | None] = contextvars.ContextVar("llm_tape", default=None)

F = TypeVar("F", bound=Callable[..., dict])


def taped(fn: F) -> F:
    @functools.wraps(fn)
    def wrapper(
        self: Any,
        prompt: str,
        max_tokens: int,
        json_schema: dict,
        schema_name: str,
        system: str | None = None,
        **kwargs: Any,
    ) -> dict:
        def live() -> dict:
            return fn(self, prompt, max_tokens, json_schema, schema_name, system, **kwargs)

        tape = _TAPE.get()
        if tape is None:
            return live()
        request = {"prompt": prompt, "system": system, "schema_name": schema_name, "json_schema": json_schema}
        return tape.call(request, live)

    return wrapper  # type: ignore[return-value]


def current_tape() -> Tape | None:
    return _TAPE.get()


@contextmanager
def using_tape(tape: Tape | None) -> Iterator[None]:
    token = _TAPE.set(tape)
    try:
        yield
    finally:
        _TAPE.reset(token)
