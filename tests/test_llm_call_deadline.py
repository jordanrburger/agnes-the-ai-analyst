"""The caller's deadline is enforced for the caller (Devin Review on #2700).

An httpx timeout is per phase, not a stopwatch: ``with_options(timeout=r)``
alone lets one request run for several times ``r``. ``call_with_deadline``
returns control at ``r`` regardless of what the transport is still doing.
"""

from __future__ import annotations

import contextlib
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from connectors.llm import deadline as deadline_mod
from connectors.llm.anthropic_provider import AnthropicExtractor
from connectors.llm.deadline import call_with_deadline
from connectors.llm.exceptions import LLMTimeoutError
from connectors.llm.openai_compat import OpenAICompatExtractor

SCHEMA = {"type": "object", "properties": {"items": {"type": "array"}}}


@pytest.fixture(autouse=True)
def _drain_abandoned_calls():
    """Every hung call a test abandons is still counted until its thread
    ends; a later test must not inherit that pile."""
    for _ in range(600):
        if deadline_mod.abandoned_calls() == 0:
            break
        time.sleep(0.01)
    assert deadline_mod.abandoned_calls() == 0
    yield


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
        with contextlib.suppress(Exception):  # a MagicMock response fails JSON parsing; the thread is the point
            ext.extract_json("test", 1024, SCHEMA, "test_schema")
        assert seen and seen[0] == threading.current_thread().name
        client.with_options.assert_not_called()


class TestAbandonedCallsAreBounded:
    def test_a_pile_of_abandoned_calls_refuses_the_next_one_until_it_drains(self):
        """Devin Review on #2700: a peer that trickles bytes forever defeats
        the per-phase timeouts and Python cannot kill the helper thread, so
        abandoned calls must be bounded, not merely daemonised."""
        gates = [threading.Event() for _ in range(deadline_mod.MAX_ABANDONED_CALLS)]
        try:
            for gate in gates:
                with pytest.raises(LLMTimeoutError, match="exceeded"):
                    call_with_deadline(gate.wait, 0.05, what="hung")
            assert deadline_mod.abandoned_calls() == deadline_mod.MAX_ABANDONED_CALLS
            called = []
            with pytest.raises(LLMTimeoutError, match="abandoned provider calls are still in flight"):
                call_with_deadline(lambda: called.append(1), 1.0, what="refused")
            assert called == [], "the refused call must not even start"
        finally:
            for gate in gates:
                gate.set()
        for _ in range(200):
            if deadline_mod.abandoned_calls() == 0:
                break
            time.sleep(0.01)
        assert deadline_mod.abandoned_calls() == 0
        assert call_with_deadline(lambda: "ok", 1.0, what="after-drain") == "ok"


class TestPreparationTimeCountsAgainstTheBudget:
    @patch("connectors.llm.anthropic_provider.time.sleep")
    @patch("connectors.llm.anthropic_provider.anthropic.Anthropic")
    def test_the_wait_gets_what_is_left_after_request_preparation(self, mock_client_cls, _sleep):
        """Devin Review on #2700: the attempt used to receive a duration
        computed before schema copying / request construction, so the wait
        could overrun the whole-call budget by the preparation time."""
        client = MagicMock()
        mock_client_cls.return_value = client
        client.with_options.return_value = client
        client.messages.create.side_effect = _hang(3)

        import connectors.llm.anthropic_provider as mod

        real_strict = mod._strict_json_schema
        depth = {"n": 0}

        def slow_strict(schema):
            # Recursive helper: sleep on the outermost call only, so the
            # preparation costs 0.25 s, not 0.25 s per nested schema node.
            if depth["n"] == 0:
                threading.Event().wait(0.25)
            depth["n"] += 1
            try:
                return real_strict(schema)
            finally:
                depth["n"] -= 1

        with patch.object(mod, "_strict_json_schema", slow_strict):
            ext = AnthropicExtractor(api_key="sk-ant-test", model="claude-haiku-4-5-20251001")
            t0 = time.monotonic()
            with pytest.raises(LLMTimeoutError):
                ext.extract_json("test", 1024, SCHEMA, "test_schema", timeout_s=0.5)
            elapsed = time.monotonic() - t0
        assert elapsed < 0.9, f"the whole call overran its 0.5s budget: {elapsed:.2f}s"
        timeouts = [c.kwargs["timeout"] for c in client.with_options.call_args_list]
        assert timeouts and timeouts[0] <= 0.3, (
            f"the wait was handed a budget preparation had already spent: {timeouts}"
        )


class TestLiveCallsAreCapped:
    def test_a_burst_cannot_hold_more_threads_than_the_cap(self, monkeypatch):
        """Devin Review on #2700, round 3: the abandoned count only bounds
        accumulation over time; a burst that hangs together must be stopped
        by a reservation taken before each helper thread starts."""
        monkeypatch.setattr(deadline_mod, "MAX_LIVE_CALLS", 3)
        gate = threading.Event()
        errors: list[BaseException] = []

        def hold():
            try:
                call_with_deadline(gate.wait, 5.0, what="burst")
            except BaseException as e:  # noqa: BLE001
                errors.append(e)

        callers = [threading.Thread(target=hold, daemon=True) for _ in range(3)]
        try:
            for c in callers:
                c.start()
            for _ in range(500):
                if deadline_mod.live_calls() == 3:
                    break
                time.sleep(0.01)
            assert deadline_mod.live_calls() == 3
            with pytest.raises(LLMTimeoutError, match="already hold a thread"):
                call_with_deadline(lambda: "never", 1.0, what="fourth")
        finally:
            gate.set()
            for c in callers:
                c.join(timeout=5)
        assert errors == [], errors
        for _ in range(500):
            if deadline_mod.live_calls() == 0:
                break
            time.sleep(0.01)
        assert deadline_mod.live_calls() == 0
        assert call_with_deadline(lambda: "ok", 1.0, what="after") == "ok"
