"""Tests for src.ingest.embeddings — query-time ``encode()`` must never raise
uncaught into a search request (#2151)."""

from __future__ import annotations

import pytest


class _BoomModel:
    """A loaded model whose ``encode`` fails at inference time — the class
    of failure ``model.encode`` was previously unguarded against (bad input,
    or a genuine ``MemoryError`` from the C++/torch runtime under load)."""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def encode(self, *_args, **_kwargs):
        raise self._exc


def test_embed_texts_returns_none_when_encode_raises(monkeypatch):
    """A ``.encode()`` failure must degrade to lexical-only — never propagate
    and take the whole search request down with it (#2151), mirroring the
    ingest side's best-effort embedding contract
    (``src.ingest.runner._chunk_embed_store``)."""
    import src.ingest.embeddings as embeddings

    monkeypatch.setattr(embeddings, "_model", _BoomModel(RuntimeError("boom")))
    assert embeddings.embed_texts(["hello"]) is None


def test_embed_query_returns_none_when_encode_raises(monkeypatch):
    import src.ingest.embeddings as embeddings

    monkeypatch.setattr(embeddings, "_model", _BoomModel(RuntimeError("boom")))
    assert embeddings.embed_query("hello") is None


def test_embed_texts_memory_error_is_also_guarded(monkeypatch):
    """``MemoryError`` is a real, expected failure mode under load (#2151)
    and must degrade the same way as any other encode exception."""
    import src.ingest.embeddings as embeddings

    monkeypatch.setattr(embeddings, "_model", _BoomModel(MemoryError("out of memory")))
    assert embeddings.embed_texts(["hello"]) is None


def test_embed_texts_encode_failure_self_corrects_capability(monkeypatch):
    """After an encode failure, ``embedding_capability()`` must report
    False — the same self-correcting contract its docstring already
    documents for a LOAD-time failure, extended to an ENCODE-time one so a
    response's ``retrieval`` label (computed right after ranking runs)
    matches what actually happened for THIS query."""
    import src.ingest.embeddings as embeddings

    monkeypatch.setattr(embeddings, "_model", _BoomModel(RuntimeError("boom")))
    embeddings.embed_texts(["hello"])
    assert embeddings.embedding_capability() is False


def test_extra_installed_ignores_the_cached_model(monkeypatch):
    """``embedding_extra_installed`` answers about the PACKAGE, nothing else.

    ``_load_model`` caches ``_model = False`` for two very different
    reasons — the import failed, or the model would not construct — and
    ``embedding_capability`` folds that cache in, so it cannot separate
    them. This probe deliberately does not, which is what lets a caller
    tell "rebuild the image" from "fix this host's model cache or egress"
    (Devin review PR #2746).
    """
    import importlib.util

    import src.ingest.embeddings as embeddings

    installed = importlib.util.find_spec("sentence_transformers") is not None

    monkeypatch.setattr(embeddings, "_model", False)
    assert embeddings.embedding_capability() is False
    assert embeddings.embedding_extra_installed() is installed, (
        "a failed model load must not make the package look absent"
    )


def test_embed_texts_success_path_unaffected(monkeypatch):
    """The guard must not change anything about a normal, successful encode."""
    import src.ingest.embeddings as embeddings

    class _OkModel:
        def encode(self, texts, normalize_embeddings=True, show_progress_bar=None):
            return [[float(i)] * embeddings.embedding_dimension() for i, _ in enumerate(texts)]

    monkeypatch.setattr(embeddings, "_model", _OkModel())
    out = embeddings.embed_texts(["a", "b"])
    assert out == [[0.0] * embeddings.embedding_dimension(), [1.0] * embeddings.embedding_dimension()]
    assert embeddings.embedding_capability() is True


def test_the_model_is_built_once_under_the_load_lock(monkeypatch):
    import sys
    from types import SimpleNamespace

    from src.ingest import embeddings

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=object))

    held = []

    def construct(_cls, _hf_id):
        held.append(embeddings._model_lock.locked())
        return object()

    monkeypatch.setattr(embeddings, "_model", None)
    monkeypatch.setattr(embeddings, "_construct_model", construct)
    first = embeddings._load_model()

    assert embeddings._load_model() is first
    assert held == [True]


def test_encodes_hold_the_lock_only_on_mps(monkeypatch):
    from types import SimpleNamespace

    from src.ingest import embeddings

    held = []

    class _Model:
        def __init__(self, device_type):
            self.device = SimpleNamespace(type=device_type)

        def encode(self, texts, **_kwargs):
            held.append(embeddings._mps_encode_lock.locked())
            return [[0.0] for _ in texts]

    for device_type in ("mps", "cpu"):
        monkeypatch.setattr(embeddings, "_model", _Model(device_type))
        embeddings.embed_texts(["hi"])

    assert held == [True, False]


