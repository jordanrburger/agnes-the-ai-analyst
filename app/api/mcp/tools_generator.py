"""Generate outbound MCP tools from ``tool_registry``.

For each passthrough-mode tool registered in ``tool_registry``, register a
FastMCP tool on the given server that forwards the call to the upstream MCP
source. The exposed name + JSON input schema from the registry are surfaced
verbatim to AI clients, so the upstream tool's contract reaches Claude
Desktop / Cursor / Cline unchanged.

Materialize-mode tools are NOT registered here — they live as DuckDB tables
in ``analytics.duckdb`` and are reachable via the existing generic ``query``
and ``catalog`` tools from @mf's foundation.
"""

from __future__ import annotations

import logging
import time
import weakref
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, List, Optional

from mcp.server.mcpserver import MCPServer
from mcp.types import ListToolsResult, ToolAnnotations

from app.api.mcp_policy import SourceUrlRefused, caller_safe_upstream_error
from connectors.mcp.client import call_tool_async, exc_summary
from src.repositories import mcp_sources_repo, tool_registry_repo
from src.repositories.tool_registry import PASSTHROUGH

logger = logging.getLogger(__name__)


_JSON_TYPE_TO_PY = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
    "array": "list",
    "object": "dict",
}


_PY_IDENT_RE = __import__("re").compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _safe_ident(name: str) -> bool:
    """Reject anything that isn't a safe Python identifier — keeps exec() safe."""
    # Reserved words would shadow Python builtins (def, class, lambda, ...).
    return bool(_PY_IDENT_RE.match(name)) and not __import__("keyword").iskeyword(name)


def _source_url_refused(exc: SourceUrlRefused, source: dict[str, Any]) -> RuntimeError:
    logger.warning(
        "mcp tool call refused for source %s: url failed the runtime policy (%s)",
        source.get("id"),
        exc.reason,
    )
    return RuntimeError(f"{exc.source_name} is not configured correctly. Ask an admin to check it.")


def _active_caller(caller: Any) -> Any:
    if not isinstance(caller, str):
        return caller
    from src.repositories import users_repo

    user = users_repo().get_by_id(caller)
    return caller if user and bool(user.get("active", True)) else None


