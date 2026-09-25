"""Subprocess worker: check ONE JSON value against ONE caller-supplied JSON Schema.

A ``response_format`` schema is written by whoever calls the API, and a schema
is code in all but name: jsonschema applies its ``pattern`` regexes with Python's
``re``, follows its ``$ref`` chains, and fans out over ``anyOf``. A few hundred
bytes of schema can make any of the three run for minutes or hours, and ``re``
holds the GIL for a whole match, so neither an ``async`` handler nor a worker
thread survives it. ``app/chat/structured_output.py::validate`` therefore never
evaluates a schema in its own process: it hands the pair to this module through
``src/_subprocess_runner.py``, which kills the process group when its wall-clock
bound runs out.

The evaluation must not reach beyond the two values it was given, either.
jsonschema's default registry answers a ``$ref`` that points at a URL with a
blocking HTTP GET (a ``DeprecationWarning`` and no timeout), so the validator is
built against an EMPTY ``referencing.Registry``: a reference to anything outside
the schema is unresolvable rather than fetched, while ``#/$defs/...``,
``$anchor`` and ``$id`` references inside the schema still resolve.

Contract (``src/_subprocess_runner.py``): one JSON object on stdin,
``{"instance": <any JSON value>, "schema": <JSON Schema>}``; one JSON object on
stdout, ``{"verdict": "ok" | "mismatch" | "schema" | "unevaluable", "message": str}``:

- ``ok`` — the instance satisfies the schema;
- ``mismatch`` — it does not; ``message`` is jsonschema's best-match reason;
- ``schema`` — the schema is not a valid JSON Schema;
- ``unevaluable`` — jsonschema could not evaluate the schema at all (in practice
  a ``$ref`` that resolves to nothing, or one that leaves the schema).
"""

from __future__ import annotations

import json
import sys
from typing import Any

import jsonschema
from referencing import Registry


def evaluate(instance: Any, schema: Any) -> dict[str, str]:
    """Never called in the API process: see the module docstring."""
    try:
        jsonschema.validate(instance, schema, registry=Registry())
    except jsonschema.ValidationError as exc:
        return {"verdict": "mismatch", "message": exc.message}
    except jsonschema.SchemaError as exc:
        return {"verdict": "schema", "message": exc.message}
    except Exception as exc:  # noqa: BLE001 — an arbitrary schema can make jsonschema raise anything; always answer
        return {"verdict": "unevaluable", "message": str(exc)[:300]}
    return {"verdict": "ok", "message": ""}


def main() -> None:
    args = json.load(sys.stdin)
    json.dump(evaluate(args["instance"], args["schema"]), sys.stdout)


if __name__ == "__main__":
    main()