@pytest.mark.parametrize(
    ("cpu_max", "cpu_count", "threads"),
    [("800000 100000", 32, 4), ("200000 100000", 32, 1), ("1600000 100000", 32, 4), ("max 100000", 6, 3), (None, 2, 1)],
)
def test_encode_threads_take_half_the_container_cpus_up_to_four(tmp_path, monkeypatch, cpu_max, cpu_count, threads):
    from src.ingest import embeddings

    cpu_file = tmp_path / "cpu.max"
    if cpu_max is not None:
        cpu_file.write_text(cpu_max + "\n")
    monkeypatch.setattr(embeddings, "_CGROUP_CPU_MAX", cpu_file)
    monkeypatch.setattr(embeddings.os, "cpu_count", lambda: cpu_count)
    assert embeddings.encode_threads() == threads


@pytest.mark.parametrize(
    ("configured", "postgres", "key", "dimension", "min_cosine"),
    [
        (None, True, "bge-m3", 1024, 0.5),
        (" BGE-M3 ", True, "bge-m3", 1024, 0.5),
        ("bge-small", True, "bge-small", 384, 0.58),
        ("not-a-model", True, "bge-m3", 1024, 0.5),
        ("bge-m3", False, "bge-small", 384, 0.58),
    ],
)
def test_the_built_in_model_follows_the_setting(monkeypatch, configured, postgres, key, dimension, min_cosine):
    import src.ingest.embeddings as embeddings

    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: configured if keys[-1] == "builtin_model" else default,
    )
    monkeypatch.setattr("src.repositories.use_pg", lambda: postgres)

    assert embeddings.builtin_model_key() == key
    assert embeddings.embedding_dimension() == dimension
    assert embeddings.default_min_cosine() == min_cosine


def test_changing_the_setting_loads_the_other_model(monkeypatch):
    import sys
    from types import SimpleNamespace

    import src.ingest.embeddings as embeddings

    built = []

    class _Transformer:
        def __init__(self, hf_id, **_kwargs):
            built.append(hf_id)
            self.max_seq_length = 8192

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=_Transformer))
    monkeypatch.setattr(embeddings, "_model", None)
    monkeypatch.setattr(embeddings, "_model_name", None)
    active = {"key": "bge-small"}
    monkeypatch.setattr(embeddings, "builtin_model_key", lambda: active["key"])

    small = embeddings._load_model()
    assert embeddings._load_model() is small
    active["key"] = "bge-m3"
    m3 = embeddings._load_model()

    assert built == ["BAAI/bge-small-en-v1.5", "BAAI/bge-m3"]
    assert m3 is not small
    assert m3.max_seq_length == embeddings.MAX_SEQ_LENGTH


