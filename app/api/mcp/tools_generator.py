"""Serve outbound MCP tools from ``tool_registry``.

Passthrough-mode tools registered in ``tool_registry`` are never mounted on
the MCP server instance: ``tools/list`` and ``tools/call`` read the registry
on every request, so a tool or source registered while the server runs is
visible to the next request without a restart. The exposed name + JSON input
schema from the registry are surfaced verbatim to AI clients, so the upstream
tool's contract reaches Claude Desktop / Cursor / Cline unchanged.

Materialize-mode tools are NOT served here — they live as DuckDB tables
in ``analytics.duckdb`` and are reachable via the existing generic ``query``
and ``catalog`` tools from @mf's foundation.
"""

from __future__ import annotations

import asyncio
import hashlib
import keyword
import logging
import re
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Mapping, Optional

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.shared.exceptions import MCPError
from mcp.shared.inbound import validate_mcp_param_headers
from mcp.types import INVALID_PARAMS, CallToolResult, InitializeResult, ListToolsResult, ToolAnnotations
from mcp.types import Tool as MCPTool
from starlette.concurrency import run_in_threadpool

from app.api.mcp_policy import (
    SourceUrlRefused,
    credential_read_refusal,
    source_unavailable_text,
    tool_error_text,
    upstream_failure_text,
)
from app.chat import slack_post_approval
from connectors.mcp.client import (
    PerUserCredentialUnavailable,
    ReaderCredentialRequired,
    call_tool_async,
    exc_summary,
)
from src.artifacts.recent_opens import PRIVATE_HISTORY_READ_TOOL_NAMES, PRIVATE_HISTORY_TOOL_NAMES
from src.artifacts.action_dispatch import (
    DispatchGuard,
    DispatchRefused,
    action_recheck,
    forward_guarded,
    prepare_guard,
)
from src.mcp_tool_shape import OPEN_ARGUMENTS_SCHEMA, passthrough_schema_problem
from src.mcp_images import (
    begin_call_image_audit,
    effective_is_error,
    end_call_image_audit,
    image_policy,
    record_call_images,
    screen_images,
    with_image_summary,
)
from src.mcp_tooling import (
    cap_passthrough_result,
    missing_arguments_message,
    passthrough_tool_result,
    schema_is_closed,
    tool_result_is_error,
    unknown_arguments_message,
)
from src.repositories import mcp_sources_repo, tool_registry_repo
from src.repositories.tool_registry import PASSTHROUGH

logger = logging.getLogger(__name__)


TOOL_CHANGED_MESSAGE = "this tool changed while the call was starting; list tools again"

_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_SDK_LIST_TOOLS_ATTR = "_agnes_sdk_list_tools"
_SDK_CALL_TOOL_ATTR = "_agnes_sdk_call_tool"
_TOOLS_LIST_FILTER_ATTR = "_agnes_tools_list_filter"
_UNAUDITED_CALL_TOOL_ATTR = "_agnes_unaudited_call_tool"
_INSTRUCTION_METHODS = frozenset({"initialize", "server/discover"})


class PassthroughRefusal(RuntimeError):
    pass


def _safe_ident(name: str) -> bool:
    return bool(_SAFE_IDENT_RE.match(name)) and not keyword.iskeyword(name)


def _source_url_refused(exc: SourceUrlRefused, source: dict[str, Any]) -> PassthroughRefusal:
    logger.warning(
        "mcp tool call refused for source %s: url failed the runtime policy (%s)",
        source.get("id"),
        exc.reason,
    )
    return PassthroughRefusal(f"{exc.source_name} is not configured correctly. Ask an admin to check it.")


def _active_caller(caller: Any) -> Any:
    if not isinstance(caller, str):
        return caller
    from src.repositories import users_repo

    user = users_repo().get_by_id(caller)
    return caller if user and bool(user.get("active", True)) else None


@dataclass(frozen=True)
class _AuthorizedCall:
    source: Dict[str, Any]
    original_name: str
    arguments: Dict[str, Any]
    caller_agent_id: Optional[str]
    forward_user_id: Optional[str]
    caller_is_admin: bool
    pii_fields: Optional[List[str]]
    reader_credential_only: bool = False
    dispatch_guard: Optional[DispatchGuard] = None


_IDENTITY_FIELDS = ("source_id", "original_name", "exposed_name", "input_schema")


def _mcp_param_mismatch(schema: Any, arguments: Mapping[str, Any], headers: Any) -> None:
    if headers is None or not isinstance(schema, dict):
        return
    rejection = validate_mcp_param_headers(schema, arguments, headers)
    if rejection is not None:
        raise MCPError(code=rejection.code, message=rejection.message, data=rejection.data)


def passthrough_arguments(schema: Any, arguments: Optional[Mapping[str, Any]], tool_name: str) -> Dict[str, Any]:
    given = dict(arguments or {})
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return given
    refusal = unknown_arguments_message(tool_name, schema, given) if schema_is_closed(schema) else None
    if refusal:
        raise ToolError(refusal)
    if not all(_safe_ident(name) for name in properties):
        return given
    required = schema.get("required") if isinstance(schema, dict) else None
    missing = sorted(name for name in (required or []) if name in properties and name not in given)
    if missing:
        raise ToolError(missing_arguments_message(missing))
    return {name: value for name, value in given.items() if name in properties and value is not None}


def _note_unavailable(caller: Any, caller_agent_id: Optional[str], tool_id: str, code: str) -> None:
    try:
        from app.api.mcp_policy import agent_call_authority, credential_agent_id, note_denial

        active = _active_caller(caller)
        agent_id = caller_agent_id if caller_agent_id is not None else credential_agent_id(active)
        note_denial(agent_call_authority(active, agent_id), {"tool_id": tool_id}, code)
    except Exception:
        logger.warning("a refused passthrough call could not be recorded", exc_info=True)


