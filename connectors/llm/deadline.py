"""Give a caller its deadline back even when the transport will not.

An httpx timeout is per phase — connect, write, read (inactivity between
chunks), pool — not a stopwatch over the whole request. A scalar
``timeout=remaining`` therefore bounds ONE provider request at several times
``remaining`` in the worst case: a slow connect, then a body that trickles a
chunk in before every read timeout. The worker thread that owns the call is
uncancellable by design (``app/worker/runtime.py``), so the only way to
honour the caller's deadline is to stop *waiting* at it: run the provider
request in a helper thread and abandon that thread when the deadline passes.
The abandoned request normally ends on the transport's own per-phase
timeouts; the caller gets :class:`LLMTimeoutError` on time, and its usage —
if the provider finishes later — is never recorded (a documented
under-count, the same one a timed-out call already has).

A peer that keeps trickling bytes defeats even the per-phase timeouts, and
Python cannot kill the helper thread, so abandoned calls are **bounded**:
once :data:`MAX_ABANDONED_CALLS` of them are still in flight, a new call is
refused up front with a transient error instead of adding another thread,
socket and provider slot to the pile — and :data:`MAX_LIVE_CALLS` caps the
helper threads alive at any moment, abandoned or not, so a concurrent burst
cannot exceed the bound either. The worker treats that like any other
transient failure and retries next tick, by which time the pile has usually
drained.
"""

from __future__ import annotations

import contextvars
import logging
import threading
import time
from collections.abc import Callable
from typing import TypeVar

from connectors.llm.exceptions import LLMTimeoutError

logger = logging.getLogger(__name__)

#: How many abandoned provider calls may still be running before a new
#: deadline-bounded call is refused outright. Four is well above what a
#: healthy provider ever leaves behind (a handful of timeouts per hour at
#: most) and well below anything that could exhaust threads or sockets.
MAX_ABANDONED_CALLS = 4

#: Hard cap on helper threads alive at once — in flight OR abandoned. The
#: abandoned count alone only bounds accumulation over time: a burst of
#: concurrent calls that all hang passes the admission check together and
#: only then becomes a pile (Devin Review on #2700). This reservation is
#: taken before the helper thread starts and released when it exits, so no
#: burst can exceed it. Generous for healthy concurrency (the worker pools
#: that call here run a handful of calls at a time), tight against a pile.
MAX_LIVE_CALLS = 32

_lock = threading.Lock()
_abandoned = 0
_live = 0


def abandoned_calls() -> int:
    """How many deadline-bounded calls were abandoned and are still running."""
    with _lock:
        return _abandoned


def live_calls() -> int:
    """How many deadline-bounded calls hold a helper thread right now."""
    with _lock:
        return _live


# ``pyproject.toml`` declares ``requires-python = ">=3.11"``; PEP 695 syntax
# (``def f[T](...)``) is a SyntaxError on 3.11, so the TypeVar spelling stays
# until the floor moves to 3.12 (ruff's ``target-version = "py313"`` would
# otherwise ask for the bracket form — hence the noqa).
T = TypeVar("T")


def call_with_deadline(fn: Callable[[], T], seconds: float, *, what: str) -> T:  # noqa: UP047
    """Run ``fn()`` and give up waiting after ``seconds``.

    Raises :class:`LLMTimeoutError` at the deadline; an exception ``fn``
    raises before it is re-raised as-is, so a provider's own error mapping
    keeps working. The helper thread is a daemon and runs ``fn`` under a
    copy of the caller's context (tracing propagates), so an abandoned call
    never holds process exit hostage. Refuses to start at all while
    :data:`MAX_ABANDONED_CALLS` earlier calls are still running abandoned.
    """
    global _abandoned, _live
    if seconds <= 0:
        raise LLMTimeoutError(f"{what}: the caller's budget was already spent")
    with _lock:
        if _abandoned >= MAX_ABANDONED_CALLS:
            raise LLMTimeoutError(
                f"{what}: {_abandoned} abandoned provider calls are still in flight; not starting another"
            )
        if _live >= MAX_LIVE_CALLS:
            raise LLMTimeoutError(
                f"{what}: {_live} deadline-bounded provider calls already hold a thread (cap {MAX_LIVE_CALLS}); "
                "not starting another"
            )
        _live += 1  # the reservation: released in the helper's finally, never earlier
    box: dict[str, object] = {}
    state = {"abandoned": False}
    done = threading.Event()
    started = time.monotonic()

    def _run() -> None:
        global _abandoned, _live
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001 — re-raised in the caller's thread below
            box["error"] = e
        finally:
            with _lock:
                done.set()
                _live -= 1
                if state["abandoned"]:
                    _abandoned -= 1
                    logger.warning(
                        "%s: abandoned provider call ended after %.1fs (%d still in flight)",
                        what,
                        time.monotonic() - started,
                        _abandoned,
                    )

    ctx = contextvars.copy_context()
    try:
        threading.Thread(target=ctx.run, args=(_run,), name="llm-call", daemon=True).start()
    except BaseException:
        with _lock:
            _live -= 1  # the thread never started, so its finally never runs
        raise
    if not done.wait(timeout=seconds):
        with _lock:
            if not done.is_set():
                state["abandoned"] = True
                _abandoned += 1
                logger.warning(
                    "%s: exceeded the caller's remaining budget of %.1fs; abandoning the request (%d in flight)",
                    what,
                    seconds,
                    _abandoned,
                )
                raise LLMTimeoutError(f"{what} exceeded the caller's remaining budget of {seconds:.1f}s")
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return box["value"]  # type: ignore[return-value]
