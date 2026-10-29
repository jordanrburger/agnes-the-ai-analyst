import pytest

from connectors.llm.exceptions import LLMAuthError, LLMModelNotFoundError, LLMRateLimitError, LLMTimeoutError
from src.corporate_memory.llm_client import DefaultModelExtractor, build_memory_extractor
from src.session_analysis.llm_model import extractor_model


def _config(monkeypatch, **sections):
    monkeypatch.setattr("app.instance_config.load_instance_config", lambda **_kwargs: sections)


ANTHROPIC = {"provider": "anthropic", "api_key": "test-key", "model": "claude-sonnet-5"}


def test_memory_defaults_to_haiku_5_5_whatever_session_analysis_pins(monkeypatch):
    _config(monkeypatch, ai=ANTHROPIC, session_analysis={"model": "claude-haiku-4-5-20251001"})
    assert extractor_model(build_memory_extractor()) == "claude-haiku-5-5"


def test_a_pinned_memory_model_is_used_as_is(monkeypatch):
    _config(monkeypatch, ai=ANTHROPIC, corporate_memory_v2={"model": "claude-haiku-4-5-20251001"})
    extractor = build_memory_extractor()
    assert not isinstance(extractor, DefaultModelExtractor)
    assert extractor_model(extractor) == "claude-haiku-4-5-20251001"


def test_an_openai_compatible_provider_keeps_the_session_analysis_model(monkeypatch):
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gateway.example.com")
    _config(
        monkeypatch,
        ai={"provider": "openai_compat", "api_key": "k", "base_url": "https://gateway.example.com/v1", "model": "m"},
        session_analysis={"model": "local-small"},
    )
    assert extractor_model(build_memory_extractor()) == "local-small"


class _Fake:
    def __init__(self, model, error=None):
        self.model = model
        self.error = error
        self.calls = 0
        self.timeouts = []

    def extract_json(self, *args, timeout_s=None, **kwargs):
        self.calls += 1
        self.timeouts.append(timeout_s)
        if self.error:
            raise self.error
        return {"model": self.model}


def _default_model(primary, fallback):
    return DefaultModelExtractor(primary, fallback, owner="corporate memory", setting="corporate_memory_v2.model")


def test_an_unreachable_default_falls_back_once_and_stays_there():
    primary = _Fake("claude-haiku-5-5", LLMModelNotFoundError("404"))
    fallback = _Fake("claude-haiku-4-5-20251001")
    extractor = _default_model(primary, lambda: fallback)
    assert extractor.extract_json("p", 10, {}, "s") == {"model": "claude-haiku-4-5-20251001"}
    assert extractor.extract_json("p", 10, {}, "s") == {"model": "claude-haiku-4-5-20251001"}
    assert (primary.calls, fallback.calls) == (1, 2)
    assert extractor_model(extractor) == "claude-haiku-4-5-20251001"


def test_the_fallback_call_gets_only_the_budget_left():
    primary = _Fake("claude-haiku-5-5", LLMModelNotFoundError("404"))
    fallback = _Fake("claude-haiku-4-5-20251001")
    _default_model(primary, lambda: fallback).extract_json("p", 10, {}, "s", timeout_s=30.0)
    assert 0 < fallback.timeouts[0] <= 30.0
    spent = _default_model(_Fake("claude-haiku-5-5", LLMModelNotFoundError("404")), lambda: _Fake("x"))
    with pytest.raises(LLMTimeoutError):
        spent.extract_json("p", 10, {}, "s", timeout_s=0.0)


def _auth_error(status):
    error = LLMAuthError(str(status))
    error.__cause__ = type("ProviderError", (Exception,), {"status_code": status})()
    return error


def test_a_permission_denied_default_falls_back_but_a_bad_credential_is_raised():
    denied = _default_model(_Fake("claude-haiku-5-5", _auth_error(403)), lambda: _Fake("fallback"))
    assert denied.extract_json("p", 10, {}, "s") == {"model": "fallback"}
    rejected = _default_model(_Fake("claude-haiku-5-5", _auth_error(401)), lambda: _Fake("fallback"))
    with pytest.raises(LLMAuthError):
        rejected.extract_json("p", 10, {}, "s")


def test_other_errors_and_a_same_model_fallback_are_raised():
    limited = _default_model(_Fake("claude-haiku-5-5", LLMRateLimitError("429")), lambda: _Fake("x"))
    with pytest.raises(LLMRateLimitError):
        limited.extract_json("p", 10, {}, "s")
    same = _default_model(_Fake("claude-haiku-5-5", LLMModelNotFoundError("404")), lambda: _Fake("claude-haiku-5-5"))
    with pytest.raises(LLMModelNotFoundError):
        same.extract_json("p", 10, {}, "s")
