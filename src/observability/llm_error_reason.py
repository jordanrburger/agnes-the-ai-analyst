from __future__ import annotations

import re
from typing import Any

REASONS: tuple[str, ...] = (
    "prompt_too_long",
    "max_tokens_too_large",
    "invalid_tool_sequence",
    "unsupported_parameter",
    "invalid_content",
    "invalid_image",
    "model_not_found",
    "quota_exceeded",
    "billing",
    "other",
)

_MAX_MESSAGE_CHARS = 4096

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (reason, re.compile(pattern, re.IGNORECASE))
    for reason, pattern in (
        ("invalid_tool_sequence", r"tool_use.{0,80}tool_result|tool_result.{0,80}tool_use"),
        (
            "prompt_too_long",
            (
                r"prompt is too long|exceed(?:s|ed)? (?:the )?context (?:window|limit)|input length and `max_tokens` exceed"
                r"|maximum context length"
            ),
        ),
        ("max_tokens_too_large", r"max_tokens:? .{0,40}(?:maximum allowed|must be)"),
        ("invalid_image", r"\bimage\b.{0,60}(?:exceeds|too large|media type|could not be processed)"),
        (
            "unsupported_parameter",
            (
                r"extra inputs are not permitted|cannot both be specified"
                r"|\b(?:temperature|top_p|top_k|thinking)\b.{0,60}(?:deprecated|not supported|unsupported|not allowed)"
            ),
        ),
        ("invalid_content", r"must be non-empty|non-whitespace|at least one message|roles must alternate"),
        ("model_not_found", r"model\b.{0,200}(?:not found|does not have access)|no_entitlement"),
    )
)

_TYPE_REASONS = {
    "LLMQuotaExhaustedError": "billing",
    "LLMRateLimitError": "quota_exceeded",
    "RateLimitError": "quota_exceeded",
    "LLMModelNotFoundError": "model_not_found",
    "NotFoundError": "model_not_found",
}

_STATUS_REASONS = {404: "model_not_found", 429: "quota_exceeded"}


def classify_error_reason(
    message: str | None = None, *, http_status: int | None = None, error_type: str | None = None
) -> str:
    text = (message or "")[:_MAX_MESSAGE_CHARS]
    for reason, pattern in _PATTERNS:
        if pattern.search(text):
            return reason
    if text:
        from connectors.llm.anthropic_provider import _QUOTA_RE

        if _QUOTA_RE.search(text):
            return "billing"
    return _TYPE_REASONS.get(error_type or "") or _STATUS_REASONS.get(http_status or 0) or "other"


def exception_message(exc: BaseException) -> str:
    message = getattr(exc, "message", None)
    return message if isinstance(message, str) else str(exc)


def describe_exception(exc: BaseException, *, error_type: str | None = None) -> tuple[int | None, str]:
    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and len(chain) < 3:
        chain.append(current)
        current = current.__cause__
    http_status = next(
        (status for link in chain if isinstance(status := getattr(link, "status_code", None), int)), None
    )
    reasons = (
        classify_error_reason(exception_message(link), http_status=http_status, error_type=error_type) for link in chain
    )
    return http_status, next((reason for reason in reasons if reason != "other"), "other")


def exception_reason(exc: BaseException, error_type: str | None) -> tuple[int | None, str]:
    recorded: Any = getattr(exc, "recorded_reason", None)
    if isinstance(recorded, str):
        return None, recorded
    return describe_exception(exc, error_type=error_type)


__all__ = ["REASONS", "classify_error_reason", "describe_exception", "exception_message", "exception_reason"]
