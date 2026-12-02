"""
Tests for LLM connector module.

Covers:
- Factory (create_extractor) with various configs
- AnthropicExtractor (mock anthropic SDK)
- OpenAICompatExtractor (mock openai SDK) with fallback strategies
- Security (no secrets in logs)
"""

import json
import logging
import threading
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock, patch

import anthropic
import openai
import pytest

from connectors.llm.anthropic_provider import AnthropicExtractor
from connectors.llm.exceptions import (
    LLMAuthError,
    LLMFormatError,
    LLMModelNotFoundError,
    LLMQuotaExhaustedError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMTimeoutError,
    LLMUnsupportedError,
    LLMUpstreamError,
)
from connectors.llm.factory import DEFAULT_MODEL, create_extractor
from connectors.llm.openai_compat import (
    OpenAICompatExtractor,
    _extract_json_from_text,
    _sanitize_url,
)

# ---------------------------------------------------------------------------
# Helpers: mock response builders
# ---------------------------------------------------------------------------


def _anthropic_response(text: str, stop_reason: str = "end_turn"):
    """Build a mock Anthropic API response."""
    block = MagicMock()
    block.text = text
    response = MagicMock()
    response.content = [block]
    response.stop_reason = stop_reason
    return response


def _openai_response(content: str | None, finish_reason: str = "stop"):
    """Build a mock OpenAI chat completion response."""
    message = MagicMock()
    message.content = content
    choice = MagicMock()
    choice.message = message
    choice.finish_reason = finish_reason
    response = MagicMock()
    response.choices = [choice]
    return response


# ===================================================================
# Factory tests
# ===================================================================


class TestCreateExtractor:
    """Tests for connectors.llm.factory.create_extractor."""

    @pytest.mark.parametrize(
        "config",
        [
            pytest.param({"provider": "anthropic", "api_key": "sk-ant-test123"}, id="provider-anthropic"),
            pytest.param({"anthropic_api_key": "sk-ant-legacy"}, id="legacy-anthropic-api-key"),
        ],
    )
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_anthropic_config(self, mock_client_cls, config):
        assert isinstance(create_extractor(config), AnthropicExtractor)

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_openai_compat_config(self, mock_client_cls, monkeypatch):
        """openai_compat provider config returns OpenAICompatExtractor."""
        # The api_key is sent to base_url as a bearer token, so the host must
        # be allowlisted for the client to be built at all (#2515) — see
        # tests/test_credential_endpoint_egress.py for that gate's own tests.
        monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "api.example.com")
        config = {
            "provider": "openai_compat",
            "api_key": "sk-test",
            "base_url": "https://api.example.com/v1",
        }
        ext = create_extractor(config)
        assert isinstance(ext, OpenAICompatExtractor)

    def test_empty_config_raises(self):
        """Empty config dict raises ValueError."""
        with pytest.raises(ValueError, match="non-empty dict"):
            create_extractor({})

    def test_none_config_raises(self):
        """None config raises ValueError."""
        with pytest.raises(ValueError, match="non-empty dict"):
            create_extractor(None)  # type: ignore[arg-type]

    def test_missing_api_key_raises(self):
        """Config with provider but empty api_key raises ValueError."""
        with pytest.raises(ValueError, match="must not be empty"):
            create_extractor({"provider": "anthropic", "api_key": ""})

    def test_missing_api_key_whitespace_raises(self):
        """Config with whitespace-only api_key raises ValueError."""
        with pytest.raises(ValueError, match="must not be empty"):
            create_extractor({"provider": "anthropic", "api_key": "   "})

    def test_openai_compat_missing_base_url_raises(self):
        """openai_compat without base_url raises ValueError."""
        with pytest.raises(ValueError, match="base_url is required"):
            create_extractor(
                {
                    "provider": "openai_compat",
                    "api_key": "sk-test",
                }
            )

    def test_unknown_provider_raises(self):
        """Unknown provider string raises ValueError."""
        with pytest.raises(ValueError, match="Unknown ai.provider"):
            create_extractor(
                {
                    "provider": "gemini",
                    "api_key": "sk-test",
                }
            )

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_default_model(self, mock_client_cls):
        """Default model is claude-haiku-5-5."""
        config = {"provider": "anthropic", "api_key": "sk-ant-test"}
        ext = create_extractor(config)
        assert ext._model == DEFAULT_MODEL
        assert ext._model == "claude-haiku-5-5"

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_custom_model(self, mock_client_cls):
        """Custom model from config is used."""
        config = {
            "provider": "anthropic",
            "api_key": "sk-ant-test",
            "model": "claude-sonnet-4-20250514",
        }
        ext = create_extractor(config)
        assert ext._model == "claude-sonnet-4-20250514"

    def test_invalid_structured_output_raises(self, monkeypatch):
        """Invalid structured_output value raises ValueError."""
        # Allowlisted so the call reaches the structured_output check — the
        # credential-egress gate (#2515) refuses earlier, by design.
        monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "api.example.com")
        with pytest.raises(ValueError, match="strict.*json.*auto"):
            create_extractor(
                {
                    "provider": "openai_compat",
                    "api_key": "sk-test",
                    "base_url": "https://api.example.com/v1",
                    "structured_output": "whatever",
                }
            )


# ===================================================================
# AnthropicExtractor tests
# ===================================================================


class TestStrictJsonSchema:
    """The Anthropic API rejects object schemas without additionalProperties=False."""

    def test_adds_to_top_level_object(self):
        from connectors.llm.anthropic_provider import _strict_json_schema

        out = _strict_json_schema({"type": "object", "properties": {"a": {"type": "string"}}})
        assert out["additionalProperties"] is False

    def test_recurses_into_nested_objects(self):
        from connectors.llm.anthropic_provider import _strict_json_schema

        schema = {
            "type": "object",
            "properties": {
                "nested": {
                    "type": "object",
                    "properties": {"deep": {"type": "object", "properties": {}}},
                },
            },
        }
        out = _strict_json_schema(schema)
        assert out["additionalProperties"] is False
        assert out["properties"]["nested"]["additionalProperties"] is False
        assert out["properties"]["nested"]["properties"]["deep"]["additionalProperties"] is False

    def test_recurses_into_array_items(self):
        from connectors.llm.anthropic_provider import _strict_json_schema

        schema = {
            "type": "object",
            "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {}}}},
        }
        out = _strict_json_schema(schema)
        assert out["properties"]["items"]["items"]["additionalProperties"] is False

    def test_preserves_explicit_additional_properties(self):
        from connectors.llm.anthropic_provider import _strict_json_schema

        schema = {"type": "object", "additionalProperties": True, "properties": {}}
        out = _strict_json_schema(schema)
        assert out["additionalProperties"] is True

    def test_does_not_mutate_input(self):
        from connectors.llm.anthropic_provider import _strict_json_schema

        schema = {"type": "object", "properties": {}}
        _strict_json_schema(schema)
        assert "additionalProperties" not in schema

    def test_drops_the_constraints_anthropic_rejects_and_keeps_property_names(self):
        from connectors.llm.anthropic_provider import _strict_json_schema
        from src.corporate_memory.check_drafting import DRAFT_SCHEMA

        out = _strict_json_schema(DRAFT_SCHEMA)
        assert "maxItems" not in out["properties"]["checks"]
        assert (
            out["properties"]["checks"]["items"]["required"]
            == DRAFT_SCHEMA["properties"]["checks"]["items"]["required"]
        )
        named = _strict_json_schema(
            {
                "type": "object",
                "properties": {"maximum": {"type": "integer", "minimum": 1}, "tags": {"type": "array", "minItems": 1}},
            }
        )
        assert named["properties"]["maximum"] == {"type": "integer"}
        assert named["properties"]["tags"]["minItems"] == 1
        literal = {"maximum": 5, "type": "object", "properties": {}}
        kept = _strict_json_schema({"type": "object", "properties": {}, "const": literal, "enum": [literal]})
        assert kept["const"] == literal and kept["enum"] == [literal]

    def test_non_object_schemas_untouched(self):
        from connectors.llm.anthropic_provider import _strict_json_schema

        out = _strict_json_schema({"type": "string"})
        assert "additionalProperties" not in out

    def test_typeless_enum_gets_a_type_the_sdk_transform_accepts(self):
        from anthropic.lib._parse._transform import transform_schema

        from connectors.llm.anthropic_provider import _strict_json_schema

        schema = {
            "type": "object",
            "properties": {"kind": {"enum": ["a", "b"]}, "mixed": {"enum": ["a", 1]}},
            "required": ["kind"],
        }
        out = _strict_json_schema(schema)
        assert out["properties"]["kind"] == {"enum": ["a", "b"], "type": "string"}
        assert "type" not in out["properties"]["mixed"]
        del out["properties"]["mixed"]
        transform_schema(out)