async def _forward_with_gates(
    *,
    source: Dict[str, Any],
    original_name: str,
    arguments: Dict[str, Any],
    caller: Any,
    tool_id: Optional[str],
    caller_agent_id: Optional[str] = None,
) -> str:
    """Gate, forward, and redact a single passthrough call — the transport-side
    twin of ``app/api/mcp_passthrough.invoke_passthrough_tool``.

    When ``tool_id`` is set (every production registration), this re-fetches the
    live ``tool_registry`` row and runs the SAME authorization stack the REST
    endpoint runs — ``enforce_passthrough_access`` (grant → mutating → rate
    limit) — then applies the tool's ``pii_fields`` redaction to a successful
    result, so the SSE / Streamable-HTTP transports can't forward what REST
    would refuse. Re-fetching per call (not trusting the row captured at
    registration time) means an admin toggling ``mutating`` / ``rate_limit_pm``
    / grants / ``enabled`` takes effect immediately, matching REST.

    A gate denial surfaces as a ``RuntimeError`` — FastMCP renders it as a tool
    error to the MCP client. ``tool_id=None`` skips gating entirely; it exists
    only for the caller-less direct-synthesis unit tests.
    """
    pii_fields: Optional[List[str]] = None
    caller_is_admin = False
    forward_user_id = caller if isinstance(caller, str) else None
    if tool_id is not None:
        from app.api.mcp_policy import (
            GrantDenied,
            MutatingNotAllowed,
            OwnerLoginNotLent,
            PerUserCredentialMissing,
            RateLimited,
            SignInUnavailable,
            agent_call_authority,
            credential_agent_id,
            enforce_passthrough_access,
            enforce_per_user_credential,
            enforce_personal_sign_in,
            enforce_source_url_runtime_policy,
        )
        from src.agent_credentials import AgentCredentialUnavailable
        from src.repositories import mcp_sources_repo, tool_registry_repo
        from src.repositories.tool_registry import PASSTHROUGH

        fresh = tool_registry_repo().get(tool_id)
        if fresh is None or fresh.get("mode") != PASSTHROUGH or not fresh.get("enabled", True):
            raise RuntimeError(f"passthrough tool {tool_id!r} not found or disabled")
        caller = _active_caller(caller)
        if caller_agent_id is None:
            caller_agent_id = credential_agent_id(caller)
        try:
            # A resolved agent gates as a restricted authority, never with
            # its owner's admin short-circuit — see ``agent_call_authority``.
            authority = agent_call_authority(caller, caller_agent_id)
            enforce_passthrough_access(fresh, authority)
        except (GrantDenied, MutatingNotAllowed, RateLimited) as exc:
            raise RuntimeError(str(exc)) from exc
        caller_is_admin = authority.is_admin
        forward_user_id = authority.user_id
        # Re-fetch the source row fresh too (not the one captured at
        # registration time), so an admin disabling the source or flipping its
        # scope/credentials takes effect immediately — matching the REST
        # endpoint, which re-fetches per call. The closure-captured ``source``
        # is only a fallback for the caller-less unit-test path (tool_id=None).
        live_source = mcp_sources_repo().get(fresh["source_id"])
        if live_source is None or not live_source.get("enabled", True):
            raise RuntimeError(f"upstream MCP source for tool {tool_id!r} missing or disabled")
        source = live_source
        try:
            enforce_source_url_runtime_policy(source)
        except SourceUrlRefused as exc:
            raise _source_url_refused(exc, source) from exc
        # Same pre-forward per-user credential guard the REST endpoint runs, so a
        # per_user source without the caller's own credential fails closed with
        # an actionable message rather than an opaque upstream auth error.
        try:
            forward_user_id = enforce_personal_sign_in(fresh, source, authority)
        except (OwnerLoginNotLent, GrantDenied, MutatingNotAllowed) as exc:
            raise RuntimeError(str(exc)) from exc
        try:
            enforce_per_user_credential(source, forward_user_id, agent_id=caller_agent_id)
        except PerUserCredentialMissing as exc:
            raise RuntimeError(str(exc)) from exc
        except AgentCredentialUnavailable as exc:
            raise RuntimeError(str(SignInUnavailable(source.get("name") or source["id"]))) from exc
        pii = fresh.get("pii_fields")
        pii_fields = pii if isinstance(pii, list) else None

    # ``caller_agent_id`` (resolved by the transport through
    # ``app.api.mcp_policy.credential_agent_id``): an agent holding its own
    # credential for this source forwards under it rather than its owner's.
    try:
        result = await call_tool_async(
            source,
            original_name,
            arguments=arguments,
            caller_user_id=forward_user_id,
            caller_agent_id=caller_agent_id,
        )
    except SourceUrlRefused as exc:
        raise _source_url_refused(exc, source) from exc
    except Exception as exc:
        logger.warning("mcp tool call to source %s failed: %s", source.get("id"), exc_summary(exc), exc_info=True)
        raise RuntimeError(caller_safe_upstream_error(exc, source, is_admin=caller_is_admin)) from exc
    if result.is_error:
        raise RuntimeError(f"upstream tool {original_name!r} returned error: {result.text[:300]}")
    if pii_fields:
        from app.api.mcp_policy import redact_response

        text, _ = redact_response(text=result.text, data=result.data, pii_fields=pii_fields)
        return text
    return result.text


