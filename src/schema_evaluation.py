"""Check one JSON value against one JSON Schema that someone else wrote, and never in this process.

A schema is code in all but name. jsonschema applies its ``pattern`` regexes with Python's
``re``, which holds the GIL for a whole match, so neither an ``async`` handler nor a worker
thread survives ``^(a+)+$`` against a near-match; it follows ``$ref`` chains and fans out over
``anyOf``, so a kilobyte of nested two-way ``anyOf`` over ``$ref`` costs seconds, then minutes,
while the process grows by hundreds of megabytes a second; and, given the chance, it answers a
``$ref`` that is a URL with a blocking HTTP GET and reads a ``file:`` one. A schema that is not
ours is therefore handed to ``src/_schema_eval_worker.py`` in a child process
(``src/_subprocess_runner.py``) that is killed after :data:`EVALUATION_TIMEOUT_S`, caps its own
memory, and can reach nothing but the two values it was given.

Two callers go through here, and each phrases the verdict in its own words:

* ``app/chat/structured_output.py`` — a ``response_format`` schema, written by whoever calls the
  agent API;
* ``connectors/mcp/bounded_session.py`` — a tool's ``outputSchema``, written by the upstream MCP
  server the result came from.

A new caller of a schema it did not write uses :func:`evaluate` / :func:`evaluate_async`; it does
not call ``jsonschema`` itself. Every way the evaluation can fail (time out, crash, not start, need
too much memory, an unresolvable reference) comes back as a :class:`Verdict`, never as an exception
and never as a fallback to evaluating in this process: an unbounded evaluation is exactly what is
being avoided, and what the caller does with an unevaluable schema is its own decision.

The evaluation blocks for as long as its child runs, so a caller on an event loop awaits
:func:`evaluate_async`, which keeps those waits on a small pool of its own.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NamedTuple, TypeVar

from src._subprocess_runner import SubprocessJobError, run_subprocess_job

logger = logging.getLogger(__name__)

#: How long ONE schema may take to be evaluated against ONE value, in seconds. A real schema takes
#: milliseconds; what costs is the child's start (0.06 s on an idle laptop, 0.25 s in a small
#: Linux container) and the value, at 0.2 to 0.3 s per megabyte of JSON. So this allows a value of
#: roughly 15 MB on an idle host and about half of that while every CPU is busy (measured, Linux,
#: 2 CPUs); a bigger one is refused, and a big one under ``uniqueItems`` is quadratic (3,000 objects
#: took 4 s). A backstop against a schema written to run forever, not a tuning knob, and not a
#: promise about how big a legitimate value may be.
EVALUATION_TIMEOUT_S = 5

_EVALUATOR_MODULE = "src._schema_eval_worker"

#: How many schemas the async callers evaluate at once, one child each: two, the CPUs the app
#: container is given, and the memory a runaway may take is capped per child
#: (``src/_schema_eval_worker.py``). The pool is shared by everyone who awaits
#: :func:`evaluate_async` (the API path of ``response_format``, the MCP tool-result check), so it
#: also caps their children together, and a flood of slow schemas from one delays the other. A
#: plain :func:`evaluate` (the background job worker's path) is not counted here: it runs under its
#: own lane's concurrency.
_EVALUATION_WORKERS = 2
_evaluation_pool = ThreadPoolExecutor(max_workers=_EVALUATION_WORKERS, thread_name_prefix="schema-eval")


class Verdict(NamedTuple):
    """How one evaluation ended. ``kind`` is one of:

    * ``ok`` — the value satisfies the schema;
    * ``mismatch`` — it does not; ``message`` is jsonschema's best-match reason;
    * ``schema`` — the schema is not a valid JSON Schema;
    * ``unevaluable`` — it could not be decided: the evaluation did not finish, outgrew its memory
      allowance, crashed or could not start, or the schema needs something outside itself (a
      ``$ref`` that resolves to nothing, or to a URL or file, which is never fetched).

    ``message`` says why, in words a caller can put in front of its own caller: the OS's words for a
    failure to start a child can carry a server path, so those stay in the log.
    """

    kind: str
    message: str


def evaluate(instance: Any, schema: Any) -> Verdict:
    """Decide whether ``instance`` satisfies ``schema``, in a child process, under a bound."""
    try:
        result = run_subprocess_job(
            _EVALUATOR_MODULE,
            {"instance": instance, "schema": schema},
            timeout_sec=EVALUATION_TIMEOUT_S,
        )
    except SubprocessJobError as exc:
        if exc.exit_code is None:  # the runner's only exit_code=None failure is the wall-clock timeout
            logger.warning("schema evaluation exceeded %ss and was killed", EVALUATION_TIMEOUT_S)
            return Verdict("unevaluable", f"it did not finish within {EVALUATION_TIMEOUT_S} seconds")
        logger.warning("schema evaluator failed: %s (stderr tail: %r)", exc, exc.stderr[-300:])
        return Verdict("unevaluable", "the evaluator failed")
    except OSError as exc:
        # Could not start the child (out of processes or memory, a missing interpreter). The message
        # can carry a server path, so the caller gets a fixed one and the log the rest.
        logger.warning("schema evaluator could not be started: %s", exc)
        return Verdict("unevaluable", "the evaluator could not be started")
    except (TypeError, ValueError, RecursionError) as exc:
        # The pair cannot be sent to the child: json.dumps refuses a non-JSON value, or nesting past
        # the recursion limit.
        return Verdict("unevaluable", str(exc)[:300])

    kind = result.get("verdict") if isinstance(result, dict) else None
    message = str(result.get("message", "")) if isinstance(result, dict) else ""
    if kind in ("ok", "mismatch", "schema"):
        return Verdict(kind, message)
    # "unevaluable" — in practice a `$ref` that resolves to nothing or leaves the schema — and any
    # reply this code does not know: fail closed, as a verdict. Only an explicit "ok" lets a value through.
    return Verdict("unevaluable", message or "unrecognised evaluator reply")


# The TypeVar spelling stays while ``requires-python`` is ">=3.11" (PEP 695 brackets are a
# SyntaxError there); ruff's py313 target would ask for them, hence the noqa.
_T = TypeVar("_T")


async def run_in_pool(func: Callable[..., _T], *args: Any) -> _T:  # noqa: UP047
    """Run ``func(*args)`` on the evaluation pool instead of the event loop.

    Never on the loop's default executor either: that one is shared with ``/api/health`` and the LLM
    broker, and a caller who parks every thread of it behind hostile schemas would take those down
    with it. The pool is also what caps how many children the process runs at once. The caller's
    context variables travel with the call, as with ``asyncio.to_thread`` (``run_in_executor`` does
    not copy them).
    """
    context = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(
        _evaluation_pool, functools.partial(context.run, func, *args)
    )


async def evaluate_async(instance: Any, schema: Any) -> Verdict:
    """:func:`evaluate` for a caller on the event loop."""
    return await run_in_pool(evaluate, instance, schema)
