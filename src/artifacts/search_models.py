from __future__ import annotations

import contextlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

SECTION = "search"
SECRET_NAME = "search/api_key"
PROMPT_TEMPLATES = ("none", "qwen3")
MAX_RESPONSE_BYTES = 32 * 1024 * 1024

MODEL_CALL_SLOTS = 8

_CALLS = ThreadPoolExecutor(max_workers=MODEL_CALL_SLOTS, thread_name_prefix="search-model")
_SLOTS = threading.BoundedSemaphore(MODEL_CALL_SLOTS)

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


class _Call:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client: httpx.Client | None = None
        self.closed = False

    def attach(self, client: httpx.Client) -> None:
        with self._lock:
            if not self.closed:
                self._client = client
                return
        client.close()
        raise SearchModelSkipped("search deadline exhausted")

    def close(self) -> None:
        with self._lock:
            self.closed = True
            client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()


def _client(timeout_s: float, headers: dict[str, str]) -> httpx.Client:
    return httpx.Client(
        headers=headers,
        timeout=httpx.Timeout(timeout_s),
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
        follow_redirects=False,
    )


@dataclass(frozen=True)
class EmbeddingsConfig:
    url: str
    model: str
    dimensions: int
    timeout_ms: int
    batch: int
    revision: str = ""

    @property
    def fingerprint(self) -> str:
        return "|".join((self.model, str(self.dimensions), normalized_url(self.url), self.revision))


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


def embeddings_config() -> EmbeddingsConfig | None:
    url, model = _text("embeddings", "url"), _text("embeddings", "model")
    if not url or not model:
        return None
    return EmbeddingsConfig(
        url=url,
        model=model,
        dimensions=_positive_int(1024, "embeddings", "dimensions"),
        timeout_ms=_positive_int(300, "embeddings", "timeout_ms"),
        batch=_positive_int(32, "embeddings", "batch"),
        revision=_text("embeddings", "model_revision"),
    )


def reranker_config() -> RerankerConfig | None:
    url, model = _text("reranker", "url"), _text("reranker", "model")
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
    )


def deadline_ms() -> int:
    return _positive_int(1500, "deadline_ms")


def _api_key() -> str | None:
    from src.repositories import system_secrets_repo

    value = system_secrets_repo().get(SECRET_NAME)
    text = str(value).strip() if value is not None else ""
    return text or None


def _require_allowed(url: str) -> None:
    from src.orchestrator_security import is_llm_base_url_host_allowed

    if not is_llm_base_url_host_allowed(url):
        raise SearchModelError("search model host is not allowlisted")


def _receive(url: str, body: dict[str, Any], headers: dict[str, str], deadline: float, call: _Call) -> Any:
    try:
        return _read(url, body, headers, deadline, call)
    finally:
        call.close()
        _SLOTS.release()


def _read(url: str, body: dict[str, Any], headers: dict[str, str], deadline: float, call: _Call) -> Any:
    remaining = deadline - time.monotonic()
    if remaining <= 0 or call.closed:
        raise SearchModelSkipped("search deadline exhausted")
    received = bytearray()
    client = _client(remaining, headers)
    call.attach(client)
    try:
        with client.stream("POST", url, json=body) as response:
            if response.status_code != 200:
                raise SearchModelError(f"search model answered {response.status_code}")
            encoding = str(response.headers.get("content-encoding") or "identity").strip().lower()
            if encoding != "identity":
                raise SearchModelError("search model answered with an encoded body")
            for chunk in response.iter_raw():
                received.extend(chunk)
                if len(received) > MAX_RESPONSE_BYTES:
                    raise SearchModelError("search model answer is too large")
                if call.closed or time.monotonic() > deadline:
                    raise SearchModelSkipped("search deadline exhausted")
    except Exception as exc:
        if call.closed:
            raise SearchModelSkipped("search deadline exhausted") from None
        if isinstance(exc, httpx.HTTPError):
            raise SearchModelError(f"search model call failed: {type(exc).__name__}") from None
        raise
    try:
        return json.loads(bytes(received))
    except ValueError:
        raise SearchModelError("search model answered with invalid JSON") from None