def _make_passthrough_callable(
    source: Dict[str, Any],
    original_name: str,
    input_schema: Optional[Dict[str, Any]],
    caller_id_fn: Optional[Callable[[], Any]] = None,
    tool_id: Optional[str] = None,
    caller_agent_fn: Optional[Callable[[], Optional[str]]] = None,
) -> Callable[..., Any]:
    """Build an async callable forwarding to the upstream MCP tool.

    FastMCP infers its validation Pydantic model from the function signature,
    so a single ``**kwargs`` wrapper makes every call fail validation. We
    materialize a real signature from ``input_schema.properties`` via exec()
    — required props are positional, optional get ``= None`` defaults.

    Property names from the upstream schema are validated against a strict
    identifier regex before being inserted into the synthesized source; any
    non-identifier prop name falls back to ``**kwargs`` for that tool. This
    keeps the exec() call free of upstream-controlled syntax.

    ``tool_id`` binds the closure to its ``tool_registry`` row so every call
    runs the shared RBAC + policy gate (``_forward_with_gates``); it is always
    set by ``register_passthrough_tools``. Omitting it (unit tests only) skips
    gating.
    """
    props: Dict[str, Dict[str, Any]] = (input_schema or {}).get("properties") or {}
    required = set((input_schema or {}).get("required") or [])

    safe_props = [name for name in props if _safe_ident(name)]
    fallback_kwargs = len(safe_props) != len(props)  # any unsafe key → use **kwargs

    # NOTE: only the genuine non-identifier case takes the **kwargs wrapper.
    # An EMPTY schema (no props) must fall through to the synthesized path
    # below, which emits a valid parameterless ``async def _passthrough():``.
    # Routing empty schemas here instead makes FastMCP render a *required*
    # ``kwargs`` field, so the only valid (empty) call 422s.
    if fallback_kwargs:

        async def _passthrough(**kwargs: Any) -> str:
            return await _forward_with_gates(
                source=source,
                original_name=original_name,
                arguments=kwargs,
                caller=caller_id_fn() if caller_id_fn else None,
                tool_id=tool_id,
                caller_agent_id=caller_agent_fn() if caller_agent_fn else None,
            )

        _passthrough.__name__ = original_name
        _passthrough.__doc__ = f"Passthrough to upstream MCP tool {original_name!r}."
        return _passthrough

    # Required params must precede optional ones in the synthesized
    # signature — Python rejects `def f(opt=None, req):` as
    # SyntaxError ("non-default argument follows default argument"),
    # and the SyntaxError lands at `exec()` below, OUTSIDE the per-tool
    # try/except that wraps `add_tool` — so a single upstream schema
    # listing an optional property before a required one would crash
    # the entire `register_passthrough_tools` loop and lose every
    # passthrough tool, not just the one with the bad property order.
    # Two-pass build keeps the synthesized callable parseable
    # regardless of upstream property ordering.
    # (Devin Review on #474)
    sig_parts: List[str] = []
    for name in safe_props:
        if name in required:
            sig_parts.append(name)
    for name in safe_props:
        if name not in required:
            sig_parts.append(f"{name}=None")
    sig_str = ", ".join(sig_parts)
    arg_dict_items = ", ".join(f'"{n}": {n}' for n in safe_props)

    # ``__forward`` runs the shared gate stack, forwards, and returns the final
    # (redacted) text — so the synthesized body just assembles the non-None
    # args and returns what the gate allows.
    src = (
        f"async def _passthrough({sig_str}):\n"
        f"    raw = {{{arg_dict_items}}}\n"
        f"    args = {{k: v for k, v in raw.items() if v is not None}}\n"
        f"    return await __forward(args)\n"
    )

    async def _forward(args: Dict[str, Any]) -> str:
        return await _forward_with_gates(
            source=source,
            original_name=original_name,
            arguments=args,
            caller=caller_id_fn() if caller_id_fn else None,
            tool_id=tool_id,
            caller_agent_id=caller_agent_fn() if caller_agent_fn else None,
        )

    namespace: Dict[str, Any] = {"__forward": _forward}
    exec(src, namespace)  # noqa: S102 - synthesized source only references vetted idents
    fn = namespace["_passthrough"]
    fn.__name__ = original_name
    fn.__doc__ = f"Passthrough to upstream MCP tool {original_name!r}."
    return fn


