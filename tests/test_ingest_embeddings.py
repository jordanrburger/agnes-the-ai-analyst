"""Tests for src.ingest.embeddings — query-time ``encode()`` must never raise
uncaught into a search request (#2151)."""

from __future__ import annotations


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
        def encode(self, texts, normalize_embeddings=True):
            return [[float(i)] * embeddings.EMBED_DIM for i, _ in enumerate(texts)]

    monkeypatch.setattr(embeddings, "_model", _OkModel())
    out = embeddings.embed_texts(["a", "b"])
    assert out == [[0.0] * embeddings.EMBED_DIM, [1.0] * embeddings.EMBED_DIM]
    assert embeddings.embedding_capability() is True


def test_concurrent_first_loads_construct_the_model_once(monkeypatch):
    import threading
    import time

    from src.ingest import embeddings

    built = []

    def slow_construct(_cls):
        time.sleep(0.05)
        built.append(object())
        return built[-1]

    monkeypatch.setattr(embeddings, "_model", None)
    monkeypatch.setattr(embeddings, "_construct_model", slow_construct)
    results = []
    threads = [threading.Thread(target=lambda: results.append(embeddings._load_model())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(built) == 1
    assert all(r is built[0] for r in results)


def test_encodes_on_mps_run_one_at_a_time(monkeypatch):
    import threading
    import time
    from types import SimpleNamespace

    from src.ingest import embeddings

    active, peak = [0], [0]

    class _MpsModel:
        device = SimpleNamespace(type="mps")

        def encode(self, texts, **_kwargs):
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            time.sleep(0.02)
            active[0] -= 1
            return [[0.0] for _ in texts]

    monkeypatch.setattr(embeddings, "_model", _MpsModel())
    threads = [threading.Thread(target=embeddings.embed_texts, args=(["hi"],)) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert peak[0] == 1
