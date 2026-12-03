from __future__ import annotations

import atexit
import contextlib
import json
import logging
import os
import selectors
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

SECTION = "search"
SECRET_NAME = "search/api_key"
BUILTIN = "builtin"
PROVIDER_ROUTES = {"embeddings": "/embeddings", "reranker": "/rerank"}
PROMPT_TEMPLATES = ("none", "qwen3")
NEARBY_MIN_SCORE_DEFAULT = 0.65
TEMPLATE_MIN_ARTIFACTS_DEFAULT = 10
TEMPLATE_MIN_ARTIFACTS_MAX = 2000
TEMPLATE_SIMILARITY_DEFAULT = 0.9
TEMPLATE_SIMILARITY_RANGE = (0.8, 0.99)
MAX_RESPONSE_BYTES = 32 * 1024 * 1024

BUILTIN_RERANK_TIMEOUT_MS_DEFAULT = 2000
BUILTIN_RERANK_TOP_N_DEFAULT = 10
BUILTIN_RERANK_PASSAGE_CHARS_DEFAULT = 400
EMBED_TIMEOUT_MS_DEFAULT = 300
EMBED_BATCH_DEFAULT = 32
MODEL_CALL_SLOTS = 8
BREAKER_FAILURES_DEFAULT = 5
BREAKER_FAILURES_MAX = 100
BREAKER_PAUSE_S_DEFAULT = 30
BREAKER_UNCLIPPED = 0.9
INDEX, SEARCH, PROBE = "index", "search", "probe"
IDLE_WORKERS = MODEL_CALL_SLOTS
WARM_WORKERS = 4

_CALLS = ThreadPoolExecutor(max_workers=MODEL_CALL_SLOTS, thread_name_prefix="search-model")
_SLOTS = threading.BoundedSemaphore(MODEL_CALL_SLOTS)
_WARM = threading.Event()
_FAILED = threading.Event()
_WARMING = threading.Lock()
_FRAME = struct.Struct(">Q")
_OK, _SKIPPED = b"o", b"s"

_QWEN3_QUERY_PREFIX = (
    "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the Instruct "
    'provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n'
    "<Instruct>: Given a search query, judge whether the document passage answers it\n<Query>: "
)
_QWEN3_DOCUMENT_SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"


class SearchModelError(Exception):
    pass


class SearchModelSkipped(SearchModelError):
    pass


class SearchModelUnavailable(SearchModelError):
    pass


class _Breaker:
    def __init__(self, host: str) -> None:
        self._lock = threading.Lock()
        self._host = host
        self._failures = 0
        self._failure_times: list[float] = []
        self._retry_at: float | None = None
        self._last_error = ""

    def admit(self, pause: float) -> float | None:
        with self._lock:
            if self._retry_at is None:
                return None
            now = time.monotonic()
            if now < self._retry_at:
                raise SearchModelUnavailable(f"search model paused after repeated failures: {self._last_error}")
            claimed, self._retry_at = self._retry_at, now + pause
            return claimed

    def release(self, claimed: float) -> None:
        with self._lock:
            if self._retry_at is not None:
                self._retry_at = claimed

    def ok(self, completed_at: float | None = None, threshold: int = 1) -> None:
        with self._lock:
            later = [t for t in self._failure_times if completed_at is not None and t > completed_at]
            self._failure_times = later
            self._failures = len(later)
            if len(later) >= threshold:
                return
            reopened = self._retry_at is not None
            self._retry_at = None
        if reopened:
            log.info("artifacts: the search model answers again (%s)", self._host)

    def failed(self, error: str, threshold: int, pause: float) -> None:
        with self._lock:
            self._failure_times = [*self._failure_times[-(BREAKER_FAILURES_MAX - 1) :], time.monotonic()]
            self._failures = len(self._failure_times)
            self._last_error = error
            opening = self._retry_at is None
            if opening and self._failures < threshold:
                return
            self._retry_at = time.monotonic() + pause
            failures = self._failures
        if opening:
            log.warning(
                "artifacts: the search model is paused for %d s after %d failures in a row (%s): %s",
                pause,
                failures,
                self._host,
                error,
            )

    def state(self) -> dict[str, Any]:
        with self._lock:
            retry_in = 0 if self._retry_at is None else max(round(self._retry_at - time.monotonic()), 0)
            return {
                "paused": self._retry_at is not None,
                "failures": self._failures,
                "last_error": self._last_error,
                "retry_in_seconds": retry_in,
            }