def _authorize_call(
    *,
    source: Optional[Dict[str, Any]],
    original_name: Optional[str],
    arguments: Dict[str, Any],
    caller: Any,
    tool_id: Optional[str],
    caller_agent_id: Optional[str],
    row: Optional[Dict[str, Any]],
    headers: Any,
    chat_session_id: Optional[str] = None,
) -> _AuthorizedCall:
    if tool_id is None:
        return _AuthorizedCall(
            source=source or {},
            original_name=original_name or "",
            arguments=arguments,
            caller_agent_id=caller_agent_id,
            forward_user_id=caller if isinstance(caller, str) else None,
            caller_is_admin=False,
            pii_fields=None,
        )

    from app.api.mcp_policy import (
        GrantDenied,
        MutatingNotAllowed,
        OwnerLoginNotLent,
        PerUserCredentialMissing,
        RateLimited,
        SignInUnavailable,
        agent_call_authority,
        credential_agent_id,
        enforce_agent_tool_arguments,
        enforce_passthrough_access,
        enforce_per_user_credential,
        enforce_personal_sign_in,
        enforce_source_url_runtime_policy,
        forward_agent_id,
        note_denial,
    )
    from src.agent_credentials import AgentCredentialUnavailable

    fresh = tool_registry_repo().get(tool_id)
    if fresh is None or fresh.get("mode") != PASSTHROUGH or not fresh.get("enabled", True):
        _note_unavailable(caller, caller_agent_id, tool_id, "tool_unavailable")
        raise PassthroughRefusal(f"passthrough tool {tool_id!r} not found or disabled")
    if row is not None and any(row.get(name) != fresh.get(name) for name in _IDENTITY_FIELDS):
        _note_unavailable(caller, caller_agent_id, tool_id, "tool_changed")
        raise PassthroughRefusal(TOOL_CHANGED_MESSAGE)
    caller = _active_caller(caller)
    if caller_agent_id is None:
        caller_agent_id = credential_agent_id(caller)
    raw_arguments = arguments
    shaped = {"arguments": arguments}

    def validate_request() -> None:
        if row is not None:
            _mcp_param_mismatch(fresh.get("input_schema"), arguments, headers)
            shaped["arguments"] = passthrough_arguments(
                fresh.get("input_schema"), arguments, str(fresh.get("exposed_name") or tool_id)
            )

    try:
        authority = agent_call_authority(caller, caller_agent_id)
        enforce_passthrough_access(fresh, authority, validate_request)
    except (GrantDenied, MutatingNotAllowed, RateLimited) as exc:
        raise PassthroughRefusal(str(exc)) from exc
    arguments = shaped["arguments"]
    live_source = mcp_sources_repo().get(fresh["source_id"])
    if live_source is None or not live_source.get("enabled", True):
        note_denial(authority, fresh, "source_unavailable")
        raise PassthroughRefusal(
            source_unavailable_text(live_source or source, fresh["original_name"], fresh["source_id"])
        )
    try:
        enforce_source_url_runtime_policy(live_source)
    except SourceUrlRefused as exc:
        note_denial(authority, fresh, "SourceUrlRefused")
        raise _source_url_refused(exc, live_source) from exc
    try:
        forward_user_id = enforce_personal_sign_in(fresh, live_source, authority)
    except (OwnerLoginNotLent, GrantDenied, MutatingNotAllowed) as exc:
        raise PassthroughRefusal(str(exc)) from exc
    slack_post = slack_post_approval.is_slack_post(live_source, fresh)
    forwarded_agent_id = None if slack_post else forward_agent_id(authority, caller_agent_id)
    try:
        enforce_per_user_credential(live_source, forward_user_id, agent_id=forwarded_agent_id)
    except PerUserCredentialMissing as exc:
        note_denial(authority, fresh, "PerUserCredentialMissing")
        raise PassthroughRefusal(str(exc)) from exc
    except AgentCredentialUnavailable as exc:
        note_denial(authority, fresh, "AgentCredentialUnavailable")
        raise PassthroughRefusal(str(SignInUnavailable(live_source.get("name") or live_source["id"]))) from exc
    except PerUserCredentialUnavailable as exc:
        note_denial(authority, fresh, "PerUserCredentialUnavailable")
        raise PassthroughRefusal(credential_read_refusal(live_source)) from exc
    if slack_post:
        try:
            arguments = slack_post_approval.post_arguments(fresh, raw_arguments)
        except slack_post_approval.InvalidPostArguments as exc:
            note_denial(authority, fresh, "slack_post_invalid_arguments")
            raise PassthroughRefusal(str(exc)) from exc
    try:
        enforce_agent_tool_arguments(fresh, authority, arguments)
    except GrantDenied as exc:
        raise PassthroughRefusal(str(exc)) from exc
    try:
        guard = prepare_guard(authority, fresh, live_source, arguments, action_recheck(authority))
    except DispatchRefused as exc:
        raise PassthroughRefusal(exc.message) from exc
    if slack_post and not slack_post_approval.take(
        live_source,
        fresh,
        arguments,
        session_id=chat_session_id,
        user_id=forward_user_id,
        actor_user_id=authority.rate_limit_user_id,
    ):
        note_denial(authority, fresh, "slack_post_approval_required")
        raise PassthroughRefusal(slack_post_approval.REFUSAL)
    pii = fresh.get("pii_fields")
    return _AuthorizedCall(
        source=live_source,
        original_name=fresh["original_name"],
        arguments=guard.arguments if guard is not None else arguments,
        caller_agent_id=forwarded_agent_id,
        forward_user_id=forward_user_id,
        caller_is_admin=authority.is_admin,
        pii_fields=pii if isinstance(pii, list) else None,
        reader_credential_only=authority.action_mode or slack_post,
        dispatch_guard=guard,
    )


def _redacted_error_body(result: Any, pii_fields: List[str]) -> str:
    import json

    from app.api.mcp_policy import redact_response

    scrubbed = result.error_document
    if scrubbed is None:
        return ""
    try:
        data = json.loads(scrubbed)
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, (dict, list)):
        return ""
    redacted, _ = redact_response(text=scrubbed, data=data, pii_fields=pii_fields)
    return redacted