class PendingCall:
    def __init__(self, future: Any, call: _Call) -> None:
        self._future = future
        self._call = call
        self._cancelled = False

    def result(self, deadline: float) -> Any:
        try:
            return self._future.result(timeout=max(0.0, deadline - time.monotonic()))
        except FutureTimeout:
            self.cancel()
            raise SearchModelSkipped("search deadline exhausted") from None

    def cancel(self) -> None:
        if self._cancelled or self._future.done():
            self._call.close()
            return
        self._cancelled = True
        self._call.close()
        if self._future.cancel():
            _SLOTS.release()


def _start(url: str, body: dict[str, Any], deadline: float) -> PendingCall:
    if deadline - time.monotonic() <= 0:
        raise SearchModelSkipped("search deadline exhausted")
    _require_allowed(url)
    headers = {"Content-Type": "application/json", "Accept-Encoding": "identity"}
    key = _api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if not _SLOTS.acquire(blocking=False):
        raise SearchModelSkipped("every search model slot is busy")
    call = _Call()
    try:
        future = _CALLS.submit(_receive, url, body, headers, deadline, call)
    except BaseException:
        _SLOTS.release()
        raise
    return PendingCall(future, call)


def _post(url: str, body: dict[str, Any], deadline: float) -> Any:
    return _start(url, body, deadline).result(deadline)


def _vectors(config: EmbeddingsConfig, payload: Any, count: int) -> list[list[float]]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list) or len(data) != count:
        raise SearchModelError("embeddings answer does not match the request")
    try:
        ordered = sorted(data, key=lambda item: int(item["index"]))
        vectors = [[float(x) for x in item["embedding"]] for item in ordered]
    except (KeyError, TypeError, ValueError):
        raise SearchModelError("embeddings answer is malformed") from None
    if any(len(v) != config.dimensions for v in vectors):
        raise SearchModelError("embeddings answer has the wrong dimensions")
    return vectors


def embed(
    config: EmbeddingsConfig, texts: list[str], *, timeout_s: float | None = None, deadline: float | None = None
) -> list[list[float]]:
    out: list[list[float]] = []
    budget = config.timeout_ms / 1000 if timeout_s is None else timeout_s
    for start in range(0, len(texts), config.batch):
        batch = texts[start : start + config.batch]
        end = time.monotonic() + budget
        payload = _post(
            config.url, {"model": config.model, "input": batch}, end if deadline is None else min(end, deadline)
        )
        out.extend(_vectors(config, payload, len(batch)))
    return out


class PendingEmbedding:
    def __init__(self, config: EmbeddingsConfig, call: PendingCall, deadline: float) -> None:
        self._config = config
        self._call = call
        self._deadline = deadline

    def result(self) -> list[float]:
        [vector] = _vectors(self._config, self._call.result(self._deadline), 1)
        return vector

    def cancel(self) -> None:
        self._call.cancel()


def start_query_embedding(config: EmbeddingsConfig, text: str, deadline: float) -> PendingEmbedding:
    end = min(deadline, time.monotonic() + config.timeout_ms / 1000)
    return PendingEmbedding(config, _start(config.url, {"model": config.model, "input": [text]}, end), end)


def rerank(config: RerankerConfig, query: str, documents: list[str], deadline: float) -> list[float]:
    if not documents:
        return []
    if config.prompt_template == "qwen3":
        query = _QWEN3_QUERY_PREFIX + query + "\n"
        documents = ["<Document>: " + d + _QWEN3_DOCUMENT_SUFFIX for d in documents]
    payload = _post(
        config.url,
        {"model": config.model, "query": query, "documents": documents},
        min(deadline, time.monotonic() + config.timeout_ms / 1000),
    )
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise SearchModelError("rerank answer is malformed")
    scores: dict[int, float] = {}
    try:
        for item in results:
            index = int(item["index"])
            if 0 <= index < len(documents):
                scores[index] = float(item["relevance_score"])
    except (KeyError, TypeError, ValueError):
        raise SearchModelError("rerank answer is malformed") from None
    if len(scores) != len(documents):
        raise SearchModelError("rerank answer is missing documents")
    return [scores[i] for i in range(len(documents))]