class TestAnthropicExtractor:
    """Tests for connectors.llm.anthropic_provider.AnthropicExtractor."""

    SCHEMA: ClassVar[dict] = {"type": "object", "properties": {"items": {"type": "array"}}}

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_extract_json_success(self, mock_client_cls):
        """Successful extraction returns parsed dict."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        payload = {"items": [{"name": "test"}]}
        mock_client.messages.create.return_value = _anthropic_response(json.dumps(payload))

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        result = ext.extract_json(
            prompt="Extract items",
            max_tokens=1024,
            json_schema=self.SCHEMA,
            schema_name="test_schema",
        )

        assert result == payload
        mock_client.messages.create.assert_called_once()

    @pytest.mark.parametrize("timeout_s", [None, 30.0], ids=["direct", "deadline-helper-thread"])
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_overlapping_calls_keep_their_own_usage(self, mock_client_cls, timeout_s):
        first_sent, second_done = threading.Event(), threading.Event()

        def create(**kwargs):
            tokens = 10 if kwargs["messages"][0]["content"] == "first" else 30
            if tokens == 10:
                first_sent.set()
                second_done.wait(5)
            response = _anthropic_response(json.dumps({"items": []}))
            response.usage = SimpleNamespace(input_tokens=tokens, output_tokens=1)
            return response

        client = mock_client_cls.return_value
        client.with_options.return_value = client
        client.messages.create.side_effect = create
        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        seen = {}

        def run(prompt):
            ext.extract_json(
                prompt=prompt, max_tokens=64, json_schema=self.SCHEMA, schema_name="test_schema", timeout_s=timeout_s
            )
            seen[prompt] = ext.last_usage["input_tokens"]

        first = threading.Thread(target=run, args=("first",))
        first.start()
        first_sent.wait(5)
        run("second")
        second_done.set()
        first.join(5)
        assert seen == {"first": 10, "second": 30}

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_auth_error_raises_immediately(self, mock_client_cls):
        """AuthenticationError raises LLMAuthError without retries."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.side_effect = anthropic.AuthenticationError(
            message="bad key",
            response=MagicMock(status_code=401),
            body=None,
        )

        ext = AnthropicExtractor(api_key="sk-bad", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMAuthError, match="authentication failed"):
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

        # Only one call - no retries for auth errors
        assert mock_client.messages.create.call_count == 1

    @patch("connectors.llm.anthropic_provider.time.sleep")
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_rate_limit_retries_then_succeeds(self, mock_client_cls, mock_sleep):
        """RateLimitError retries and succeeds on second attempt."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        payload = {"items": []}
        mock_client.messages.create.side_effect = [
            anthropic.RateLimitError(
                message="rate limited",
                response=MagicMock(status_code=429),
                body=None,
            ),
            _anthropic_response(json.dumps(payload)),
        ]

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        result = ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

        assert result == payload
        assert mock_client.messages.create.call_count == 2
        mock_sleep.assert_called_once()

    @patch("connectors.llm.anthropic_provider.time.sleep")
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_rate_limit_exhausts_retries(self, mock_client_cls, mock_sleep):
        """RateLimitError after max retries raises LLMRateLimitError."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.side_effect = anthropic.RateLimitError(
            message="rate limited",
            response=MagicMock(status_code=429),
            body=None,
        )

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMRateLimitError):
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

        assert mock_client.messages.create.call_count == 3  # MAX_RETRIES

    @patch("connectors.llm.anthropic_provider.time.sleep")
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_timeout_retries(self, mock_client_cls, mock_sleep):
        """APITimeoutError retries with backoff then succeeds."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        payload = {"items": []}
        mock_client.messages.create.side_effect = [
            anthropic.APITimeoutError(request=MagicMock()),
            _anthropic_response(json.dumps(payload)),
        ]

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        result = ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

        assert result == payload
        mock_sleep.assert_called_once_with(2)  # INITIAL_BACKOFF_SECONDS

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_truncation_retries_with_doubled_budget(self, mock_client_cls, caplog):
        """stop_reason='max_tokens' on first attempt retries with 2x budget."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        truncated = _anthropic_response('{"items": [', stop_reason="max_tokens")
        success = _anthropic_response('{"items": ["ok"]}')
        mock_client.messages.create.side_effect = [truncated, success]

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with caplog.at_level(logging.INFO):
            result = ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

        attempts = [r for r in caplog.records if getattr(r, "event", None) == "llm_generation"]
        assert [(r.is_error, getattr(r, "error_type", None)) for r in attempts] == [
            (True, "LLMTruncatedError"),
            (False, None),
        ]

        assert result == {"items": ["ok"]}
        assert mock_client.messages.create.call_count == 2
        # First call used the caller's budget; second call doubled.
        first_kwargs = mock_client.messages.create.call_args_list[0].kwargs
        second_kwargs = mock_client.messages.create.call_args_list[1].kwargs
        assert first_kwargs["max_tokens"] == 1024
        assert second_kwargs["max_tokens"] == 2048

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_truncation_persistent_raises_format_error(self, mock_client_cls):
        """Truncation on every attempt eventually surfaces LLMFormatError."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        truncated = _anthropic_response('{"items": [', stop_reason="max_tokens")
        mock_client.messages.create.return_value = truncated

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMFormatError, match="truncated"):
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

        # MAX_TRUNCATION_RETRIES=2 → up to 3 calls (initial + 2 retries
        # at 2x and 4x), bounded by MAX_RETRIES=3 loop slots.
        assert mock_client.messages.create.call_count == 3
        # Final call hit the 4x cap.
        last_kwargs = mock_client.messages.create.call_args_list[-1].kwargs
        assert last_kwargs["max_tokens"] == 4096

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_a_bounded_call_does_not_escalate_a_truncated_response(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.return_value = _anthropic_response('{"items": [', stop_reason="max_tokens")

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMFormatError, match="truncated"):
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema", max_attempts=2)

        assert mock_client.messages.create.call_count == 1
        assert mock_client.messages.create.call_args.kwargs["max_tokens"] == 1024

    @patch("connectors.llm.anthropic_provider.time.sleep")
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_a_bounded_call_makes_at_most_the_given_attempts_on_transient_errors(self, mock_client_cls, _sleep):
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.side_effect = anthropic.APITimeoutError(request=MagicMock())

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMTimeoutError):
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema", max_attempts=2)

        assert mock_client.messages.create.call_count == 2

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_invalid_json_raises_format_error(self, mock_client_cls):
        """Non-JSON response raises LLMFormatError."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.return_value = _anthropic_response("This is not JSON at all")

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMFormatError, match="Failed to parse"):
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_deeply_nested_json_raises_format_error_not_bare_recursion_error(self, mock_client_cls):
        """A model's own text is untrusted — whoever writes the prompt
        steers it (prompt injection) — and CPython's C JSON scanner raises
        a bare RecursionError on deep nesting, which the existing
        `except json.JSONDecodeError` does not catch. Also not retried:
        `LLMFormatError` is absent from this extractor's own backoff set
        `(LLMRateLimitError, LLMTimeoutError)`, and the one message-matched
        exception to that (truncation) does not match this message either."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.return_value = _anthropic_response("[" * 100_000)

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMFormatError, match="Failed to parse"):
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

        assert mock_client.messages.create.call_count == 1, "a pathological response is not retried"

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_empty_content_raises_refusal(self, mock_client_cls):
        """Empty content list with end_turn raises LLMRefusalError."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        response = MagicMock()
        response.content = []
        response.stop_reason = "end_turn"
        mock_client.messages.create.return_value = response

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMRefusalError, match="refused"):
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

    @patch("connectors.llm.anthropic_provider.time.sleep")
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_backoff_multiplier(self, mock_client_cls, mock_sleep):
        """Exponential backoff doubles the delay on each retry."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.side_effect = anthropic.RateLimitError(
            message="limited",
            response=MagicMock(status_code=429),
            body=None,
        )

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMRateLimitError):
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

        # 3 attempts, 2 sleeps: delay(1)=2, delay(2)=4
        assert mock_sleep.call_count == 2
        mock_sleep.assert_any_call(2)
        mock_sleep.assert_any_call(4)

    # -----------------------------------------------------------------
    # timeout_s: per-call wall-clock budget (TEAG-36 / #2543)
    # -----------------------------------------------------------------

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_timeout_s_is_forwarded_per_request(self, mock_client_cls):
        """timeout_s becomes a per-attempt with_options(timeout=..., max_retries=0)
        call — never the caller's raw budget itself, since some of it is
        already spent by the time the request goes out."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.with_options.return_value = mock_client

        payload = {"items": []}
        mock_client.messages.create.return_value = _anthropic_response(json.dumps(payload))

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        result = ext.extract_json("test", 1024, self.SCHEMA, "test_schema", timeout_s=30.0)

        assert result == payload
        mock_client.with_options.assert_called_once()
        kwargs = mock_client.with_options.call_args.kwargs
        assert kwargs["max_retries"] == 0
        assert 0 < kwargs["timeout"] <= 30.0

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_no_timeout_s_with_options_never_called(self, mock_client_cls):
        """The default (no timeout_s) path is byte-for-byte the old
        behavior: with_options must never be reached, so an existing
        MagicMock-based test asserting on `messages.create` alone stays
        valid."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        payload = {"items": []}
        mock_client.messages.create.return_value = _anthropic_response(json.dumps(payload))

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        result = ext.extract_json("test", 1024, self.SCHEMA, "test_schema")

        assert result == payload
        mock_client.with_options.assert_not_called()

    @patch("connectors.llm.anthropic_provider.time.sleep")
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_deadline_stops_retry_backoff(self, mock_client_cls, mock_sleep):
        """A transient error would normally sleep (INITIAL_BACKOFF_SECONDS=2s)
        and retry — but with a budget far smaller than that backoff, the
        retry loop must raise immediately instead of sleeping past the
        caller's deadline."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.with_options.return_value = mock_client
        mock_client.messages.create.side_effect = anthropic.APITimeoutError(request=MagicMock())

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMTimeoutError):
            # Comfortably long enough for attempt 1 itself (a mocked, local
            # call) to start and fail, but far shorter than the 2s initial
            # backoff — so the sleep-check refuses to sleep past it.
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema", timeout_s=0.2)

        assert mock_client.messages.create.call_count == 1
        mock_sleep.assert_not_called()

    @patch("connectors.llm.anthropic_provider.time.sleep")
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_remaining_budget_shrinks_strictly_across_attempts(self, mock_client_cls, mock_sleep):
        """Each retry gets what is LEFT of the whole-call budget, not a
        fresh copy of it — the with_options(timeout=...) kwarg must shrink
        attempt over attempt as real wall-clock time passes between them."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.with_options.return_value = mock_client

        payload = {"items": []}
        mock_client.messages.create.side_effect = [
            anthropic.APITimeoutError(request=MagicMock()),
            anthropic.APITimeoutError(request=MagicMock()),
            _anthropic_response(json.dumps(payload)),
        ]

        # A generous budget: only `time.sleep` is mocked, so real wall-clock
        # time (however small) elapses between the three attempts.
        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        result = ext.extract_json("test", 1024, self.SCHEMA, "test_schema", timeout_s=100.0)

        assert result == payload
        timeouts = [c.kwargs["timeout"] for c in mock_client.with_options.call_args_list]
        assert len(timeouts) == 3
        assert timeouts[0] > timeouts[1] > timeouts[2]

    @patch("connectors.llm.anthropic_provider.time.sleep")
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_5xx_maps_to_upstream_transient_error(self, mock_client_cls, mock_sleep):
        """A provider 5xx must never escape as a raw, unclassified SDK
        exception — it is transient (subclasses LLMTimeoutError) so the
        worker's own transient-failure set keeps matching it, and the
        existing retry loop retries it exactly like any other timeout."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.side_effect = anthropic.InternalServerError(
            message="internal error",
            response=MagicMock(status_code=500),
            body=None,
        )

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        with pytest.raises(LLMUpstreamError):
            ext.extract_json("test", 1024, self.SCHEMA, "test_schema")
        assert mock_client.messages.create.call_count == 3  # MAX_RETRIES
        assert issubclass(LLMUpstreamError, LLMTimeoutError)