@dataclass(frozen=True)
class _Guard:
    breaker: _Breaker
    endpoint: str
    threshold: int
    pause: float
    counts_timeouts: bool
    closes: bool
    claimed: float | None


_BREAKERS: dict[str, _Breaker] = {}
_BREAKERS_LOCK = threading.Lock()


class _Worker:
    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-I", _WORKER_PATH],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            close_fds=True,
            start_new_session=True,
        )
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.stdin = self.proc.stdin.fileno()
        self.stdout = self.proc.stdout.fileno()
        os.set_blocking(self.stdin, False)
        os.set_blocking(self.stdout, False)

    def alive(self) -> bool:
        return self.proc.poll() is None

    def kill(self) -> None:
        with contextlib.suppress(OSError):
            self.proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            self.proc.wait(timeout=1)
        for pipe in (self.proc.stdin, self.proc.stdout):
            with contextlib.suppress(OSError):
                if pipe is not None:
                    pipe.close()


_WORKER_PATH = str(Path(__file__).with_name("search_model_worker.py"))
_POOL_LOCK = threading.Lock()
_IDLE: list[_Worker] = []
_POOL_PID = 0
_STARTING = 0
_CLOSED = False


def _own_pool() -> None:
    global _POOL_PID, _STARTING
    if _POOL_PID != os.getpid():
        _IDLE.clear()
        _STARTING = 0
        _POOL_PID = os.getpid()


def _spawn() -> _Worker:
    try:
        return _Worker()
    except OSError:
        raise SearchModelError("search model worker could not start") from None


def _replenish() -> None:
    worker = None
    with contextlib.suppress(SearchModelError):
        worker = _spawn()
    global _STARTING
    with _POOL_LOCK:
        _STARTING = max(_STARTING - 1, 0)
        if worker is not None and not _CLOSED and worker.alive() and len(_IDLE) < IDLE_WORKERS:
            _IDLE.insert(0, worker)
            return
    if worker is not None:
        worker.kill()


def _take() -> _Worker:
    global _STARTING, _CLOSED
    worker = None
    with _POOL_LOCK:
        _own_pool()
        _CLOSED = False
        while _IDLE and worker is None:
            candidate = _IDLE.pop()
            if candidate.alive():
                worker = candidate
            else:
                candidate.kill()
        missing = max(WARM_WORKERS - len(_IDLE) - _STARTING, 0)
        _STARTING += missing
    for started in range(missing):
        try:
            threading.Thread(target=_replenish, daemon=True, name="search-model-spare").start()
        except RuntimeError:
            with _POOL_LOCK:
                _STARTING = max(_STARTING - (missing - started), 0)
            break
    if worker is None:
        worker = _spawn()
    return worker


def _give_back(worker: _Worker) -> None:
    with _POOL_LOCK:
        _own_pool()
        if worker.alive() and not _CLOSED and len(_IDLE) < IDLE_WORKERS:
            _IDLE.append(worker)
            return
    worker.kill()


def _shutdown() -> None:
    global _CLOSED
    with _POOL_LOCK:
        _CLOSED = True
        workers = list(_IDLE) if _POOL_PID == os.getpid() else []
        _IDLE.clear()
    for worker in workers:
        worker.kill()


atexit.register(_shutdown)


