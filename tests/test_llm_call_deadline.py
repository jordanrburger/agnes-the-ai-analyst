"""The caller's deadline is enforced for the caller (Devin Review on #2700).

An httpx timeout is per phase, not a stopwatch: ``with_options(timeout=r)``
alone lets one request run for several times ``r``. ``call_with_deadline``
returns control at ``r`` regardless of what the transport is still doing.
"""

from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from connectors.llm.anthropic_provider import AnthropicExtractor
from connectors.llm.deadline import call_with_deadline
from connectors.llm.exceptions import LLMTimeoutError
from connectors.llm.openai_compat import OpenAICompatExtractor

SCHEMA = {"type": "object", "properties": {"items": {"type": "array"}}}


def _hang(seconds: float):
    """A provider call that neither returns nor times out on its own."""

    def _call(**_kwargs):
        threading.Event().wait(seconds)
        return MagicMock()

    return _call


class TestCallWithDeadline:
    def test_a_fast_call_returns_its_value(self):
        assert call_with_deadline(lambda: 42, 1.0, what="fast") == 42

    def test_a_hung_call_is_abandoned_at_the_deadline(self):
        t0 = time.monotonic()
        with pytest.raises(LLMTimeoutError, match="exceeded the caller's remaining budget"):
            call_with_deadline(lambda: threading.Event().wait(3), 0.2, what="slow")
        assert time.monotonic() - t0 < 1.0, "the caller waited for the transport, not for its deadline"

    def test_the_calls_own_exception_is_reraised_as_is(self):
        with pytest.raises(ValueError, match="boom"):
            call_with_deadline(lambda: (_ for _ in ()).throw(ValueError("boom")), 1.0, what="raise")

    def test_a_spent_budget_never_starts_the_call(self):
        called = []
        with pytest.raises(LLMTimeoutError):
            call_with_deadline(lambda: called.append(1), 0.0, what="spent")
        assert called == []


class TestProvidersHonourTheDeadline:
    @patch("connectors.llm.anthropic_provider.time.sleep")
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_anthropic_returns_at_the_deadline_while_the_request_hangs(self, mock_client_cls, _sleep):
        client = MagicMock()
        mock_client_cls.return_value = client
        client.with_options.return_value = client
        client.messages.create.side_effect = _hang(3)

        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        t0 = time.monotonic()
        with pytest.raises(LLMTimeoutError):
            ext.extract_json("test", 1024, SCHEMA, "test_schema", timeout_s=0.3)
        assert time.monotonic() - t0 < 1.5
        timeouts = [c.kwargs["timeout"] for c in client.with_options.call_args_list]
        assert timeouts and all(0 < t <= 0.3 for t in timeouts), timeouts
        assert all(c.kwargs["max_retries"] == 0 for c in client.with_options.call_args_list)

    @patch("connectors.llm.openai_compat.time.sleep")
    @patch("connectors.llm.openai_compat.openai.OpenAI")
    def test_openai_compat_returns_at_the_deadline_while_the_request_hangs(self, mock_client_cls, _sleep):
        client = MagicMock()
        mock_client_cls.return_value = client
        client.with_options.return_value = client
        client.chat.completions.create.side_effect = _hang(3)

        ext = OpenAICompatExtractor(api_key="test-key", base_url="https://example.invalid/v1", model="m1")
        t0 = time.monotonic()
        with pytest.raises(LLMTimeoutError):
            ext.extract_json("test", 1024, SCHEMA, "test_schema", timeout_s=0.3)
        assert time.monotonic() - t0 < 1.5
        timeouts = [c.kwargs["timeout"] for c in client.with_options.call_args_list]
        assert timeouts and all(0 < t <= 0.3 for t in timeouts), timeouts

    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_without_a_budget_the_call_is_made_inline(self, mock_client_cls):
        client = MagicMock()
        mock_client_cls.return_value = client
        seen = []
        client.messages.create.side_effect = lambda **kw: seen.append(threading.current_thread().name) or MagicMock()
        ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
        try:
            ext.extract_json("test", 1024, SCHEMA, "test_schema")
        except Exception:  # noqa: BLE001 — a MagicMock response fails JSON parsing; the thread is the point
            pass
        assert seen and seen[0] == threading.current_thread().name
        client.with_options.assert_not_called()