async def _forward_with_gates(
    *,
    arguments: Dict[str, Any],
    caller: Any,
    tool_id: Optional[str],
    source: Optional[Dict[str, Any]] = None,
    original_name: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
    row: Optional[Dict[str, Any]] = None,
    headers: Any = None,
    chat_session_id: Optional[str] = None,
) -> CallToolResult:
    call = await asyncio.to_thread(
        _authorize_call,
        source=source,
        original_name=original_name,
        arguments=arguments,
        caller=caller,
        tool_id=tool_id,
        caller_agent_id=caller_agent_id,
        row=row,
        headers=headers,
        chat_session_id=chat_session_id,
    )
    images_policy = image_policy()
    try:
        result = await forward_guarded(
            call.dispatch_guard,
            lambda before_call: call_tool_async(
                call.source,
                call.original_name,
                arguments=call.arguments,
                caller_user_id=call.forward_user_id,
                caller_agent_id=call.caller_agent_id,
                **({"before_call": before_call} if before_call is not None else {}),
                **({"reader_credential_only": True} if call.reader_credential_only else {}),
            ),
        )
    except DispatchRefused as exc:
        raise PassthroughRefusal(exc.message) from exc
    except SourceUrlRefused as exc:
        raise _source_url_refused(exc, call.source) from exc
    except PerUserCredentialUnavailable as exc:
        raise PassthroughRefusal(credential_read_refusal(call.source)) from exc
    except ReaderCredentialRequired as exc:
        from app.api.mcp_policy import PerUserCredentialMissing

        raise PassthroughRefusal(
            str(
                PerUserCredentialMissing(
                    source_label=call.source.get("name") or call.source["id"],
                    source_id=call.source["id"],
                    oauth=(call.source.get("auth_method") or "").lower() == "oauth",
                )
            )
        ) from exc
    except Exception as exc:
        logger.warning("mcp tool call to source %s failed: %s", call.source.get("id"), exc_summary(exc), exc_info=True)
        raise PassthroughRefusal(upstream_failure_text(exc, call.source, is_admin=call.caller_is_admin)) from exc
    images = await screen_images(
        result, pii_fields=call.pii_fields, is_error=effective_is_error(result), policy=images_policy
    )
    record_call_images(images)
    if result.is_error:
        error_body = result.text
        error_scrubbed = result.error_text
        if call.pii_fields:
            error_body = _redacted_error_body(result, call.pii_fields)
            error_scrubbed = error_body
        raise PassthroughRefusal(
            tool_error_text(
                call.source,
                call.original_name,
                error_body,
                is_admin=call.caller_is_admin,
                scrubbed=error_scrubbed,
            )
        )
    text, data = result.text, result.data
    if call.pii_fields:
        from app.api.mcp_policy import redact_response

        text, data = redact_response(text=result.text, data=result.data, pii_fields=call.pii_fields)
    text = _with_embedded_files(text, result.resource_text, masked=bool(call.pii_fields))
    text, data = await asyncio.to_thread(cap_passthrough_result, text, data, tool_name=call.original_name)
    return passthrough_tool_result(with_image_summary(text, images, tool_name=call.original_name), data, images.wire())


EMBEDDED_FILE_WITHHELD = (
    "[An embedded file was left out: this tool has masked fields, and fields inside a file cannot be masked.]"
)


def _with_embedded_files(text: str, resource_text: str, *, masked: bool) -> str:
    if not resource_text:
        return text
    addition = EMBEDDED_FILE_WITHHELD if masked else resource_text
    return f"{text}\n{addition}" if text else addition


def passthrough_annotations(mutating: Any) -> ToolAnnotations:
    """Behaviour hints for one passthrough tool, derived from ``tool_registry.mutating``.

    An MCP client that auto-approves read-only calls keys on
    ``annotations.readOnlyHint`` — a sandbox gate does exactly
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


@dataclass(frozen=True)
class PassthroughCatalog:
    serveable: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    by_tool_id: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    skipped: Dict[str, str] = field(default_factory=dict)
    sources: Dict[str, Dict[str, Any]] = field(default_factory=dict)


def _registration_order(row: Dict[str, Any]) -> tuple[str, str]:
    return (str(row.get("created_at") or ""), row["tool_id"])


def passthrough_catalog(is_taken: Optional[Callable[[str], bool]] = None) -> PassthroughCatalog:
    from app.api.mcp.foundation_tools import is_reserved_tool_name
    from src.wallet.access_classify import SourceClassificationUnavailable, purchased_source_ids

    rows = tool_registry_repo().list_by_mode(PASSTHROUGH, enabled_only=True)
    if not rows:
        return PassthroughCatalog()
    sources = {source["id"]: source for source in mcp_sources_repo().list_all()}
    try:
        purchased = purchased_source_ids()
    except SourceClassificationUnavailable:
        logger.warning("passthrough catalog: source classification unavailable; each call re-checks it")
        purchased = frozenset()
    skipped: Dict[str, str] = {}
    contenders: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        source = sources.get(row["source_id"])
        exposed = row["exposed_name"]
        if source is None:
            skipped[row["tool_id"]] = "source_missing"
        elif not source.get("enabled", True):
            skipped[row["tool_id"]] = "source_disabled"
        elif row["source_id"] in purchased:
            skipped[row["tool_id"]] = "purchased_access"
        elif passthrough_schema_problem(row.get("input_schema")):
            skipped[row["tool_id"]] = "schema_invalid"
        elif is_reserved_tool_name(exposed) or (is_taken is not None and is_taken(exposed)):
            skipped[row["tool_id"]] = "name_reserved"
        else:
            contenders.setdefault(exposed, []).append(row)
    serveable: Dict[str, Dict[str, Any]] = {}
    for exposed, group in contenders.items():
        winner, *losers = sorted(group, key=_registration_order)
        serveable[exposed] = winner
        for loser in losers:
            skipped[loser["tool_id"]] = "name_collision"
    if skipped:
        logger.info("passthrough catalog: %d tool(s) not served: %s", len(skipped), skipped)
    return PassthroughCatalog(
        serveable=serveable,
        by_tool_id={row["tool_id"]: row for row in serveable.values()},
        skipped=skipped,
        sources=sources,
    )


def passthrough_mcp_tool(
    row: Dict[str, Any], source_name: Optional[str] = None, *, source: Optional[Dict[str, Any]] = None
) -> MCPTool:
    from app.services.slack_mcp import description

    schema = row.get("input_schema") if isinstance(row.get("input_schema"), dict) else None
    base = row.get("description") or f"Passthrough to {source_name or row['source_id']}.{row['original_name']}"
    return MCPTool(
        name=row["exposed_name"],
        description=description(source or {}, row, base) or base,
        input_schema=schema or dict(OPEN_ARGUMENTS_SCHEMA),
        annotations=passthrough_annotations(row.get("mutating")),
    )


def http_members(catalog: PassthroughCatalog, authority: Any) -> List[Dict[str, Any]]:
    from app.api.mcp_passthrough import _visible_passthrough_tools

    if not catalog.by_tool_id:
        return []
    visible = _visible_passthrough_tools(
        authority,
        catalog_rows=list(catalog.by_tool_id.values()),
        sources=catalog.sources,
    )
    return [catalog.by_tool_id[tool["tool_id"]] for tool in visible if tool.get("tool_id") in catalog.by_tool_id]


def _visible_catalog_rows(
    catalog: PassthroughCatalog, caller: Any, caller_agent_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    from app.api.mcp_policy import agent_call_authority, credential_agent_id

    if not catalog.by_tool_id:
        return []
    caller = _active_caller(caller)
    if caller_agent_id is None:
        caller_agent_id = credential_agent_id(caller)
    return http_members(catalog, agent_call_authority(caller, caller_agent_id))


def _allowed_passthrough_names(caller: Any, caller_agent_id: Optional[str] = None) -> set[str]:
    return {row["exposed_name"] for row in _visible_catalog_rows(passthrough_catalog(), caller, caller_agent_id)}


def _admin_hidden_tool_names(caller_user_id: Optional[str]) -> set[str]:
    """The predicate mirrors ``require_admin`` exactly — live Admin-group
    membership AND the elevation consent gate — rather than re-deriving one,
    so a paused admin's listing matches what their calls would actually do.
    The restricted-principal half of that gate needs no mirror here: a
    transport that cannot express a principal resolves no caller id at all
    (an agent-session token deliberately carries no ``sub``), which lands on
    the same "not an admin" branch. Same reason an unresolved caller is
    treated as a non-admin rather than waved through.

    With super admin mode on, the audit log tools follow
    ``require_audit_log_access`` instead.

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
        from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES, AUDIT_LOG_TOOL_NAMES
    except Exception:
        logger.exception("admin tools/list filtering unavailable; listing every admin-gated tool")
        return set()

    if not caller_user_id:
        return set(ADMIN_TOOL_NAMES)
    try:
        from app.auth.access import is_user_admin
        from app.auth.elevation import elevation_paused
        from app.auth.super_admin import can_read_audit_log, super_admin_mode

        admin = is_user_admin(caller_user_id) and not elevation_paused(caller_user_id)
        hidden = set() if admin else set(ADMIN_TOOL_NAMES)
        if not super_admin_mode():
            return hidden
        if can_read_audit_log(caller_user_id):
            return hidden - AUDIT_LOG_TOOL_NAMES
        return hidden | AUDIT_LOG_TOOL_NAMES
    except Exception:
        logger.exception("admin tools/list filtering failed; hiding every admin-gated tool")
    return set(ADMIN_TOOL_NAMES)


