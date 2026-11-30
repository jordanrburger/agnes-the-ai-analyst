"""The MCP client session Agnes opens: the SDK's, with its one in-process schema check moved out.

The MCP SDK's ``ClientSession.call_tool`` checks a tool's result against the tool's
``outputSchema`` — cached from the upstream's own ``tools/list`` — with ``jsonschema.validate``, in
the calling process, on the calling event loop, against jsonschema's default registry (up to mcp
1.29; the end of this docstring covers 1.30). That schema is written by the upstream server:
admin-registered, but third-party code. A hostile or compromised one can stall the API process with
a catastrophic ``pattern`` (``re`` holds the GIL for a whole match, so a worker thread does not
help), burn CPU and memory with a ``$ref`` / ``anyOf`` fan-out that needs no regex at all, make the
API issue an HTTP GET to an address of its choosing (jsonschema answers a ``$ref`` that is a URL
with a blocking ``urlopen``, no timeout), and have it read a local JSON file and apply it as the
schema (a ``file:`` ``$ref``).

:class:`BoundedClientSession` hands the schema and the result to ``src/schema_evaluation.py``
(a child process under a bound on its CPU time and a memory cap, that resolves nothing outside the
schema it was given). Everything else the hook does — refreshing the schema cache for a tool it
has not seen, skipping a tool that declares no schema, refusing a schema'd tool that returned no
structured content — is the SDK's, kept as it was, and so are the error class and the wording of
the two failures the SDK already had. What is new is a third: a schema that could not be
evaluated (it did not finish, outgrew its memory allowance, or points outside itself), or an
evaluator that is itself down (it could not start, it crashed, or the pool it shares with every
``response_format`` check has no room for another evaluation right now), refuses the result,
cleanly, as ``RuntimeError`` like the other two. The result is never handed on unchecked because
its check could not be made. The wording says the CHECK failed, not that the
schema is at fault: a very large result that cannot be checked inside the bound (roughly 20 MB of
JSON on a fast machine, less on a slower CPU, and the same whether or not the host is busy) ends
the same way.

Every MCP session Agnes opens is built from this class, never from the SDK's
(``tests/test_mcp_output_schema_bound.py`` fails on a module that constructs or extends
``ClientSession`` itself).

The override stays necessary after an SDK upgrade: mcp 1.30 passes an explicit empty
``referencing.Registry`` to ``jsonschema.validate`` there, which closes the URL and ``file:``
``$ref`` but leaves the ``pattern`` and the fan-out running in the calling process.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from mcp import ClientSession, types

from src import mcp_call_timings, refresh_auth_cache
from src.schema_evaluation import EvaluatorUnavailable, evaluate_async

logger = logging.getLogger(__name__)

#: How much of jsonschema's reason goes into the error. It quotes the offending value, which an
#: upstream chose, and the error travels on to the logs and to the caller's 502.
_MAX_REASON_CHARS = 500


#: The refusal of a result whose check could not be made, ahead of the reason. It says the CHECK
#: failed, not that the schema is at fault.
_COULD_NOT_CHECK = "Could not check the structured content returned by tool {name} against its output schema"


_schema_namespace: ContextVar[Hashable | None] = ContextVar("mcp_tool_schema_namespace", default=None)


@contextmanager
def tool_schema_namespace(namespace: Hashable) -> Iterator[None]:
    token = _schema_namespace.set(namespace)
    try:
        yield
    finally:
        _schema_namespace.reset(token)


def _reason(message: str) -> str:
    return message if len(message) <= _MAX_REASON_CHARS else message[:_MAX_REASON_CHARS] + "..."


class BoundedClientSession(ClientSession):
    """``ClientSession`` whose tool-result check does not run in this process."""

    reply_received = False

    def expect_reply(self) -> None:
        self.reply_received = False

    async def _output_schema(self, name: str) -> Any:
        if name in self._tool_output_schemas:
            return self._tool_output_schemas[name]
        namespace = _schema_namespace.get()
        cached = refresh_auth_cache.tool_schemas_cached(namespace)
        if cached:
            found = await asyncio.to_thread(refresh_auth_cache.cached_tool_schema, namespace, name)
            if found is not refresh_auth_cache.UNLISTED:
                return found
        with mcp_call_timings.step("list_tools_ms"):
            await self.list_tools()
        if cached:
            await asyncio.to_thread(refresh_auth_cache.publish_tool_schemas, namespace, dict(self._tool_output_schemas))
        return self._tool_output_schemas.get(name, refresh_auth_cache.UNLISTED)

    async def validate_tool_result(self, name: str, result: types.CallToolResult) -> None:
        """The SDK's hook of the same name, with the ``jsonschema.validate`` call replaced by
        :func:`src.schema_evaluation.evaluate_async`. See the module docstring."""
        self.reply_received = True
        timings = mcp_call_timings.current()
        if timings is not None:
            timings.reply_received()
        output_schema = await self._output_schema(name)
        if output_schema is refresh_auth_cache.UNLISTED:
            logger.warning("Tool %s not listed by server, cannot validate any structured content", name)
            return
        if output_schema is None:
            return

        if result.structured_content is None and "structured_content" not in result.model_fields_set:
            raise RuntimeError(f"Tool {name} has an output schema but did not return structured content")

        try:
            verdict = await evaluate_async(result.structured_content, output_schema)
        except EvaluatorUnavailable as exc:
            # The evaluator itself is down (could not start, crashed): nothing was checked, and the
            # result is not handed on unchecked. Each tool call is its own attempt, so a retry is
            # the caller's to make; the words in ``exc`` are fixed (no OS message, no path).
            raise RuntimeError(f"{_COULD_NOT_CHECK.format(name=name)}: {exc}") from exc
        if verdict.kind == "ok":
            return
        if verdict.kind == "mismatch":
            raise RuntimeError(f"Invalid structured content returned by tool {name}: {_reason(verdict.message)}")
        if verdict.kind == "schema":
            raise RuntimeError(f"Invalid schema for tool {name}: {_reason(verdict.message)}")
        raise RuntimeError(f"{_COULD_NOT_CHECK.format(name=name)}: {_reason(verdict.message)}")
