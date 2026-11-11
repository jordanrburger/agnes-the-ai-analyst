from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.api.mcp_policy import (
    CallerAuthority,
    GrantDenied,
    MutatingNotAllowed,
    OwnerLoginNotLent,
    PerUserCredentialMissing,
    RateLimited,
    ReaderSignInRequired,
    SignInUnavailable,
    SourceUrlRefused,
    caller_authority,
    credential_read_refusal,
    enforce_agent_tool_arguments,
    enforce_passthrough_access,
    enforce_per_user_credential,
    enforce_personal_sign_in,
    enforce_source_url_runtime_policy,
    forward_agent_id,
    note_denial,
    redact_response,
    source_unavailable_text,
    tool_error_text,
    upstream_failure_text,
)
from connectors.mcp.client import (
    PerUserCredentialUnavailable,
    ReaderCredentialRequired,
    ToolCallResult,
    call_tool_async,
    credential_origin,
)
from src.agent_credentials import AgentCredentialUnavailable
from src.artifacts.action_dispatch import DispatchRefused, action_recheck, forward_guarded, prepare_guard
from src.audit_helpers import log_safe
from src.repositories import mcp_sources_repo, tool_registry_repo
from src.repositories.tool_registry import PASSTHROUGH

logger = logging.getLogger(__name__)

OK = "ok"
NEEDS_CONNECTION = "needs_connection"
FORBIDDEN = "forbidden"
THROTTLED = "throttled"
UNAVAILABLE = "unavailable"
UPSTREAM_ERROR = "upstream_error"
TOO_LARGE = "too_large"
OUTCOME_KINDS = frozenset({OK, NEEDS_CONNECTION, FORBIDDEN, THROTTLED, UNAVAILABLE, UPSTREAM_ERROR, TOO_LARGE})

CallTool = Callable[..., Awaitable[ToolCallResult]]


@dataclass(frozen=True)
class Attribution:
    artifact_id: str
    version: Any = None
    run_id: str | None = None

    def audit_params(self) -> dict[str, Any]:
        return {"artifact_id": self.artifact_id, "artifact_version": self.version, "run_id": self.run_id}


@dataclass(frozen=True)
class PassthroughContext:
    authority: CallerAuthority
    agent_id: str | None = None
    reader_credential_only: bool = False
    attribution: Attribution | None = None
    max_response_bytes: int | None = None

    @property
    def reader_only(self) -> bool:
        return self.attribution is not None


@dataclass(frozen=True)
class PassthroughOutcome:
    kind: str
    reason: str
    detail: Any = None
    retry_after: float | None = None
    source_id: str | None = None
    text: str = ""
    data: Any = None
    is_error: bool = False
    response_bytes: int = 0
    tool: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def ok(self) -> bool:
        return self.kind == OK

    @property
    def message(self) -> str:
        if isinstance(self.detail, dict):
            return str(self.detail.get("message") or "")
        return "" if self.detail is None else str(self.detail)


def reader_context(
    principal: Any, attribution: Attribution, *, max_response_bytes: int | None = None
) -> PassthroughContext:
    user_id = principal.get("id") if isinstance(principal, dict) else None
    authority = caller_authority({"id": str(user_id)}) if user_id else CallerAuthority(user_id=None)
    return PassthroughContext(
        authority=authority,
        reader_credential_only=True,
        attribution=attribution,
        max_response_bytes=max_response_bytes,
    )


@dataclass(frozen=True)
class _Plan:
    tool: dict[str, Any]
    source: dict[str, Any]
    sign_in_user: str | None
    forwarded_agent_id: str | None


def _deny(authority: CallerAuthority, tool_id: str, reason: str) -> None:
    log_safe(
        user_id=authority.user_id,
        action="mcp.passthrough_denied",
        resource=f"mcp_tool:{tool_id}",
        result="denied",
        params={"reason": reason},
    )