class _Call:
    def __init__(self, guard: _Guard | None = None) -> None:
        self._lock = threading.Lock()
        self._worker: _Worker | None = None
        self._guard = guard
        self._recorded = False
        self._counted = False
        self.closed = False
        self.started_at = time.monotonic()
        self.finished_at: float | None = None

    def attach(self, worker: _Worker) -> None:
        with self._lock:
            if not self.closed:
                self._worker = worker
                return
        worker.kill()
        raise SearchModelSkipped("search deadline exhausted")

    def detach(self) -> _Worker | None:
        with self._lock:
            worker, self._worker = self._worker, None
        return worker

    def failed(self, error: str, *, timeout: bool = False) -> None:
        guard = self._guard
        if guard is None:
            return
        clipped = timeout and not guard.counts_timeouts
        with self._lock:
            count = guard.closes and not self._counted
            self._counted = self._counted or count
            record = not clipped and not self._recorded
            self._recorded = self._recorded or record
        if record:
            guard.breaker.failed(error, guard.threshold, guard.pause)
        if count:
            _count_call(guard.endpoint, "timeout" if timeout else "error")

    def succeeded(self) -> None:
        if self._guard is not None and self._guard.closes:
            self._guard.breaker.ok(self.finished_at, self._guard.threshold)
            _count_call(self._guard.endpoint, "ok")

    def rejected(self) -> None:
        if self._guard is not None and self._guard.closes:
            _count_call(self._guard.endpoint, "error")

    def release_claim(self) -> None:
        guard = self._guard
        if guard is not None and guard.claimed is not None:
            guard.breaker.release(guard.claimed)

    def close(self) -> None:
        with self._lock:
            self.closed = True
            worker, self._worker = self._worker, None
        if worker is not None:
            worker.kill()


class _Expired(Exception):
    pass


def _wait(selector: selectors.BaseSelector, fd: int, event: int, deadline: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _Expired
    selector.register(fd, event)
    try:
        if not selector.select(remaining):
            raise _Expired
    finally:
        selector.unregister(fd)


def _send(selector: selectors.BaseSelector, fd: int, data: bytes, deadline: float) -> None:
    view = memoryview(data)
    while view:
        _wait(selector, fd, selectors.EVENT_WRITE, deadline)
        try:
            written = os.write(fd, view)
        except BlockingIOError:
            continue
        view = view[written:]


def _receive_exact(selector: selectors.BaseSelector, fd: int, size: int, deadline: float) -> bytes:
    data = bytearray()
    while len(data) < size:
        _wait(selector, fd, selectors.EVENT_READ, deadline)
        try:
            chunk = os.read(fd, min(size - len(data), 1 << 20))
        except BlockingIOError:
            continue
        if not chunk:
            raise EOFError
        data.extend(chunk)
    return bytes(data)


def _exchange(worker: _Worker, request: bytes, deadline: float) -> tuple[bytes, bytes]:
    with selectors.DefaultSelector() as selector:
        _send(selector, worker.stdin, _FRAME.pack(len(request)) + request, deadline)
        (size,) = _FRAME.unpack(_receive_exact(selector, worker.stdout, _FRAME.size, deadline))
        if not 1 <= size <= MAX_RESPONSE_BYTES + 1:
            raise EOFError
        answer = _receive_exact(selector, worker.stdout, size, deadline)
    return answer[:1], answer[1:]


@dataclass(frozen=True)
class EmbeddingsConfig:
    url: str
    model: str
    dimensions: int
    timeout_ms: int
    batch: int
    revision: str = ""
    provider: str = ""

    @property
    def builtin(self) -> bool:
        return not self.url

    @property
    def fingerprint(self) -> str:
        return "|".join((self.model, str(self.dimensions), self.revision))


def normalized_url(url: str) -> str:
    parts = urlsplit(url.strip())
    query = f"?{parts.query}" if parts.query else ""
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path.rstrip('/')}{query}"


@dataclass(frozen=True)
class RerankerConfig:
    url: str
    model: str
    prompt_template: str
    timeout_ms: int
    top_n: int
    passage_chars: int = 1200
    provider: str = ""

    @property
    def builtin(self) -> bool:
        return not self.url


def _value(*keys: str) -> Any:
    from app.instance_config import get_value

    return get_value(SECTION, *keys, default=None)


