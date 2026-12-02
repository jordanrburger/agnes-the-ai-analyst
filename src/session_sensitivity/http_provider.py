from __future__ import annotations

import gzip
import json
import logging
import time
from collections.abc import Callable

import httpx

from src.orchestrator_security import is_llm_base_url_host_allowed
from src.session_sensitivity.contract import (
    ChunkRecord,
    Rating,
    RatingPlan,
    build_request,
    error_rating,
    failed_plan,
    one_call,
    run_plan,
    validate_response,
)
from src.session_sensitivity.events import SessionEvent

logger = logging.getLogger(__name__)

BACKOFF_SECONDS = (1, 2, 4, 8, 16)
MAX_RETRY_AFTER_SECONDS = 60
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
PROVIDER_TOKEN_SECRET = "session_analysis/sensitivity/provider_token"


def vault_token() -> str | None:
    try:
        from src.repositories import system_secrets_repo

        return (system_secrets_repo().get(PROVIDER_TOKEN_SECRET) or "").strip() or None
    except Exception:
        logger.warning("could not read the sensitivity provider token from the vault", exc_info=False)
        return None


class _TooLarge(Exception):
    pass


class _TooLate(Exception):
    pass


def _delay(attempt: int, headers: httpx.Headers | None) -> float:
    delay = float(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
    if headers is not None:
        header = headers.get("retry-after", "").strip()
        if header.isdigit():
            delay = float(min(int(header), MAX_RETRY_AFTER_SECONDS))
    return delay


def _read_capped(response: httpx.Response, until: float) -> bytes:
    declared = response.headers.get("content-length", "").strip()
    if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
        raise _TooLarge
    body = bytearray()
    for chunk in response.iter_bytes():
        if time.monotonic() >= until:
            raise _TooLate
        body.extend(chunk)
        if len(body) > MAX_RESPONSE_BYTES:
            raise _TooLarge
    return bytes(body)


class HttpProvider:
    name = "http"

    def __init__(
        self,
        url: str,
        token: Callable[[], str | None],
        timeout_s: float,
        retries: int,
        client: httpx.Client | None = None,
        deadline: float | None = None,
        compress: bool = False,
    ) -> None:
        self._url = url
        self._compress = compress
        self._token = token
        self._timeout_s = timeout_s
        self._retries = max(0, retries)
        self._client = client
        self._deadline = deadline

    def _remaining(self) -> float | None:
        return None if self._deadline is None else self._deadline - time.monotonic()

    def _open_client(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        from src.net.ssrf_safe_client import build_client

        return build_client(timeout=self._timeout_s, private_networks="allow", follow_redirects=False), True

    def rate(
        self,
        *,
        content_id: str,
        source: str,
        events: list[SessionEvent],
        raw_lines: list[str],
        previous: list[ChunkRecord],
        origin: str | None = None,
    ) -> Rating:
        return run_plan(
            self.plan(
                content_id=content_id,
                source=source,
                events=events,
                raw_lines=raw_lines,
                previous=previous,
                origin=origin,
            )
        )

    def plan(
        self,
        *,
        content_id: str,
        source: str,
        events: list[SessionEvent],
        raw_lines: list[str],
        previous: list[ChunkRecord],
        origin: str | None = None,
    ) -> RatingPlan:
        try:
            return self._plan(content_id, source, events, raw_lines, previous, origin)
        except Exception:
            logger.warning("the sensitivity HTTP provider failed unexpectedly", exc_info=False)
            return failed_plan("provider call failed")

    def _plan(
        self,
        content_id: str,
        source: str,
        events: list[SessionEvent],
        raw_lines: list[str],
        previous: list[ChunkRecord],
        origin: str | None = None,
    ) -> RatingPlan:
        if not events:
            return failed_plan("no events to rate")
        if not self._url or not is_llm_base_url_host_allowed(self._url):
            return failed_plan("provider host is not on the egress allowlist")
        token = (self._token() or "").strip()
        if not token:
            return failed_plan("no provider token saved")
        body = build_request(
            content_id=content_id, source=source, events=events, raw_lines=raw_lines, previous=previous, origin=origin
        )
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        return one_call(lambda: self._call(body, headers, events))

    def _encode(self, body: dict, headers: dict) -> bytes:
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if not self._compress:
            return data
        headers["Content-Encoding"] = "gzip"
        return gzip.compress(data, compresslevel=6)

    def _call(self, body: dict, headers: dict, events: list[SessionEvent]) -> Rating:
        try:
            client, owned = self._open_client()
            try:
                return self._post(client, self._encode(body, headers), headers, events)
            finally:
                if owned:
                    client.close()
        except Exception:
            logger.warning("the sensitivity HTTP provider failed unexpectedly", exc_info=False)
            return error_rating("provider call failed")

    def _send(
        self, client: httpx.Client, body: bytes, headers: dict, timeout: float
    ) -> tuple[int, httpx.Headers, bytes]:
        until = time.monotonic() + timeout
        with client.stream("POST", self._url, content=body, headers=headers, timeout=timeout) as response:
            if time.monotonic() >= until:
                raise _TooLate
            content = _read_capped(response, until) if response.status_code == 200 else b""
            return response.status_code, response.headers, content

    def _post(self, client: httpx.Client, body: bytes, headers: dict, events: list[SessionEvent]) -> Rating:
        failure = "provider call failed"
        for attempt in range(self._retries + 1):
            remaining = self._remaining()
            if remaining is not None and remaining <= 0:
                return error_rating("run budget spent")
            timeout = self._timeout_s if remaining is None else min(self._timeout_s, remaining)
            answered: httpx.Headers | None = None
            try:
                status, answered, content = self._send(client, body, headers, timeout)
            except (httpx.UnsupportedProtocol, httpx.InvalidURL):
                return error_rating("provider URL is not usable")
            except _TooLarge:
                return error_rating("provider answer is too large")
            except _TooLate:
                failure = "provider answer took longer than allowed"
            except httpx.HTTPError:
                failure = "provider unreachable"
            except Exception:
                return error_rating("provider call refused")
            if answered is not None:
                if status in RETRYABLE_STATUS:
                    failure = f"provider answered {status}"
                elif status != 200:
                    return error_rating(f"provider answered {status}")
                else:
                    try:
                        payload = json.loads(content)
                    except ValueError:
                        return error_rating("provider answer is not JSON")
                    return validate_response(payload, events)
            if attempt < self._retries:
                delay = _delay(attempt, answered)
                remaining = self._remaining()
                if remaining is not None and delay >= remaining:
                    return error_rating("run budget spent")
                time.sleep(delay)
        return error_rating(failure)