def _delegation_hidden_tool_names(in_artifact_conversation_fn: Optional[Callable[[], bool]]) -> set[str]:
    from app.chat.artifact_delegation_guard import AGENT_DELEGATION_TOOL_NAMES

    if in_artifact_conversation_fn is None:
        return set()
    try:
        if not in_artifact_conversation_fn():
            return set()
    except Exception:
        logger.exception("delegation tools/list filtering failed; hiding the delegation tools")
    return set(AGENT_DELEGATION_TOOL_NAMES)


def _graph_hidden_tool_names(graph_disabled_fn: Optional[Callable[[], bool]]) -> set[str]:
    from app.api.mcp.foundation_tools import GRAPH_TOOL_NAMES

    if graph_disabled_fn is None:
        return set()
    try:
        if not graph_disabled_fn():
            return set()
    except Exception:
        logger.exception("graph tools/list filtering failed; hiding the graph tools")
    return set(GRAPH_TOOL_NAMES)


def current_admin_hidden_tool_names(mcp_instance: Optional[MCPServer] = None) -> set[str]:
    try:
        from app.api.mcp_streamable import _admin_gate_closed, _admin_reads_only, _current_caller_id

        if _admin_gate_is_closed(_admin_gate_closed):
            return _admin_hidden_tool_names(None)
        caller_user_id = _current_caller_id()
        if caller_user_id and _admin_gate_reads_only(_admin_reads_only):
            writes = (
                _admin_write_tool_names(mcp_instance)
                - _noted_admin_write_tool_names(mcp_instance, _chat_admin_writes_open)
                if mcp_instance is not None
                else _admin_hidden_tool_names(None)
            )
            return _lifted_admin_hidden_tool_names(caller_user_id) | writes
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


def _admin_gate_reads_only(admin_reads_only_fn: Optional[Callable[[], bool]]) -> bool:
    if admin_reads_only_fn is None:
        return False
    try:
        return bool(admin_reads_only_fn())
    except Exception:
        logger.exception("admin read resolution failed; listing no admin tools for a chat")
        return False


def _lifted_admin_hidden_tool_names(caller_user_id: Optional[str]) -> set[str]:
    from app.auth.admin_gate import run_with_gate_state

    return run_with_gate_state(None, _admin_hidden_tool_names, caller_user_id)


def _read_only_names(tools: list[Any]) -> frozenset[str]:
    return frozenset(
        tool.name for tool in tools if getattr(getattr(tool, "annotations", None), "read_only_hint", None) is True
    )


def _admin_write_tool_names(mcp_instance: MCPServer) -> set[str]:
    try:
        from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

        return set(ADMIN_TOOL_NAMES) - _read_only_names(mcp_instance._tool_manager.list_tools())
    except Exception:
        logger.exception("admin write tools/list filtering failed; hiding every admin-gated tool")
        return _admin_hidden_tool_names(None)


ADMIN_CHANGE_CARD_NOTE = "Some changes wait for the person on a card in the chat."
ADMIN_CHANGE_WAIT_TOOL = "admin_change_wait"


def _chat_admin_writes_open() -> bool:
    try:
        from mcp.server.auth.middleware.auth_context import get_access_token

        from app.auth.admin_gate import chat_admin_change_eligibility
        from app.auth.jwt import verify_token
        from app.auth.mcp_oauth import NATIVE_SANDBOX_BROKER_CLIENT_ID

        access = get_access_token()
        if access is None or not access.token or getattr(access, "client_id", None) != NATIVE_SANDBOX_BROKER_CLIENT_ID:
            return False
        return chat_admin_change_eligibility(verify_token(access.token), "POST") == "eligible"
    except Exception:
        logger.exception("admin write eligibility failed; listing no admin write tools for a chat")
        return False


