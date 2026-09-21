"""Give a caller its deadline back even when the transport will not.

An httpx timeout is per phase — connect, write, read (inactivity between
chunks), pool — not a stopwatch over the whole request. A scalar
``timeout=remaining`` therefore bounds ONE provider request at several times
``remaining`` in the worst case: a slow connect, then a body that trickles a
chunk in before every read timeout. The worker thread that owns the call is
uncancellable by design (``app/worker/runtime.py``), so the only way to
honour the caller's deadline is to stop *waiting* at it: run the provider
request in a helper thread and abandon that thread when the deadline passes.
The abandoned request still ends on the transport's own per-phase timeouts;
the caller gets :class:`LLMTimeoutError` on time, and its usage — if the
provider finishes later — is never recorded (a documented under-count, the
same one a timed-out call already has).
"""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Callable

from connectors.llm.exceptions import LLMTimeoutError


def call_with_deadline[T](fn: Callable[[], T], seconds: float, *, what: str) -> T:
    """Run ``fn()`` and give up waiting after ``seconds``.

    Raises :class:`LLMTimeoutError` at the deadline; an exception ``fn``
    raises before it is re-raised as-is, so a provider's own error mapping
    keeps working. The helper thread is a daemon and runs ``fn`` under a
    copy of the caller's context (tracing propagates), so an abandoned call
    never holds process exit hostage.
    """
    if seconds <= 0:
        raise LLMTimeoutError(f"{what}: the caller's budget was already spent")
    box: dict[str, object] = {}
    done = threading.Event()

    def _run() -> None:
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001 — re-raised in the caller's thread below
            box["error"] = e
        finally:
            done.set()

    ctx = contextvars.copy_context()
    threading.Thread(target=ctx.run, args=(_run,), name="llm-call", daemon=True).start()
    if not done.wait(timeout=seconds):
        raise LLMTimeoutError(f"{what} exceeded the caller's remaining budget of {seconds:.1f}s")
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return box["value"]  # type: ignore[return-value]
