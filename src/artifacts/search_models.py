from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

SECTION = "search"
SECRET_NAME = "search/api_key"
PROMPT_TEMPLATES = ("none", "qwen3")

_QWEN3_QUERY_PREFIX = (
    "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the Instruct "
    'provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n'
    "<Instruct>: Given a search query, judge whether the document passage answers it\n<Query>: "
)
_QWEN3_DOCUMENT_SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"


class SearchModelError(Exception):
    pass


@dataclass(frozen=True)
class EmbeddingsConfig:
    url: str
    model: str
    dimensions: int
    timeout_ms: int
    batch: int

    @property
    def fingerprint(self) -> str:
        return f"{self.model}|{self.dimensions}"


@dataclass(frozen=True)
class RerankerConfig:
    url: str
    model: str
    prompt_template: str
    timeout_ms: int
    top_n: int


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


def _post(url: str, body: dict[str, Any], timeout_s: float) -> Any:
    if timeout_s <= 0:
        raise SearchModelError("search deadline exhausted")
    _require_allowed(url)
    headers = {"Content-Type": "application/json"}
    key = _api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        response = httpx.post(url, json=body, headers=headers, timeout=timeout_s, follow_redirects=False)
    except httpx.HTTPError as exc:
        raise SearchModelError(f"search model call failed: {type(exc).__name__}") from None
    if response.status_code != 200:
        raise SearchModelError(f"search model answered {response.status_code}")
    try:
        return response.json()
    except ValueError:
        raise SearchModelError("search model answered with invalid JSON") from None


def embed(config: EmbeddingsConfig, texts: list[str], *, timeout_s: float | None = None) -> list[list[float]]:
    out: list[list[float]] = []
    budget = config.timeout_ms / 1000 if timeout_s is None else timeout_s
    for start in range(0, len(texts), config.batch):
        batch = texts[start : start + config.batch]
        payload = _post(config.url, {"model": config.model, "input": batch}, budget)
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list) or len(data) != len(batch):
            raise SearchModelError("embeddings answer does not match the request")
        try:
            ordered = sorted(data, key=lambda item: int(item["index"]))
            vectors = [[float(x) for x in item["embedding"]] for item in ordered]
        except (KeyError, TypeError, ValueError):
            raise SearchModelError("embeddings answer is malformed") from None
        if any(len(v) != config.dimensions for v in vectors):
            raise SearchModelError("embeddings answer has the wrong dimensions")
        out.extend(vectors)
    return out


def embed_with_deadline(config: EmbeddingsConfig, texts: list[str], deadline: float) -> list[list[float]]:
    remaining = deadline - time.monotonic()
    return embed(config, texts, timeout_s=min(config.timeout_ms / 1000, remaining))


def rerank(config: RerankerConfig, query: str, documents: list[str], deadline: float) -> list[float]:
    if not documents:
        return []
    if config.prompt_template == "qwen3":
        query = _QWEN3_QUERY_PREFIX + query + "\n"
        documents = ["<Document>: " + d + _QWEN3_DOCUMENT_SUFFIX for d in documents]
    remaining = deadline - time.monotonic()
    payload = _post(
        config.url,
        {"model": config.model, "query": query, "documents": documents},
        min(config.timeout_ms / 1000, remaining),
    )
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise SearchModelError("rerank answer is malformed")
    scores: list[float | None] = [None] * len(documents)
    try:
        for item in results:
            index = int(item["index"])
            if 0 <= index < len(documents):
                scores[index] = float(item["relevance_score"])
    except (KeyError, TypeError, ValueError):
        raise SearchModelError("rerank answer is malformed") from None
    if any(score is None for score in scores):
        raise SearchModelError("rerank answer is missing documents")
    return [float(s) for s in scores]  # type: ignore[arg-type]