def _call_writes_open(admin_writes_open_fn: Optional[Callable[[], bool]]) -> bool:
    if admin_writes_open_fn is None:
        return False
    try:
        return bool(admin_writes_open_fn())
    except Exception:
        logger.exception("admin write eligibility failed; listing no admin write tools for a chat")
        return False


def _noted_admin_write_tool_names(
    mcp_instance: MCPServer, admin_writes_open_fn: Optional[Callable[[], bool]]
) -> set[str]:
    if not _call_writes_open(admin_writes_open_fn):
        return set()
    try:
        return _policy_listed_admin_write_tool_names() & _admin_write_tool_names(mcp_instance)
    except Exception:
        logger.exception("admin write tool policy listing failed; listing no admin write tools for a chat")
        return set()


def _policy_listed_admin_write_tool_names() -> set[str]:
    from src.chat_admin_categories import ADMIN_WRITE_TOOL_CATEGORIES
    from src.chat_admin_policy import policy_for

    return {
        name
        for name, categories in ADMIN_WRITE_TOOL_CATEGORIES.items()
        if any(policy_for(category) != "deny" for category in categories)
    }


def _with_card_note(tool: Any) -> Any:
    description = getattr(tool, "description", None) or ""
    if ADMIN_CHANGE_CARD_NOTE in description or not hasattr(tool, "model_copy"):
        return tool
    return tool.model_copy(update={"description": f"{description} {ADMIN_CHANGE_CARD_NOTE}".strip()})


def _chat_session_hidden_tool_names(caller_may_remember_fn: Optional[Callable[[], bool]]) -> set[str]:
    from app.api.mcp.foundation_tools import CHAT_SESSION_TOOL_NAMES

    try:
        if caller_may_remember_fn is not None and caller_may_remember_fn():
            return set()
    except Exception:
        logger.exception("chat-session tools/list filtering failed; hiding the chat-session tools")
    return set(CHAT_SESSION_TOOL_NAMES)


def _personal_history_hidden_tool_names(caller_may_search_fn: Optional[Callable[[], bool]]) -> set[str]:
    from app.api.mcp.foundation_tools import PERSONAL_HISTORY_TOOL_NAMES

    try:
        if caller_may_search_fn is not None and caller_may_search_fn():
            return set()
    except Exception:
        logger.exception("personal-history tools/list filtering failed; hiding the conversation search")
    return set(PERSONAL_HISTORY_TOOL_NAMES)


def _knowledge_repository_hidden_tool_names(caller_may_read_repository_fn: Optional[Callable[[], bool]]) -> set[str]:
    from app.api.mcp.foundation_tools import KNOWLEDGE_REPOSITORY_TOOL_NAMES, OWNER_SHARE_TOOL_NAMES

    try:
        if caller_may_read_repository_fn is not None and caller_may_read_repository_fn():
            return set()
    except Exception:
        logger.exception("knowledge repository tools/list filtering failed; hiding the repository tools")
    return set(KNOWLEDGE_REPOSITORY_TOOL_NAMES | OWNER_SHARE_TOOL_NAMES)


def _shared_knowledge_hidden_tool_names(caller_has_shared_notes_fn: Optional[Callable[[], bool]]) -> set[str]:
    from app.api.mcp.foundation_tools import SHARED_KNOWLEDGE_TOOL_NAMES

    try:
        if caller_has_shared_notes_fn is not None and caller_has_shared_notes_fn():
            return set()
    except Exception:
        logger.exception("shared knowledge tools/list filtering failed; hiding the shared-with-me tools")
    return set(SHARED_KNOWLEDGE_TOOL_NAMES)


def _interactive_session_hidden_tool_names(caller_has_interactive_session_fn: Optional[Callable[[], bool]]) -> set[str]:
    from app.api.mcp.foundation_tools import INTERACTIVE_SESSION_ONLY_TOOL_NAMES

    try:
        if caller_has_interactive_session_fn is not None and caller_has_interactive_session_fn():
            return set()
    except Exception:
        logger.exception("interactive-session tools/list filtering failed; hiding the session-only tools")
    return set(INTERACTIVE_SESSION_ONLY_TOOL_NAMES)


def _person_agent_tools_open(caller_is_person_fn: Callable[[], bool] | None) -> bool:
    from src.agent_chat_setup.switch import enabled

    try:
        return enabled() and caller_is_person_fn is not None and caller_is_person_fn()
    except Exception:
        logger.exception("person agent tools/list filtering failed; hiding agent_create and agent_update")
        return False


def _person_agent_hidden_tool_names(
    caller_has_interactive_session_fn: Callable[[], bool] | None,
    caller_is_person_fn: Callable[[], bool] | None,
) -> set[str]:
    from app.api.mcp.foundation_tools import PERSON_AGENT_TOOL_NAMES

    session_hidden = _interactive_session_hidden_tool_names(caller_has_interactive_session_fn)
    if _person_agent_tools_open(caller_is_person_fn):
        return session_hidden - PERSON_AGENT_TOOL_NAMES
    return session_hidden | (PERSON_AGENT_TOOL_NAMES - {"agent_duplicate"})


def _person_parity_hidden_tool_names(caller_is_person_fn: Callable[[], bool] | None) -> set[str]:
    from app.api.mcp.foundation_tools import PERSON_PARITY_TOOL_NAMES

    try:
        if caller_is_person_fn is not None and caller_is_person_fn():
            return set()
    except Exception:
        logger.exception("person parity tools/list filtering failed; hiding the person-only agent tools")
    return set(PERSON_PARITY_TOOL_NAMES)


def _agent_computer_hidden_tool_names(caller_is_person_fn: Callable[[], bool] | None) -> set[str]:
    from app.api.mcp.foundation_tools import AGENT_COMPUTER_TOOL_NAMES

    try:
        if caller_is_person_fn is not None and caller_is_person_fn():
            return set()
    except Exception:
        logger.exception("agent computer tools/list filtering failed; hiding the person-only computer tools")
    return set(AGENT_COMPUTER_TOOL_NAMES)


def _request_headers(context: Any) -> Any:
    try:
        headers = context.transport.headers
    except Exception:
        headers = None
    if headers is not None:
        return headers
    try:
        return context.request_context.request.headers
    except Exception:
        return None


class EdgeToolNotAllowed(MCPError):
    def __init__(self, name: str) -> None:
        super().__init__(INVALID_PARAMS, f"Unknown tool: {name}. This tool is not available to this client.")