# ===================================================================
# OpenAICompatExtractor tests
# ===================================================================


class TestOpenAICompatExtractor:
    """Tests for connectors.llm.openai_compat.OpenAICompatExtractor."""

    SCHEMA: ClassVar[dict] = {"type": "object", "properties": {"items": {"type": "array"}}}
    BASE_URL = "https://api.example.com/v1"

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_json_schema_success(self, mock_client_cls):
        """json_schema strategy returns parsed dict on success."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        payload = {"items": [{"id": 1}]}
        mock_client.chat.completions.create.return_value = _openai_response(json.dumps(payload))

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="auto",
        )
        result = ext.extract_json("Extract", 1024, self.SCHEMA, "test")

        assert result == payload
        call_kwargs = mock_client.chat.completions.create.call_args[1]
        assert call_kwargs["response_format"]["type"] == "json_schema"

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_fallback_json_schema_to_json_object(self, mock_client_cls):
        """Auto mode falls back from json_schema to json_object."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        payload = {"items": []}
        # First call (json_schema) fails with BadRequestError, second (json_object) succeeds
        mock_client.chat.completions.create.side_effect = [
            openai.BadRequestError(
                message="response_format json_schema not supported",
                response=MagicMock(status_code=400),
                body=None,
            ),
            _openai_response(json.dumps(payload)),
        ]

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="local-model",
            structured_output="auto",
        )
        result = ext.extract_json("Extract", 1024, self.SCHEMA, "test")

        assert result == payload
        assert mock_client.chat.completions.create.call_count == 2

        # Second call should use json_object format
        second_call_kwargs = mock_client.chat.completions.create.call_args_list[1][1]
        assert second_call_kwargs["response_format"]["type"] == "json_object"

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_fallback_to_text_mode(self, mock_client_cls):
        """Auto mode falls back to text when both json_schema and json_object fail."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        payload = {"items": [{"x": 1}]}
        mock_client.chat.completions.create.side_effect = [
            openai.BadRequestError(
                message="response_format json_schema not supported",
                response=MagicMock(status_code=400),
                body=None,
            ),
            openai.BadRequestError(
                message="response_format json_object not supported",
                response=MagicMock(status_code=400),
                body=None,
            ),
            _openai_response(json.dumps(payload)),
        ]

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="local-model",
            structured_output="auto",
        )
        result = ext.extract_json("Extract", 1024, self.SCHEMA, "test")

        assert result == payload
        assert mock_client.chat.completions.create.call_count == 3

        # Third call should NOT have response_format (text fallback)
        third_call_kwargs = mock_client.chat.completions.create.call_args_list[2][1]
        assert "response_format" not in third_call_kwargs

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_strict_mode_raises_unsupported(self, mock_client_cls):
        """strict mode raises LLMUnsupportedError when json_schema fails."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.chat.completions.create.side_effect = openai.BadRequestError(
            message="response_format json_schema not supported",
            response=MagicMock(status_code=400),
            body=None,
        )

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="local-model",
            structured_output="strict",
        )
        with pytest.raises(LLMUnsupportedError, match="No supported structured output"):
            ext.extract_json("Extract", 1024, self.SCHEMA, "test")

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_json_mode_no_text_fallback(self, mock_client_cls):
        """json mode tries json_schema + json_object but NOT text."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.chat.completions.create.side_effect = openai.BadRequestError(
            message="response_format json_schema not supported",
            response=MagicMock(status_code=400),
            body=None,
        )

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="local-model",
            structured_output="json",
        )
        with pytest.raises(LLMUnsupportedError, match="No supported structured output"):
            ext.extract_json("Extract", 1024, self.SCHEMA, "test")

        # json mode: json_schema -> LLMUnsupportedError (skip), json_object -> same
        assert mock_client.chat.completions.create.call_count == 2

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_text_fallback_strips_markdown_fences(self, mock_client_cls):
        """Text fallback strips markdown code fences from response."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        payload = {"items": [{"v": 42}]}
        fenced_json = f"```json\n{json.dumps(payload)}\n```"

        mock_client.chat.completions.create.side_effect = [
            openai.BadRequestError(
                message="response_format json_schema not supported",
                response=MagicMock(status_code=400),
                body=None,
            ),
            openai.BadRequestError(
                message="response_format json_object not supported",
                response=MagicMock(status_code=400),
                body=None,
            ),
            _openai_response(fenced_json),
        ]

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="local-model",
            structured_output="auto",
        )
        result = ext.extract_json("Extract", 1024, self.SCHEMA, "test")

        assert result == payload

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_auth_error(self, mock_client_cls):
        """AuthenticationError raises LLMAuthError without retries."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.chat.completions.create.side_effect = openai.AuthenticationError(
            message="invalid key",
            response=MagicMock(status_code=401),
            body=None,
        )

        ext = OpenAICompatExtractor(
            api_key="sk-bad",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="auto",
        )
        with pytest.raises(LLMAuthError, match="authentication failed"):
            ext.extract_json("Extract", 1024, self.SCHEMA, "test")

        assert mock_client.chat.completions.create.call_count == 1

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_truncation_raises_format_error(self, mock_client_cls):
        """finish_reason='length' raises LLMFormatError immediately (no recursion)."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        mock_client.chat.completions.create.return_value = _openai_response(
            '{"items": [',
            finish_reason="length",
        )

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="auto",
        )
        with pytest.raises(LLMFormatError, match="truncated"):
            ext.extract_json("Extract", 1024, self.SCHEMA, "test")

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_deeply_nested_json_raises_format_error_not_bare_recursion_error(self, mock_client_cls):
        """Same failure as anthropic_provider's sibling test, at this
        provider's own `json.loads(content)` call site: a model's own text
        is untrusted (prompt injection), and CPython's C JSON scanner raises
        a bare RecursionError on deep nesting that the existing
        `except json.JSONDecodeError` does not catch. Not retried either —
        `LLMFormatError` is absent from `(LLMRateLimitError, LLMTimeoutError)`,
        the only exception types this extractor's own loop backs off on."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.chat.completions.create.return_value = _openai_response("[" * 100_000)

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="strict",
        )
        with pytest.raises(LLMFormatError, match="Failed to parse"):
            ext.extract_json("Extract", 1024, self.SCHEMA, "test")

        assert mock_client.chat.completions.create.call_count == 1, "a pathological response is not retried"

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_empty_content_raises_refusal(self, mock_client_cls):
        """Empty content raises LLMRefusalError."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        mock_client.chat.completions.create.return_value = _openai_response(None, finish_reason="stop")

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="auto",
        )
        with pytest.raises(LLMRefusalError, match="refused"):
            ext.extract_json("Extract", 1024, self.SCHEMA, "test")

    @patch("connectors.llm.openai_compat.time.sleep")
    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_rate_limit_retries(self, mock_client_cls, mock_sleep):
        """RateLimitError retries with backoff then succeeds."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        payload = {"items": []}
        mock_client.chat.completions.create.side_effect = [
            openai.RateLimitError(
                message="too many requests",
                response=MagicMock(status_code=429),
                body=None,
            ),
            _openai_response(json.dumps(payload)),
        ]

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="auto",
        )
        result = ext.extract_json("Extract", 1024, self.SCHEMA, "test")

        assert result == payload
        mock_sleep.assert_called_once_with(2)

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_bad_request_non_format_raises_format_error(self, mock_client_cls):
        """BadRequestError not about response_format raises LLMFormatError."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.chat.completions.create.side_effect = openai.BadRequestError(
            message="invalid model parameter",
            response=MagicMock(status_code=400),
            body=None,
        )

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="auto",
        )
        with pytest.raises(LLMFormatError, match="Bad request"):
            ext.extract_json("Extract", 1024, self.SCHEMA, "test")

    # -----------------------------------------------------------------
    # timeout_s: per-call wall-clock budget (TEAG-36 / #2543)
    # -----------------------------------------------------------------

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_timeout_s_is_forwarded_per_request(self, mock_client_cls):
        """timeout_s becomes a per-attempt with_options(timeout=..., max_retries=0)
        call — never the caller's raw budget itself, since some of it is
        already spent by the time the request goes out."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.with_options.return_value = mock_client

        payload = {"items": []}
        mock_client.chat.completions.create.return_value = _openai_response(json.dumps(payload))

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="strict",
        )
        result = ext.extract_json("Extract", 1024, self.SCHEMA, "test", timeout_s=30.0)

        assert result == payload
        mock_client.with_options.assert_called_once()
        kwargs = mock_client.with_options.call_args.kwargs
        assert kwargs["max_retries"] == 0
        assert 0 < kwargs["timeout"] <= 30.0

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_no_timeout_s_with_options_never_called(self, mock_client_cls):
        """The default (no timeout_s) path is byte-for-byte the old
        behavior: with_options must never be reached."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        payload = {"items": []}
        mock_client.chat.completions.create.return_value = _openai_response(json.dumps(payload))

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="strict",
        )
        result = ext.extract_json("Extract", 1024, self.SCHEMA, "test")

        assert result == payload
        mock_client.with_options.assert_not_called()

    @patch("connectors.llm.openai_compat.time.sleep")
    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_deadline_stops_retry_backoff(self, mock_client_cls, mock_sleep):
        """A transient error would normally sleep (INITIAL_BACKOFF_SECONDS=2s)
        and retry — but with a budget far smaller than that backoff, the
        retry loop must raise immediately instead of sleeping past the
        caller's deadline."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.with_options.return_value = mock_client
        mock_client.chat.completions.create.side_effect = openai.APITimeoutError(request=MagicMock())

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="strict",
        )
        with pytest.raises(LLMTimeoutError):
            ext.extract_json("Extract", 1024, self.SCHEMA, "test", timeout_s=0.2)

        assert mock_client.chat.completions.create.call_count == 1
        mock_sleep.assert_not_called()

    @patch("connectors.llm.openai_compat.time.sleep")
    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_remaining_budget_shrinks_strictly_across_attempts(self, mock_client_cls, mock_sleep):
        """Each retry gets what is LEFT of the whole-call budget, not a
        fresh copy of it — the with_options(timeout=...) kwarg must shrink
        attempt over attempt as real wall-clock time passes between them."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.with_options.return_value = mock_client

        payload = {"items": []}
        mock_client.chat.completions.create.side_effect = [
            openai.APITimeoutError(request=MagicMock()),
            openai.APITimeoutError(request=MagicMock()),
            _openai_response(json.dumps(payload)),
        ]

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="strict",
        )
        result = ext.extract_json("Extract", 1024, self.SCHEMA, "test", timeout_s=100.0)

        assert result == payload
        timeouts = [c.kwargs["timeout"] for c in mock_client.with_options.call_args_list]
        assert len(timeouts) == 3
        assert timeouts[0] > timeouts[1] > timeouts[2]

    @patch("connectors.llm.openai_compat.time.sleep")
    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_5xx_maps_to_upstream_transient_error(self, mock_client_cls, mock_sleep):
        """A provider 5xx must never escape as a raw, unclassified SDK
        exception — it is transient (subclasses LLMTimeoutError) so the
        worker's own transient-failure set keeps matching it, and the
        existing retry loop retries it exactly like any other timeout."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.chat.completions.create.side_effect = openai.InternalServerError(
            message="internal error",
            response=MagicMock(status_code=500),
            body=None,
        )

        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=self.BASE_URL,
            model="gpt-4o",
            structured_output="strict",
        )
        with pytest.raises(LLMUpstreamError):
            ext.extract_json("Extract", 1024, self.SCHEMA, "test")
        assert mock_client.chat.completions.create.call_count == 3  # MAX_RETRIES
        assert issubclass(LLMUpstreamError, LLMTimeoutError)


# ===================================================================
# URL sanitization tests
# ===================================================================


class TestURLSanitization:
    """Tests for URL sanitization in logging."""

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            pytest.param("https://api.example.com/v1/chat/completions", "https://api.example.com", id="path"),
            pytest.param("https://api.example.com/v1?token=secret123", "https://api.example.com", id="query"),
            pytest.param("http://localhost:8080/v1", "http://localhost:8080", id="port"),
        ],
    )
    def test_sanitize_url(self, url, expected):
        assert _sanitize_url(url) == expected


# ===================================================================
# _extract_json_from_text tests
# ===================================================================


class TestExtractJsonFromText:
    """Tests for the text-based JSON extraction helper."""

    @pytest.mark.parametrize(
        "text",
        [
            pytest.param('{"key": "value"}', id="direct"),
            pytest.param('```json\n{"key": "value"}\n```', id="fence-json"),
            pytest.param('```\n{"key": "value"}\n```', id="fence-no-lang"),
            pytest.param('Here is the result: {"key": "value"} -- done', id="brace"),
        ],
    )
    def test_extracts(self, text):
        assert _extract_json_from_text(text) == {"key": "value"}

    def test_no_json_raises_format_error(self):
        """No valid JSON raises LLMFormatError."""
        with pytest.raises(LLMFormatError, match="Could not extract valid JSON"):
            _extract_json_from_text("This is just plain text without braces")

    def test_invalid_json_in_braces_raises(self):
        """Malformed JSON in braces raises LLMFormatError."""
        with pytest.raises(LLMFormatError):
            _extract_json_from_text("{not: valid json}")

    # -----------------------------------------------------------------
    # Pathological nesting: the model's own text is untrusted, and
    # whoever writes the prompt steers it (prompt injection). CPython's
    # C JSON scanner raises a bare RecursionError on deep nesting, which
    # `except json.JSONDecodeError` does not catch — each of the three
    # call sites below is exercised on its OWN path, not just the first.
    # -----------------------------------------------------------------

    def test_deeply_nested_array_raises_format_error(self):
        """Direct-parse site: a bare array nests validly at every level,
        so the decoder recurses instead of hitting a syntax error."""
        with pytest.raises(LLMFormatError, match="Could not extract valid JSON"):
            _extract_json_from_text("[" * 100_000)

    def test_deeply_nested_fenced_json_raises_format_error(self):
        """Markdown-fence site: the whole text fails the direct parse fast
        (it starts with a backtick, not a JSON token), so this reaches the
        fence-extraction try/except specifically."""
        with pytest.raises(LLMFormatError, match="Could not extract valid JSON"):
            _extract_json_from_text("```json\n" + "[" * 100_000 + "\n```")

    def test_deeply_nested_brace_fallback_raises_format_error(self):
        """Brace-fallback site: a non-JSON prefix fails the direct parse
        fast and there is no markdown fence, so only the first-brace/
        last-brace slice — itself deeply nested — reaches this try/except."""
        text = "prefix " + ('{"a":' * 50_000) + "0}"
        with pytest.raises(LLMFormatError, match="Could not extract valid JSON"):
            _extract_json_from_text(text)

    def test_oversized_integer_literal_raises_format_error(self):
        """CPython 3.11+ caps int-from-string conversion at
        sys.get_int_max_str_digits() digits (default 4300); past it,
        int() raises a bare ValueError that `except json.JSONDecodeError`
        does not catch either — a different escape from the same call."""
        with pytest.raises(LLMFormatError, match="Could not extract valid JSON"):
            _extract_json_from_text("9" * 5000)


# ===================================================================
# Security tests (no secrets in logs)
# ===================================================================


class TestSecurity:
    """Verify that API keys, prompts, and responses never appear in log output."""

    SECRET_KEY = "sk-ant-SUPER-SECRET-KEY-12345"
    PROMPT_TEXT = "Extract the following secret data from documents"
    RESPONSE_TEXT = '{"items": [{"classified": "top-secret-info"}]}'

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_api_key_not_in_logs(self, mock_client_cls, caplog):
        """API key must never appear in log messages."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.return_value = _anthropic_response(self.RESPONSE_TEXT)

        ext = AnthropicExtractor(api_key=self.SECRET_KEY, model="claude-haiku-4-5-20251001")
        with caplog.at_level(logging.DEBUG, logger="connectors.llm"):
            ext.extract_json(
                self.PROMPT_TEXT,
                1024,
                {"type": "object"},
                "test_schema",
            )

        full_log = caplog.text
        assert self.SECRET_KEY not in full_log

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_prompt_not_in_logs(self, mock_client_cls, caplog):
        """Prompt content must never appear in log messages."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.return_value = _anthropic_response(self.RESPONSE_TEXT)

        ext = AnthropicExtractor(api_key=self.SECRET_KEY, model="claude-haiku-4-5-20251001")
        with caplog.at_level(logging.DEBUG, logger="connectors.llm"):
            ext.extract_json(
                self.PROMPT_TEXT,
                1024,
                {"type": "object"},
                "test_schema",
            )

        full_log = caplog.text
        assert self.PROMPT_TEXT not in full_log

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_response_not_in_logs(self, mock_client_cls, caplog):
        """Response content must never appear in log messages."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.messages.create.return_value = _anthropic_response(self.RESPONSE_TEXT)

        ext = AnthropicExtractor(api_key=self.SECRET_KEY, model="claude-haiku-4-5-20251001")
        with caplog.at_level(logging.DEBUG, logger="connectors.llm"):
            ext.extract_json(
                self.PROMPT_TEXT,
                1024,
                {"type": "object"},
                "test_schema",
            )

        full_log = caplog.text
        assert "top-secret-info" not in full_log
        assert self.RESPONSE_TEXT not in full_log

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_openai_api_key_not_in_logs(self, mock_client_cls, caplog):
        """OpenAI-compat API key must never appear in log messages."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.chat.completions.create.return_value = _openai_response(self.RESPONSE_TEXT)

        ext = OpenAICompatExtractor(
            api_key=self.SECRET_KEY,
            base_url="https://api.example.com/v1",
            model="gpt-4o",
            structured_output="auto",
        )
        with caplog.at_level(logging.DEBUG, logger="connectors.llm"):
            ext.extract_json(
                self.PROMPT_TEXT,
                1024,
                {"type": "object"},
                "test_schema",
            )

        full_log = caplog.text
        assert self.SECRET_KEY not in full_log

    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_openai_url_path_not_in_logs(self, mock_client_cls, caplog):
        """URL paths (may contain tokens) must not appear in logs."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.chat.completions.create.return_value = _openai_response('{"ok": true}')

        sensitive_url = "https://api.example.com/v1/secret-path?token=abc123"
        ext = OpenAICompatExtractor(
            api_key="sk-test",
            base_url=sensitive_url,
            model="gpt-4o",
            structured_output="auto",
        )
        with caplog.at_level(logging.DEBUG, logger="connectors.llm"):
            ext.extract_json("test", 1024, {"type": "object"}, "test_schema")

        full_log = caplog.text
        assert "secret-path" not in full_log
        assert "token=abc123" not in full_log
        # But the host SHOULD be present (safe to log)
        assert "api.example.com" in full_log


