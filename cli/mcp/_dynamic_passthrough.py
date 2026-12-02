"""Dynamic registration of passthrough MCP tools on the stdio server.

Called once at ``run()`` start (see ``cli/mcp/server.py``). Behavior:

  1. ``GET /api/mcp/passthrough/tools`` to learn which tools the caller's
     groups have grants on.
  2. For each, synthesize a FastMCP tool whose body posts to
     ``/api/mcp/passthrough/tools/{tool_id}/call`` and returns the upstream
     text content.

Best-effort — any error (server unreachable, no PAT, /api/mcp/passthrough
not present on the server, schema not v61) leaves the static cowork
tools in place and logs to stderr. We never want a transient server
issue to break the stdio MCP for the analyst's session.

The synthesized signature mirrors ``app/api/mcp/tools_generator`` so AI
clients see typed parameters from the upstream JSON schema. The exec()
construction stays safe through the same strict identifier validation —
non-identifier prop names fall back to ``**kwargs`` for that tool.
"""
from __future__ import annotations

import inspect
import keyword
import logging
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from mcp.server.mcpserver.utilities.func_metadata import ArgModelBase
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import ConfigDict

from cli.v2_client import V2ClientError, api_get_json, api_post_json
from src.mcp_tool_shape import OPEN_ARGUMENTS_SCHEMA, transport_schema_code
from src.mcp_tooling import passthrough_tool_result

logger = logging.getLogger(__name__)

_PY_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _safe_ident(name: str) -> bool:
    return bool(_PY_IDENT_RE.match(name)) and not keyword.iskeyword(name)


def passthrough_annotations(mutating: Any) -> ToolAnnotations:
    """``tool_registry.mutating`` → MCP behaviour hints.

    A copy of ``app.api.mcp.tools_generator.passthrough_annotations`` — this
    module runs on the analyst's laptop and must not import the server side
    (duckdb, the repositories). ``tests/test_mcp_cli_dynamic_passthrough.py``
    pins the two to the same verdicts.
    """
    is_mutating = bool(mutating)
    return ToolAnnotations(read_only_hint=not is_mutating, destructive_hint=is_mutating)


class _AnyArguments(ArgModelBase):
    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)

    def model_dump_one_level(self) -> dict[str, Any]:
        return dict(self.model_extra or {})


def _takes_any_arguments(fn: Callable[..., Any]) -> bool:
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in inspect.signature(fn).parameters.values())


def _make_rest_passthrough_callable(
    tool_id: str,
    input_schema: Optional[Dict[str, Any]],
) -> Callable[..., Any]:
    """Return a callable that posts to ``/api/mcp/passthrough/tools/{tool_id}/call``.

    Mirrors ``tools_generator._make_passthrough_callable`` but forwards via
    HTTP REST rather than a direct ``connectors.mcp.client.call_tool_async``
    — the CLI runs on the analyst's laptop and has no DuckDB access.
    """
    schema = input_schema or {}
    props = schema.get("properties")
    raw_required = schema.get("required")
    schemaless = props is None
    if props is None:
        props = {}
    if raw_required is None:
        raw_required = []
    if not isinstance(props, dict):
        raise TypeError("input_schema.properties must be an object")
    if not isinstance(raw_required, list) or not all(isinstance(n, str) for n in raw_required):
        raise TypeError("input_schema.required must be a list of strings")
    required = set(raw_required)
    safe_props = [name for name in props if _safe_ident(name)]
    fallback_kwargs = schemaless or len(safe_props) != len(props)

    def _forward(args: Dict[str, Any]) -> CallToolResult:
        payload = {"arguments": {k: v for k, v in args.items() if v is not None}, "for_model": True}
        resp = api_post_json(f"/api/mcp/passthrough/tools/{tool_id}/call", payload)
        if resp.get("is_error"):
            raise RuntimeError(f"upstream error: {str(resp.get('text', ''))[:300]}")
        images = resp.get("images")
        return passthrough_tool_result(
            resp.get("text", ""), resp.get("data"), images if isinstance(images, list) else ()
        )

    # Empty schema (no props) must fall through to the synthesized
    # parameterless ``def _passthrough():`` below — only genuine
    # non-identifier prop names take the **kwargs wrapper. (FastMCP renders
    # **kwargs as a required field, which breaks no-arg calls.)
    if fallback_kwargs:
        def _wrap(**kwargs: Any) -> CallToolResult:
            return _forward(kwargs)

        _wrap.__name__ = tool_id.replace(".", "_")
        _wrap.__doc__ = f"Passthrough to upstream MCP tool {tool_id!r}."
        return _wrap

    # Required params must precede optional ones in the synthesized
    # signature — Python rejects `def f(opt=None, req):` as
    # SyntaxError ("non-default argument follows default argument").
    # Same fix as `app/api/mcp/tools_generator.py` (Devin Review on
    # #474); single insertion-order loop here would have crashed the
    # stdio MCP server's dynamic-tool registration loop on any upstream
    # schema listing an optional property before a required one.
    sig_parts: List[str] = []
    for name in safe_props:
        if name in required:
            sig_parts.append(name)
    for name in safe_props:
        if name not in required:
            sig_parts.append(f"{name}=None")
    sig_str = ", ".join(sig_parts)
    arg_dict_items = ", ".join(f'"{n}": {n}' for n in safe_props)
    src = (
        f"def _passthrough({sig_str}):\n"
        f"    raw = {{{arg_dict_items}}}\n"
        f"    return __forward(raw)\n"
    )
    namespace: Dict[str, Any] = {"__forward": _forward}
    exec(src, namespace)  # noqa: S102 - synthesized source references only vetted idents
    fn = namespace["_passthrough"]
    fn.__name__ = tool_id.replace(".", "_")
    fn.__doc__ = f"Passthrough to upstream MCP tool {tool_id!r}."
    return fn