def passthrough_annotations(mutating: Any) -> ToolAnnotations:
    """Behaviour hints for one passthrough tool, derived from ``tool_registry.mutating``.

    An MCP client that auto-approves read-only calls keys on
    ``annotations.readOnlyHint`` — the kai-agent engine's sandbox does exactly
    that, and raises a ``tool-approval-request`` for every tool without it
    (issue #2161: every passthrough search tool asked for approval on every
    call, because the passthrough registration carried no annotations at all
    while the foundation tools get theirs from ``@tool(read_only=…)``).

    ``mutating`` is the admin's recorded decision for the row (the Keboola
    chat-tools provisioning copies it from the upstream's own ``readOnlyHint``,
    recording an unannotated tool as mutating), so the hint follows the same
    flag the passthrough policy gate already enforces: a read-only row runs
    unasked, a mutating one keeps asking. Shared by the Streamable-HTTP/SSE
    servers here and the stdio mirror in ``cli/mcp/_dynamic_passthrough.py``,
    so the two surfaces cannot drift.
    """
    is_mutating = bool(mutating)
    return ToolAnnotations(read_only_hint=not is_mutating, destructive_hint=is_mutating)


_FALLBACK_OWNED: weakref.WeakKeyDictionary[Any, set[str]] = weakref.WeakKeyDictionary()


def _owned_passthrough_names(mcp_instance: Any) -> set[str]:
    owned = getattr(mcp_instance, "_agnes_passthrough_names", None)
    if owned is None:
        owned = set()
        try:
            mcp_instance._agnes_passthrough_names = owned
        except (AttributeError, TypeError):
            owned = _FALLBACK_OWNED.setdefault(mcp_instance, owned)
    return owned


def register_passthrough_tools(
    mcp_instance: MCPServer,
    caller_id_fn: Optional[Callable[[], Any]] = None,
    caller_agent_fn: Optional[Callable[[], Optional[str]]] = None,
) -> List[str]:
    """Register every enabled passthrough tool from ``tool_registry`` on ``mcp_instance``.

    ``caller_id_fn`` resolves the current caller's user id at tool-call time.
    Each transport passes its own resolver so the synthesized closures —
    registered once at startup — can still forward caller identity into
    ``call_tool_async``. Scope differs by transport: Streamable-HTTP resolves
    per tool-call POST (off ``get_access_token()``), whereas SSE resolves the
    identity bound when the ``/sse`` connection was opened (the tool executes
    in that connection's task tree; harmless under the one-token-per-connection
    usage this serves). Without a resolver, a ``scope='per_user'`` source would
    see ``caller_user_id=None`` (the caller-less materialize signal) and resolve
    to the shared credential for every authenticated caller. Omit it only where
    no caller exists.

    ``caller_agent_fn`` resolves the agent (if any) the current call runs for,
    so an agent holding its own ``agent_credentials`` row for a source forwards
    under it. Only the Streamable-HTTP transport passes one (it is what
    ``/api/kai/mcp`` bridges into); omitted, forwards behave exactly as before.

    Returns the list of exposed tool names that were registered (useful for
    logging and tests).
    """
    sources_repo = mcp_sources_repo()
    tools_repo = tool_registry_repo()

    owned = _owned_passthrough_names(mcp_instance)
    from app.api.mcp.foundation_tools import is_reserved_tool_name
    from src.wallet.access_classify import SourceClassificationUnavailable, without_purchased

    candidates = tools_repo.list_by_mode(PASSTHROUGH, enabled_only=True)
    try:
        tools = without_purchased(candidates, key="source_id")
    except SourceClassificationUnavailable:
        logger.warning("passthrough registration: source classification unavailable; each call re-checks it")
        tools = candidates
    registered: List[str] = []
    for tool in tools:
        source = sources_repo.get(tool["source_id"])
        if source is None or not source.get("enabled", True):
            logger.warning(
                "passthrough %s skipped — source %s missing/disabled", tool["exposed_name"], tool["source_id"]
            )
            continue

        exposed = tool["exposed_name"]
        taken = mcp_instance._tool_manager.get_tool(exposed) is not None
        if is_reserved_tool_name(exposed) or (taken and (exposed in registered or exposed not in owned)):
            logger.warning("passthrough %s skipped — the name is reserved for an Agnes tool; rename it", exposed)
            continue

        input_schema = tool.get("input_schema") if isinstance(tool.get("input_schema"), dict) else None
        fn = _make_passthrough_callable(
            source,
            tool["original_name"],
            input_schema,
            caller_id_fn,
            tool_id=tool["tool_id"],
            caller_agent_fn=caller_agent_fn,
        )
        description = tool.get("description") or f"Passthrough to {source['name']}.{tool['original_name']}"

        try:
            mcp_instance.add_tool(
                fn,
                name=tool["exposed_name"],
                description=description,
                annotations=passthrough_annotations(tool.get("mutating")),
            )
        except Exception:
            logger.exception("failed to register passthrough tool %s", tool["exposed_name"])
            continue

        # Surface the upstream's JSON schema verbatim — covers cases where
        # the schema has descriptions/enums/constraints richer than what we
        # can express through plain Python parameter defaults.
        if input_schema:
            registered_tool = mcp_instance._tool_manager.get_tool(tool["exposed_name"])
            if registered_tool is not None:
                try:
                    registered_tool.parameters = input_schema
                except Exception:
                    logger.exception("could not patch parameters for %s", tool["exposed_name"])

        registered.append(tool["exposed_name"])
        owned.add(tool["exposed_name"])

    if registered:
        logger.info("registered %d passthrough MCP tools: %s", len(registered), ", ".join(registered))
    return registered