def _text(*keys: str) -> str:
    raw = _value(*keys)
    return str(raw).strip() if raw is not None else ""


def _positive_int(default: int, *keys: str) -> int:
    try:
        value = int(_value(*keys))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def builtin_config_for(model_key: str) -> EmbeddingsConfig | None:
    from src.ingest.embeddings import BUILTIN_MODELS, embedding_extra_installed

    if not embedding_extra_installed():
        return None
    name, dimensions = BUILTIN_MODELS[model_key]
    return EmbeddingsConfig(
        url="",
        model=name,
        dimensions=dimensions,
        timeout_ms=_positive_int(EMBED_TIMEOUT_MS_DEFAULT, "embeddings", "timeout_ms"),
        batch=_positive_int(EMBED_BATCH_DEFAULT, "embeddings", "batch"),
        revision=_text("embeddings", "model_revision"),
    )


def _builtin_config() -> EmbeddingsConfig | None:
    from src.ingest.embeddings import builtin_model_key

    return builtin_config_for(builtin_model_key())


def target_builtin_config() -> EmbeddingsConfig | None:
    from src.ingest.embeddings import serving_model_key, target_model_key, transition_enabled

    if not transition_enabled():
        return None
    target = target_model_key()
    return None if target == serving_model_key() else builtin_config_for(target)


def builtin_key_of_fingerprint(fingerprint: str) -> str | None:
    from src.ingest.embeddings import BUILTIN_MODELS

    parts = fingerprint.split("|")
    if len(parts) < 2:
        return None
    return next((key for key, (name, dim) in BUILTIN_MODELS.items() if name == parts[0] and str(dim) == parts[1]), None)


def picked_provider(node: Any) -> str:
    node = node if isinstance(node, dict) else {}
    if str(node.get("url") or "").strip():
        return ""
    return str(node.get("provider") or "").strip()


def provider_parts(search: Any) -> dict[str, list[str]]:
    picked: dict[str, list[str]] = {}
    for part in PROVIDER_ROUTES:
        name = picked_provider(search.get(part) if isinstance(search, dict) else None)
        if name:
            picked.setdefault(name, []).append(part)
    return picked


def _endpoint(part: str) -> tuple[str, str]:
    url = _text(part, "url")
    name = picked_provider({"url": url, "provider": _value(part, "provider")})
    if not name:
        return url, ""
    from app.instance_config import get_value
    from connectors.llm.providers import compat_base_url

    base = compat_base_url(name, get_value("ai", default={}))
    return (base.rstrip("/") + PROVIDER_ROUTES[part] if base else ""), name


def _unset(part: str) -> bool:
    url, provider = _endpoint(part)
    return not (url or provider or _text(part, "model"))


def half_set(part: str) -> bool:
    url, provider = _endpoint(part)
    return bool(url) != bool(_text(part, "model")) or bool(provider and not url)


def embeddings_config() -> EmbeddingsConfig | None:
    if _unset("embeddings"):
        return _builtin_config()
    return endpoint_embeddings_config()


def endpoint_embeddings_config() -> EmbeddingsConfig | None:
    (url, provider), model = _endpoint("embeddings"), _text("embeddings", "model")
    if not url or not model:
        return None
    return EmbeddingsConfig(
        url=url,
        model=model,
        dimensions=_positive_int(1024, "embeddings", "dimensions"),
        timeout_ms=_positive_int(EMBED_TIMEOUT_MS_DEFAULT, "embeddings", "timeout_ms"),
        batch=_positive_int(EMBED_BATCH_DEFAULT, "embeddings", "batch"),
        revision=_text("embeddings", "model_revision"),
        provider=provider,
    )


