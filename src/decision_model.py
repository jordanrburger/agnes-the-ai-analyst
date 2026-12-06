from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

TOKEN_SECRET = "decision_model/token"
ANSWER_PATH = "/v1/systemone"
PROVIDER = "decision_model"
MAX_PARALLEL = 8
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
BACKOFF_SECONDS = (0.5, 1.0, 2.0)
MAX_RESPONSE_BYTES = 1024 * 1024

NOT_CONFIGURED = "not_configured"
HOST_NOT_ALLOWED = "host_not_allowed"
NO_TOKEN = "no_token"
REFUSED = "refused"
TOO_LONG = "too_long"
UNAVAILABLE = "unavailable"
BAD_ANSWER = "bad_answer"
OUT_OF_TIME = "out_of_time"
ADDRESS_REFUSED = "address_refused"
MESSAGES = {
    NOT_CONFIGURED: "decision_model.url and decision_model.model are not both set, or the URL is not usable",
    HOST_NOT_ALLOWED: "the decision model host is not on the egress allowlist",
    NO_TOKEN: "no decision model token is saved",
    REFUSED: "the decision model refused the token",
    TOO_LONG: "the decision model refused the text as too long",
    UNAVAILABLE: "the decision model did not answer",
    BAD_ANSWER: "the decision model's answer could not be read",
    OUT_OF_TIME: "the run's time budget was spent",
    ADDRESS_REFUSED: "the decision model address could not be resolved or points somewhere it may not",
}


class DecisionModelError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Settings:
    url: str
    model: str
    timeout_s: float


@dataclass(frozen=True)
class Answer:
    probabilities: dict[str, float]
    input_tokens: int
    output_tokens: int
    latency_ms: int


_slots = threading.BoundedSemaphore(MAX_PARALLEL)
_clients: dict[str, httpx.Client] = {}
_clients_lock = threading.Lock()


def settings() -> Settings | None:
    from app.instance_config import get_decision_model_config

    return get_decision_model_config()


def configured_model() -> str | None:
    found = settings()
    return found.model if found is not None else None


def model_label(found: Settings) -> str:
    endpoint = hashlib.sha256(found.url.rstrip("/").encode()).hexdigest()[:8]
    return f"{PROVIDER}/{found.model}@{endpoint}"


def token() -> str | None:
    try:
        from src.repositories import system_secrets_repo

        return (system_secrets_repo().get(TOKEN_SECRET) or "").strip() or None
    except Exception:
        logger.warning("could not read the decision model token from the vault", exc_info=False)
        return None


def _client(url: str, timeout_s: float) -> httpx.Client:
    with _clients_lock:
        client = _clients.get(url)
        if client is None:
            from src.net.ssrf_safe_client import build_client

            client = build_client(timeout=timeout_s, private_networks="allow", follow_redirects=False)
            _clients[url] = client
        return client


def _endpoint(found: Settings) -> str:
    from src.orchestrator_security import is_llm_base_url_host_allowed

    if not is_llm_base_url_host_allowed(found.url):
        raise DecisionModelError(HOST_NOT_ALLOWED, "the decision model host is not on the egress allowlist")
    return found.url.rstrip("/") + ANSWER_PATH