def _allowed_passthrough_names(caller: Any, caller_agent_id: Optional[str] = None) -> set[str]:
    from app.api.mcp_passthrough import _visible_passthrough_tools
    from app.api.mcp_policy import agent_call_authority, credential_agent_id

    caller = _active_caller(caller)
    if caller_agent_id is None:
        caller_agent_id = credential_agent_id(caller)
    visible = _visible_passthrough_tools(agent_call_authority(caller, caller_agent_id))
    enabled_sources = {s["id"] for s in mcp_sources_repo().list_all(enabled_only=True)}
    return {t["exposed_name"] for t in visible if t.get("source_id") in enabled_sources}


def _admin_hidden_tool_names(caller_user_id: Optional[str]) -> set[str]:
    """The admin-gated foundation tools ``tools/list`` must hide from THIS
    caller — empty for an admin, all of them for everyone else.

    Invocation was already gated because each tool self-calls a route that
    requires administrator access. This closes the visibility gap:
    non-admin listings previously disclosed these tools' names, descriptions,
    and input schemas even though their calls returned 403 (issue #2475).

    The predicate mirrors ``require_admin`` exactly — live Admin-group
    membership AND the elevation consent gate — rather than re-deriving one,
    so a paused admin's listing matches what their calls would actually do.
    The restricted-principal half of that gate needs no mirror here: a
    transport that cannot express a principal resolves no caller id at all
    (an agent-session token deliberately carries no ``sub``), which lands on
    the same "not an admin" branch. Same reason an unresolved caller is
    treated as a non-admin rather than waved through.

    Fail-closed: any error resolving the caller's authority hides the family.
    A listing that is one group short costs tokens; one that is a group too
    long is the leak this exists to prevent. The ONE thing that cannot fail
    closed is not knowing the family's names at all — an unimportable
    constant leaves nothing to hide by, so that branch logs and lists them,
    exactly as the feature filter above does when its switch read blows up.
    Never raise: this runs inside ``tools/list``, and a filter that throws
    takes the whole listing with it.
    """
    try:
        from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES
    except Exception:
        logger.exception("admin tools/list filtering unavailable; listing every admin-gated tool")
        return set()

    if not caller_user_id:
        return set(ADMIN_TOOL_NAMES)
    try:
        from app.auth.access import is_user_admin
        from app.auth.elevation import elevation_paused

        if is_user_admin(caller_user_id) and not elevation_paused(caller_user_id):
            return set()
    except Exception:
        logger.exception("admin tools/list filtering failed; hiding every admin-gated tool")
    return set(ADMIN_TOOL_NAMES)


