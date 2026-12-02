"""Text embeddings for Collections retrieval.

Self-hosted, OPTIONAL: when the model isn't importable, ``embed_texts``
returns ``None`` and retrieval falls back to lexical (BM25/term) search only.
Install with ``agnes[embeddings]`` to enable semantic search.

One built-in model is active per instance, chosen by ``search.embeddings.builtin_model``
(``bge-small``, 384 dimensions, or ``bge-m3``, 1024 dimensions; unset, ``bge-small`` until the
rollout switch ``bge_m3_default`` is on). The PG
``embedding`` columns are unbounded ``real[]``; callers validate the length against
``embedding_dimension()`` and ignore stored vectors of another length. The frozen
DuckDB backend keeps ``FLOAT[384]`` columns and so always uses ``bge-small``.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import threading
import time
from contextlib import nullcontext
from contextvars import ContextVar
from pathlib import Path

from src.ingest.builtin_models import BUILTIN_MODELS

logger = logging.getLogger(__name__)

DEFAULT_BUILTIN = "bge-m3"
MIN_COSINE_DEFAULT = {"bge-m3": 0.5, "bge-small": 0.58}
SAME_TOPIC_COSINE = {"bge-m3": 0.57, "bge-small": 0.70}
LEGACY_BUILTIN = "bge-small"
BUILTIN_SEARCH = "builtin"
UNTAGGED, BUILTIN_TAGGED, ENDPOINT_TAGGED = 0, 1, 2
VECTOR_SAMPLE_ROWS = 2000
CPU_PERCENT_DEFAULT = 25
TRANSITION_READY = True
SERVING_TTL_S = 30.0
RETIRE_BATCH = 2000
RETIRE_SECONDS = 20.0
MAX_SEQ_LENGTH = 1024
INDEX_TIMEOUT_S = 30.0
_MAX_ENCODE_THREADS = 4
_CGROUP_CPU_MAX = Path("/sys/fs/cgroup/cpu.max")
_CGROUP_CPU_PRESSURE = Path("/sys/fs/cgroup/cpu.pressure")
_CGROUP_CPU_STAT = Path("/sys/fs/cgroup/cpu.stat")
CPU_PERCENT_STEP = 25
PRESSURE_BUSY_PERCENT = 5.0
THROTTLED_BUSY_SHARE = 0.05

_model = None  # lazily loaded SentenceTransformer (or False once known-absent)
_model_name = None
_model_lock = threading.Lock()
_mps_encode_lock = threading.Lock()
_serving_cache: tuple[float, str] | None = None
_search_cache: tuple[float, str | None, str] | None = None
BACKGROUND: ContextVar[bool] = ContextVar("embedding_background", default=False)
YIELD_SLICE = 2
YIELD_QUIET_S = 3.0
YIELD_MAX_WAIT_S = 30.0
_foreground_until = [0.0]
_pace_lock = threading.Lock()
_pace: dict[str, int] = {"percent": 0, "periods": 0, "throttled": 0}


def _m3_default_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("bge_m3_default"))


def background_cpu_percent() -> int:
    try:
        from app.instance_config import get_value

        percent = int(get_value("search", "embeddings", "background_cpu_percent", default=CPU_PERCENT_DEFAULT))
    except Exception:
        return CPU_PERCENT_DEFAULT
    return min(100, max(1, percent))


def background_cpu_ceiling() -> int:
    floor = background_cpu_percent()
    try:
        from app.instance_config import get_value

        ceiling = int(get_value("search", "embeddings", "background_cpu_percent_max", default=floor))
    except Exception:
        return floor
    return min(100, max(floor, ceiling))


def _container_busy() -> bool | None:
    pressure = _cgroup_cpu_pressure()
    periods, throttled = _cgroup_throttling()
    with _pace_lock:
        last_periods, last_throttled = _pace["periods"], _pace["throttled"]
        _pace["periods"], _pace["throttled"] = periods, throttled
    if pressure is None and not periods:
        return None
    waited = pressure is not None and pressure >= PRESSURE_BUSY_PERCENT
    new_periods = periods - last_periods
    held = new_periods > 0 and (throttled - last_throttled) / new_periods >= THROTTLED_BUSY_SHARE
    return waited or held


def _paced_percent() -> int:
    floor = background_cpu_percent()
    busy = _container_busy()
    with _pace_lock:
        if busy is None or busy:
            _pace["percent"] = floor
        else:
            _pace["percent"] = min(background_cpu_ceiling(), max(floor, _pace["percent"] or floor) + CPU_PERCENT_STEP)
        return _pace["percent"]


def background_rest_seconds(busy_seconds: float) -> float:
    cpu_seconds = busy_seconds * encode_threads()
    return max(0.0, cpu_seconds * 100 / _paced_percent() - busy_seconds)


def transition_enabled() -> bool:
    if not TRANSITION_READY or _endpoint_config() is not None:
        return False
    from src.repositories import use_pg

    return use_pg()


def reset_serving_cache() -> None:
    global _serving_cache, _search_cache
    _serving_cache = None
    _search_cache = None


def _source_repos() -> list:
    from src.repositories import (
        artifact_search_sections_repo,
        corpus_chunks_repo,
        session_facet_embeddings_repo,
    )
    from app.instance_config import get_session_analysis_clustering_config
    from src.knowledge_repository.indexer import VectorSource
    from src.knowledge_repository.settings import feature_enabled as knowledge_repository_enabled

    sources = [corpus_chunks_repo(), artifact_search_sections_repo()]
    if knowledge_repository_enabled():
        sources.append(VectorSource())
    if get_session_analysis_clustering_config() is not None:
        sources.append(session_facet_embeddings_repo())
    return sources


def _stored_serving(target: str) -> str:
    from src.repositories import embedding_serving_repo

    repo = embedding_serving_repo()
    model = repo.get()
    if model in BUILTIN_MODELS:
        return model
    stored: set[str] = set()
    for source in _source_repos():
        stored |= source.stored_models()
    chosen = LEGACY_BUILTIN if LEGACY_BUILTIN in stored else (next(iter(sorted(stored)), None) or target)
    return repo.ensure(chosen)


def endpoint_vector_key(config) -> str:
    revision = f"@{config.revision}" if config.revision else ""
    return f"{config.model}{revision}#{config.dimensions}"


def is_endpoint_key(key: str) -> bool:
    return "#" in key


def key_dimension(key: str) -> int:
    return int(key.rsplit("#", 1)[1]) if is_endpoint_key(key) else BUILTIN_MODELS[key][1]


def _can_hold(builtin: str, endpoint_dimensions: int | None) -> bool:
    if not embedding_extra_installed():
        return False
    from src.repositories import corpus_chunks_repo

    chunks = corpus_chunks_repo()
    shapes = chunks.sample_vector_shapes(VECTOR_SAMPLE_ROWS)
    dimension = BUILTIN_MODELS[builtin][1]
    held = any(size == dimension and kind != ENDPOINT_TAGGED for size, kind in shapes)
    if not held and not chunks.has_side_vectors(builtin):
        return False
    if endpoint_dimensions is None:
        return True
    if any(kind == ENDPOINT_TAGGED for _, kind in shapes):
        return False
    return (dimension, BUILTIN_TAGGED) in shapes or not any(size == endpoint_dimensions for size, _ in shapes)


def _stored_search(config) -> str:
    from src.repositories import embedding_serving_repo

    repo = embedding_serving_repo()
    stored = repo.search()
    if config is None:
        if _endpoint_half_set():
            return stored or BUILTIN_SEARCH
        if stored not in (None, BUILTIN_SEARCH) or (stored == BUILTIN_SEARCH and repo.has_endpoint_fill()):
            builtin = _stored_serving(target_model_key())
            repo.drop_fills()
            repo.fill(builtin)
        if stored != BUILTIN_SEARCH:
            repo.set_search(BUILTIN_SEARCH)
        return BUILTIN_SEARCH
    key = endpoint_vector_key(config)
    if stored == BUILTIN_SEARCH:
        if repo.find_fill(key) is None:
            if not _can_hold(_stored_serving(target_model_key()), None):
                repo.set_search(key)
                return key
            repo.fill(key)
        return BUILTIN_SEARCH
    if stored is None:
        builtin = repo.get()
        if builtin in BUILTIN_MODELS and _can_hold(builtin, config.dimensions):
            repo.fill(key)
            repo.set_search(BUILTIN_SEARCH)
            return BUILTIN_SEARCH
        repo.set_search(key)
        return key
    if key_dimension(stored) != config.dimensions:
        repo.drop_fills()
        repo.set_search(key)
        return key
    return stored


def _search_key() -> str:
    global _search_cache
    config = _endpoint_config()
    wanted: str | None = "" if config is None and _endpoint_half_set() else None
    if config is not None:
        wanted = endpoint_vector_key(config)
    cached = _search_cache if _search_cache is not None and _search_cache[1] == wanted else None
    if cached is not None and time.monotonic() - cached[0] < SERVING_TTL_S:
        return cached[2]
    try:
        key = _stored_search(config)
    except Exception as exc:
        logger.warning("embeddings: the search model state is unreadable, using the last known one: %s", exc)
        key = cached[2] if cached is not None else wanted or BUILTIN_SEARCH
    _search_cache = (time.monotonic(), wanted, key)
    return key


def _builtin_held() -> bool:
    return _endpoint_config() is not None and _search_key() == BUILTIN_SEARCH


def search_endpoint():
    config = _endpoint_config()
    return config if config is not None and _search_key() != BUILTIN_SEARCH else None


def search_vector_key() -> str | None:
    from src.repositories import use_pg

    if not use_pg():
        return None
    key = _search_key()
    return vector_model_key() if _endpoint_config() is None or key == BUILTIN_SEARCH else key


def endpoint_fill_key() -> str | None:
    from src.repositories import use_pg

    if not use_pg():
        return None
    config, key = _endpoint_config(), _search_key()
    if config is None:
        return None
    return endpoint_vector_key(config) if key == BUILTIN_SEARCH else key


def configured_vector_key() -> str | None:
    return endpoint_fill_key() or search_vector_key()


def switch_search_to(key: str) -> None:
    from src.repositories import embedding_serving_repo

    repo = embedding_serving_repo()
    repo.set_search(key)
    repo.drop_fills()
    reset_serving_cache()
    logger.info("embeddings: Collections search now uses %s", key)


def serving_model_key() -> str:
    global _serving_cache
    target = target_model_key()
    if not transition_enabled() and not _builtin_held():
        return target
    cached = _serving_cache
    if cached is not None and time.monotonic() - cached[0] < SERVING_TTL_S:
        return cached[1]
    try:
        key = _stored_serving(target)
    except Exception as exc:
        logger.warning("embeddings: serving model unreadable, using the last known one: %s", exc)
        return cached[1] if cached is not None else target
    _serving_cache = (time.monotonic(), key)
    return key


def fingerprint_vector_key() -> str | None:
    return None if search_endpoint() is not None else vector_model_key()


def vector_model_key() -> str | None:
    return serving_model_key() if transition_enabled() or _builtin_held() else None


def promote_if_complete() -> bool:
    if not transition_enabled():
        return False
    target = target_model_key()
    if serving_model_key() == target:
        return False
    from src.repositories import embedding_serving_repo

    if any(source.has_missing_embeddings(target) for source in _source_repos()):
        return False
    embedding_serving_repo().set(target)
    reset_serving_cache()
    logger.info("embeddings: every source has %s vectors, queries now use it", target)
    return True


def _retiring_sources() -> list:
    from src.knowledge_repository.indexer import VectorSource
    from src.knowledge_repository.settings import feature_enabled as knowledge_repository_enabled
    from src.repositories import corpus_chunks_repo

    sources = [corpus_chunks_repo()]
    if knowledge_repository_enabled():
        sources.append(VectorSource())
    return sources


def forget_retired() -> None:
    from src.repositories import embedding_serving_repo

    embedding_serving_repo().clear_retired()


def retire_old_vectors(seconds: float = RETIRE_SECONDS, clock=time.monotonic) -> bool:
    if not transition_enabled():
        return False
    from src.repositories import embedding_serving_repo

    state = embedding_serving_repo()
    target = target_model_key()
    if state.get() != target:
        state.clear_retired()
        return False
    if state.retired() == target:
        return False
    if state.serving_age_seconds() < 2 * SERVING_TTL_S:
        return True
    deadline = clock() + seconds
    for source in _retiring_sources():
        while clock() < deadline and state.get() == target:
            if source.drop_retired_vectors(target, RETIRE_BATCH) < RETIRE_BATCH:
                break
        else:
            return True
    state.mark_retired(target)
    return False


def builtin_model_key() -> str:
    return serving_model_key()


def target_model_key() -> str:
    """The configured built-in model key (``bge-m3`` or ``bge-small``)."""
    try:
        from app.instance_config import get_value

        raw = get_value("search", "embeddings", "builtin_model", default=None)
    except Exception:
        raw = None
    key = str(raw).strip().lower() if raw is not None else ""
    if key not in BUILTIN_MODELS:
        key = DEFAULT_BUILTIN if _m3_default_on() else LEGACY_BUILTIN
    if key != LEGACY_BUILTIN:
        from src.repositories import use_pg

        if not use_pg():
            return LEGACY_BUILTIN
    return key


def builtin_min_cosine() -> float:
    return MIN_COSINE_DEFAULT[builtin_model_key()]


def builtin_same_topic_cosine() -> float:
    return SAME_TOPIC_COSINE[builtin_model_key()]


def default_min_cosine() -> float:
    config = search_endpoint()
    if config is not None:
        return MIN_COSINE_DEFAULT["bge-small" if "bge-small" in config.model.lower() else "bge-m3"]
    return MIN_COSINE_DEFAULT[builtin_model_key()]


def embeds_on_cpu() -> bool:
    return _endpoint_config() is None


def embedding_dimension() -> int:
    config = search_endpoint()
    return config.dimensions if config is not None else BUILTIN_MODELS[builtin_model_key()][1]


def configured_embedding_dimension() -> int:
    config = _endpoint_config()
    return config.dimensions if config is not None else embedding_dimension()


def configured_embedding_model_name() -> str:
    config = _endpoint_config()
    return endpoint_vector_key(config) if config is not None else embedding_model_name()


def _loaded_for_other_model(key: str) -> bool:
    return _model_name is not None and _model_name != key


def _load_model(model_key: str | None = None):
    """Return a cached embedding model, or None if the extra isn't installed."""
    key = model_key or builtin_model_key()
    if _model is not None and not _loaded_for_other_model(key):
        return _model or None
    with _model_lock:
        return _load_model_once(key)


