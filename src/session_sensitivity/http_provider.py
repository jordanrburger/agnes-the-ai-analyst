from __future__ import annotations

import logging
import time
from collections.abc import Callable

import httpx

from src.orchestrator_security import is_llm_base_url_host_allowed
from src.session_sensitivity.contract import ChunkRecord, Rating, build_request, error_rating, validate_response
from src.session_sensitivity.events import SessionEvent

logger = logging.getLogger(__name__)

BACKOFF_SECONDS = (1, 2, 4, 8, 16)
MAX_RETRY_AFTER_SECONDS = 60
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
PROVIDER_TOKEN_SECRET = "session_analysis/sensitivity/provider_token"


def vault_token() -> str | None:
    try:
        from src.repositories import system_secrets_repo

        return (system_secrets_repo().get(PROVIDER_TOKEN_SECRET) or "").strip() or None
    except Exception:
        logger.warning("could not read the sensitivity provider token from the vault", exc_info=False)
        return None


def _delay(attempt: int, response: httpx.Response | None) -> float:
    delay = float(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
    if response is not None:
        header = response.headers.get("retry-after", "").strip()
        if header.isdigit():
            delay = float(min(int(header), MAX_RETRY_AFTER_SECONDS))
    return delay


class HttpProvider:
    name = "http"

    def __init__(
        self,
        url: str,
        token: Callable[[], str | None],
        timeout_s: float,
        retries: int,
        client: httpx.Client | None = None,
    ) -> None:
        self._url = url
        self._token = token
        self._timeout_s = timeout_s
        self._retries = max(0, retries)
        self._client = client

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
    ) -> Rating:
        try:
            return self._rate(content_id, source, events, raw_lines, previous)
        except Exception:
            logger.warning("the sensitivity HTTP provider failed unexpectedly", exc_info=False)
            return error_rating("provider call failed")

    def _rate(
        self,
        content_id: str,
        source: str,
        events: list[SessionEvent],
        raw_lines: list[str],
        previous: list[ChunkRecord],
    ) -> Rating:
        if not events:
            return error_rating("no events to rate")
        if not self._url or not is_llm_base_url_host_allowed(self._url):
            return error_rating("provider host is not on the egress allowlist")
        token = (self._token() or "").strip()
        if not token:
            return error_rating("no provider token saved")
        body = build_request(
            content_id=content_id, source=source, events=events, raw_lines=raw_lines, previous=previous
        )
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        client, owned = self._open_client()
        try:
            return self._post(client, body, headers, events)
        finally:
            if owned:
                client.close()

    def _post(self, client: httpx.Client, body: dict, headers: dict, events: list[SessionEvent]) -> Rating:
        failure = "provider call failed"
        for attempt in range(self._retries + 1):
            response: httpx.Response | None = None
            try:
                response = client.post(self._url, json=body, headers=headers, timeout=self._timeout_s)
            except (httpx.UnsupportedProtocol, httpx.InvalidURL):
                return error_rating("provider URL is not usable")
            except httpx.HTTPError:
                failure = "provider unreachable"
            except Exception:
                return error_rating("provider call refused")
            if response is not None:
                if response.status_code in RETRYABLE_STATUS:
                    failure = f"provider answered {response.status_code}"
                elif response.status_code != 200:
                    return error_rating(f"provider answered {response.status_code}")
                else:
                    try:
                        payload = response.json()
                    except ValueError:
                        return error_rating("provider answer is not JSON")
                    return validate_response(payload, events)
            if attempt < self._retries:
                time.sleep(_delay(attempt, response))
        return error_rating(failure)
