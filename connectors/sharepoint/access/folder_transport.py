from __future__ import annotations

from contextvars import ContextVar
from typing import Any

import httpx

from connectors.sharepoint import crawler
from connectors.sharepoint.access.rate_limit import ResourceUnitLimiter, ru_cost


class FolderGraphTransport(crawler.GraphTransport):
    def __init__(self, auth: crawler.GraphAuth, stats: crawler.CrawlStats, settings: Any) -> None:
        super().__init__(auth, stats)
        self._limiter = ResourceUnitLimiter(settings.tenant_id, settings.client_id, share=0.8)
        self._units: ContextVar[int] = ContextVar("folder_graph_units", default=1)

    async def get_json(self, url: str) -> dict[str, Any]:
        token = self._units.set(ru_cost("GET", url))
        try:
            return await super().get_json(url)
        finally:
            self._units.reset(token)

    async def _authorized(self) -> tuple[dict[str, str], str]:
        await self._limiter.acquire(self._units.get())
        return await super()._authorized()

    def _classify(self, resp: httpx.Response, attempt: int, throttle_wait: float, refreshed: bool) -> tuple[str, float]:
        action, wait = super()._classify(resp, attempt, throttle_wait, refreshed)
        if resp.status_code in (429, 503):
            self._limiter.on_throttle(self._retry_after(resp, attempt))
        return action, wait