def reranker_config() -> RerankerConfig | None:
    if _unset("reranker"):
        return _builtin_reranker_config()
    (url, provider), model = _endpoint("reranker"), _text("reranker", "model")
    if not url or not model:
        return None
    template = _text("reranker", "prompt_template").lower() or "none"
    return RerankerConfig(
        url=url,
        model=model,
        prompt_template=template if template in PROMPT_TEMPLATES else "none",
        timeout_ms=_positive_int(800, "reranker", "timeout_ms"),
        top_n=_positive_int(20, "reranker", "top_n"),
        passage_chars=_positive_int(1200, "reranker", "passage_chars"),
        provider=provider,
    )


def _builtin_reranker_config() -> RerankerConfig | None:
    from src.ingest.builtin_models import BUILTIN_RERANKERS

    model = BUILTIN_RERANKERS.get(_text("reranker", "builtin_model").lower(), "")
    if not model:
        return None
    return RerankerConfig(
        url="",
        model=model,
        prompt_template="none",
        timeout_ms=_positive_int(BUILTIN_RERANK_TIMEOUT_MS_DEFAULT, "reranker", "timeout_ms"),
        top_n=_positive_int(BUILTIN_RERANK_TOP_N_DEFAULT, "reranker", "top_n"),
        passage_chars=_positive_int(BUILTIN_RERANK_PASSAGE_CHARS_DEFAULT, "reranker", "passage_chars"),
    )


def deadline_ms() -> int:
    return _positive_int(1500, "deadline_ms")


def nearby_min_score() -> float:
    try:
        value = float(_value("nearby_min_score"))
    except (TypeError, ValueError):
        return NEARBY_MIN_SCORE_DEFAULT
    return value if 0.0 <= value <= 1.0 else NEARBY_MIN_SCORE_DEFAULT


def nearby_template_min_artifacts() -> int:
    try:
        value = int(_value("nearby_template_min_artifacts"))
    except (TypeError, ValueError):
        return TEMPLATE_MIN_ARTIFACTS_DEFAULT
    return value if 2 <= value <= TEMPLATE_MIN_ARTIFACTS_MAX else TEMPLATE_MIN_ARTIFACTS_DEFAULT


def nearby_template_similarity() -> float:
    try:
        value = float(_value("nearby_template_similarity"))
    except (TypeError, ValueError):
        return TEMPLATE_SIMILARITY_DEFAULT
    low, high = TEMPLATE_SIMILARITY_RANGE
    return value if low <= value <= high else TEMPLATE_SIMILARITY_DEFAULT


def breaker_failures() -> int:
    return min(_positive_int(BREAKER_FAILURES_DEFAULT, "breaker_failures"), BREAKER_FAILURES_MAX)


def breaker_pause_seconds() -> int:
    return _positive_int(BREAKER_PAUSE_S_DEFAULT, "breaker_pause_seconds")


def memory_max_sections() -> int:
    return _positive_int(200000, "memory_max_sections")


def _api_key() -> str | None:
    from src.repositories import system_secrets_repo

    value = system_secrets_repo().get(SECRET_NAME)
    text = str(value).strip() if value is not None else ""
    return text or None


def _key_for(provider: str) -> str | None:
    if not provider:
        return _api_key()
    from connectors.llm.factory import provider_key

    return provider_key(provider) or None


def _require_allowed(url: str) -> None:
    from src.orchestrator_security import is_llm_base_url_host_allowed

    if not is_llm_base_url_host_allowed(url):
        raise SearchModelError("search model host is not allowlisted")


def _receive(url: str, body: dict[str, Any], headers: dict[str, str], deadline: float, call: _Call) -> Any:
    try:
        return _read(url, body, headers, deadline, call)
    finally:
        call.finished_at = time.monotonic()
        call.close()
        _SLOTS.release()