def current_admin_hidden_tool_names() -> set[str]:
    try:
        from app.api.mcp_streamable import _admin_gate_closed, _current_caller_id

        if _admin_gate_is_closed(_admin_gate_closed):
            return _admin_hidden_tool_names(None)
        caller_user_id = _current_caller_id()
        if caller_user_id:
            return _admin_hidden_tool_names(caller_user_id)
    except Exception:
        logger.exception("Streamable MCP tool_docs caller resolution failed; hiding admin tools")
        return _admin_hidden_tool_names(None)

    try:
        from app.api.mcp_http import _current_user_id

        caller_user_id = _current_user_id.get() or None
        return _admin_hidden_tool_names(caller_user_id)
    except Exception:
        logger.exception("SSE MCP tool_docs caller resolution failed; hiding admin tools")
        return _admin_hidden_tool_names(None)


def _admin_gate_is_closed(admin_closed_fn: Optional[Callable[[], bool]]) -> bool:
    if admin_closed_fn is None:
        return False
    try:
        return bool(admin_closed_fn())
    except Exception:
        logger.exception("admin gate resolution failed; hiding every admin-gated tool")
        return True


def _chat_session_hidden_tool_names(caller_may_remember_fn: Optional[Callable[[], bool]]) -> set[str]:
    from app.api.mcp.foundation_tools import CHAT_SESSION_TOOL_NAMES

    try:
        if caller_may_remember_fn is not None and caller_may_remember_fn():
            return set()
    except Exception:
        logger.exception("chat-session tools/list filtering failed; hiding the chat-session tools")
    return set(CHAT_SESSION_TOOL_NAMES)


_TOOLS_LIST_FILTER_ATTR = "_agnes_tools_list_filter"
_UNAUDITED_CALL_TOOL_ATTR = "_agnes_unaudited_call_tool"