def _edge_call_is_active() -> bool:
    from app.auth.mcp_edge_identity import current_call_is_edge

    return current_call_is_edge()


def _edge_permits(hidden: set[str]) -> Callable[[str], bool]:
    from app.auth.mcp_edge_identity import load

    allowlist = frozenset(load().tool_allowlist)
    return lambda name: name not in hidden and (not allowlist or name in allowlist)


def _edge_audit_params(context: Any) -> dict[str, str]:
    from app.auth.mcp_edge_identity import identity_from_scope

    try:
        scope = context.request_context.request.scope
    except AttributeError:
        return {}
    identity = identity_from_scope(scope)
    if identity is None:
        return {}
    params = {"edge_subject": identity.subject, "edge_request_id": identity.request_id}
    if identity.client_ip:
        params["edge_client_ip"] = identity.client_ip
    return params


def _foundation_hidden(
    caller_id_fn: Optional[Callable[[], Optional[str]]],
    caller_may_remember_fn: Optional[Callable[[], bool]],
    admin_closed_fn: Optional[Callable[[], bool]],
    caller_in_artifact_chat_fn: Optional[Callable[[], bool]] = None,
    caller_graph_disabled_fn: Optional[Callable[[], bool]] = None,
    caller_may_search_fn: Optional[Callable[[], bool]] = None,
    caller_may_read_repository_fn: Optional[Callable[[], bool]] = None,
    caller_has_interactive_session_fn: Optional[Callable[[], bool]] = None,
    caller_has_shared_notes_fn: Optional[Callable[[], bool]] = None,
    caller_is_person_fn: Callable[[], bool] | None = None,
    admin_reads_only_fn: Optional[Callable[[], bool]] = None,
    admin_writes_open_fn: Optional[Callable[[], bool]] = None,
) -> set[str]:
    try:
        caller_user_id = caller_id_fn() if caller_id_fn else None
    except Exception:
        logger.exception("tools/list caller resolution failed; filtering as an unidentified caller")
        caller_user_id = None
    try:
        from app.api.mcp.foundation_tools import feature_hidden_tool_names

        hidden = set(feature_hidden_tool_names())
    except Exception:
        logger.exception("feature-gated tools/list filtering failed; listing every foundation tool")
        hidden = set()
    if not _admin_gate_is_closed(admin_closed_fn) and _admin_gate_reads_only(admin_reads_only_fn):
        hidden |= _lifted_admin_hidden_tool_names(caller_user_id)
    else:
        hidden |= _admin_hidden_tool_names(caller_user_id)
    if _admin_gate_is_closed(admin_closed_fn):
        hidden |= _admin_hidden_tool_names(None)
    hidden |= _chat_session_hidden_tool_names(caller_may_remember_fn)
    hidden |= _personal_history_hidden_tool_names(caller_may_search_fn)
    hidden |= _knowledge_repository_hidden_tool_names(caller_may_read_repository_fn)
    hidden |= _shared_knowledge_hidden_tool_names(caller_has_shared_notes_fn)
    hidden |= _delegation_hidden_tool_names(caller_in_artifact_chat_fn)
    hidden |= _graph_hidden_tool_names(caller_graph_disabled_fn)
    hidden |= _person_agent_hidden_tool_names(caller_has_interactive_session_fn, caller_is_person_fn)
    hidden |= _person_parity_hidden_tool_names(caller_is_person_fn)
    hidden |= _agent_computer_hidden_tool_names(caller_is_person_fn)
    if not _call_writes_open(admin_writes_open_fn):
        hidden.add(ADMIN_CHANGE_WAIT_TOOL)
    return hidden