@dataclass(frozen=True)
class PassthroughRegistration:
    registered: Dict[str, str] = field(default_factory=dict)
    rejected: Dict[str, str] = field(default_factory=dict)


def client_tool_name(tool: Dict[str, Any]) -> str:
    return f"{tool.get('source_name', 'src')}.{tool['exposed_name']}"


def register_passthrough_rows(mcp_instance, tools: List[Dict[str, Any]]) -> PassthroughRegistration:
    registered: Dict[str, str] = {}
    rejected: Dict[str, str] = {}
    for tool in tools:
        tool_id = tool.get("tool_id")
        exposed_name = tool.get("exposed_name")
        if not tool_id or not exposed_name:
            continue
        client_exposed = client_tool_name(tool)
        if client_exposed in registered:
            rejected[tool_id] = "name_collision"
            continue
        raw_schema = tool.get("input_schema")
        schema_code = transport_schema_code(raw_schema)
        if schema_code:
            rejected[tool_id] = schema_code
            print(f"[agnes mcp] skipped passthrough tool {client_exposed}: {schema_code}", file=sys.stderr)
            continue
        input_schema = raw_schema if isinstance(raw_schema, dict) else None
        description = tool.get("description") or (
            f"Passthrough to {tool.get('source_name', tool_id)}.{exposed_name}"
        )
        try:
            fn = _make_rest_passthrough_callable(tool_id, input_schema)
            mcp_instance.add_tool(
                fn,
                name=client_exposed,
                description=description,
                annotations=passthrough_annotations(tool.get("mutating", True)),
            )
            registered_tool = mcp_instance._tool_manager.get_tool(client_exposed)
            if registered_tool is None:
                raise RuntimeError("the tool is not in the registry after add_tool")
        except Exception as exc:
            logger.warning("could not register passthrough tool %s: %s", client_exposed, exc)
            print(
                f"[agnes mcp] skipped passthrough tool {client_exposed}: {exc}",
                file=sys.stderr,
            )
            rejected[tool_id] = "registration_failed"
            continue

        advertised = input_schema if input_schema and "properties" in input_schema else dict(OPEN_ARGUMENTS_SCHEMA)
        try:
            registered_tool.parameters = advertised
            if _takes_any_arguments(fn):
                registered_tool.fn_metadata = registered_tool.fn_metadata.model_copy(
                    update={"arg_model": _AnyArguments}
                )
        except Exception:
            pass

        registered[client_exposed] = tool_id
    return PassthroughRegistration(registered=registered, rejected=rejected)


def register_passthrough_tools(mcp_instance) -> List[str]:
    """Best-effort registration of passthrough tools on the stdio MCP server.

    Returns the list of exposed names registered. Returns ``[]`` (silently)
    on any error so a transient server issue doesn't break the static tool
    surface for the analyst's session.
    """
    try:
        tools = api_get_json("/api/mcp/passthrough/tools")
    except V2ClientError as exc:
        logger.info("passthrough list unavailable: %s", exc)
        print(f"[agnes mcp] passthrough tools unavailable: {exc}", file=sys.stderr)
        return []
    except Exception as exc:
        logger.warning("passthrough list failed: %s", exc)
        print(f"[agnes mcp] passthrough tools unavailable: {exc}", file=sys.stderr)
        return []

    if not isinstance(tools, list):
        return []

    registered = list(
        register_passthrough_rows(mcp_instance, [t for t in tools if isinstance(t, dict)]).registered
    )
    if registered:
        print(
            f"[agnes mcp] registered {len(registered)} passthrough tools: "
            f"{', '.join(registered)}",
            file=sys.stderr,
        )
    return registered


def add_source_instructions(mcp_instance) -> bool:
    try:
        payload = api_get_json("/api/mcp/passthrough/instructions")
    except V2ClientError as exc:
        logger.info("MCP Source instructions unavailable: %s", exc)
        return False
    except Exception as exc:
        logger.warning("MCP Source instructions failed: %s", exc)
        print(f"[agnes mcp] MCP Source instructions unavailable: {exc}", file=sys.stderr)
        return False
    block = payload.get("instructions") if isinstance(payload, dict) else None
    if not isinstance(block, str) or not block.strip():
        return False
    server = mcp_instance._lowlevel_server
    server.instructions = f"{server.instructions}\n\n{block}" if server.instructions else block
    return True
