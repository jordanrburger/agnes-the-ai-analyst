from __future__ import annotations

import logging
import threading
from collections import defaultdict

_TOKEN_KINDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")


class GenerationLedger(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self._lock = threading.Lock()
        self.by_purpose: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self.total_usd = 0.0

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage() != "llm generation":
            return
        purpose = str(getattr(record, "purpose", None) or "unknown")
        with self._lock:
            row = self.by_purpose[purpose]
            row["calls"] += 1
            call_cost = float(getattr(record, "cost_usd", None) or 0.0)
            row["cost_usd"] += call_cost
            self.total_usd += call_cost
            for kind in _TOKEN_KINDS:
                row[kind] += int(getattr(record, kind, None) or 0)

    def snapshot(self) -> dict[str, dict[str, float]]:
        with self._lock:
            return {purpose: dict(row) for purpose, row in self.by_purpose.items()}

    def drain(self) -> dict[str, dict[str, float]]:
        with self._lock:
            snapshot = {purpose: dict(row) for purpose, row in self.by_purpose.items()}
            self.by_purpose.clear()
            return snapshot


def install() -> GenerationLedger:
    handler = GenerationLedger()
    tracing = logging.getLogger("src.observability.llm_tracing")
    tracing.setLevel(logging.INFO)
    tracing.addHandler(handler)
    return handler
