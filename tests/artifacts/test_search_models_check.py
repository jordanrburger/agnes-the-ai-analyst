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


@pytest.mark.parametrize(
    ("keys", "builtin", "model"),
    [
        ({("reranker", "builtin_model"): "minilm-multilingual"}, True, "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"),
        (
            {
                ("reranker", "builtin_model"): "minilm-multilingual",
                ("reranker", "url"): "http://models.internal/v1/rerank",
                ("reranker", "model"): "Qwen/Qwen3-Reranker-4B",
            },
            False,
            "Qwen/Qwen3-Reranker-4B",
        ),
        ({("reranker", "builtin_model"): "none"}, None, None),
        ({}, None, None),
    ],
)
def test_the_reranker_is_the_endpoint_when_set_else_the_built_in_model_when_chosen(monkeypatch, keys, builtin, model):
    monkeypatch.setattr(search_models, "_value", lambda *k: keys.get(k))
    config = search_models.reranker_config()
    assert (None if config is None else config.builtin) is builtin
    assert (None if config is None else config.model) == model


def test_a_slow_embedding_model_is_not_ready(monkeypatch):
    monkeypatch.setattr(search_models, "embeddings_config", lambda: _embeddings(timeout_ms=-1))
    monkeypatch.setattr(search_models, "probe_embedding", lambda config, text, timeout_s: [0.1] * 4)
    monkeypatch.setattr(search_models, "reranker_config", lambda: None)

    result = search_models_check.check()

    assert (result["embeddings"]["state"], result["ready"]) == ("slow", False)


@pytest.mark.parametrize(
    "error",
    [
        "search model host is not allowlisted",
        "search model answered 401",
        "search model answered 403",
        "search model answered 404",
        "search model answered 503",
        "search model call failed: ConnectError",
        "search model answered with invalid JSON",
        "embeddings answer is malformed",
        "rerank answer is malformed",
    ],
)
def test_a_failed_call_with_a_known_cause_carries_a_hint(error):
    assert search_models_check._hint(error)


def test_an_error_without_a_known_cause_has_no_hint():
    assert search_models_check._hint("something else") is None


def test_the_index_check_times_full_size_chunks_when_asked(monkeypatch):
    import src.ingest.embeddings as local

    class _Model:
        def encode(self, texts, **kwargs):
            assert all(len(t) == search_models_check.THROUGHPUT_CHUNK_CHARS for t in texts)
            return [[0.5] * 4 for _ in texts]

    monkeypatch.setattr(local, "_model", _Model())

    quiet = search_models_check.check_index(throughput=False)
    timed = search_models_check.check_index(throughput=True)

    assert "chunks_per_second" not in quiet
    assert timed["chunks_per_second"] > 0


class _IndexStats:
    def __init__(self, total: int, current: int) -> None:
        self._stats = {"chunks_total_estimate": total, "chunks_embedded_estimate": current}

    def search_index_stats(self):
        return self._stats


@pytest.mark.parametrize(("total", "current", "to_embed"), [(10, 4, 6), (3, 5, 0)])
def test_the_index_check_counts_chunks_without_a_vector_of_the_active_model(monkeypatch, total, current, to_embed):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories.ops_export_repo", lambda: _IndexStats(total, current))

    row = search_models_check.check_index(throughput=False)

    assert (row["state"], row["chunks_total"], row["chunks_current_model"], row["chunks_to_embed"]) == (
        "ok",
        total,
        current,
        to_embed,
    )


def test_the_index_check_turns_the_speed_into_hours_and_reports_a_failed_sample(monkeypatch):
    import src.ingest.embeddings as local

    class _Model:
        def encode(self, texts, **kwargs):
            return [[0.5] * 4 for _ in texts]

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories.ops_export_repo", lambda: _IndexStats(7200, 0))
    monkeypatch.setattr(local, "_model", _Model())

    timed = search_models_check.check_index(throughput=True)
    assert timed["state"] == "ok" and timed["estimated_hours"] >= 0

    monkeypatch.setattr(local, "_model", False)
    assert search_models_check.check_index(throughput=True)["state"] == "failed"


def test_the_index_check_is_off_without_postgres(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)

    row = search_models_check.check_index(throughput=False)

    assert row["state"] == "off" and "chunks_total" not in row


@pytest.mark.parametrize(
    ("pending", "shown", "more"),
    [(0, 0, False), (1000, 1000, False), (1001, 1000, True)],
)
def test_the_artifact_progress_counts_up_to_the_cap_and_then_says_there_is_more(pending, shown, more):
    assert search_models_check.artifact_progress(pending) == {"artifacts_to_index": shown, "artifacts_more": more}
