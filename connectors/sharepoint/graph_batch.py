from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from connectors.sharepoint.access.http import MAX_ATTEMPTS, MAX_SINGLE_WAIT_S, AccessHttp
from connectors.sharepoint.graph_client import GRAPH_BASE, SharePointGraphError, graph_path_from_link

BATCH_SIZE = 20
_RETRY_STATUS = frozenset({429, 503, 500, 502, 504})


@dataclass
class BatchStats:
    sub_requests: int = 0
    sub_throttled: int = 0
    envelopes: int = 0
    gave_up: int = 0


@dataclass(frozen=True)
class SubResult:
    status: int
    body: dict[str, Any] = field(default_factory=dict)


def _sub_retry_after(headers: dict[str, Any] | None) -> float:
    for key, value in (headers or {}).items():
        if key.lower() == "retry-after":
            try:
                return max(0.0, min(float(value), MAX_SINGLE_WAIT_S))
            except (TypeError, ValueError):
                return 5.0
    return 5.0


async def _follow_next_links(http: AccessHttp, body: dict[str, Any]) -> dict[str, Any]:
    values = list(body.get("value") or [])
    next_link = body.get("@odata.nextLink")
    while next_link:
        path = graph_path_from_link(next_link)
        if path is None:
            raise SharePointGraphError("refusing a nextLink outside Graph", status_code=None)
        page = await http.get_json(f"{GRAPH_BASE}{path}")
        values.extend(page.get("value") or [])
        next_link = page.get("@odata.nextLink")
    return {**body, "value": values}


async def batch_get(
    http: AccessHttp,
    paths: Sequence[str],
    *,
    units_per_request: int,
    stats: BatchStats | None = None,
) -> dict[str, SubResult]:
    stats = stats if stats is not None else BatchStats()
    results: dict[str, SubResult] = {}
    attempts: dict[str, int] = {p: 0 for p in paths}
    pending = list(dict.fromkeys(paths))
    while pending:
        chunk, pending = pending[:BATCH_SIZE], pending[BATCH_SIZE:]
        await http.charge(units_per_request * len(chunk))
        envelope = {"requests": [{"id": str(i), "method": "GET", "url": p} for i, p in enumerate(chunk)]}
        resp = await http.request("POST", f"{GRAPH_BASE}/$batch", json=envelope)
        stats.envelopes += 1
        if resp.status_code != 200:
            raise SharePointGraphError(f"$batch failed: HTTP {resp.status_code}", status_code=resp.status_code)
        wait = 0.0
        retry: list[str] = []
        for sub in resp.json().get("responses") or []:
            path = chunk[int(sub["id"])]
            status = int(sub.get("status") or 0)
            stats.sub_requests += 1
            attempts[path] += 1
            if status in _RETRY_STATUS and attempts[path] < MAX_ATTEMPTS:
                if status in (429, 503):
                    stats.sub_throttled += 1
                    wait = max(wait, _sub_retry_after(sub.get("headers")))
                retry.append(path)
                continue
            body = sub.get("body") or {}
            if status == 200 and body.get("@odata.nextLink"):
                body = await _follow_next_links(http, body)
            if status != 200 and status in _RETRY_STATUS:
                stats.gave_up += 1
            results[path] = SubResult(status, body if isinstance(body, dict) else {})
        for path in chunk:
            if path in results or path in retry:
                continue
            attempts[path] += 1
            if attempts[path] >= MAX_ATTEMPTS:
                stats.gave_up += 1
                results[path] = SubResult(0)
            else:
                retry.append(path)
        if retry:
            if wait:
                http.report_throttle(wait)
                await http.pause(wait)
            pending = retry + pending
    return results