class TestVertexProvider:
    """provider: vertex — Claude through Google Vertex AI (ADC, no API key)."""

    def test_to_vertex_model_id_table(self):
        from connectors.llm.vertex_provider import to_vertex_model_id

        cases = {
            "claude-haiku-4-5-20251001": "claude-haiku-4-5@20251001",
            "claude-3-5-sonnet-20241022": "claude-3-5-sonnet@20241022",
            "claude-sonnet-4-6": "claude-sonnet-4-6",  # bare current-gen id
            "claude-haiku-4-5@20251001": "claude-haiku-4-5@20251001",  # idempotent
            "": "",
            "  claude-opus-4-7  ": "claude-opus-4-7",
        }
        for given, expected in cases.items():
            assert to_vertex_model_id(given) == expected, given

    @patch("connectors.llm.vertex_provider.anthropic.AnthropicVertex")
    def test_factory_builds_vertex_extractor(self, mock_vertex_cls):
        from connectors.llm.vertex_provider import VertexExtractor

        ext = create_extractor(
            {
                "provider": "vertex",
                "vertex": {"project_id": "proj-1", "region": "Europe-West1"},
                "model": "claude-haiku-4-5-20251001",
            }
        )
        assert isinstance(ext, VertexExtractor)
        assert ext._model == "claude-haiku-4-5@20251001"
        assert ext._TRACE_PROVIDER == "gcp.vertex_ai"  # bills through Google Cloud, not a direct Anthropic call
        ctor = dict(mock_vertex_cls.call_args.kwargs)
        assert ctor.pop("http_client") is not None
        assert ctor == {"project_id": "proj-1", "region": "europe-west1"}

    @patch("connectors.llm.vertex_provider.anthropic.AnthropicVertex")
    def test_vertex_needs_no_api_key(self, mock_vertex_cls):
        """No api_key in the config is fine — auth is Google ADC in the SDK."""
        ext = create_extractor({"provider": "vertex", "vertex": {"project_id": "p"}})
        assert ext._model == DEFAULT_MODEL.replace("-20251001", "@20251001")

    def test_vertex_missing_project_id_raises(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_VERTEX_PROJECT_ID", raising=False)
        with pytest.raises(ValueError, match="project id"):
            create_extractor({"provider": "vertex"})

    def test_vertex_region_defaults_to_global(self, monkeypatch):
        from connectors.llm.vertex_provider import resolve_vertex_settings

        monkeypatch.delenv("CLOUD_ML_REGION", raising=False)
        assert resolve_vertex_settings({"project_id": "p"}) == ("p", "global")

    def test_vertex_settings_env_fallback(self, monkeypatch):
        from connectors.llm.vertex_provider import resolve_vertex_settings

        monkeypatch.setenv("ANTHROPIC_VERTEX_PROJECT_ID", "env-proj")
        monkeypatch.setenv("CLOUD_ML_REGION", "US-EAST5")
        assert resolve_vertex_settings(None) == ("env-proj", "us-east5")

    def test_vertex_malformed_settings_raise(self, monkeypatch):
        """The region is interpolated into the Vertex HOSTNAME and the project
        into the path, so both are held to the Google resource-id character
        set — otherwise `ai.provider: vertex` with a crafted region would send
        the server-side Google OAuth token to a non-Google host."""
        from connectors.llm.vertex_provider import resolve_vertex_settings

        monkeypatch.delenv("CLOUD_ML_REGION", raising=False)
        monkeypatch.delenv("ANTHROPIC_VERTEX_PROJECT_ID", raising=False)

        for region in ("evil.com/x", "us-east5.evil.com", "eu@west", "-eu"):
            with pytest.raises(ValueError, match="region is malformed"):
                resolve_vertex_settings({"project_id": "p", "region": region})
        for project in ("proj/../x", "proj?a=b", "-proj"):
            with pytest.raises(ValueError, match="project_id is malformed"):
                resolve_vertex_settings({"project_id": project, "region": "us-east5"})

        assert resolve_vertex_settings({"project_id": "my-proj", "region": "us-east5"}) == ("my-proj", "us-east5")

    def test_vertex_missing_google_auth_fails_fast(self, monkeypatch):
        import builtins

        real_import = builtins.__import__

        def _no_google(name, *a, **k):
            if name == "google.auth" or name.startswith("google.auth"):
                raise ImportError("No module named 'google'")
            return real_import(name, *a, **k)

        monkeypatch.setattr(builtins, "__import__", _no_google)
        with pytest.raises(ValueError, match=r"anthropic\[vertex\]"):
            create_extractor({"provider": "vertex", "vertex": {"project_id": "p"}})

    @patch("connectors.llm.vertex_provider.anthropic.AnthropicVertex")
    def test_vertex_extract_json_happy_path(self, mock_vertex_cls):
        from connectors.llm.factory import create_vertex_extractor

        mock_client = MagicMock()
        mock_vertex_cls.return_value = mock_client
        resp = MagicMock()
        resp.stop_reason = "end_turn"
        resp.content = [MagicMock(text='{"answer": 42}')]
        mock_client.messages.create.return_value = resp

        ext = create_vertex_extractor("claude-haiku-4-5-20251001", {"vertex": {"project_id": "p", "region": "global"}})
        out = ext.extract_json(
            prompt="q",
            max_tokens=64,
            json_schema={"type": "object", "properties": {"answer": {"type": "integer"}}},
            schema_name="t",
        )
        assert out == {"answer": 42}
        assert mock_client.messages.create.call_args.kwargs["model"] == "claude-haiku-4-5@20251001"

    @patch("connectors.llm.vertex_provider.anthropic.AnthropicVertex")
    def test_vertex_forwards_timeout_s(self, mock_vertex_cls):
        """Vertex inherits extract_json wholesale from AnthropicExtractor —
        timeout_s must flow through the same with_options(...) path with no
        code of its own."""
        from connectors.llm.factory import create_vertex_extractor

        mock_client = MagicMock()
        mock_vertex_cls.return_value = mock_client
        mock_client.with_options.return_value = mock_client
        resp = MagicMock()
        resp.stop_reason = "end_turn"
        resp.content = [MagicMock(text='{"answer": 42}')]
        mock_client.messages.create.return_value = resp

        ext = create_vertex_extractor("claude-haiku-4-5-20251001", {"vertex": {"project_id": "p", "region": "global"}})
        out = ext.extract_json(
            prompt="q",
            max_tokens=64,
            json_schema={"type": "object", "properties": {"answer": {"type": "integer"}}},
            schema_name="t",
            timeout_s=30.0,
        )
        assert out == {"answer": 42}
        mock_client.with_options.assert_called_once()
        kwargs = mock_client.with_options.call_args.kwargs
        assert kwargs["max_retries"] == 0
        assert 0 < kwargs["timeout"] <= 30.0

    def test_vertex_permission_denied_maps_to_auth_error(self):
        """403 (API not enabled / missing aiplatform permission) is an
        auth-shaped, non-retryable failure."""
        from connectors.llm.vertex_provider import VertexExtractor

        class _PermErr(anthropic.PermissionDeniedError):
            def __init__(self):
                Exception.__init__(self, "permission denied")

        ext = VertexExtractor.__new__(VertexExtractor)
        ext._model = "m"
        client = MagicMock()
        client.messages.create.side_effect = _PermErr()
        ext._client = client
        with pytest.raises(LLMAuthError, match="permission denied"):
            ext.extract_json(prompt="q", max_tokens=8, json_schema={"type": "object"}, schema_name="t")

    def test_vertex_google_auth_exception_maps_to_auth_error(self):
        from google.auth.exceptions import DefaultCredentialsError

        from connectors.llm.vertex_provider import VertexExtractor

        ext = VertexExtractor.__new__(VertexExtractor)
        ext._model = "m"
        client = MagicMock()
        client.messages.create.side_effect = DefaultCredentialsError("no ADC")
        ext._client = client
        with pytest.raises(LLMAuthError, match="GOOGLE_APPLICATION_CREDENTIALS"):
            ext.extract_json(prompt="q", max_tokens=8, json_schema={"type": "object"}, schema_name="t")

    def test_vertex_inherits_the_deep_nesting_fix(self):
        """VertexExtractor does not override `_attempt_extraction`'s JSON-
        parsing tail — it inherits AnthropicExtractor's wholesale — so the
        fix for a bare RecursionError escaping `json.loads` must carry over
        without a Vertex-specific change."""
        from connectors.llm.vertex_provider import VertexExtractor

        ext = VertexExtractor.__new__(VertexExtractor)
        ext._model = "m"
        client = MagicMock()
        client.messages.create.return_value = _anthropic_response("[" * 100_000)
        ext._client = client
        with pytest.raises(LLMFormatError, match="Failed to parse"):
            ext.extract_json(prompt="q", max_tokens=8, json_schema={"type": "object"}, schema_name="t")

    @patch("connectors.llm.vertex_provider.anthropic.AnthropicVertex")
    def test_factory_log_carries_no_secrets(self, mock_vertex_cls, caplog):
        """project/region are not secrets and may be logged; nothing else is."""
        with caplog.at_level(logging.INFO, logger="connectors.llm.factory"):
            create_extractor({"provider": "vertex", "vertex": {"project_id": "proj-1", "region": "global"}})
        joined = " ".join(r.getMessage() for r in caplog.records)
        assert "proj-1" in joined
        assert "sk-" not in joined


class TestVertexConfigOrNone:
    def test_explicit_vertex_config_wins(self):
        from connectors.llm.factory import vertex_config_or_none

        assert vertex_config_or_none({"provider": "vertex", "vertex": {"project_id": "p", "region": "eu"}}) == (
            "p",
            "eu",
        )

    def test_other_provider_returns_none(self, monkeypatch):
        from connectors.llm.factory import vertex_config_or_none

        monkeypatch.setenv("ANTHROPIC_VERTEX_PROJECT_ID", "env-proj")
        assert vertex_config_or_none({"provider": "anthropic", "api_key": "sk-x"}) is None

    def test_incomplete_vertex_block_warns_and_returns_none(self, monkeypatch, caplog):
        from connectors.llm.factory import vertex_config_or_none

        monkeypatch.delenv("ANTHROPIC_VERTEX_PROJECT_ID", raising=False)
        with caplog.at_level(logging.WARNING, logger="connectors.llm.factory"):
            assert vertex_config_or_none({"provider": "vertex"}) is None
        assert "incomplete" in caplog.text

    def test_env_pair_counts_only_without_static_keys(self, monkeypatch):
        from connectors.llm import factory

        monkeypatch.setattr(factory, "_load_ai_config_or_none", lambda: None)
        monkeypatch.setenv("ANTHROPIC_VERTEX_PROJECT_ID", "env-proj")
        monkeypatch.setenv("CLOUD_ML_REGION", "global")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        assert factory.vertex_config_or_none(None) == ("env-proj", "global")
        # A static key wins — existing deployments are unchanged.
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
        assert factory.vertex_config_or_none(None) is None


def _runtime_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "inprocess_llm_runtime" else real(name))


