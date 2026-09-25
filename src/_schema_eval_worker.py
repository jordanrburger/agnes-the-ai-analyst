"""Subprocess worker: check ONE JSON value against ONE JSON Schema someone else wrote.

A ``response_format`` schema is written by whoever calls the API, a tool's ``outputSchema``
by the upstream MCP server, and a schema is code in all but name: jsonschema applies its
``pattern`` regexes with Python's ``re``, follows its ``$ref`` chains, and fans out over
``anyOf``. A schema of a couple of kilobytes can make any of the three run for minutes or
hours, and ``re`` holds the GIL for a whole match, so neither an ``async`` handler nor a
worker thread survives it. ``src/schema_evaluation.py`` (the one door both callers go
through) therefore never evaluates a schema in its own process: it hands the pair to this
module through ``src/_subprocess_runner.py``, which kills the process group when its
wall-clock bound runs out.

A bounded time is not a bounded memory: a ``$ref`` chain over ``anyOf`` keeps every
failed branch's error alive, and grows by tens to hundreds of megabytes a second. The
process therefore caps its own address space (``RLIMIT_AS``, Linux; see
:func:`_cap_memory`), and running out is a verdict like any other.

It also stops itself after :data:`_CPU_LIMIT_SECONDS` of CPU time and runs at the lowest
priority: the parent kills it at its wall-clock bound long before, but a parent that dies
first leaves it running at full speed, and a runaway must not slow the API it shares a
container with.

The evaluation must not reach beyond the two values it was given, either.
jsonschema's default registry answers a ``$ref`` that points at a URL with a
blocking HTTP GET (a ``DeprecationWarning`` and no timeout), and one that points at
a ``file:`` path by reading that file and applying it as the schema, so the validator
is built against an EMPTY ``referencing.Registry``: a reference to anything outside
the schema is unresolvable rather than fetched or read, while ``#/$defs/...``,
``$anchor`` and ``$id`` references inside the schema still resolve.

Contract (``src/_subprocess_runner.py``): one JSON object on stdin,
``{"instance": <any JSON value>, "schema": <JSON Schema>}``; one JSON object on
stdout, ``{"verdict": "ok" | "mismatch" | "schema" | "unevaluable", "message": str}``:

- ``ok`` — the instance satisfies the schema;
- ``mismatch`` — it does not; ``message`` is jsonschema's best-match reason;
- ``schema`` — the schema is not a valid JSON Schema;
- ``unevaluable`` — jsonschema could not evaluate the schema at all (in practice
  a ``$ref`` that resolves to nothing, or one that leaves the schema), or the evaluation
  needed more memory than :data:`_MEMORY_HEADROOM_BYTES`.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import jsonschema
from referencing import Registry

#: How much address space one evaluation may add to what the interpreter starts with. A
#: real answer needs a few tens of megabytes at most (a 4 MB array of objects: under 90 MB
#: resident); the generous rest is headroom, not a target.
_MEMORY_HEADROOM_BYTES = 512 * 1024 * 1024


def _cap_memory(headroom: int = _MEMORY_HEADROOM_BYTES) -> None:
    """Cap THIS process's address space at ``headroom`` above what it already uses, so an
    evaluation that expands without bound fails with a ``MemoryError`` (which
    :func:`evaluate` reports as a verdict) instead of growing until the container's cgroup
    kills something, and the app's own process is as likely a victim as this one.

    Headroom above the current ``VmSize``, never an absolute ceiling: an interpreter can
    start larger than any number guessed for it (``connectors/sharepoint/crawler.py``'s
    ``_install_memory_limit`` has the live-deployment story). Best effort and silent: Linux
    enforces ``RLIMIT_AS``; macOS refuses to lower it, and without ``/proc`` there is no
    ``VmSize`` to add to, so the cap is skipped there rather than guessed.
    """
    try:
        import resource

        with open("/proc/self/status") as status:
            vmsize = next(int(line.split()[1]) * 1024 for line in status if line.startswith("VmSize:"))
        resource.setrlimit(resource.RLIMIT_AS, (vmsize + headroom, vmsize + headroom))
    except (ImportError, OSError, ValueError, StopIteration):
        pass


#: CPU seconds one evaluation may burn before the kernel stops it. The parent kills the child at
#: its wall-clock bound long before this; it is for the child the parent never got to kill: the
#: one left running (re-parented to init, at full speed) when the worker that started it died.
_CPU_LIMIT_SECONDS = 15


def _cap_cpu(seconds: int = _CPU_LIMIT_SECONDS) -> None:
    """Stop THIS process after ``seconds`` of CPU time (SIGXCPU, and SIGKILL two seconds later).
    Best effort, like :func:`_cap_memory`."""
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds + 2))
    except (ImportError, ValueError, OSError):
        pass


def _lower_priority() -> None:
    """Give the CPU to the API process first: a runaway evaluation must not slow the requests
    it shares a container with."""
    try:
        os.nice(19)
    except OSError:
        pass


def evaluate(instance: Any, schema: Any) -> dict[str, str]:
    """Never called in the API process: see the module docstring."""
    try:
        jsonschema.validate(instance, schema, registry=Registry())
    except jsonschema.ValidationError as exc:
        return {"verdict": "mismatch", "message": exc.message}
    except jsonschema.SchemaError as exc:
        return {"verdict": "schema", "message": exc.message}
    except MemoryError:
        return {"verdict": "unevaluable", "message": "it needed more memory than one evaluation may use"}
    except Exception as exc:  # noqa: BLE001 — an arbitrary schema can make jsonschema raise anything; always answer
        return {"verdict": "unevaluable", "message": str(exc)[:300] or type(exc).__name__}
    return {"verdict": "ok", "message": ""}


def main() -> None:
    _lower_priority()
    _cap_cpu()
    _cap_memory()
    args = json.load(sys.stdin)
    json.dump(evaluate(args["instance"], args["schema"]), sys.stdout)


if __name__ == "__main__":
    main()
