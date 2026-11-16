"""Text embeddings for Collections retrieval.

Self-hosted, OPTIONAL: when the model isn't importable, ``embed_texts``
returns ``None`` and retrieval falls back to lexical (BM25/term) search only.
Install with ``agnes[embeddings]`` to enable semantic search.

Dimension is fixed at 384 (``bge-small-en-v1.5``) — the ``corpus_chunks.embedding``
column is ``FLOAT[384]`` on DuckDB; the PG side validates length at write time.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import threading
from contextlib import nullcontext
from pathlib import Path

logger = logging.getLogger(__name__)

EMBED_DIM = 384
_MODEL_NAME = os.environ.get("AGNES_EMBED_MODEL", "BAAI/bge-small-en-v1.5")
_MAX_ENCODE_THREADS = 4
_CGROUP_CPU_MAX = Path("/sys/fs/cgroup/cpu.max")

_model = None  # lazily loaded SentenceTransformer (or False once known-absent)
_model_lock = threading.Lock()
_mps_encode_lock = threading.Lock()


def _load_model():
    """Return a cached embedding model, or None if the extra isn't installed."""
    if _model is not None:
        return _model or None
    with _model_lock:
        return _load_model_once()


def _load_model_once():
    global _model
    if _model is not None:
        return _model or None
    try:
        from sentence_transformers import SentenceTransformer  # type: ignore
    except Exception:
        logger.info("embeddings: sentence-transformers not installed — lexical-only retrieval")
        _model = False
        return None
    try:
        _model = _construct_model(SentenceTransformer)
        _apply_encode_threads()
        return _model
    except Exception as exc:  # pragma: no cover - model-download/runtime issues
        logger.warning("embeddings: failed to load model %s: %s", _MODEL_NAME, exc)
        _model = False
        return None


def _construct_model(sentence_transformer):
    try:
        return sentence_transformer(_MODEL_NAME, local_files_only=True)
    except Exception:
        return sentence_transformer(_MODEL_NAME)


def _cgroup_cpus() -> float | None:
    try:
        quota, period = _CGROUP_CPU_MAX.read_text().split()[:2]
        return None if quota == "max" else int(quota) / int(period)
    except (OSError, ValueError):
        return None


def encode_threads() -> int:
    cpus = _cgroup_cpus() or os.cpu_count() or 1
    return max(1, min(_MAX_ENCODE_THREADS, int(cpus // 2)))


def _apply_encode_threads() -> None:
    try:
        import torch  # type: ignore

        torch.set_num_threads(encode_threads())
    except (ImportError, RuntimeError, ValueError) as exc:
        logger.warning("embeddings: could not set the encode thread count: %s", exc)


def embedding_available() -> bool:
    """True when an embedding model is loadable (the ``embeddings`` extra is in)."""
    return _load_model() is not None


def embedding_capability() -> bool:
    """Cheap availability probe that NEVER triggers a model load.

    Response-labeling paths (``retrieval_mode`` in ``src/ingest/retrieval.py``)
    call this on every search request — including ones where no chunk ranking
    runs at all — so it must not pay ``_load_model``'s instantiation/download
    cost just to compute a label. Uses the already-resolved state when
    ``_load_model`` has run (the truth), else an import-spec probe: the extra
    being importable is what separates hybrid from lexical-only deployments.
    The one edge this can mislabel is an importable extra whose model fails to
    load at runtime — the first real embed call resolves ``_model`` to False
    and subsequent labels self-correct.
    """
    if _model is not None:
        return bool(_model)
    return importlib.util.find_spec("sentence_transformers") is not None


def embedding_extra_installed() -> bool:
    """True when the ``embeddings`` extra is IMPORTABLE, whatever the model did.

    Deliberately not :func:`embedding_capability`: that one folds in the
    cached ``_model`` and so answers False in both of the states
    ``_load_model`` collapses together — "the package was never installed"
    and "the package is here but the model would not construct". Those have
    different fixes (rebuild the image vs. fix the host's model cache or
    egress) and, more importantly, only the second is a DEGRADATION worth
    shouting about: it is sticky for the life of the process but invisible
    to any other one, because a process that never called ``_load_model``
    still answers True to the package probe. The clustering worker needs to
    tell them apart to decide between a clean skip and a persisted marker —
    see ``app/worker/kinds_session_topics.py::_gate``.
    """
    return importlib.util.find_spec("sentence_transformers") is not None


def embedding_model_name() -> str:
    """The configured model id, without loading anything.

    Recorded on every topic run so a later reader can tell which model's
    vector space that run's centroids live in.
    """
    return _MODEL_NAME


def embed_texts(texts: list[str]) -> list[list[float]] | None:
    """Embed texts → list of 384-float vectors, or None when unavailable.

    Returning None (not raising) is deliberate: callers treat "no embeddings"
    as "lexical-only", never as an error.

    ``model.encode`` itself is guarded too (#2151): a query-time failure
    (malformed input, or a genuine ``MemoryError`` surfacing from the
    C++/torch runtime under memory pressure — a real, observed failure mode
    for a large corpus's search path) must degrade exactly like "the extra
    isn't installed" rather than propagate and take the request down.
    Mirrors the ingest side's best-effort embedding contract
    (``src.ingest.runner._chunk_embed_store``), which already tolerates a
    failed embed without failing the ingest.

    A failure here also flips the module's cached ``_model`` to ``False`` —
    the SAME self-correction ``embedding_capability()``'s docstring already
    documents for a load-time failure ("the first real embed call resolves
    `_model` to False and subsequent labels self-correct"), extended to an
    encode-time one. Retrying the identical call on every following request
    would just repeat the same expensive failure (e.g. an input shape that
    always OOMs), so one bad encode degrades the whole process to
    lexical-only until restart — same tradeoff a load failure already makes,
    and it is what makes a `retrieval: "lexical_only"` label (read right
    after this same failure, in the same request) honest.
    """
    if not texts:
        return []
    model = _load_model()
    if model is None:
        return None
    try:
        vectors = _encode(model, list(texts))
    except Exception as exc:  # noqa: BLE001 - any runtime encode failure degrades, never propagates
        global _model
        logger.warning("embeddings: encode failed — degrading to lexical-only: %s", exc)
        _model = False
        return None
    return [[float(x) for x in row] for row in vectors]


def _encode(model, texts: list[str]):
    on_mps = getattr(getattr(model, "device", None), "type", None) == "mps"
    with _mps_encode_lock if on_mps else nullcontext():
        return model.encode(texts, normalize_embeddings=True, show_progress_bar=False)


def embed_query(text: str) -> list[float] | None:
    """Embed a single query string, or None when unavailable."""
    out = embed_texts([text])
    if not out:
        return None
    return out[0]