def source_url_refused_detail(
    exc: SourceUrlRefused, source: dict[str, Any], authority: CallerAuthority
) -> dict[str, Any]:
    logger.warning(
        "mcp passthrough refused for source %s: url failed the runtime policy (%s)",
        source.get("id"),
        exc.reason,
    )
    detail: dict[str, Any] = {
        "error": "mcp_source_url_refused",
        "message": (
            str(exc)
            if authority.is_admin
            else f"{source.get('name') or source.get('id')} is not configured correctly. Ask an admin to check it."
        ),
    }
    if authority.is_admin:
        detail["reason"] = exc.reason
        detail["admin_report"] = exc.admin_report_hint
        detail["switch"] = exc.switch
    return detail


def _missing_credential_text(source: dict[str, Any]) -> str:
    return str(
        PerUserCredentialMissing(
            source_label=source.get("name") or source["id"],
            source_id=source["id"],
            oauth=(source.get("auth_method") or "").lower() == "oauth",
        )
    )


def _gate(
    tool_id: str, arguments: dict[str, Any], ctx: PassthroughContext, *, consume_rate_limit: bool
) -> _Plan | PassthroughOutcome:
    authority = ctx.authority
    if not authority.user_id:
        return PassthroughOutcome(FORBIDDEN, "no_owner", "not available to this token")
    tool = tool_registry_repo().get(tool_id)
    if tool is None or tool.get("mode") != PASSTHROUGH or not tool.get("enabled", True):
        note_denial(authority, {"tool_id": tool_id}, "tool_unavailable")
        return PassthroughOutcome(UNAVAILABLE, "tool_not_found", "passthrough tool not found")
    if ctx.reader_only and tool.get("mutating"):
        _deny(authority, tool_id, "mutating_tool")
        return PassthroughOutcome(
            FORBIDDEN, "mutating_tool", "this tool can change data, so an artifact cannot call it", tool=tool
        )

    try:
        enforce_passthrough_access(tool, authority, consume_rate_limit=consume_rate_limit)
    except (GrantDenied, MutatingNotAllowed) as exc:
        _deny(authority, tool_id, type(exc).__name__)
        reason = "mutating_not_allowed" if isinstance(exc, MutatingNotAllowed) else "grant_denied"
        return PassthroughOutcome(FORBIDDEN, reason, str(exc), tool=tool)
    except RateLimited as exc:
        _deny(authority, tool_id, "rate_limited")
        return PassthroughOutcome(THROTTLED, "rate_limited", str(exc), retry_after=exc.retry_after_seconds, tool=tool)

    source = mcp_sources_repo().get(tool["source_id"])
    if source is None or not source.get("enabled", True):
        note_denial(authority, tool, "source_unavailable")
        return PassthroughOutcome(
            UNAVAILABLE,
            "source_unavailable",
            source_unavailable_text(source, tool.get("original_name") or tool_id, tool["source_id"]),
            source_id=tool["source_id"],
            tool=tool,
        )
    if ctx.reader_only and (source.get("scope") or "shared").lower() != "per_user":
        _deny(authority, tool_id, "source_not_per_user")
        return PassthroughOutcome(
            FORBIDDEN,
            "source_not_per_user",
            f"{source.get('name') or source['id']} does not sign in with each person's own account",
            source_id=source["id"],
            tool=tool,
        )

    try:
        enforce_source_url_runtime_policy(source)
    except SourceUrlRefused as exc:
        note_denial(authority, tool, "SourceUrlRefused")
        return PassthroughOutcome(
            FORBIDDEN,
            "source_url_refused",
            source_url_refused_detail(exc, source, authority),
            source_id=source["id"],
            tool=tool,
        )

    try:
        sign_in_user = enforce_personal_sign_in(tool, source, authority)
    except (OwnerLoginNotLent, ReaderSignInRequired, GrantDenied, MutatingNotAllowed) as exc:
        _deny(authority, tool_id, type(exc).__name__)
        return PassthroughOutcome(FORBIDDEN, "sign_in_refused", str(exc), source_id=source["id"], tool=tool)
    forwarded_agent_id = forward_agent_id(authority, ctx.agent_id)
    try:
        enforce_per_user_credential(source, sign_in_user, agent_id=forwarded_agent_id)
    except PerUserCredentialMissing as exc:
        note_denial(authority, tool, "PerUserCredentialMissing")
        return PassthroughOutcome(NEEDS_CONNECTION, "credential_missing", str(exc), source_id=source["id"], tool=tool)
    except AgentCredentialUnavailable:
        note_denial(authority, tool, "AgentCredentialUnavailable")
        return PassthroughOutcome(
            UNAVAILABLE,
            "agent_credential_unavailable",
            str(SignInUnavailable(source.get("name") or source["id"])),
            source_id=source["id"],
            tool=tool,
        )
    except PerUserCredentialUnavailable:
        note_denial(authority, tool, "PerUserCredentialUnavailable")
        return PassthroughOutcome(
            UNAVAILABLE, "credential_unreadable", credential_read_refusal(source), source_id=source["id"], tool=tool
        )

    try:
        enforce_agent_tool_arguments(tool, authority, arguments)
    except GrantDenied as exc:
        _deny(authority, tool_id, type(exc).__name__)
        return PassthroughOutcome(FORBIDDEN, "argument_policy", str(exc), source_id=source["id"], tool=tool)
    return _Plan(tool=tool, source=source, sign_in_user=sign_in_user, forwarded_agent_id=forwarded_agent_id)