def _load_model_once(key: str):
    global _model, _model_name
    if _model is not None and not _loaded_for_other_model(key):
        return _model or None
    _model = None
    try:
        from sentence_transformers import SentenceTransformer  # type: ignore
    except Exception:
        logger.info("embeddings: sentence-transformers not installed — lexical-only retrieval")
        _model = False
        _model_name = key
        return None
    hf_id = BUILTIN_MODELS[key][0]
    try:
        _model = _construct_model(SentenceTransformer, hf_id)
        _model_name = key
        _apply_encode_threads()
        return _model
    except Exception as exc:  # pragma: no cover - model-download/runtime issues
        logger.warning("embeddings: failed to load model %s: %s", hf_id, exc)
        _model = False
        _model_name = key
        return None


def _construct_model(sentence_transformer, hf_id: str):
    try:
        model = sentence_transformer(hf_id, local_files_only=True)
    except Exception:
        model = sentence_transformer(hf_id)
    model.max_seq_length = min(getattr(model, "max_seq_length", MAX_SEQ_LENGTH) or MAX_SEQ_LENGTH, MAX_SEQ_LENGTH)
    return model


def _cgroup_cpus() -> float | None:
    try:
        quota, period = _CGROUP_CPU_MAX.read_text().split()[:2]
        return None if quota == "max" else int(quota) / int(period)
    except (OSError, ValueError):
        return None


