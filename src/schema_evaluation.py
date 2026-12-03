"""Check one JSON value against one JSON Schema that someone else wrote, and never in this process.

A schema is code in all but name. jsonschema applies its ``pattern`` regexes with Python's
``re``, which holds the GIL for a whole match, so neither an ``async`` handler nor a worker
thread survives ``^(a+)+$`` against a near-match; it follows ``$ref`` chains and fans out over
``anyOf``, so a kilobyte of nested two-way ``anyOf`` over ``$ref`` costs seconds, then minutes,
while the process grows by hundreds of megabytes a second; and, given the chance, it answers a
``$ref`` that is a URL with a blocking HTTP GET and reads a ``file:`` one. A schema that is not
ours is therefore handed to ``src/_schema_eval_worker.py`` in a child process
(``src/_subprocess_runner.py``) that is held to :data:`EVALUATION_CPU_S` seconds of CPU time (a bound
that does not move with the host's load, unlike the wall clock, which is only a backstop),
caps its own memory, and can reach nothing but the two values it was given.

A new caller of a schema it did not write uses :func:`evaluate` / :func:`evaluate_async`; it does
not call ``jsonschema`` itself. What the child says about the SCHEMA and the value (it matches, it
does not, it is not a valid schema, it cannot be evaluated: it ran too long, used too much memory, or
refers to something outside itself) comes back as a :class:`Verdict`. What goes wrong with the child
ITSELF (it cannot start, it crashes, it is killed, it answers something nobody wrote) says nothing
about the schema, so it raises :class:`EvaluatorUnavailable` after a few tries instead of passing for
a verdict. Neither is ever a fallback to evaluating in this process: an unbounded evaluation is
exactly what is being avoided, and what a caller does with an unevaluable schema, or an evaluator
that is down, is its own decision.

The evaluation blocks for as long as its child runs, so a caller on an event loop awaits
:func:`evaluate_async`, which keeps those waits on a small pool of its own.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import signal
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, NamedTuple, TypeVar

from src import mcp_call_timings
from src._subprocess_runner import SubprocessJobError, run_subprocess_job

logger = logging.getLogger(__name__)

#: How much CPU ONE evaluation may use, in seconds: the bound that decides. What a hostile schema
#: burns is CPU, and what a legitimate value needs is CPU (the child's start, 0.06 s on an idle
#: laptop and 0.25 s in a small Linux container, and 0.2 to 0.4 s per megabyte of JSON, depending on
#: shape), and neither changes when the host is busy, which a wall-clock bound does not survive:
#: measured on Linux with 2 CPUs, 2.6 MB took 0.7 s idle and 4.1 s beside one busy process per CPU,
#: and 5.2 MB was refused. So this is the size of value that can be checked, whatever the load:
#: roughly 19 MB of JSON on the machine that was measured (an arm64 Linux VM: 16 MB used 3.5 CPU
#: seconds, 23 MB used 6.4), less on a slower CPU. A big value under ``uniqueItems`` is quadratic
#: (3,000 objects took 4 s). What a hostile upstream may burn per call is this many seconds of one
#: core. A backstop against a schema written to run forever, not a tuning knob, and not a promise
#: about how big a legitimate value may be.
EVALUATION_CPU_S = 5

#: How long ONE evaluation may take on the wall clock, in seconds: only a backstop for a child that
#: is starved rather than busy (it uses no CPU while it waits for one), so it leaves room for a host
#: several times too busy to give it a core (measured: up to 6x with one busy process per CPU — 4.1 s
#: against an idle 0.7 s, above). A child that burns its CPU seconds never gets this far, but on a
#: busy host it holds its pool slot for a multiple of them (a hostile pattern held it 18 to 20 s with
#: every CPU busy, 6 s idle).
EVALUATION_WALL_CLOCK_S = 30

_EVALUATOR_MODULE = "src._schema_eval_worker"


def wall_clock_timeout() -> str:
    return f"it did not finish within {EVALUATION_WALL_CLOCK_S} seconds"


#: How many schemas the async callers evaluate at once, one child each: two, the CPUs the app
#: container is given, and the memory a runaway may take is capped per child
#: (``src/_schema_eval_worker.py``). The pool is shared by everyone who awaits
#: :func:`evaluate_async` or calls :func:`submit` (the API path of ``response_format``, the MCP
#: tool-result check), so it also caps their children together, and a flood of slow schemas from one
#: delays the other. A plain :func:`evaluate` (the background job worker's path) is not counted here:
#: it runs under its own lane's concurrency.
_EVALUATION_WORKERS = 2
_evaluation_pool = ThreadPoolExecutor(max_workers=_EVALUATION_WORKERS, thread_name_prefix="schema-eval")

#: How many evaluations :func:`submit` holds at once, running plus waiting, across EVERY caller — a
#: ``response_format`` check, an MCP tool-result check — not per caller: `_evaluation_pool` is a
#: `ThreadPoolExecutor`, whose own work queue has no bound of its own, so a caller that submits
#: faster than the two workers drain would otherwise queue without limit, and every queued item
#: holds its own value and schema in memory until a worker reaches it.
_EVALUATION_ADMISSION_LIMIT = 16
_evaluations_held = 0
_evaluations_lock = threading.Lock()


def _release_evaluation_slot(_future: Any) -> None:
    global _evaluations_held
    with _evaluations_lock:
        _evaluations_held -= 1


#: How many times ONE evaluation is attempted when the evaluator itself fails (cannot start, or
#: exits abnormally): a fork that fails once under memory pressure usually works a moment later.
#: A timeout is not retried (the schema ran too long), and neither is a child killed by a signal
#: (out of memory, out of CPU: that is the evaluation, and a retry would do it again).
_EVALUATION_ATTEMPTS = 3
_EVALUATION_RETRY_PAUSE_S = 0.25


class Verdict(NamedTuple):
    """What the child said about one schema and one value. ``kind`` is one of:

    * ``ok`` — the value satisfies the schema;
    * ``mismatch`` — it does not; ``message`` is jsonschema's best-match reason;
    * ``schema`` — the schema is not a valid JSON Schema;
    * ``unevaluable`` — it could not be decided: the evaluation did not finish, outgrew its memory
      allowance, or the schema needs something outside itself (a ``$ref`` that resolves to nothing,
      or to a URL or file, which is never fetched), or the pair cannot be sent to the child.

    ``message`` says why, in words a caller can put in front of its own caller.
    """

    kind: str
    message: str


class EvaluatorUnavailable(RuntimeError):
    """The evaluator itself could not do its job: it could not be started, it crashed or
    answered nonsense, or there is no room for another evaluation right now. A SERVER fault.
    It says nothing about the schema or the value, so it is never a verdict: a caller that
    reported it as one would tell someone their schema is wrong about a value that was never
    checked. Callers turn it into whatever a retryable failure is for them (a ``503`` with
    ``Retry-After`` on ``/responses``, a refused MCP tool result). ``str(exc)`` is the reason, in
    fixed words (never an OS message, which can carry a server path).
    """


def evaluate(instance: Any, schema: Any, ignored_paths: Any = ()) -> Verdict:
    """Decide whether ``instance`` satisfies ``schema``, in a child process, under a bound.

    Returns a :class:`Verdict` for everything the child says about the schema and the value, and
    raises :class:`EvaluatorUnavailable` when the child itself failed (after
    :data:`_EVALUATION_ATTEMPTS` tries where a retry can help). Blocks for as long as the child runs.
    """
    reply: Any = None
    fault = ""
    for attempt in range(_EVALUATION_ATTEMPTS):
        if attempt:
            time.sleep(_EVALUATION_RETRY_PAUSE_S * attempt)
        try:
            reply = run_subprocess_job(
                _EVALUATOR_MODULE,
                {
                    "instance": instance,
                    "schema": schema,
                    "cpu_seconds": EVALUATION_CPU_S,
                    **({"ignored_paths": [list(path) for path in ignored_paths]} if ignored_paths else {}),
                },
                timeout_sec=EVALUATION_WALL_CLOCK_S,
            )
            break
        except SubprocessJobError as exc:
            if exc.exit_code is None:  # the runner's only exit_code=None failure is the wall-clock timeout
                logger.warning("schema evaluation outlasted %ss of wall clock and was killed", EVALUATION_WALL_CLOCK_S)
                return Verdict("unevaluable", wall_clock_timeout())
            if exc.exit_code == -signal.SIGXCPU:  # the kernel stopped it at its CPU limit: the evaluation itself
                logger.warning("schema evaluation used its %s CPU seconds and was stopped", EVALUATION_CPU_S)
                return Verdict("unevaluable", f"it did not finish within {EVALUATION_CPU_S} seconds of CPU time")
            logger.warning(
                "schema evaluator failed (attempt %d of %d): %s (stderr tail: %r)",
                attempt + 1,
                _EVALUATION_ATTEMPTS,
                exc,
                exc.stderr[-300:],
            )
            if exc.exit_code < 0:  # killed by a signal: out of memory or CPU, the evaluation itself
                raise EvaluatorUnavailable("the evaluator was killed") from exc
            fault = "the evaluator failed to answer"
        except OSError as exc:
            # Could not start the child (out of processes or memory, a missing interpreter). The
            # message can carry a server path, so callers get fixed words and the log the rest.
            logger.warning(
                "schema evaluator could not be started (attempt %d of %d): %s",
                attempt + 1,
                _EVALUATION_ATTEMPTS,
                exc,
            )
            fault = "the evaluator could not be started"
        except (TypeError, ValueError, RecursionError) as exc:
            # The pair cannot be sent to the child: json.dumps refuses a non-JSON value, or nesting
            # past the recursion limit. That is the pair's doing, and a retry would fail the same way.
            return Verdict("unevaluable", str(exc)[:300])
    else:
        logger.error("schema evaluator unavailable after %d attempts: %s", _EVALUATION_ATTEMPTS, fault)
        raise EvaluatorUnavailable(fault)

    kind = reply.get("verdict") if isinstance(reply, dict) else None
    message = str(reply.get("message", "")) if isinstance(reply, dict) else ""
    if kind in ("ok", "mismatch", "schema"):
        return Verdict(kind, message)
    if kind == "unevaluable":  # in practice a `$ref` that resolves to nothing or leaves the schema
        return Verdict("unevaluable", message or "unknown reason")
    # Only an explicit verdict lets a value through, and an answer nobody wrote is not one.
    logger.error("schema evaluator gave an unrecognised reply: %r", str(reply)[:200])
    raise EvaluatorUnavailable("the evaluator gave a reply this server does not understand")


# The TypeVar spelling stays while ``requires-python`` is ">=3.11" (PEP 695 brackets are a
# SyntaxError there); ruff's py313 target would ask for them, hence the noqa.
_T = TypeVar("_T")


def submit(func: Callable[..., _T], *args: Any) -> Future[_T]:  # noqa: UP047
    """Queue ``func(*args)`` on the evaluation pool, under a copy of the caller's context variables.

    Never on the event loop, and never on the loop's default executor: that one is shared with
    ``/api/health`` and the LLM broker, and a caller who parks every thread of it behind hostile
    schemas would take those down with it. What THIS holds, running plus waiting, is capped at
    :data:`_EVALUATION_ADMISSION_LIMIT` — across every caller (a ``response_format`` check, an MCP
    tool-result check), not per caller, since this is the one door both go through: a burst beyond
    it raises :class:`EvaluatorUnavailable` at once instead of queueing without bound, and the slot
    is freed when the future ENDS (finishes, fails, or is cancelled before it starts running), not
    when whoever is awaiting it stops waiting. Also raises :class:`EvaluatorUnavailable` once the
    interpreter is shutting down and the pool refuses work.
    """
    global _evaluations_held
    with _evaluations_lock:
        if _evaluations_held >= _EVALUATION_ADMISSION_LIMIT:
            raise EvaluatorUnavailable("too many evaluations are waiting")
        _evaluations_held += 1
    try:
        future = _evaluation_pool.submit(contextvars.copy_context().run, func, *args)
    except RuntimeError as exc:
        _release_evaluation_slot(None)
        raise EvaluatorUnavailable("the evaluator is shutting down") from exc
    future.add_done_callback(_release_evaluation_slot)
    return future


async def run_in_pool(func: Callable[..., _T], *args: Any) -> _T:  # noqa: UP047
    """Await ``func(*args)`` run by :func:`submit`. Cancelling the awaiting task frees the event loop
    at once but not the child: an evaluation that has started runs to its own end, and occupies its
    worker until then."""
    return await asyncio.wrap_future(submit(func, *args))


async def evaluate_async(instance: Any, schema: Any, ignored_paths: Any = ()) -> Verdict:
    """:func:`evaluate` for a caller on the event loop."""
    timed = mcp_call_timings.offloaded(evaluate, wait_key="schema_wait_ms", run_key="schema_ms", cpu=False)
    if ignored_paths:
        return await run_in_pool(timed, instance, schema, ignored_paths)
    return await run_in_pool(timed, instance, schema)
