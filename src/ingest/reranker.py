import logging
import threading

logger = logging.getLogger(__name__)

MAX_LENGTH = 512

_models: dict[str, object] = {}
_failed: set[str] = set()
_load_lock = threading.Lock()
_score_lock = threading.Lock()
_warming: set[str] = set()


def _load(hf_id: str):
    with _load_lock:
        if hf_id in _models:
            return _models[hf_id]
        if hf_id in _failed:
            return None
        try:
            from sentence_transformers import CrossEncoder  # type: ignore

            try:
                model = CrossEncoder(hf_id, max_length=MAX_LENGTH, device="cpu", local_files_only=True)
            except Exception:
                model = CrossEncoder(hf_id, max_length=MAX_LENGTH, device="cpu")
        except Exception as exc:
            logger.warning("reranker: failed to load model %s: %s", hf_id, exc)
            _failed.add(hf_id)
            return None
        _models[hf_id] = model
        return model


def status(hf_id: str) -> str:
    if hf_id in _models:
        return "ready"
    if hf_id in _failed:
        return "failed"
    with _load_lock:
        start = hf_id not in _warming
        _warming.add(hf_id)
    if start:
        threading.Thread(target=_load, args=(hf_id,), daemon=True, name="search-reranker-warm").start()
    return "loading"


def score(hf_id: str, query: str, passages: list[str]) -> list[float] | None:
    model = _load(hf_id)
    if model is None:
        return None
    with _score_lock:
        return [float(x) for x in model.predict([(query, p) for p in passages], show_progress_bar=False)]