def install_grant_filtered_list_tools(
    mcp_instance: MCPServer,
    caller_id_fn: Optional[Callable[[], Optional[str]]] = None,
    passthrough_names: Optional[Iterable[str]] = None,
    caller_agent_fn: Optional[Callable[[], Optional[str]]] = None,
    caller_may_remember_fn: Optional[Callable[[], bool]] = None,
    admin_closed_fn: Optional[Callable[[], bool]] = None,
    passthrough_caller_fn: Optional[Callable[[], Any]] = None,
) -> Callable[[], Any]:
    """Replace the FastMCP ``tools/list`` handler with one that hides
    passthrough tools the current caller has no grant on.

    The transports register every enabled passthrough tool once at startup, so
    by default ``tools/list`` advertises all of them to any authenticated
    caller — leaking tool names / descriptions / input schemas regardless of
    ``tool_grants`` (invocation is already gated by ``enforce_passthrough_policy``;
    this closes the *visibility* gap so the SSE / Streamable listing matches the
    REST ``_visible_passthrough_tools`` intersection). Foundation tools are
    never passthrough-mode, so they remain visible — except two families this
    caller could not use anyway: the ones whose feature switch is off on this
    instance (``feature_hidden_tool_names``), which would only 404, and the
    admin-gated family when the caller is not an admin
    (``_admin_hidden_tool_names``), which would only 403. Both are hidden,
    never unregistered, so a hidden tool that is called anyway still answers
    with its own gate's verdict.

    The passthrough universe is fixed at install time — pass ``passthrough_names``
    (the ``register_passthrough_tools`` return value) so we don't re-query the
    registry on every ``tools/list``. This is also what makes the request-time
    path genuinely fail closed: the set of names to potentially hide is already
    known, so a runtime error resolving the caller's grants collapses ``allowed``
    to the empty set and the *entire* known universe is dropped (never the
    unfiltered list). If ``passthrough_names`` is omitted we snapshot it once
    here at install time.
    """
    base_list_tools = mcp_instance.list_tools

    if passthrough_names is not None:
        universe = set(passthrough_names)
    else:
        try:
            universe = {t["exposed_name"] for t in tool_registry_repo().list_by_mode(PASSTHROUGH, enabled_only=True)}
        except Exception:
            # Can't determine the universe at install time → nothing to hide
            # yet, but log loudly: this is a security-visibility control.
            logger.exception("could not snapshot passthrough universe; tools/list filter disabled")
            universe = set()

    from app.api.mcp.foundation_tools import is_reserved_tool_name

    universe = {name for name in universe if not is_reserved_tool_name(name)}

    def _visible(all_tools: list[Any]) -> list[Any]:
        # Resolved once, up front: BOTH filters below key off the caller —
        # the admin one directly, the passthrough one through
        # ``_allowed_passthrough_names``. A resolver that raises is the
        # unauthenticated case as far as both are concerned (no admin tools,
        # no passthrough tools), which is the fail-closed answer.
        try:
            caller_user_id = caller_id_fn() if caller_id_fn else None
        except Exception:
            logger.exception("tools/list caller resolution failed; filtering as an unidentified caller")
            caller_user_id = None
        # Foundation tools whose feature switch is off on this instance are
        # hidden too (issue #2161: `graph_search` was offered — and its own
        # description told the agent to call it first — while every call
        # 404'd with `facts_disabled`). Evaluated per listing so a switch
        # flipped in the server-config overlay takes effect without a restart.
        try:
            from app.api.mcp.foundation_tools import feature_hidden_tool_names

            hidden = set(feature_hidden_tool_names())
        except Exception:
            logger.exception("feature-gated tools/list filtering failed; listing every foundation tool")
            hidden = set()
        hidden |= _admin_hidden_tool_names(caller_user_id)
        if _admin_gate_is_closed(admin_closed_fn):
            hidden |= _admin_hidden_tool_names(None)
        hidden |= _chat_session_hidden_tool_names(caller_may_remember_fn)
        if hidden:
            all_tools = [t for t in all_tools if t.name not in hidden]
        if not universe:
            return all_tools
        try:
            caller_agent_id = caller_agent_fn() if caller_agent_fn else None
            passthrough_caller = passthrough_caller_fn() if passthrough_caller_fn else caller_user_id
            allowed = _allowed_passthrough_names(passthrough_caller, caller_agent_id)
        except Exception:
            # Never let a filtering error expose the unfiltered list — fail
            # closed by dropping every passthrough tool in the known universe,
            # keeping foundation tools (which are never in the universe).
            logger.exception("passthrough tools/list filtering failed; hiding all passthrough tools")
            allowed = set()
        return [t for t in all_tools if t.name not in universe or t.name in allowed]

    async def _filtered_list_tools() -> list[Any]:
        return _visible(await base_list_tools())

    async def _filter_tools_list_response(ctx: Any, call_next: Callable[[Any], Any]) -> Any:
        result = await call_next(ctx)
        if ctx.method != "tools/list":
            return result
        if isinstance(result, ListToolsResult):
            return result.model_copy(update={"tools": _visible(result.tools)})
        listed = [tool for tool in result.get("tools") or [] if isinstance(tool, dict)]
        keep = {tool.name for tool in _visible([SimpleNamespace(name=entry.get("name")) for entry in listed])}
        return {**result, "tools": [entry for entry in listed if entry.get("name") in keep]}

    previous_filter = mcp_instance.__dict__.get(_TOOLS_LIST_FILTER_ATTR)
    if previous_filter in mcp_instance.middleware:
        mcp_instance.middleware.remove(previous_filter)
    mcp_instance.__dict__[_TOOLS_LIST_FILTER_ATTR] = _filter_tools_list_response
    mcp_instance.middleware.append(_filter_tools_list_response)
    return _filtered_list_tools


