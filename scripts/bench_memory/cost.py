from __future__ import annotations

import logging
import threading
from collections import defaultdict
from typing import Any

import httpx

_TOKEN_KINDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")


class GenerationLedger(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self._lock = threading.Lock()
        self.by_purpose: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage() != "llm generation":
            return
        purpose = str(getattr(record, "purpose", None) or "unknown")
        with self._lock:
            row = self.by_purpose[purpose]
            row["calls"] += 1
            row["cost_usd"] += float(getattr(record, "cost_usd", None) or 0.0)
            for kind in _TOKEN_KINDS:
                row[kind] += int(getattr(record, kind, None) or 0)

    def snapshot(self) -> dict[str, dict[str, float]]:
        with self._lock:
            return {purpose: dict(row) for purpose, row in self.by_purpose.items()}


def install() -> GenerationLedger:
    handler = GenerationLedger()
    tracing = logging.getLogger("src.observability.llm_tracing")
    tracing.setLevel(logging.INFO)
    tracing.addHandler(handler)
    return handler


def instance_cost(base_url: str, token: str, *, by: str = "purpose") -> dict[str, Any]:
    response = httpx.get(
        f"{base_url.rstrip('/')}/api/admin/telemetry/llm-cost",
        params={"window": "1d", "by": by},
        headers={"Authorization": f"Bearer {token}"},
        timeout=30.0,
    )
    response.raise_for_status()
    return response.json()


def instance_cost_delta(before: dict[str, Any], after: dict[str, Any]) -> dict[str, float]:
    keys = ("calls", *_TOKEN_KINDS, "cost_usd")
    return {key: round(float(after["totals"][key]) - float(before["totals"][key]), 6) for key in keys}
