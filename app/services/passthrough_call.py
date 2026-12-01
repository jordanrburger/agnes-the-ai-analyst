from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import json
import logging
import time
from dataclasses import dataclass, field, replace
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
    passthrough_text,
    redact_pii,
    redact_response,
    source_unavailable_text,
    tool_error_text,
    upstream_failure_text,
)
from app.auth.scoring_identity import SCORING_VIA
from app.chat import slack_post_approval
from app.services.slack_mcp import is_slack_source
from connectors.mcp.client import (
    PerUserCredentialUnavailable,
    ReaderCredentialRequired,
    ToolCallResult,
    call_tool_async,
    credential_origin,
    response_size,
)
from src import mcp_call_timings, refresh_auth_cache
from src.agent_credentials import AgentCredentialUnavailable
from src.artifacts.action_dispatch import DispatchRefused, action_recheck, forward_guarded, prepare_guard
from src.audit_helpers import log_safe
from src.mcp_images import NO_IMAGES, ImageOutcome, effective_is_error, image_policy, screen_images
from src.repositories import mcp_sources_repo, tool_registry_repo
from src.repositories.tool_registry import PASSTHROUGH
from src.request_memo import operation_memo, without_request_memo
from src.source_access.session_origin import BRAIN_SCORE_HINT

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
BeforeDispatch = Callable[[], Any]


@dataclass(frozen=True)
class Attribution:
    artifact_id: str
    version: Any = None
    run_id: str | None = None

    @property
    def reader_only(self) -> bool:
        return True

    @property
    def subject(self) -> str:
        return "an artifact"

    @property
    def budget_key(self) -> str:
        return self.artifact_id

    def audit_params(self) -> dict[str, Any]:
        return {"artifact_id": self.artifact_id, "artifact_version": self.version, "run_id": self.run_id}


@dataclass(frozen=True)
class RunAttribution:
    via: str
    run_kind: str
    subject: str

    @property
    def reader_only(self) -> bool:
        return True

    @property
    def budget_key(self) -> str:
        return self.via

    def audit_params(self) -> dict[str, Any]:
        return {"via": self.via, "run_kind": self.run_kind}


@dataclass(frozen=True)
class PassthroughContext:
    authority: CallerAuthority
    agent_id: str | None = None
    reader_credential_only: bool = False
    attribution: Attribution | RunAttribution | None = None
    max_response_bytes: int | None = None
    executor: Any = None
    sessions: Any = None
    chat_session_id: str | None = None

    @property
    def reader_only(self) -> bool:
        return self.attribution is not None and self.attribution.reader_only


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
    images: ImageOutcome = field(default=NO_IMAGES, repr=False, compare=False)

    @property
    def ok(self) -> bool:
        return self.kind == OK

    @property
    def message(self) -> str:
        if isinstance(self.detail, dict):
            return str(self.detail.get("message") or "")
        return "" if self.detail is None else str(self.detail)