def _read(url: str, body: dict[str, Any], headers: dict[str, str], deadline: float, call: _Call) -> Any:
    remaining = deadline - time.monotonic()
    if remaining <= 0 or call.closed:
        raise SearchModelSkipped("search deadline exhausted")
    request = json.dumps(
        {"url": url, "body": body, "headers": headers, "timeout": remaining, "max_bytes": MAX_RESPONSE_BYTES}
    ).encode()
    worker = _take()
    call.attach(worker)
    try:
        kind, payload = _exchange(worker, request, deadline)
    except _Expired:
        call.close()
        call.failed("timed out", timeout=True)
        raise SearchModelSkipped("search deadline exhausted") from None
    except (OSError, EOFError, ValueError):
        closed = call.closed
        call.close()
        if closed:
            raise SearchModelSkipped("search deadline exhausted") from None
        raise SearchModelError("search model worker stopped") from None
    finished = call.detach()
    if finished is not None:
        _give_back(finished)
    if kind == _SKIPPED:
        call.failed("timed out", timeout=True)
        raise SearchModelSkipped(payload.decode(errors="replace"))
    if kind != _OK:
        message = payload.decode(errors="replace")
        call.failed(message)
        raise SearchModelError(message)
    try:
        answer = json.loads(payload)
    except ValueError:
        call.failed("answered with invalid JSON")
        raise SearchModelError("search model answered with invalid JSON") from None
    return answer


class PendingCall:
    def __init__(self, future: Any, call: _Call) -> None:
        self._future = future
        self._call = call
        self._cancelled = False

    @property
    def elapsed_ms(self) -> float | None:
        finished = self._call.finished_at
        return None if finished is None else (finished - self._call.started_at) * 1000

    def result(self, deadline: float) -> Any:
        try:
            return self._future.result(timeout=max(0.0, deadline - time.monotonic()))
        except FutureTimeout:
            self._call.failed("timed out", timeout=True)
            self.cancel()
            raise SearchModelSkipped("search deadline exhausted") from None

    def succeeded(self) -> None:
        self._call.succeeded()

    def rejected(self) -> None:
        self._call.rejected()

    def cancel(self) -> None:
        if self._cancelled or self._future.done():
            self._call.close()
            return
        self._cancelled = True
        self._call.close()
        if self._future.cancel():
            self._call.release_claim()
            _SLOTS.release()


def _submit(run: Callable[[_Call], Any], guard: _Guard | None = None) -> PendingCall:
    if not _SLOTS.acquire(blocking=False):
        raise SearchModelSkipped("every search model slot is busy")
    call = _Call(guard)
    try:
        future = _CALLS.submit(run, call)
    except BaseException:
        _SLOTS.release()
        raise
    return PendingCall(future, call)


def _breaker(url: str) -> _Breaker:
    key = normalized_url(url)
    with _BREAKERS_LOCK:
        found = _BREAKERS.get(key)
        if found is None:
            parts = urlsplit(key)
            host = parts.hostname or ""
            try:
                port = parts.port
            except ValueError:
                port = None
            found = _BREAKERS[key] = _Breaker(f"{host}:{port}" if port else host)
        return found


def breaker_state(url: str) -> dict[str, Any]:
    return _breaker(url).state()


def breaker_close(url: str) -> None:
    _breaker(url).ok()


def _count_call(endpoint: str, result: str) -> None:
    from app.observability.metrics import record_search_model_call

    record_search_model_call(endpoint, result)


def _guard(url: str, deadline: float, mode: str, allowance: float | None, endpoint: str) -> _Guard | None:
    if mode == INDEX:
        return None
    breaker = _breaker(url)
    pause = float(breaker_pause_seconds())
    try:
        claimed = breaker.admit(pause) if mode == SEARCH else None
    except SearchModelUnavailable:
        if mode == SEARCH:
            _count_call(endpoint, "paused")
        raise
    counts = allowance is None or deadline - time.monotonic() >= BREAKER_UNCLIPPED * allowance
    return _Guard(breaker, endpoint, breaker_failures(), pause, counts, mode == SEARCH, claimed)


def _start(
    url: str,
    body: dict[str, Any],
    deadline: float,
    mode: str = INDEX,
    allowance: float | None = None,
    endpoint: str = "",
    provider: str = "",
) -> PendingCall:
    if deadline - time.monotonic() <= 0:
        raise SearchModelSkipped("search deadline exhausted")
    _require_allowed(url)
    guard = _guard(url, deadline, mode, allowance, endpoint)
    try:
        headers = {"Content-Type": "application/json", "Accept-Encoding": "identity"}
        key = _key_for(provider)
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return _submit(lambda call: _receive(url, body, headers, deadline, call), guard)
    except BaseException:
        if guard is not None and guard.claimed is not None:
            guard.breaker.release(guard.claimed)
        raise


