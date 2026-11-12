"""HTTP client for the Claude Enterprise Analytics API.

Rate limit is 60 requests per minute for the whole organization, so every call is spaced and a
429 backs off by the server's ``Retry-After``.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import httpx

logger = logging.getLogger(__name__)

ANTHROPIC_VERSION = "2026-10-21"
USAGE_BETA = "analytics-usage-cost-2026-08-24"
MAX_RANGE_DAYS = 31
PAGE_SIZE = 1000
MIN_REQUEST_INTERVAL_S = 1.1
MAX_ATTEMPTS = 5
REQUEST_TIMEOUT_S = 60.0

_PACE_LOCK = threading.Lock()
_last_request_at = 0.0


class AnalyticsApiError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"Claude Analytics API HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class CursorExpiredError(AnalyticsApiError):
    pass


def _pace() -> None:
    global _last_request_at
    with _PACE_LOCK:
        wait = MIN_REQUEST_INTERVAL_S - (time.monotonic() - _last_request_at)
        if wait > 0:
            time.sleep(wait)
        _last_request_at = time.monotonic()


def _iso(d: date) -> str:
    return datetime(d.year, d.month, d.day, tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def windows(start: date, end: date, width_days: int = MAX_RANGE_DAYS) -> Iterator[tuple[date, date]]:
    """Consecutive ``[from, to)`` windows covering ``[start, end)``, each at most ``width_days`` long."""
    cursor = start
    while cursor < end:
        nxt = min(cursor + timedelta(days=width_days), end)
        yield cursor, nxt
        cursor = nxt


class AnalyticsClient:
    def __init__(self, api_key: str, base_url: str, *, http: httpx.Client | None = None):
        self._base = base_url.rstrip("/") + "/v1/organizations/analytics"
        self._headers = {"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION}
        self._http = http or httpx.Client(timeout=REQUEST_TIMEOUT_S)

    def close(self) -> None:
        self._http.close()

    def _get(self, path: str, params: list[tuple[str, str]], extra_headers: dict[str, str] | None = None) -> dict:
        headers = {**self._headers, **(extra_headers or {})}
        for attempt in range(1, MAX_ATTEMPTS + 1):
            _pace()
            try:
                resp = self._http.get(f"{self._base}/{path}", params=params, headers=headers)
            except httpx.TransportError as exc:
                if attempt == MAX_ATTEMPTS:
                    raise AnalyticsApiError(0, f"transport error: {type(exc).__name__}") from exc
                time.sleep(2**attempt)
                continue
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 410:
                raise CursorExpiredError(410, "pagination cursor expired")
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < MAX_ATTEMPTS:
                retry_after = resp.headers.get("retry-after")
                delay = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else 2**attempt
                logger.warning("analytics api %s on %s, retrying in %.0fs", resp.status_code, path, delay)
                time.sleep(min(delay, 60.0))
                continue
            raise AnalyticsApiError(resp.status_code, resp.text[:300])
        raise AnalyticsApiError(0, "retries exhausted")

    def _paginate(self, path: str, params: list[tuple[str, str]], headers: dict[str, str] | None) -> Iterator[dict]:
        page: str | None = None
        while True:
            page_params = params + ([("page", page)] if page else [])
            body = self._get(path, page_params, headers)
            yield from body.get("data") or []
            page = body.get("next_page")
            if not page or body.get("has_more") is False:
                return

    def probe(self) -> None:
        """One minimal usage request; raises ``AnalyticsApiError`` when the key is refused."""
        today = datetime.now(UTC).date()
        params = [
            ("starting_at", _iso(today - timedelta(days=2))),
            ("ending_at", _iso(today - timedelta(days=1))),
            ("limit", "1"),
        ]
        self._get("usage", params, {"anthropic-beta": USAGE_BETA})

    def usage_rows(self, start: date, end: date) -> list[dict]:
        """Daily token usage per actor, product and model for ``[start, end)``."""
        rows: list[dict] = []
        for win_start, win_end in windows(start, end):
            params = [
                ("starting_at", _iso(win_start)),
                ("ending_at", _iso(win_end)),
                ("time_bucket_width", "1d"),
                ("limit", str(PAGE_SIZE)),
                ("group_by[]", "actor"),
                ("group_by[]", "product"),
                ("group_by[]", "model"),
            ]
            for attempt in (1, 2):
                try:
                    rows.extend(self._paginate("usage", params, {"anthropic-beta": USAGE_BETA}))
                    break
                except CursorExpiredError:
                    if attempt == 2:
                        raise
                    logger.info("analytics usage cursor expired, restarting window %s", win_start)
        return rows

    def user_activity_for_day(self, day: date) -> list[dict]:
        """Per-user engagement metrics for one UTC day."""
        params = [("date", day.isoformat()), ("limit", str(PAGE_SIZE))]
        return list(self._paginate("users", params, None))
