"""Subprocess worker: check ONE JSON value against ONE JSON Schema someone else wrote.

A ``response_format`` schema is written by whoever calls the API, a tool's ``outputSchema``
by the upstream MCP server, and a schema is code in all but name: jsonschema applies its
``pattern`` regexes with Python's ``re``, follows its ``$ref`` chains, and fans out over
``anyOf``. A schema of a couple of kilobytes can make any of the three run for minutes or
hours, and ``re`` holds the GIL for a whole match, so neither an ``async`` handler nor a
worker thread survives it. ``src/schema_evaluation.py`` (the one door both callers go
through) therefore never evaluates a schema in its own process: it hands the pair to this
module through ``src/_subprocess_runner.py``, which also kills the process group if its
wall-clock backstop runs out.

The bound that DECIDES is CPU time, and the parent chooses how much (``cpu_seconds`` in the
payload). A wall-clock bound moves with the host's load: with every CPU busy a child that needs 3 s
of CPU takes 15 s and would be refused for it, while what a hostile schema burns and what a
legitimate value needs are both CPU and do not change. So the process holds itself to those CPU
seconds with ``RLIMIT_CPU`` (:func:`_cap_cpu`): the KERNEL stops it (SIGXCPU, exit status -24), which
a ``re`` match holding the GIL cannot get in the way of, and the parent reads that as "used its CPU
seconds". The wall clock is only a backstop for a child that is starved rather than busy.

A bounded time is not a bounded memory: a ``$ref`` chain over ``anyOf`` keeps every
failed branch's error alive, and grows by tens to hundreds of megabytes a second. The
process therefore caps its own address space (``RLIMIT_AS``, Linux; see
:func:`_cap_memory`), and running out is a verdict like any other.

:data:`_CPU_LIMIT_SECONDS` is the most CPU it will ever be held to, whatever the parent asks
for, and what it runs under while the payload is read: a child whose parent died first is
re-parented to init and would otherwise run at full speed. It leaves no core file behind
(:func:`_disable_core_dumps`): SIGXCPU dumps core by default.
It deliberately does NOT lower its own priority: a niced child starves when the container's
CPUs are busy, and a valid answer then times out (measured: 8 s at nice 19 against 0.5 s at
nice 0 for a 650 KB array, with two other processes spinning).

The evaluation must not reach beyond the two values it was given, either.
jsonschema's default registry answers a ``$ref`` that points at a URL with a
blocking HTTP GET (a ``DeprecationWarning`` and no timeout), and one that points at
a ``file:`` path by reading that file and applying it as the schema, so the validator
is built against an EMPTY ``referencing.Registry``: a reference to anything outside
the schema is unresolvable rather than fetched or read, while ``#/$defs/...``,
``$anchor`` and ``$id`` references inside the schema still resolve.

Contract (``src/_subprocess_runner.py``): one JSON object on stdin,
``{"instance": <any JSON value>, "schema": <JSON Schema>, "cpu_seconds": <positive number,
optional>}``; one JSON object on stdout,
``{"verdict": "ok" | "mismatch" | "schema" | "unevaluable", "message": str}``. A child that used
its CPU seconds answers nothing: it dies of SIGXCPU:

- ``ok`` — the instance satisfies the schema;
- ``mismatch`` — it does not; ``message`` is jsonschema's best-match reason;
- ``schema`` — the schema is not a valid JSON Schema;
- ``unevaluable`` — jsonschema could not evaluate the schema at all (in practice
  a ``$ref`` that resolves to nothing, or one that leaves the schema), or the evaluation
  needed more memory than :data:`_MEMORY_HEADROOM_BYTES`.
"""

from __future__ import annotations

import json
import math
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


#: The most CPU seconds one evaluation may ever burn before the kernel stops it, whatever the parent
#: asks for. It is also what runs while the payload is being read, and what a payload that asks for
#: nothing sensible gets: the child the parent never got to kill (re-parented to init, at full
#: speed, when the worker that started it died) must not run unbounded.
_CPU_LIMIT_SECONDS = 15


def _cap_cpu(seconds: int = _CPU_LIMIT_SECONDS) -> None:
    """Stop THIS process after ``seconds`` of CPU time (SIGXCPU, and SIGKILL two seconds later).
    Best effort, like :func:`_cap_memory`. Lowering the limit again later is allowed; the kernel
    counts the CPU the process has ALREADY used against the new one."""
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds + 2))
    except (ImportError, ValueError, OSError):
        pass


def _cpu_seconds_asked(requested: Any) -> int:
    """How many CPU seconds this evaluation is held to: what the parent asked for, rounded up to
    the whole seconds the kernel counts in, never fewer than one and never more than
    :data:`_CPU_LIMIT_SECONDS`. Anything that is not a positive finite number (absent, null, a
    string, a boolean, NaN, infinity) gets the ceiling: never no limit at all."""
    if (
        isinstance(requested, bool)
        or not isinstance(requested, (int, float))
        or not math.isfinite(requested)
        or requested <= 0
    ):
        return _CPU_LIMIT_SECONDS
    return max(1, min(math.ceil(requested), _CPU_LIMIT_SECONDS))


def _disable_core_dumps() -> None:
    """Leave no core file behind. SIGXCPU, the signal that now ends a runaway evaluation, dumps
    core by default, and the process can hold hundreds of megabytes by then."""
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ImportError, ValueError, OSError):
        pass


def _ignorable(error: Any, prefixes: list[tuple[Any, ...]]) -> bool:
    path = tuple(error.absolute_path)
    if any(path[: len(prefix)] == prefix for prefix in prefixes):
        return True
    if error.validator not in ("anyOf", "oneOf") or not error.context:
        return False
    branches: dict[Any, list[Any]] = {}
    for sub in error.context:
        branches.setdefault(sub.relative_schema_path[0], []).append(sub)
    return any(all(_ignorable(sub, prefixes) for sub in subs) for subs in branches.values())


def _first_kept_error(instance: Any, schema: Any, prefixes: list[tuple[Any, ...]]) -> Any:
    validator_class = jsonschema.validators.validator_for(schema)
    validator_class.check_schema(schema)
    validator = validator_class(schema, registry=Registry())
    errors = sorted(
        (e for e in validator.iter_errors(instance) if not _ignorable(e, prefixes)),
        key=lambda e: [str(p) for p in e.absolute_path],
    )
    return errors[0] if errors else None


def evaluate(instance: Any, schema: Any, ignored_paths: Any = ()) -> dict[str, str]:
    """Never called in the API process: see the module docstring."""
    prefixes = [tuple(path) for path in ignored_paths if isinstance(path, list)]
    try:
        if prefixes:
            first = _first_kept_error(instance, schema, prefixes)
            if first is not None:
                where = ".".join(str(p) for p in first.absolute_path) or "arguments"
                return {"verdict": "mismatch", "message": f"{where}: {first.message}"}
        else:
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
    _disable_core_dumps()
    _cap_cpu()  # the ceiling, in force while the payload is read and parsed
    _cap_memory()
    args = json.load(sys.stdin)
    _cap_cpu(_cpu_seconds_asked(args.get("cpu_seconds")))
    ignored = args.get("ignored_paths")
    verdict = (
        evaluate(args["instance"], args["schema"], ignored) if ignored else evaluate(args["instance"], args["schema"])
    )
    json.dump(verdict, sys.stdout)


if __name__ == "__main__":
    main()