def _wire_anthropic(monkeypatch, steps):
    import httpx2

    requests = []

    def answer(request):
        requests.append(json.loads(request.content))
        status, payload = steps.pop(0)
        return httpx2.Response(status, json=payload)

    class WiredAnthropic(anthropic.AsyncAnthropic):
        def __init__(self, **kwargs):
            transport = httpx2.MockTransport(answer)
            super().__init__(**kwargs, http_client=anthropic.DefaultAsyncHttpxClient(transport=transport))

    monkeypatch.setattr(anthropic, "AsyncAnthropic", WiredAnthropic)
    return requests


def _wire_openai(monkeypatch, steps):
    import httpx2

    requests = []

    def answer(request):
        requests.append(json.loads(request.content))
        status, payload = steps.pop(0)
        return httpx2.Response(status, json=payload)

    class WiredOpenAI(openai.AsyncOpenAI):
        def __init__(self, **kwargs):
            kwargs["http_client"] = openai.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(answer))
            super().__init__(**kwargs)

    monkeypatch.setattr(openai, "AsyncOpenAI", WiredOpenAI)
    return requests


def _chat_completion(text):
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": "gateway-model",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def _message(text, *, stop_reason="end_turn", cache_read=0, cache_write=0):
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 100,
            "output_tokens": 20,
            "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_write,
        },
    }


