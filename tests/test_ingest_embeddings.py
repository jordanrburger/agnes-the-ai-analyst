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

    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: configured)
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