def install_passthrough(
    mcp_instance: MCPServer,
    caller_id_fn: Optional[Callable[[], Any]] = None,
    caller_agent_fn: Optional[Callable[[], Optional[str]]] = None,
    caller_may_remember_fn: Optional[Callable[[], bool]] = None,
    caller_in_artifact_chat_fn: Optional[Callable[[], bool]] = None,
    admin_closed_fn: Optional[Callable[[], bool]] = None,
    passthrough_caller_fn: Optional[Callable[[], Any]] = None,
    caller_graph_disabled_fn: Optional[Callable[[], bool]] = None,
    caller_may_search_fn: Optional[Callable[[], bool]] = None,
    caller_may_read_repository_fn: Optional[Callable[[], bool]] = None,
    caller_has_interactive_session_fn: Optional[Callable[[], bool]] = None,
    caller_has_shared_notes_fn: Optional[Callable[[], bool]] = None,
    caller_is_person_fn: Callable[[], bool] | None = None,
    admin_reads_only_fn: Optional[Callable[[], bool]] = None,
    admin_writes_open_fn: Optional[Callable[[], bool]] = None,
    chat_session_fn: Optional[Callable[[], Optional[str]]] = None,
) -> Callable[[], Any]:
    writes_open_fn = admin_writes_open_fn or _chat_admin_writes_open
    sdk_list_tools = mcp_instance.__dict__.setdefault(_SDK_LIST_TOOLS_ATTR, mcp_instance.list_tools)
    sdk_call_tool = mcp_instance.__dict__.setdefault(
        _SDK_CALL_TOOL_ATTR, mcp_instance.__dict__.get(_UNAUDITED_CALL_TOOL_ATTR, mcp_instance.call_tool)
    )

    def _is_foundation(name: str) -> bool:
        return mcp_instance._tool_manager.get_tool(name) is not None

    def _caller() -> Any:
        if passthrough_caller_fn is not None:
            return passthrough_caller_fn()
        return caller_id_fn() if caller_id_fn else None

    def _passthrough_tools() -> list[MCPTool]:
        try:
            caller = _caller()
            caller_agent_id = caller_agent_fn() if caller_agent_fn else None
            catalog = passthrough_catalog(_is_foundation)
            rows = _visible_catalog_rows(catalog, caller, caller_agent_id)
            return [
                passthrough_mcp_tool(row, source.get("name"), source=source)
                for row in rows
                if (source := catalog.sources.get(row["source_id"])) is not None
            ]
        except Exception:
            logger.exception("passthrough tools/list failed; listing no passthrough tools")
            return []

    def _source_instructions() -> str:
        from src import mcp_source_instructions

        if not mcp_source_instructions.enabled():
            return ""
        caller_agent_id = caller_agent_fn() if caller_agent_fn else None
        catalog = passthrough_catalog(_is_foundation)
        rows = _visible_catalog_rows(catalog, _caller(), caller_agent_id)
        names = {sid: str(source.get("name") or sid) for sid, source in catalog.sources.items()}
        return mcp_source_instructions.block_for(mcp_source_instructions.visible_sources(rows, names, prefixed=False))

    def _hidden() -> set[str]:
        return _foundation_hidden(
            caller_id_fn,
            caller_may_remember_fn,
            admin_closed_fn,
            caller_in_artifact_chat_fn,
            caller_graph_disabled_fn,
            caller_may_search_fn,
            caller_may_read_repository_fn,
            caller_has_interactive_session_fn,
            caller_has_shared_notes_fn,
            caller_is_person_fn,
            admin_reads_only_fn,
            writes_open_fn,
        )

    def _listed_write_names() -> set[str]:
        if not _admin_gate_reads_only(admin_reads_only_fn):
            return set()
        return _noted_admin_write_tool_names(mcp_instance, writes_open_fn)

    def _visible(tools: list[Any]) -> list[Any]:
        hidden = _hidden()
        noted: set[str] = set()
        if _admin_gate_reads_only(admin_reads_only_fn):
            noted = _listed_write_names()
            hidden |= _admin_write_tool_names(mcp_instance) - noted
        kept = [tool for tool in tools if tool.name not in hidden] if hidden else tools
        return [_with_card_note(tool) if tool.name in noted else tool for tool in kept] if noted else kept

    def _edge_visible(tools: list[Any]) -> list[Any]:
        permits = _edge_permits(_hidden())
        return [tool for tool in tools if permits(tool.name)]

    def _edge_may_call(name: str) -> bool:
        return _edge_permits(_hidden())(name)

    def _list(all_tools: list[Any]) -> list[Any]:
        if _edge_call_is_active():
            return _edge_visible(all_tools + _passthrough_tools())
        return _visible(all_tools) + (_passthrough_tools())

    async def _filtered_list_tools() -> list[Any]:
        return await asyncio.to_thread(_list, await sdk_list_tools())

    async def _list_tools() -> list[Any]:
        sdk_tools = await sdk_list_tools()
        return sdk_tools + await asyncio.to_thread(_passthrough_tools)

    def _outside_text_call() -> bool:
        from mcp.server.auth.middleware.auth_context import get_access_token

        from src.source_access.outside_text import token_is_outside_text

        access = get_access_token()
        return access is not None and token_is_outside_text(access.token)

    async def _call_passthrough(
        name: str, row: Dict[str, Any], arguments: Dict[str, Any], context: Any
    ) -> CallToolResult:
        if await asyncio.to_thread(_outside_text_call):
            from src.source_access.outside_text import REFUSAL_MESSAGE

            raise ToolError(REFUSAL_MESSAGE)
        try:
            return await _forward_with_gates(
                arguments=arguments,
                caller=await asyncio.to_thread(_caller),
                tool_id=row["tool_id"],
                caller_agent_id=caller_agent_fn() if caller_agent_fn else None,
                row=row,
                headers=_request_headers(context),
                chat_session_id=_chat_session_of(chat_session_fn),
            )
        except (ToolError, MCPError):
            raise
        except PassthroughRefusal as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:
            raise UnexpectedToolError(f"Error executing tool {name}") from exc

    async def _call_tool(name: str, arguments: Dict[str, Any], context: Any = None) -> Any:
        if _edge_call_is_active() and not await asyncio.to_thread(_edge_may_call, name):
            raise EdgeToolNotAllowed(name)
        if _is_foundation(name):
            return await sdk_call_tool(name, arguments, context)
        try:
            row = (await asyncio.to_thread(passthrough_catalog, _is_foundation)).serveable.get(name)
        except Exception as exc:
            logger.exception("passthrough tools/call could not read the registry")
            raise UnexpectedToolError(f"Error executing tool {name}") from exc
        if row is None:
            return await sdk_call_tool(name, arguments, context)
        return await _call_passthrough(name, row, arguments or {}, context)

    async def _filter_tools_list_response(ctx: Any, call_next: Callable[[Any], Any]) -> Any:
        result = await call_next(ctx)
        if ctx.method in _INSTRUCTION_METHODS:
            return await _add_source_instructions(result)
        if ctx.method != "tools/list":
            return result

        edge = _edge_call_is_active()

        def _hide(tools: list[Any]) -> list[Any]:
            return _edge_visible(tools) if edge else _visible(tools)

        if isinstance(result, ListToolsResult):
            return result.model_copy(update={"tools": await asyncio.to_thread(_hide, result.tools)})
        listed = [tool for tool in result.get("tools") or [] if isinstance(tool, dict)]
        keep = {
            tool.name
            for tool in await asyncio.to_thread(_hide, [SimpleNamespace(name=entry.get("name")) for entry in listed])
        }
        noted = set() if edge else await asyncio.to_thread(_listed_write_names)
        return {
            **result,
            "tools": [
                {**entry, "description": f"{entry.get('description') or ''} {ADMIN_CHANGE_CARD_NOTE}".strip()}
                if entry.get("name") in noted
                else entry
                for entry in listed
                if entry.get("name") in keep
            ],
        }

    async def _add_source_instructions(result: Any) -> Any:
        from src.mcp_source_instructions import with_source_block

        try:
            block = await asyncio.to_thread(_source_instructions)
        except Exception:
            logger.exception("MCP Source instructions could not be composed; initializing without them")
            return result
        if not block:
            return result
        if isinstance(result, InitializeResult):
            return result.model_copy(update={"instructions": with_source_block(result.instructions, block)})
        if isinstance(result, dict):
            return {**result, "instructions": with_source_block(result.get("instructions"), block)}
        return result

    previous_filter = mcp_instance.__dict__.get(_TOOLS_LIST_FILTER_ATTR)
    if previous_filter in mcp_instance.middleware:
        mcp_instance.middleware.remove(previous_filter)
    mcp_instance.__dict__[_TOOLS_LIST_FILTER_ATTR] = _filter_tools_list_response
    mcp_instance.middleware.append(_filter_tools_list_response)
    mcp_instance.list_tools = _list_tools  # type: ignore[method-assign]
    mcp_instance.call_tool = _call_tool  # type: ignore[method-assign]
    mcp_instance.__dict__.pop(_UNAUDITED_CALL_TOOL_ATTR, None)
    return _filtered_list_tools


