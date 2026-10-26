from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from app.coordination import coordination
from src.sharepoint_access.settings import access_settings

STATE_TTL_S = 900
WINDOW_TTL_S = 120
HALVED_FOR_S = 60.0
RECOVERY_S = 600.0
HALVED_FACTOR = 0.5


def ru_cost(method: str, url: str) -> int:
    path = urlsplit(url).path
    if method.upper() == "POST" and path.endswith("/$batch"):
        return 0
    if path.endswith("/permissions"):
        return 5
    if "/delta" in path or "/children" in path:
        return 2
    return 1


class ResourceUnitLimiter:
    def __init__(
        self,
        tenant_id: str,
        client_id: str,
        *,
        rate: Callable[[], int] | None = None,
        share: float = 1.0,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._scope = f"{tenant_id}:{client_id}"
        self._rate = rate or (lambda: access_settings().rate_limit_ru_per_minute)
        self._share = share
        self._clock = clock
        self._sleep = sleep

    def _read_float(self, key: str) -> float | None:
        raw = coordination().kv_get(key)
        if raw is None:
            return None
        try:
            return float(raw)
        except ValueError:
            return None

    def _budget(self) -> int:
        last = self._read_float(f"sp-ru-throttled:{self._scope}")
        factor = 1.0
        if last is not None:
            since = self._clock() - last
            if since < HALVED_FOR_S:
                factor = HALVED_FACTOR
            elif since < HALVED_FOR_S + RECOVERY_S:
                factor = HALVED_FACTOR + (1.0 - HALVED_FACTOR) * (since - HALVED_FOR_S) / RECOVERY_S
        return max(1, int(self._rate() * factor * self._share))

    async def _wait_out_pause(self) -> None:
        while True:
            until = self._read_float(f"sp-ru-pause:{self._scope}")
            now = self._clock()
            if until is None or until <= now:
                return
            await self._sleep(until - now)

    async def acquire(self, units: int) -> None:
        if units <= 0:
            return
        await self._wait_out_pause()
        while True:
            now = self._clock()
            minute = int(now // 60)
            key = f"sp-ru:{self._scope}:{minute}"
            used = coordination().incr(key, amount=units, ttl_s=WINDOW_TTL_S)
            if used <= self._budget() or used == units:
                return
            coordination().incr(key, amount=-units, ttl_s=WINDOW_TTL_S)
            await self._sleep((minute + 1) * 60 - now)

    def on_throttle(self, retry_after_s: float) -> None:
        now = self._clock()
        backend = coordination()
        backend.kv_set(f"sp-ru-pause:{self._scope}", str(now + retry_after_s), ttl_s=STATE_TTL_S)
        backend.kv_set(f"sp-ru-throttled:{self._scope}", str(now), ttl_s=STATE_TTL_S)
