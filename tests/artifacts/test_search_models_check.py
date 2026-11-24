from __future__ import annotations

import pytest

from src.artifacts import search_models, search_models_check


def _embeddings(dimensions: int = 4, timeout_ms: int = 300, url: str = "http://models.internal/v1/embeddings"):
    return search_models.EmbeddingsConfig(url=url, model="m", dimensions=dimensions, timeout_ms=timeout_ms, batch=8)


def _reranker():
    return search_models.RerankerConfig(
        url="http://models.internal/v1/rerank", model="r", prompt_template="none", timeout_ms=800, top_n=20
    )


@pytest.mark.parametrize(
    ("returned", "configured", "state"),
    [(4, 4, "ok"), (1024, 4, "failed")],
)
def test_the_embeddings_check_compares_the_returned_size_with_the_setting(monkeypatch, returned, configured, state):
    monkeypatch.setattr(search_models, "embeddings_config", lambda: _embeddings(configured))
    monkeypatch.setattr(search_models, "probe_embedding", lambda config, text, timeout_s: [0.1] * returned)

    row = search_models_check.check_embeddings()

    assert (row["state"], row["returned_dimensions"]) == (state, returned)
    assert ("search.embeddings.dimensions to 1024" in row["detail"]) is (state == "failed")


def test_a_model_that_cannot_be_called_is_reported_with_the_reason_and_blocks_ready(monkeypatch):
    def refuse(config, text, timeout_s):
        raise search_models.SearchModelError("search model host is not allowlisted")

    monkeypatch.setattr(search_models, "embeddings_config", lambda: _embeddings())
    monkeypatch.setattr(search_models, "probe_embedding", refuse)
    monkeypatch.setattr(search_models, "reranker_config", lambda: None)

    result = search_models_check.check()

    assert result["embeddings"]["detail"] == "search model host is not allowlisted"
    assert (result["ready"], result["reranker"]["state"]) == (False, "off")


@pytest.mark.parametrize(("scores", "state"), [([0.9, 0.1], "ok"), ([0.1, 0.9], "failed")])
def test_the_reranker_must_put_the_matching_text_first(monkeypatch, scores, state):
    monkeypatch.setattr(search_models, "reranker_config", lambda: _reranker())
    monkeypatch.setattr(search_models, "rerank", lambda config, query, documents, deadline, probe=False: scores)

    assert search_models_check.check_reranker()["state"] == state


@pytest.mark.parametrize(
    ("part", "url", "model", "state"),
    [("reranker", "http://models.internal/v1/rerank", "", "failed"), ("reranker", "", "", "off")],
)
def test_a_half_saved_reranker_is_reported_and_an_empty_one_is_off(monkeypatch, part, url, model, state):
    keys = {(part, "url"): url, (part, "model"): model}
    monkeypatch.setattr(search_models, "_value", lambda *k: keys.get(k))

    assert search_models_check.check_reranker()["state"] == state


def test_a_slow_embedding_model_is_not_ready(monkeypatch):
    monkeypatch.setattr(search_models, "embeddings_config", lambda: _embeddings(timeout_ms=-1))
    monkeypatch.setattr(search_models, "probe_embedding", lambda config, text, timeout_s: [0.1] * 4)
    monkeypatch.setattr(search_models, "reranker_config", lambda: None)

    result = search_models_check.check()

    assert (result["embeddings"]["state"], result["ready"]) == ("slow", False)


@pytest.mark.parametrize(
    ("error", "needle"),
    [
        ("search model host is not allowlisted", "AGNES_LLM_BASE_URL_HOST_ALLOWLIST"),
        ("search model answered 404", "no such route"),
        ("search model answered 503", "read its log"),
        ("search model call failed: ConnectError", "could not be reached"),
        ("embeddings answer is malformed", "OpenAI embeddings shape"),
        ("rerank answer is malformed", "rerank shape"),
    ],
)
def test_a_failed_call_names_the_cause_and_the_step_that_fixes_it(error, needle):
    assert needle in search_models_check._hint(error)


@pytest.mark.parametrize(("stored", "needle"), [(True, "refused the stored API key"), (False, "none is stored")])
def test_a_refused_key_says_whether_one_is_stored(monkeypatch, stored, needle):
    monkeypatch.setattr(search_models, "has_api_key", lambda: stored)

    assert needle in search_models_check._hint("search model answered 401")


def test_an_error_without_a_known_cause_has_no_hint():
    assert search_models_check._hint("something else") is None
