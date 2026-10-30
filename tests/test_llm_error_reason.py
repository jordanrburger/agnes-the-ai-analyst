from __future__ import annotations

import pytest

from src.observability.llm_error_reason import REASONS, classify_error_reason, describe_exception


@pytest.mark.parametrize(
    ("message", "http_status", "error_type", "expected"),
    [
        ("prompt is too long: 215000 tokens > 200000 maximum", 400, "invalid_request_error", "prompt_too_long"),
        ("input length and `max_tokens` exceed context limit: 190000 + 32000 > 200000", 400, None, "prompt_too_long"),
        (
            "messages.4: `tool_use` ids were found without `tool_result` blocks immediately after: toolu_01",
            400,
            "invalid_request_error",
            "invalid_tool_sequence",
        ),
        (
            "max_tokens: 70000 > 64000, which is the maximum allowed number of output tokens",
            400,
            None,
            "max_tokens_too_large",
        ),
        ("`temperature` is deprecated for this model", 400, None, "unsupported_parameter"),
        ("thinking.budget_tokens: Extra inputs are not permitted", 400, None, "unsupported_parameter"),
        ("messages: text content blocks must be non-empty", 400, None, "invalid_content"),
        ("image exceeds 5 MB maximum", 400, None, "invalid_image"),
        ("Your credit balance is too low to access the Anthropic API", 400, None, "billing"),
        ("Publisher Model `projects/p/publishers/anthropic/models/m` was not found", 404, None, "model_not_found"),
        (None, 404, "NotFoundError", "model_not_found"),
        (None, 429, None, "quota_exceeded"),
        ("Quota exceeded for base_model", 429, "RateLimitError", "quota_exceeded"),
        ("something unforeseen", 400, "invalid_request_error", "other"),
        (None, None, None, "other"),
    ],
)
def test_classification_picks_one_value_from_the_closed_list(message, http_status, error_type, expected):
    reason = classify_error_reason(message, http_status=http_status, error_type=error_type)

    assert reason == expected
    assert reason in REASONS


def test_only_the_start_of_a_long_message_is_read():
    secret = "alice@example.com asked about salaries " * 200 + "prompt is too long"

    assert classify_error_reason(secret) == "other"
    assert classify_error_reason("x" * 100_000 + "tool_use tool_result") == "other"


def test_the_status_and_message_come_from_the_exception_or_its_cause():
    class ApiError(Exception):
        status_code = 404

    wrapped = RuntimeError("model unavailable")
    wrapped.__cause__ = ApiError("The model was not found")

    assert describe_exception(wrapped, error_type="LLMModelNotFoundError") == (404, "model_not_found")
    assert describe_exception(ValueError("boom")) == (None, "other")