def _parse(content: bytes, names: list[str]) -> tuple[dict[str, float], int, int]:
    try:
        payload = json.loads(content)
    except ValueError as exc:
        raise DecisionModelError(BAD_ANSWER, "the answer is not JSON") from exc
    answers = payload.get("answers") if isinstance(payload, dict) else None
    probabilities: dict[str, float] = {}
    for name in names:
        entry = answers.get(name) if isinstance(answers, dict) else None
        value = entry.get("noul") if isinstance(entry, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.0 <= float(value) <= 1.0:
            raise DecisionModelError(BAD_ANSWER, "the answer misses a question")
        probabilities[name] = float(value)
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    return probabilities, _tokens(usage.get("input_tokens")), _tokens(usage.get("output_tokens"))


def _tokens(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _post(client: httpx.Client, url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    with client.stream("POST", url, content=body, headers=headers, timeout=timeout) as response:
        if response.status_code != 200:
            return response.status_code, b""
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > MAX_RESPONSE_BYTES:
                raise DecisionModelError(BAD_ANSWER, "the answer is too large")
        return 200, bytes(data)


def _exchange(
    found: Settings, url: str, body: bytes, headers: dict[str, str], deadline: float | None
) -> tuple[int, bytes]:
    from src.net.ssrf_safe_client import SSRFRejected

    failure = DecisionModelError(UNAVAILABLE)
    for attempt in range(len(BACKOFF_SECONDS) + 1):
        if not _slots.acquire(timeout=None if deadline is None else max(0.0, deadline - time.monotonic())):
            raise DecisionModelError(OUT_OF_TIME, "the run budget is spent")
        try:
            timeout = found.timeout_s
            if deadline is not None:
                timeout = min(timeout, deadline - time.monotonic())
                if timeout <= 0:
                    raise DecisionModelError(OUT_OF_TIME, "the run budget is spent")
            status, content = _post(_client(found.url, found.timeout_s), url, body, headers, timeout)
        except (httpx.UnsupportedProtocol, httpx.InvalidURL) as exc:
            raise DecisionModelError(NOT_CONFIGURED, "the decision model URL is not usable") from exc
        except SSRFRejected as exc:
            raise DecisionModelError(ADDRESS_REFUSED, exc.reason) from exc
        except httpx.HTTPError as exc:
            failure = DecisionModelError(UNAVAILABLE, type(exc).__name__)
        else:
            if status not in RETRYABLE_STATUS:
                return status, content
            failure = DecisionModelError(UNAVAILABLE, f"the decision model answered {status}")
        finally:
            _slots.release()
        if attempt < len(BACKOFF_SECONDS):
            delay = BACKOFF_SECONDS[attempt]
            if deadline is not None and time.monotonic() + delay >= deadline:
                break
            time.sleep(delay)
    raise failure


def _record(found: Settings, started: float, status: str, answer: Answer | None, error: str | None) -> None:
    try:
        from src.observability.llm_context import current_llm_context
        from src.observability.llm_ledger import record_call
        from src.observability.llm_record import build_record

        record = build_record(
            kind="generation",
            context=current_llm_context(),
            provider=PROVIDER,
            upstream=PROVIDER,
            model_requested=found.model,
            model_response=found.model,
            usage=None,
            latency_ms=int((time.monotonic() - started) * 1000),
            status=status,
            error_type=error,
            error_reason="prompt_too_long" if error == TOO_LONG else None,
        )
        record_call(
            dataclasses.replace(
                record,
                input_tokens=answer.input_tokens if answer else 0,
                output_tokens=answer.output_tokens if answer else 0,
                cost_usd=0.0,
                priced_as={"price_key": "self_hosted"},
            )
        )
    except Exception:
        logger.debug("decision model: could not record the call", exc_info=True)


def ask(state: object, questions: Mapping[str, str], *, deadline: float | None = None) -> Answer:
    found = settings()
    if found is None:
        raise DecisionModelError(NOT_CONFIGURED, "decision_model.url and decision_model.model are not set")
    url = _endpoint(found)
    secret = token()
    if secret is None:
        raise DecisionModelError(NO_TOKEN, "no decision model token is saved")
    names = list(questions)
    body = json.dumps(
        {
            "model": found.model,
            "state": state,
            "questions": {name: {"type": "noul", "instructions": text} for name, text in questions.items()},
        },
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
    started = time.monotonic()
    try:
        status, content = _exchange(found, url, body, headers, deadline)
        if status in (401, 403):
            raise DecisionModelError(REFUSED, f"the decision model answered {status}")
        if status == 422:
            raise DecisionModelError(TOO_LONG, "the decision model refused the text as too long")
        if status != 200:
            raise DecisionModelError(UNAVAILABLE, f"the decision model answered {status}")
        probabilities, input_tokens, output_tokens = _parse(content, names)
    except DecisionModelError as exc:
        _record(found, started, "error", None, exc.code)
        raise
    answer = Answer(probabilities, input_tokens, output_tokens, int((time.monotonic() - started) * 1000))
    _record(found, started, "ok", answer, None)
    return answer


def check() -> dict[str, Any]:
    started = time.monotonic()
    try:
        answer = ask("A person asks the assistant for the weather.", {"check": "Is this text about the weather?"})
    except DecisionModelError as exc:
        return {"ok": False, "error": exc.code, "detail": MESSAGES.get(exc.code, MESSAGES[UNAVAILABLE])}
    return {"ok": True, "probability": answer.probabilities["check"], "ms": int((time.monotonic() - started) * 1000)}