def _post(url: str, body: dict[str, Any], deadline: float, provider: str = "") -> Any:
    return _start(url, body, deadline, provider=provider).result(deadline)


def _checked(
    url: str,
    body: dict[str, Any],
    deadline: float,
    mode: str,
    allowance: float,
    endpoint: str,
    parse: Callable[[Any], Any],
    provider: str = "",
) -> Any:
    pending = _start(url, body, deadline, mode, allowance, endpoint, provider)
    payload = pending.result(deadline)
    try:
        value = parse(payload)
    except SearchModelError:
        pending.rejected()
        raise
    pending.succeeded()
    return value


def _parse(payload: Any, count: int) -> list[list[float]]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list) or len(data) != count:
        raise SearchModelError("embeddings answer does not match the request")
    try:
        ordered = sorted(data, key=lambda item: int(item["index"]))
        return [[float(x) for x in item["embedding"]] for item in ordered]
    except (KeyError, TypeError, ValueError):
        raise SearchModelError("embeddings answer is malformed") from None


def _vectors(config: EmbeddingsConfig, payload: Any, count: int) -> list[list[float]]:
    vectors = payload if config.builtin else _parse(payload, count)
    if len(vectors) != count:
        raise SearchModelError("embeddings answer does not match the request")
    if any(len(v) != config.dimensions for v in vectors):
        raise SearchModelError("embeddings answer has the wrong dimensions")
    return vectors


def _builtin_vectors(texts: list[str], model_name: str | None = None) -> list[list[float]]:
    from src.ingest.embeddings import BUILTIN_MODELS, embed_builtin_texts

    key = next((k for k, (name, _) in BUILTIN_MODELS.items() if name == model_name), None)
    vectors = embed_builtin_texts(texts, key)
    if vectors is None:
        raise SearchModelError("the built-in embedding model is unavailable")
    return vectors


def embed(
    config: EmbeddingsConfig, texts: list[str], *, timeout_s: float | None = None, deadline: float | None = None
) -> list[list[float]]:
    out: list[list[float]] = []
    budget = config.timeout_ms / 1000 if timeout_s is None else timeout_s
    for start in range(0, len(texts), config.batch):
        batch = texts[start : start + config.batch]
        if config.builtin:
            payload: Any = _builtin_vectors(batch, config.model)
        else:
            end = time.monotonic() + budget
            payload = _post(
                config.url,
                {"model": config.model, "input": batch},
                end if deadline is None else min(end, deadline),
                config.provider,
            )
        out.extend(_vectors(config, payload, len(batch)))
    return out


def probe_embedding(config: EmbeddingsConfig, text: str, *, timeout_s: float) -> list[float]:
    if config.builtin:
        return _builtin_vectors([text], config.model)[0]
    return _checked(
        config.url,
        {"model": config.model, "input": [text]},
        time.monotonic() + timeout_s,
        PROBE,
        timeout_s,
        "embeddings",
        lambda payload: _parse(payload, 1)[0],
        config.provider,
    )


class PendingEmbedding:
    def __init__(self, config: EmbeddingsConfig, call: PendingCall, deadline: float) -> None:
        self._config = config
        self._call = call
        self._deadline = deadline

    def result(self) -> list[float]:
        payload = self._call.result(self._deadline)
        try:
            [vector] = _vectors(self._config, payload, 1)
        except SearchModelError:
            self._call.rejected()
            raise
        self._call.succeeded()
        return vector

    def cancel(self) -> None:
        self._call.cancel()

    @property
    def elapsed_ms(self) -> float | None:
        return self._call.elapsed_ms