def check_passthrough(tool_id: str, arguments: dict[str, Any], ctx: PassthroughContext) -> PassthroughOutcome:
    plan = _gate(tool_id, arguments, ctx, consume_rate_limit=False)
    if isinstance(plan, PassthroughOutcome):
        return plan
    return PassthroughOutcome(OK, "admitted", source_id=plan.source["id"], tool=plan.tool)


def _response_bytes(result: ToolCallResult) -> int:
    size = len((result.text or "").encode("utf-8"))
    if getattr(result, "structured_present", False) and result.data is not None:
        size += len(json.dumps(result.data, default=str).encode("utf-8"))
    return size


def _failure(exc: BaseException) -> tuple[str, str]:
    from src import mcp_source_health

    diag = getattr(exc, "mcp_diagnosis", None) or mcp_source_health.diagnose(exc)
    if diag is not None and getattr(diag, "personal_credential", False):
        return NEEDS_CONNECTION, "upstream_auth_rejected"
    return UPSTREAM_ERROR, "upstream_failed"


async def call_passthrough(
    tool_id: str,
    arguments: dict[str, Any],
    ctx: PassthroughContext,
    *,
    call: CallTool | None = None,
) -> PassthroughOutcome:
    forward = call or call_tool_async
    plan = _gate(tool_id, arguments, ctx, consume_rate_limit=True)
    if isinstance(plan, PassthroughOutcome):
        return plan
    authority = ctx.authority
    tool, source = plan.tool, plan.source
    source_id = source["id"]

    try:
        guard = await asyncio.to_thread(prepare_guard, authority, tool, source, arguments, action_recheck(authority))
    except DispatchRefused as exc:
        _deny(authority, tool_id, exc.code)
        return PassthroughOutcome(FORBIDDEN, "dispatch_refused", exc.message, source_id=source_id, tool=tool)
    forwarded_arguments = guard.arguments if guard is not None else arguments

    try:
        result = await forward_guarded(
            guard,
            lambda before_call: forward(
                source,
                tool["original_name"],
                arguments=forwarded_arguments,
                caller_user_id=plan.sign_in_user,
                caller_agent_id=plan.forwarded_agent_id,
                **({"before_call": before_call} if before_call is not None else {}),
                **({"reader_credential_only": True} if ctx.reader_credential_only or ctx.reader_only else {}),
            ),
        )
    except DispatchRefused as exc:
        _deny(authority, tool_id, exc.code)
        return PassthroughOutcome(FORBIDDEN, "dispatch_refused", exc.message, source_id=source_id, tool=tool)
    except SourceUrlRefused as exc:
        return PassthroughOutcome(
            FORBIDDEN,
            "source_url_refused",
            source_url_refused_detail(exc, source, authority),
            source_id=source_id,
            tool=tool,
        )
    except PerUserCredentialUnavailable:
        return PassthroughOutcome(
            UNAVAILABLE, "credential_unreadable", credential_read_refusal(source), source_id=source_id, tool=tool
        )
    except ReaderCredentialRequired:
        return PassthroughOutcome(
            NEEDS_CONNECTION, "credential_missing", _missing_credential_text(source), source_id=source_id, tool=tool
        )
    except Exception as exc:
        logger.exception("passthrough call to %s failed", tool_id)
        kind, reason = _failure(exc)
        return PassthroughOutcome(
            kind,
            reason,
            upstream_failure_text(exc, source, is_admin=authority.is_admin),
            source_id=source_id,
            tool=tool,
        )

    size = _response_bytes(result)
    _audit_call(ctx, tool_id, tool, source, plan, result)
    if ctx.max_response_bytes is not None and size > ctx.max_response_bytes:
        return PassthroughOutcome(
            TOO_LARGE,
            "response_too_large",
            f"the answer was {size} bytes, over the {ctx.max_response_bytes} byte limit",
            source_id=source_id,
            response_bytes=size,
            tool=tool,
        )

    pii_fields = tool.get("pii_fields") if isinstance(tool.get("pii_fields"), list) else None
    redacted_text, redacted_data = redact_response(text=result.text, data=result.data, pii_fields=pii_fields)
    if ctx.reader_only and pii_fields and result.data is None:
        return PassthroughOutcome(
            UPSTREAM_ERROR,
            "pii_unredactable",
            "the answer is not JSON, so its personal fields cannot be masked",
            source_id=source_id,
            response_bytes=size,
            is_error=bool(result.is_error),
            tool=tool,
        )
    if result.is_error:
        return PassthroughOutcome(
            UPSTREAM_ERROR,
            "tool_error",
            tool_error_text(
                source,
                tool["original_name"],
                redacted_text,
                is_admin=authority.is_admin,
                scrubbed=getattr(result, "error_text", None),
            ),
            source_id=source_id,
            text=redacted_text,
            data=redacted_data,
            is_error=True,
            response_bytes=size,
            tool=tool,
        )
    return PassthroughOutcome(
        OK, "ok", source_id=source_id, text=redacted_text, data=redacted_data, response_bytes=size, tool=tool
    )


def _audit_call(
    ctx: PassthroughContext,
    tool_id: str,
    tool: dict[str, Any],
    source: dict[str, Any],
    plan: _Plan,
    result: ToolCallResult,
) -> None:
    authority = ctx.authority
    sign_in_user = plan.sign_in_user
    rode = credential_origin(source, caller_user_id=sign_in_user, caller_agent_id=plan.forwarded_agent_id)
    log_safe(
        user_id=authority.user_id,
        action="mcp.passthrough_call",
        resource=f"mcp_source:{tool['source_id']}",
        params={
            "tool_id": tool_id,
            "is_error": result.is_error,
            "credential": rode,
            **({"signed_in_as": sign_in_user} if rode == "user" and sign_in_user != authority.user_id else {}),
            **(
                {"driven_by": authority.driver_user_id}
                if authority.driven_by_non_owner and authority.driver_user_id
                else {}
            ),
            **({"agent_id": ctx.agent_id} if ctx.agent_id else {}),
            **(ctx.attribution.audit_params() if ctx.attribution is not None else {}),
        },
    )