def install_tool_call_audit(
    mcp_instance: MCPServer,
    caller_id_fn: Optional[Callable[[], Any]] = None,
) -> Callable[..., Any]:
    """Wrap every ``tools/call`` request with one ``mcp.tool_call`` audit
    row (F2c — audit-full-coverage plan, Task 5).

    Emits ``params={"tool": name, "args_hash": hash_args(arguments)}`` —
    never the raw arguments, which may carry SQL text, filter values, or
    upstream secrets. The row is written AFTER the dispatch returns, with
    ``duration_ms`` measured around the tool itself and ``result`` set to
    ``success`` or ``error:<ExceptionClass>`` (the ``result LIKE 'error%'``
    convention ``src.audit_helpers.RESULT_CLASS_CASE_SQL`` classifies).
    Written before dispatch — as this wrapper originally did — the row's
    duration was the repository's request-start→write autofill, i.e. only
    the transport and auth gates: the observability KPIs reported a ~100 ms
    p95 for ``mcp.tool_call`` while the underlying searches took seconds.
    The exception itself propagates unchanged, so the low-level server
    still turns it into the MCP error result the client expects. Also
    stamps ``audit_context.set_client_kind("mcp")``
    before dispatching: this wrapper IS the shared session/call-resolution
    point both transports install it from, so any audit row a tool writes
    directly in its OWN process — e.g. the ``graph_search``/``graph_neighbors``/
    ``graph_claims`` tools, which call ``graph_repo()`` in-process rather than
    self-calling over HTTP (see ``_graph_caller``'s docstring in
    ``foundation_tools.py``) — is correctly attributed to this MCP call
    instead of defaulting to ``client_kind="web"``.

    ``caller_id_fn`` mirrors ``register_passthrough_tools``'s resolver — an
    unresolvable caller (no id) skips the ``mcp.tool_call`` row rather than
    writing one under ``user_id=None``, matching the fallback middleware's
    own unauthenticated-skip rule (Task 2).
    """
    base_call_tool = mcp_instance.__dict__.setdefault(_UNAUDITED_CALL_TOOL_ATTR, mcp_instance.call_tool)

    async def _audited_call_tool(name: str, arguments: Dict[str, Any], context: Any = None) -> Any:
        from src.audit_context import set_client_kind
        from src.audit_helpers import hash_args, identity_for_audit, log_safe

        set_client_kind("mcp")
        driven_by = None
        try:
            caller = caller_id_fn() if caller_id_fn else None
            caller_user_id = caller if caller is None or isinstance(caller, str) else identity_for_audit(caller)[0]
            driven_by = getattr(caller, "caller_user_id", None)
        except Exception:
            caller_user_id = None
        if not caller_user_id:
            return await base_call_tool(name, arguments, context)
        started = time.perf_counter()
        result_marker = "success"
        try:
            return await base_call_tool(name, arguments, context)
        except BaseException as exc:
            # Includes a cancelled call (client gone mid-tool): that is a
            # call that did not complete, and the row should say so.
            result_marker = f"error:{type(exc).__name__}"
            raise
        finally:
            log_safe(
                user_id=caller_user_id,
                action="mcp.tool_call",
                resource=f"mcp_tool:{name}",
                params={
                    "tool": name,
                    "args_hash": hash_args(arguments),
                    **({"driven_by": driven_by} if driven_by and driven_by != caller_user_id else {}),
                },
                result=result_marker,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )

    mcp_instance.call_tool = _audited_call_tool  # type: ignore[method-assign]
    return _audited_call_tool