def _api_error(kind, message):
    return {"type": "error", "error": {"type": kind, "message": message}}


class TestInProcessRuntime:
    SCHEMA: ClassVar[dict] = {"type": "object", "properties": {"answer": {"type": "integer"}}, "required": ["answer"]}
    CONFIG: ClassVar[dict] = {"provider": "anthropic", "api_key": "sk-ant-test", "model": "claude-haiku-5-5"}

    def test_extract_json_runs_on_the_runtime_with_native_output_and_uncached_input(self, monkeypatch, caplog):
        _runtime_on(monkeypatch)
        requests = _wire_anthropic(monkeypatch, [(200, _message('{"answer": 42}', cache_read=1000, cache_write=300))])
        extractor = create_extractor(dict(self.CONFIG))

        with caplog.at_level(logging.INFO, logger="src.observability.llm_tracing"):
            result = extractor.extract_json("question", 256, self.SCHEMA, "probe", system="rules")

        assert result == {"answer": 42}
        assert requests[0]["output_config"]["format"]["type"] == "json_schema"
        assert requests[0]["system"] == [{"type": "text", "text": "rules"}]
        record = next(r for r in caplog.records if r.getMessage() == "llm generation")
        tokens = (record.input_tokens, record.cache_read_tokens, record.cache_creation_tokens, record.output_tokens)
        assert (record.provider, tokens) == ("anthropic", (100, 1000, 300, 20))
        assert extractor.last_usage == {
            "input_tokens": 100,
            "output_tokens": 20,
            "cache_read_input_tokens": 1000,
            "cache_creation_input_tokens": 300,
        }

    @pytest.mark.parametrize(
        ("runtime", "config", "message"),
        [
            pytest.param(
                False,
                {"provider": "google", "api_key": "k", "model": "gemini-2.5-flash"},
                "inprocess_llm_runtime",
                id="google-needs-the-switch",
            ),
            pytest.param(
                False,
                {"provider": "openai", "api_key": "k", "model": "gpt-5-mini"},
                "inprocess_llm_runtime",
                id="openai-needs-the-switch",
            ),
            pytest.param(
                True, {"provider": "google", "api_key": "k"}, "ai.model is required", id="google-needs-a-model"
            ),
        ],
    )
    def test_runtime_only_providers_are_refused(self, monkeypatch, runtime, config, message):
        if runtime:
            _runtime_on(monkeypatch)
        with pytest.raises(ValueError, match=message):
            create_extractor(config)

    @pytest.mark.parametrize(
        ("config", "provider", "model"),
        [
            pytest.param(
                {
                    "provider": "vertex",
                    "model": "claude-haiku-4-5-20251001",
                    "vertex": {"project_id": "p", "region": "global"},
                },
                "vertex",
                "claude-haiku-4-5@20251001",
                id="vertex-claude",
            ),
            pytest.param(
                {"provider": "vertex", "model": "gemini-2.5-flash", "vertex": {"project_id": "p", "region": "global"}},
                "vertex",
                "gemini-2.5-flash",
                id="vertex-gemini",
            ),
            pytest.param(
                {"provider": "google", "api_key": "k", "model": "gemini-2.5-flash"},
                "google",
                "gemini-2.5-flash",
                id="google",
            ),
            pytest.param(
                {"provider": "openai", "api_key": "k", "model": "gpt-5-mini"}, "openai", "gpt-5-mini", id="openai"
            ),
        ],
    )
    def test_switch_routes_each_provider_to_its_model(self, monkeypatch, config, provider, model):
        _runtime_on(monkeypatch)

        extractor = create_extractor(config)

        assert (extractor.provider_name, extractor._model) == (provider, model)

    @pytest.mark.parametrize(
        ("status", "payload", "error"),
        [
            pytest.param(401, _api_error("authentication_error", "invalid x-api-key"), LLMAuthError, id="401"),
            pytest.param(
                404, _api_error("not_found_error", "model: claude-haiku-5-5"), LLMModelNotFoundError, id="404"
            ),
            pytest.param(
                400,
                _api_error("invalid_request_error", "Your credit balance is too low to access the API"),
                LLMQuotaExhaustedError,
                id="400-quota",
            ),
            pytest.param(
                400, _api_error("invalid_request_error", "output_config.format: invalid"), LLMUnsupportedError, id="400"
            ),
        ],
    )
    def test_provider_refusals_keep_their_error_types(self, monkeypatch, status, payload, error):
        _runtime_on(monkeypatch)
        requests = _wire_anthropic(monkeypatch, [(status, payload)])
        extractor = create_extractor(dict(self.CONFIG))

        with pytest.raises(error):
            extractor.extract_json("question", 64, self.SCHEMA, "probe")
        assert len(requests) == 1

    @pytest.mark.parametrize(
        ("mode", "statuses", "formats"),
        [
            pytest.param("json", [400, 200], ["json_schema", "json_object"], id="json-falls-back-to-json-object"),
            pytest.param("auto", [400, 400, 200], ["json_schema", "json_object", None], id="auto-falls-back-to-prompt"),
        ],
    )
    def test_gateway_without_json_schema_falls_back_layer_by_layer(self, monkeypatch, mode, statuses, formats):
        _runtime_on(monkeypatch)
        monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gateway.example.com")
        refusal = {"error": {"message": "response_format is not supported", "type": "invalid_request_error"}}
        steps = [(status, _chat_completion('{"answer": 7}') if status == 200 else refusal) for status in statuses]
        requests = _wire_openai(monkeypatch, steps)
        config = {
            "provider": "openai_compat",
            "api_key": "sk-gateway",
            "base_url": "https://gateway.example.com/v1",
            "model": "gateway-model",
            "structured_output": mode,
        }

        result = create_extractor(config).extract_json("question", 64, self.SCHEMA, "probe")

        assert result == {"answer": 7}
        assert [(r.get("response_format") or {}).get("type") for r in requests] == formats

    @patch("connectors.llm.anthropic_provider.time.sleep")
    def test_truncated_answer_is_retried_with_a_doubled_budget(self, _sleep, monkeypatch):
        _runtime_on(monkeypatch)
        truncated = _message('{"answer": 4', stop_reason="max_tokens")
        requests = _wire_anthropic(monkeypatch, [(200, truncated), (200, truncated), (200, _message('{"answer": 4}'))])
        extractor = create_extractor(dict(self.CONFIG))

        assert extractor.extract_json("question", 100, self.SCHEMA, "probe") == {"answer": 4}
        assert [r["max_tokens"] for r in requests] == [100, 200, 400]