@pytest.fixture
def embedding_endpoint(monkeypatch):
    import http.server
    import json
    import threading

    from src.artifacts import search_models

    served = {"dims": 8, "requests": [], "mode": "ok"}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            served["requests"].append(body)
            data = [{"index": i, "embedding": [0.5] * served["dims"]} for i, _ in enumerate(body["input"])]
            out = b"not json" if served["mode"] == "garbage" else json.dumps({"data": data}).encode()
            self.send_response(500 if served["mode"] == "error" else 200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings = {
        ("embeddings", "url"): f"http://127.0.0.1:{server.server_port}/v1/embeddings",
        ("embeddings", "model"): "BAAI/bge-m3",
        ("embeddings", "dimensions"): 8,
    }
    monkeypatch.setattr(search_models, "_value", lambda *k: settings.get(k))
    monkeypatch.setattr(search_models, "_require_allowed", lambda url: None)
    monkeypatch.setattr(search_models, "_api_key", lambda: None)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    yield served, settings
    server.shutdown()


def test_every_caller_embeds_through_the_endpoint_when_one_is_set(monkeypatch, embedding_endpoint):
    import src.ingest.embeddings as embeddings

    served, _ = embedding_endpoint
    monkeypatch.setattr(embeddings, "_model", _BoomModel(RuntimeError("the built-in model must stay unused")))

    unit = pytest.approx([8**-0.5] * 8)
    assert embeddings.embed_texts(["a", "b"]) == [unit, unit]
    assert embeddings.embed_query("q") == unit
    assert [r["model"] for r in served["requests"]] == ["BAAI/bge-m3", "BAAI/bge-m3"]
    assert (embeddings.embedding_dimension(), embeddings.embedding_model_name()) == (8, "BAAI/bge-m3#8")
    assert embeddings.embedding_capability() is True
    assert embeddings.embedding_source_available() is True
    assert embeddings.default_min_cosine() == 0.5


def test_an_endpoint_that_answers_wrongly_or_is_half_set_degrades_to_words_only(monkeypatch, embedding_endpoint):
    import src.ingest.embeddings as embeddings

    served, settings = embedding_endpoint
    served["dims"] = 4
    assert embeddings.embed_texts(["a"]) is None
    assert embeddings.embed_query("q") is None

    for part in ("model", "url"):
        saved = settings[("embeddings", part)]
        settings[("embeddings", part)] = ""
        assert embeddings.embed_texts(["a"]) is None
        assert embeddings.embed_query("q") is None
        assert embeddings.embedding_available() is False
        assert embeddings.embedding_capability() is False
        assert embeddings.embedding_source_available() is False
        settings[("embeddings", part)] = saved


@pytest.mark.parametrize("failure", ["error", "garbage", "refused"])
def test_an_endpoint_that_cannot_be_used_degrades_to_words_only(embedding_endpoint, failure):
    import src.ingest.embeddings as embeddings

    served, settings = embedding_endpoint
    if failure == "refused":
        settings[("embeddings", "url")] = "http://127.0.0.1:9/v1/embeddings"
    else:
        served["mode"] = failure

    assert embeddings.embed_texts(["a"]) is None
    assert embeddings.embed_query("q") is None


def test_the_endpoint_is_ignored_on_the_frozen_duckdb_backend(monkeypatch, embedding_endpoint):
    import src.ingest.embeddings as embeddings

    served, _ = embedding_endpoint
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)

    class _Built:
        def encode(self, texts, **kwargs):
            return [[0.1] * 384 for _ in texts]

    monkeypatch.setattr(embeddings, "_model", _Built())

    assert embeddings.embedding_dimension() == 384
    assert embeddings.embed_texts(["a"]) == [[0.1] * 384]
    assert served["requests"] == []


def test_the_endpoint_names_its_revision_and_picks_the_floor_of_its_model(embedding_endpoint):
    import src.ingest.embeddings as embeddings

    _, settings = embedding_endpoint
    settings[("embeddings", "model_revision")] = "r1"
    assert embeddings.embedding_model_name() == "BAAI/bge-m3@r1#8"

    settings[("embeddings", "model")] = "BAAI/bge-small-en-v1.5"
    assert embeddings.default_min_cosine() == 0.58


def test_notes_sessions_and_memory_never_reach_the_endpoint(monkeypatch, embedding_endpoint):
    import src.ingest.embeddings as embeddings

    served, _ = embedding_endpoint

    class _Built:
        def encode(self, texts, **kwargs):
            return [[0.1] * embeddings.builtin_dimension() for _ in texts]

    monkeypatch.setattr(embeddings, "_model", _Built())

    vectors = embeddings.embed_builtin_texts(["a private note"])
    assert len(embeddings.embed_builtin_query("a question about it")) == embeddings.builtin_dimension()

    assert len(vectors[0]) == embeddings.builtin_dimension() != embeddings.embedding_dimension()
    assert embeddings.builtin_model_name() == "BAAI/bge-m3"
    assert served["requests"] == []


def test_endpoint_vectors_are_unit_length(embedding_endpoint):
    import src.ingest.embeddings as embeddings

    [vector] = embeddings.embed_texts(["a"])

    assert abs(sum(x * x for x in vector) - 1.0) < 1e-9


def test_notes_are_ranked_with_the_floor_and_mode_of_the_built_in_model(monkeypatch, embedding_endpoint):
    from src.ingest import retrieval

    monkeypatch.setattr("src.ingest.embeddings.builtin_model_key", lambda: "bge-small")
    monkeypatch.setattr("src.ingest.retrieval.builtin_capability", lambda: True)
    chunks = [{"id": "c", "file_id": "f", "text": "unrelated words only", "embedding": [0.54, 0.8417]}]

    shared, _ = retrieval.rank_chunks(chunks, "sourdough starter", q_vec=[1.0, 0.0], relevance_floor=True)
    notes, _ = retrieval.rank_chunks(
        chunks, "sourdough starter", q_vec=[1.0, 0.0], relevance_floor=True, builtin_vectors=True
    )

    assert (bool(shared), bool(notes)) == (True, False)
    monkeypatch.setattr("src.ingest.retrieval.builtin_capability", lambda: False)
    assert (retrieval.retrieval_mode(), retrieval.retrieval_mode(builtin=True)) == ("hybrid", "lexical_only")
