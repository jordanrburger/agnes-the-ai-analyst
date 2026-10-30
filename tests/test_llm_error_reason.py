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
        ("This model's maximum context length is 8192 tokens", 400, None, "prompt_too_long"),
        ("max_tokens must be at most 8192", 400, None, "max_tokens_too_large"),
        ("`temperature` is deprecated for this model", 400, None, "unsupported_parameter"),
        ("thinking.budget_tokens: Extra inputs are not permitted", 400, None, "unsupported_parameter"),
        ("messages: text content blocks must be non-empty", 400, None, "invalid_content"),
        ("image exceeds 5 MB maximum", 400, None, "invalid_image"),
        ("image media type is not supported", 400, None, "invalid_image"),
        ("Your credit balance is too low to access the Anthropic API", 400, None, "billing"),
        ("Publisher Model `projects/p/publishers/anthropic/models/m` was not found", 404, None, "model_not_found"),
        (None, 404, "NotFoundError", "model_not_found"),
        (None, None, "LLMModelNotFoundError", "model_not_found"),
        (None, None, "LLMQuotaExhaustedError", "billing"),
        (None, 429, None, "quota_exceeded"),
        ("Quota exceeded for base_model", 429, "RateLimitError", "quota_exceeded"),
        ("schema.properties.billing: Input should be a valid string", 400, None, "other"),
        ("messages.0.content: thinking blocks cannot be modified", 400, None, "other"),
        ("tool not found: foo", 400, None, "other"),
        ("something unforeseen", 400, "invalid_request_error", "other"),
        (None, None, None, "other"),
    ],
)
def test_classification_picks_one_value_from_the_closed_list(message, http_status, error_type, expected):
    reason = classify_error_reason(message, http_status=http_status, error_type=error_type)

    assert reason == expected
    assert reason in REASONS


def test_only_the_start_of_a_long_message_is_read():
    assert classify_error_reason("x" * 100_000 + "prompt is too long") == "other"


def test_the_status_comes_from_the_exception_chain_and_a_wrapped_message_is_read():
    class ApiError(Exception):
        status_code = 400

    wrapped = RuntimeError("request rejected by the provider")
    wrapped.__cause__ = ApiError("prompt is too long: 215000 tokens > 200000 maximum")

    assert describe_exception(wrapped, error_type="LLMUnsupportedError") == (400, "prompt_too_long")
    assert describe_exception(ValueError("boom")) == (None, "other")