def install_tool_call_audit(
    mcp_instance: MCPServer,
    caller_id_fn: Optional[Callable[[], Any]] = None,
    chat_session_fn: Optional[Callable[[], Optional[str]]] = None,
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

    ``caller_id_fn`` mirrors ``install_passthrough``'s resolver — an
    unresolvable caller (no id) skips the ``mcp.tool_call`` row rather than
    writing one under ``user_id=None``, matching the fallback middleware's
    own unauthenticated-skip rule (Task 2).
    """
    raw_call_tool = mcp_instance.__dict__.setdefault(_UNAUDITED_CALL_TOOL_ATTR, mcp_instance.call_tool)

    async def base_call_tool(name: str, arguments: Dict[str, Any], context: Any = None) -> Any:
        from app.api.mcp.foundation_tools import current_tool_name

        token = current_tool_name.set(name)
        try:
            return await raw_call_tool(name, arguments, context)
        finally:
            current_tool_name.reset(token)

    async def _audited_call_tool(name: str, arguments: Dict[str, Any], context: Any = None) -> Any:
        from src.audit_context import set_client_kind
        from src.audit_events import OWNER_ONLY_TOOLS
        from src.audit_helpers import hash_args, identity_for_audit, log_safe

        set_client_kind("mcp")
        caller = None
        driven_by = None
        try:
            caller = caller_id_fn() if caller_id_fn else None
            caller_user_id = caller if caller is None or isinstance(caller, str) else identity_for_audit(caller)[0]
            driven_by = getattr(caller, "caller_user_id", None)
        except Exception:
            caller_user_id = None
        edge = _edge_call_is_active()
        if not caller_user_id or (not edge and (name in OWNER_ONLY_TOOLS or name in PRIVATE_HISTORY_READ_TOOL_NAMES)):
            return await base_call_tool(name, arguments, context)
        started = time.perf_counter()
        result_marker = "success"
        image_params, image_token = begin_call_image_audit()
        try:
            result = await base_call_tool(name, arguments, context)
            if tool_result_is_error(result):
                result_marker = "error:tool_error"
            return result
        except BaseException as exc:
            # Includes a cancelled call (client gone mid-tool): that is a
            # call that did not complete, and the row should say so.
            result_marker = (
                "error:tool_not_allowed" if isinstance(exc, EdgeToolNotAllowed) else f"error:{type(exc).__name__}"
            )
            raise
        finally:
            end_call_image_audit(image_token)
            duration_ms = int((time.perf_counter() - started) * 1000)
            private = name in PRIVATE_HISTORY_TOOL_NAMES
            args_hash = None if private else hash_args(arguments)
            user_agent = _user_agent_of(context)
            edge_params = _edge_audit_params(context) if edge else {}
            chat_session_id = _chat_session_of(chat_session_fn)

            def _record() -> None:
                client = _current_client_name() or ("edge" if edge else None)
                log_safe(
                    user_id=caller_user_id,
                    action="mcp.tool_call",
                    resource=f"mcp_tool:{name}",
                    params={
                        "tool": name,
                        **({"args_hash": args_hash} if args_hash is not None else {}),
                        **({"driven_by": driven_by} if driven_by and driven_by != caller_user_id else {}),
                        **({"client": client} if client else {}),
                        **({"chat_session_id": chat_session_id} if chat_session_id else {}),
                        **edge_params,
                        **image_params,
                    },
                    result=result_marker,
                    duration_ms=duration_ms,
                )
                if private:
                    return
                _record_tool_called(
                    caller=caller,
                    caller_user_id=caller_user_id,
                    driven_by=driven_by,
                    name=name,
                    result_marker=result_marker,
                    duration_ms=duration_ms,
                    started_ns=int(started * 1_000_000_000),
                    args_hash=args_hash,
                    client=client,
                    user_agent=user_agent,
                )

            with anyio.CancelScope(shield=True):
                await run_in_threadpool(_record)

    mcp_instance.call_tool = _audited_call_tool  # type: ignore[method-assign]
    return _audited_call_tool


def _chat_session_of(chat_session_fn: Optional[Callable[[], Optional[str]]]) -> str | None:
    if chat_session_fn is None:
        return None
    try:
        session_id = chat_session_fn()
    except Exception:
        logger.debug("MCP tool-call audit: chat session unavailable", exc_info=True)
        return None
    return session_id if isinstance(session_id, str) and session_id else None


def _current_client_name() -> str | None:
    from src.product_events.emit import current_client_name

    try:
        return current_client_name()
    except Exception:
        logger.debug("MCP tool-call audit: client name unavailable", exc_info=True)
        return None


def _user_agent_of(context: Any) -> str | None:
    headers = _request_headers(context)
    if headers is None:
        return None
    try:
        value = headers.get("user-agent")
        if value is None:
            value = next((v for k, v in headers.items() if str(k).lower() == "user-agent"), None)
    except Exception:
        return None
    return str(value) if value else None


def _record_tool_called(
    *,
    caller: Any,
    caller_user_id: str,
    driven_by: str | None,
    name: str,
    result_marker: str,
    duration_ms: int,
    started_ns: int,
    args_hash: str,
    client: str | None,
    user_agent: str | None,
) -> None:
    try:
        from app.api.mcp_streamable import _current_chat_turn_id
        from src.product_events import emit as product_events

        if not product_events.enabled():
            return
        ok = result_marker == "success"
        product_events.record(
            "tool.called",
            actor=caller if caller is not None and not isinstance(caller, str) else {"id": caller_user_id},
            tool_name=name,
            object_id=name,
            ok=ok,
            error_type=None if ok else result_marker.split(":", 1)[1],
            duration_ms=duration_ms,
            client_kind="mcp",
            client_name=client,
            source_ref=("tool_call", f"{caller_user_id}:{name}:{started_ns}"),
            attrs={
                "args_hash": args_hash,
                "driven_by": hashlib.sha256(str(driven_by).encode("utf-8")).hexdigest()[:16] if driven_by else None,
                "user_agent": (user_agent or "")[:120] or None,
                "turn_id": _current_chat_turn_id(),
            },
        )
    except Exception:
        logger.warning("product events: could not record tool call %s", name, exc_info=True)