def _load_builtin() -> None:
    try:
        _builtin_vectors(["warm"])
        _WARM.set()
    except SearchModelError:
        _FAILED.set()
    finally:
        _WARMING.release()


def _builtin_ready() -> bool:
    if _WARM.is_set():
        return True
    if _WARMING.acquire(blocking=False):
        threading.Thread(target=_load_builtin, daemon=True, name="search-model-warm").start()
    return False


def _start_builtin(text: str, deadline: float) -> PendingCall:
    if deadline - time.monotonic() <= 0:
        raise SearchModelSkipped("search deadline exhausted")
    if _FAILED.is_set():
        raise SearchModelError("the built-in embedding model is unavailable")
    if not _builtin_ready():
        raise SearchModelSkipped("the built-in model is loading")

    def run(call: _Call) -> list[list[float]]:
        try:
            return _builtin_vectors([text])
        finally:
            call.finished_at = time.monotonic()
            _SLOTS.release()

    return _submit(run)


def start_query_embedding(config: EmbeddingsConfig, text: str, deadline: float) -> PendingEmbedding:
    end = min(deadline, time.monotonic() + config.timeout_ms / 1000)
    if config.builtin:
        return PendingEmbedding(config, _start_builtin(text, end), end)
    pending = _start(
        config.url,
        {"model": config.model, "input": [text]},
        end,
        SEARCH,
        config.timeout_ms / 1000,
        "embeddings",
        config.provider,
    )
    return PendingEmbedding(config, pending, end)


def rerank(
    config: RerankerConfig, query: str, documents: list[str], deadline: float, *, probe: bool = False
) -> list[float]:
    if not documents:
        return []
    if config.builtin:
        return _rerank_builtin(config, query, documents, deadline, probe)
    if config.prompt_template == "qwen3":
        query = _QWEN3_QUERY_PREFIX + query + "\n"
        documents = ["<Document>: " + d + _QWEN3_DOCUMENT_SUFFIX for d in documents]
    return _checked(
        config.url,
        {"model": config.model, "query": query, "documents": documents},
        min(deadline, time.monotonic() + config.timeout_ms / 1000),
        PROBE if probe else SEARCH,
        config.timeout_ms / 1000,
        "reranker",
        lambda payload: _scores(payload, len(documents)),
        config.provider,
    )


def _rerank_builtin(
    config: RerankerConfig, query: str, documents: list[str], deadline: float, probe: bool
) -> list[float]:
    from src.ingest import reranker

    if probe:
        scores = reranker.score(config.model, query, documents)
        if scores is None:
            raise SearchModelError("the built-in re-ranking model is unavailable")
        return scores
    end = min(deadline, time.monotonic() + config.timeout_ms / 1000)
    if end - time.monotonic() <= 0:
        raise SearchModelSkipped("search deadline exhausted")
    state = reranker.status(config.model)
    if state == "failed":
        raise SearchModelError("the built-in re-ranking model is unavailable")
    if state == "loading":
        raise SearchModelSkipped("the built-in re-ranking model is loading")

    def run(call: _Call) -> list[float] | None:
        try:
            return reranker.score(config.model, query, documents, block=False, cancelled=lambda: call.closed)
        except reranker.Skipped as exc:
            raise SearchModelSkipped(str(exc)) from None
        finally:
            call.finished_at = time.monotonic()
            _SLOTS.release()

    scores = _submit(run).result(end)
    if scores is None or len(scores) != len(documents):
        raise SearchModelError("the built-in re-ranking model is unavailable")
    return scores


def _scores(payload: Any, count: int) -> list[float]:
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise SearchModelError("rerank answer is malformed")
    scores: dict[int, float] = {}
    try:
        for item in results:
            index = int(item["index"])
            if 0 <= index < count:
                scores[index] = float(item["relevance_score"])
    except (KeyError, TypeError, ValueError):
        raise SearchModelError("rerank answer is malformed") from None
    if len(scores) != count:
        raise SearchModelError("rerank answer is missing documents")
    return [scores[i] for i in range(count)]
