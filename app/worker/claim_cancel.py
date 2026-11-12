from __future__ import annotations

import contextvars
import threading

_claim_lost: contextvars.ContextVar[threading.Event | None] = contextvars.ContextVar("worker_claim_lost", default=None)


def bind_claim_lost_event() -> tuple[threading.Event, contextvars.Token]:
    event = threading.Event()
    return event, _claim_lost.set(event)


def unbind_claim_lost_event(token: contextvars.Token) -> None:
    _claim_lost.reset(token)


def current_claim_lost_event() -> threading.Event | None:
    return _claim_lost.get()