def reader_context(
    principal: Any, attribution: Attribution | RunAttribution, *, max_response_bytes: int | None = None
) -> PassthroughContext:
    user_id = principal.get("id") if isinstance(principal, dict) else None
    if isinstance(principal, CallerAuthority):
        authority = principal
    else:
        authority = caller_authority(principal) if user_id else CallerAuthority(user_id=None)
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
    tool_id: str,
    arguments: dict[str, Any],
    ctx: PassthroughContext,
    *,
    consume_rate_limit: bool,
    loaded: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> _Plan | PassthroughOutcome:
    authority = ctx.authority
    if not authority.user_id:
        return PassthroughOutcome(FORBIDDEN, "no_owner", "not available to this token")
    tool, source = loaded if loaded is not None and loaded[0].get("tool_id") == tool_id else (None, None)
    tool = tool or refresh_auth_cache.tool(tool_registry_repo(), tool_id)
    if tool is None or tool.get("mode") != PASSTHROUGH or not tool.get("enabled", True):
        note_denial(authority, {"tool_id": tool_id}, "tool_unavailable")
        return PassthroughOutcome(UNAVAILABLE, "tool_not_found", "passthrough tool not found")
    if authority.read_via == SCORING_VIA and tool.get("mutating") is not False:
        _deny(authority, tool_id, "mutating_tool")
        return PassthroughOutcome(
            FORBIDDEN, "mutating_tool", "this tool can change data, so a Brain Score attempt cannot call it", tool=tool
        )
    if ctx.reader_only and ctx.attribution is not None and tool.get("mutating") is not False:
        _deny(authority, tool_id, "mutating_tool")
        return PassthroughOutcome(
            FORBIDDEN,
            "mutating_tool",
            f"this tool can change data, so {ctx.attribution.subject} cannot call it",
            tool=tool,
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

    if source is None or source.get("id") != tool["source_id"]:
        source = refresh_auth_cache.mcp_source(mcp_sources_repo(), tool["source_id"])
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

    if authority.read_via == SCORING_VIA and (source.get("scope") or "shared").lower() == "per_user":
        _deny(authority, tool_id, "view_as_personal_credential")
        return PassthroughOutcome(
            FORBIDDEN, "view_as_personal_credential", BRAIN_SCORE_HINT, source_id=source["id"], tool=tool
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
    slack_post = slack_post_approval.is_slack_post(source, tool)
    forwarded_agent_id = None if slack_post else forward_agent_id(authority, ctx.agent_id)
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


def _gate_once(*args: Any, **kwargs: Any) -> _Plan | PassthroughOutcome:
    with operation_memo():
        return _gate(*args, **kwargs)


def _without_memo(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    with without_request_memo():
        return fn(*args, **kwargs)


async def _off_loop(ctx: PassthroughContext, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    context = contextvars.copy_context()
    call = functools.partial(context.run, mcp_call_timings.offloaded(_without_memo), fn, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(ctx.executor, call)


def check_passthrough(
    tool_id: str,
    arguments: dict[str, Any],
    ctx: PassthroughContext,
    *,
    loaded: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> PassthroughOutcome:
    if ctx.reader_only:
        plan = _gate_once(tool_id, arguments, ctx, consume_rate_limit=False, loaded=loaded)
    else:
        plan = _gate(tool_id, arguments, ctx, consume_rate_limit=False, loaded=loaded)
    if isinstance(plan, PassthroughOutcome):
        return plan
    return PassthroughOutcome(OK, "admitted", source_id=plan.source["id"], tool=plan.tool)


def _response_bytes(result: ToolCallResult, limit: int | None) -> int:
    measured = getattr(result, "response_bytes", None)
    if isinstance(measured, int):
        return measured
    structured = result.data if getattr(result, "structured_present", False) else None
    embedded = getattr(result, "resource_text", "") or ""
    return response_size(result.text or "", structured, limit) + len(embedded.encode("utf-8"))


def _failure(exc: BaseException) -> tuple[str, str, float | None]:
    from src import mcp_source_health

    diag = getattr(exc, "mcp_diagnosis", None) or mcp_source_health.diagnose(exc)
    if diag is not None and getattr(diag, "fresh_credential_refused", False):
        return UNAVAILABLE, "upstream_auth_rejected", None
    if diag is not None and getattr(diag, "personal_credential", False):
        return NEEDS_CONNECTION, "upstream_auth_rejected", None
    if diag is not None and getattr(diag, "http_status", None) == 429:
        return THROTTLED, "upstream_rate_limited", getattr(diag, "retry_after", None)
    return UPSTREAM_ERROR, "upstream_failed", None


async def call_passthrough(
    tool_id: str,
    arguments: dict[str, Any],
    ctx: PassthroughContext,
    *,
    call: CallTool | None = None,
    before_dispatch: BeforeDispatch | None = None,
) -> PassthroughOutcome:
    with mcp_call_timings.recording():
        return await _call_passthrough(tool_id, arguments, ctx, call=call, before_dispatch=before_dispatch)


async def _call_passthrough(
    tool_id: str,
    arguments: dict[str, Any],
    ctx: PassthroughContext,
    *,
    call: CallTool | None,
    before_dispatch: BeforeDispatch | None,
) -> PassthroughOutcome:
    started = time.monotonic()
    forward = call or call_tool_async
    if ctx.reader_only:
        plan = await _off_loop(ctx, _gate_once, tool_id, arguments, ctx, consume_rate_limit=True)
    else:
        plan = _gate(tool_id, arguments, ctx, consume_rate_limit=True)
    if isinstance(plan, PassthroughOutcome):
        return plan
    authority = ctx.authority
    tool, source = plan.tool, plan.source
    source_id = source["id"]

    slack_post = slack_post_approval.is_slack_post(source, tool)
    if slack_post:
        try:
            arguments = slack_post_approval.post_arguments(tool, arguments)
        except slack_post_approval.InvalidPostArguments as exc:
            _deny(authority, tool_id, "slack_post_invalid_arguments")
            return PassthroughOutcome(
                FORBIDDEN, "slack_post_invalid_arguments", str(exc), source_id=source_id, tool=tool
            )

    try:
        guard = await asyncio.to_thread(
            mcp_call_timings.offloaded(prepare_guard), authority, tool, source, arguments, action_recheck(authority)
        )
    except DispatchRefused as exc:
        _deny(authority, tool_id, exc.code)
        return PassthroughOutcome(FORBIDDEN, "dispatch_refused", exc.message, source_id=source_id, tool=tool)
    forwarded_arguments = guard.arguments if guard is not None else arguments
    if before_dispatch is not None:
        held = before_dispatch()
        if inspect.isawaitable(held):
            held = await held
        if held is not None:
            return replace(held, source_id=held.source_id or source_id, tool=tool)

    if slack_post and not await asyncio.to_thread(
        slack_post_approval.take,
        source,
        tool,
        forwarded_arguments,
        session_id=ctx.chat_session_id,
        user_id=plan.sign_in_user,
        actor_user_id=authority.rate_limit_user_id,
    ):
        _deny(authority, tool_id, "slack_post_approval_required")
        return PassthroughOutcome(
            FORBIDDEN, "slack_post_approval_required", slack_post_approval.REFUSAL, source_id=source_id, tool=tool
        )

    images_policy = image_policy()
    mcp_call_timings.since("gate_ms", started)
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
                **(
                    {"reader_credential_only": True}
                    if ctx.reader_credential_only or ctx.reader_only or slack_post
                    else {}
                ),
                **({"max_text_bytes": ctx.max_response_bytes} if ctx.max_response_bytes is not None else {}),
                **({"sessions": ctx.sessions} if ctx.sessions is not None else {}),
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
        kind, reason, retry_after = _failure(exc)
        return PassthroughOutcome(
            kind,
            reason,
            upstream_failure_text(exc, source, is_admin=authority.is_admin),
            retry_after=retry_after,
            source_id=source_id,
            tool=tool,
        )

    pii_fields = tool.get("pii_fields") if isinstance(tool.get("pii_fields"), list) else None
    images = await screen_images(
        result, pii_fields=pii_fields, is_error=effective_is_error(result), policy=images_policy
    )
    size = _response_bytes(result, ctx.max_response_bytes) if ctx.max_response_bytes is not None else 0
    if ctx.max_response_bytes is not None and (getattr(result, "too_large", False) or size > ctx.max_response_bytes):
        _audit_call(ctx, tool_id, tool, source, plan, result, images)
        return PassthroughOutcome(
            TOO_LARGE,
            "response_too_large",
            f"the answer was {size} bytes, over the {ctx.max_response_bytes} byte limit",
            source_id=source_id,
            response_bytes=size,
            tool=tool,
        )

    with mcp_call_timings.step("normalize_ms"):
        if ctx.reader_only or getattr(result, "resource_text", ""):
            shaped = await _off_loop(ctx, _shape, result, pii_fields, source, tool, authority.is_admin)
        else:
            shaped = _shape(result, pii_fields, source, tool, authority.is_admin)
    _audit_call(ctx, tool_id, tool, source, plan, result, images)
    text, data, error_detail = shaped
    if ctx.reader_only and pii_fields and result.data is None and not result.is_error:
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
            error_detail,
            source_id=source_id,
            text=text,
            data=data,
            is_error=True,
            response_bytes=size,
            tool=tool,
        )
    return PassthroughOutcome(
        OK, "ok", source_id=source_id, text=text, data=data, response_bytes=size, tool=tool, images=images
    )


PII_ERROR_WITHHELD = "the tool's error message is withheld because it may contain personal data"


def _pii_safe_error_text(result: ToolCallResult, pii_fields: list[str]) -> str:
    document = getattr(result, "error_document", None)
    if document is None:
        document = getattr(result, "error_text", None)
    try:
        parsed = json.loads(document) if isinstance(document, str) else None
    except ValueError:
        parsed = None
    if parsed is None:
        return PII_ERROR_WITHHELD
    return json.dumps(redact_pii(parsed, pii_fields))


def _shape(
    result: ToolCallResult,
    pii_fields: list[str] | None,
    source: dict[str, Any],
    tool: dict[str, Any],
    is_admin: bool,
) -> tuple[str, Any, str | None]:
    if not result.is_error:
        text, data = passthrough_text(result, pii_fields)
        return text, data, None
    text, data = redact_response(text=result.text, data=result.data, pii_fields=pii_fields)
    scrubbed = getattr(result, "error_text", None)
    if pii_fields:
        text = _pii_safe_error_text(result, pii_fields)
        scrubbed = text
    detail = tool_error_text(source, tool["original_name"], text, is_admin=is_admin, scrubbed=scrubbed)
    return (detail if is_slack_source(source) else text), data, detail


def _audit_call(
    ctx: PassthroughContext,
    tool_id: str,
    tool: dict[str, Any],
    source: dict[str, Any],
    plan: _Plan,
    result: ToolCallResult,
    images: ImageOutcome = NO_IMAGES,
) -> None:
    authority = ctx.authority
    sign_in_user = plan.sign_in_user
    rode = credential_origin(source, caller_user_id=sign_in_user, caller_agent_id=plan.forwarded_agent_id)
    timings = mcp_call_timings.current()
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
            **images.audit_params(),
            **(timings.params() if timings is not None else {}),
        },
    )
