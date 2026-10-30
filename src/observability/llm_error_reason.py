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
_MAX_CAUSE_DEPTH = 3

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (reason, re.compile(pattern, re.IGNORECASE))
    for reason, pattern in (
        ("invalid_tool_sequence", r"tool_use.{0,80}tool_result|tool_result.{0,80}tool_use"),
        (
            "prompt_too_long",
            r"prompt is too long|exceed(?:s|ed)? context|context (?:length|limit|window)|too many tokens",
        ),
        ("max_tokens_too_large", r"max_tokens.{0,80}(?:maximum|exceed|must be)"),
        (
            "unsupported_parameter",
            (
                r"extra inputs are not permitted|not supported|unsupported|deprecated|cannot both be specified"
                r"|temperature|top_p|top_k|thinking"
            ),
        ),
        ("invalid_image", r"\bimage\b.{0,80}(?:exceed|too large|media type|could not|invalid)"),
        (
            "invalid_content",
            (
                r"non-empty|non-whitespace|must (?:not )?be empty|at least one message|content blocks?"
                r"|input should be|roles must alternate"
            ),
        ),
        ("billing", r"credit balance|billing|payment"),
        ("quota_exceeded", r"quota|rate.?limit|resource_exhausted|usage limit"),
        ("model_not_found", r"not found|does not have access|no_entitlement|unknown model"),
    )
)

_STATUS_REASONS = {404: "model_not_found", 429: "quota_exceeded"}


def classify_error_reason(
    message: str | None = None, *, http_status: int | None = None, error_type: str | None = None
) -> str:
    text = (message or "")[:_MAX_MESSAGE_CHARS]
    for reason, pattern in _PATTERNS:
        if pattern.search(text):
            return reason
    if http_status in _STATUS_REASONS:
        return _STATUS_REASONS[http_status]
    if error_type == "NotFoundError":
        return "model_not_found"
    if error_type in ("RateLimitError", "rate_limit_error"):
        return "quota_exceeded"
    return "other"


def describe_exception(exc: BaseException, *, error_type: str | None = None) -> tuple[int | None, str]:
    http_status: int | None = None
    message: str | None = None
    current: BaseException | None = exc
    for _ in range(_MAX_CAUSE_DEPTH):
        if current is None:
            break
        status = getattr(current, "status_code", None)
        if http_status is None and isinstance(status, int):
            http_status = status
        if message is None:
            candidate: Any = getattr(current, "message", None)
            message = candidate if isinstance(candidate, str) else str(current)
        current = current.__cause__
    return http_status, classify_error_reason(message, http_status=http_status, error_type=error_type)


__all__ = ["REASONS", "classify_error_reason", "describe_exception"]