def encode_threads() -> int:
    cpus = _cgroup_cpus() or os.cpu_count() or 1
    return max(1, min(_MAX_ENCODE_THREADS, int(cpus // 2)))


def _cgroup_cpu_pressure() -> float | None:
    try:
        for line in _CGROUP_CPU_PRESSURE.read_text().splitlines():
            if line.startswith("some "):
                return float(dict(part.split("=") for part in line.split()[1:])["avg10"])
    except (OSError, KeyError, ValueError):
        return None
    return None


def _cgroup_throttling() -> tuple[int, int]:
    try:
        fields = dict(line.split() for line in _CGROUP_CPU_STAT.read_text().splitlines())
        return int(fields["nr_periods"]), int(fields["nr_throttled"])
    except (OSError, KeyError, ValueError):
        return 0, 0


def _apply_encode_threads() -> None:
    try:
        import torch  # type: ignore

        torch.set_num_threads(encode_threads())
    except (ImportError, RuntimeError, ValueError) as exc:
        logger.warning("embeddings: could not set the encode thread count: %s", exc)


def embedding_available() -> bool:
    """True when an embedding endpoint is configured or the built-in model is loadable."""
    if _endpoint_half_set():
        return False
    if search_endpoint() is not None:
        return True
    return _load_model() is not None


def builtin_model_name() -> str:
    return BUILTIN_MODELS[builtin_model_key()][0]


def builtin_dimension() -> int:
    return BUILTIN_MODELS[builtin_model_key()][1]


def builtin_available() -> bool:
    return _load_model() is not None


def builtin_capability() -> bool:
    if _model is not None:
        return bool(_model)
    return importlib.util.find_spec("sentence_transformers") is not None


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
    and subsequent labels self-correct. A configured endpoint answers True.
    """
    if _endpoint_half_set():
        return False
    if search_endpoint() is not None:
        return True
    return builtin_capability()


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
    config = search_endpoint()
    if config is not None:
        return endpoint_vector_key(config)
    return builtin_model_name()


def embedding_reuse_identity() -> str:
    model = embedding_model_name()
    if search_endpoint() is not None:
        return model
    from src.repositories import use_pg

    if not use_pg():
        return model
    from src.artifacts import search_models

    config = search_models.builtin_config_for(builtin_model_key())
    return f"{model}@{config.revision}" if config and config.revision else model


def _endpoint_config():
    from src.repositories import use_pg

    if not use_pg():
        return None
    from src.artifacts import search_models

    return search_models.endpoint_embeddings_config()


def _endpoint_half_set() -> bool:
    from src.repositories import use_pg

    if not use_pg():
        return False
    from src.artifacts import search_models

    return search_models.half_set("embeddings")


def _embed_endpoint(config, texts: list[str], timeout_s: float) -> list[list[float]] | None:
    from src.artifacts import search_models

    try:
        vectors = search_models.embed(config, texts, timeout_s=timeout_s)
    except search_models.SearchModelError as exc:
        logger.warning("embeddings: the embedding endpoint did not answer — lexical-only for this call: %s", exc)
        return None
    return [_unit(vector) for vector in vectors]


def _unit(vector: list[float]) -> list[float]:
    norm = sum(x * x for x in vector) ** 0.5
    return [x / norm for x in vector] if norm > 0 else vector


def embedding_source_available() -> bool:
    """True when something can embed: a configured endpoint, or the built-in extra."""
    if _endpoint_half_set():
        return False
    return _endpoint_config() is not None or embedding_extra_installed()


def embed_texts(texts: list[str], model_key: str | None = None) -> list[list[float]] | None:
    """Embed texts with the configured endpoint, else with the built-in model.

    ``search.embeddings.url`` and ``.model`` both set send the texts to that
    endpoint for every caller (Collections, artifacts, corporate memory,
    session analysis); both empty uses the built-in model. An endpoint that
    does not answer, or answers with the wrong vector length, degrades exactly
    like a missing model: ``None``, never an exception.
    """
    if not texts:
        return []
    if _endpoint_half_set():
        return None
    if model_key is None:
        config = search_endpoint()
    elif not is_endpoint_key(model_key):
        return embed_builtin_texts(texts, model_key)
    else:
        config = _endpoint_config()
        if config is None or config.dimensions != key_dimension(model_key):
            return None
    if config is not None:
        return _embed_endpoint(config, list(texts), INDEX_TIMEOUT_S)
    return embed_builtin_texts(texts, model_key)


def embed_configured_texts(texts: list[str]) -> list[list[float]] | None:
    config = _endpoint_config()
    return embed_texts(texts, None if config is None else endpoint_vector_key(config))


def embed_builtin_texts(texts: list[str], model_key: str | None = None) -> list[list[float]] | None:
    """Embed texts → list of ``embedding_dimension()``-float vectors, or None when unavailable.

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
    model = _load_model(model_key)
    if model is None:
        return None
    try:
        vectors = _encode_paced(model, list(texts))
    except Exception as exc:  # noqa: BLE001 - any runtime encode failure degrades, never propagates
        global _model
        logger.warning("embeddings: encode failed — degrading to lexical-only: %s", exc)
        _model = False
        return None
    return [[float(x) for x in row] for row in vectors]


def note_foreground_encode() -> None:
    _foreground_until[0] = time.monotonic() + YIELD_QUIET_S


def _wait_for_foreground() -> None:
    give_up = time.monotonic() + YIELD_MAX_WAIT_S
    while time.monotonic() < min(_foreground_until[0], give_up):
        time.sleep(0.25)


def _encode_paced(model, texts: list[str]):
    if not BACKGROUND.get():
        note_foreground_encode()
        try:
            return _encode(model, texts)
        finally:
            note_foreground_encode()
    vectors = []
    for start in range(0, len(texts), YIELD_SLICE):
        _wait_for_foreground()
        vectors.extend(_encode(model, texts[start : start + YIELD_SLICE]))
    return vectors


def _encode(model, texts: list[str]):
    on_mps = getattr(getattr(model, "device", None), "type", None) == "mps"
    with _mps_encode_lock if on_mps else nullcontext():
        return model.encode(texts, normalize_embeddings=True, show_progress_bar=False)


def embed_builtin_query(text: str) -> list[float] | None:
    out = embed_builtin_texts([text])
    return out[0] if out else None


def embed_query(text: str) -> list[float] | None:
    """Embed a single query string, or None when unavailable."""
    config = search_endpoint()
    if config is not None and not _endpoint_half_set():
        from src.artifacts import search_models

        try:
            deadline = time.monotonic() + search_models.deadline_ms() / 1000
            return _unit(search_models.start_query_embedding(config, text, deadline).result())
        except search_models.SearchModelError as exc:
            logger.warning("embeddings: the embedding endpoint did not answer a query — words only: %s", exc)
            return None
    out = embed_texts([text])
    if not out:
        return None
    return out[0]
