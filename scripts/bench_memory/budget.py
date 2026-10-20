from __future__ import annotations

import threading
from dataclasses import dataclass, field

from scripts.bench_memory.cost import GenerationLedger

PRIOR_ESTIMATES_USD = {
    "relay": 0.25,
    "conversation": 2.0,
    "capture": 0.5,
    "answer": 0.08,
    "judge": 0.02,
    "diagnose": 0.03,
    "ingest": 0.5,
    "checks": 3.0,
}


class BudgetExceeded(Exception):
    pass


@dataclass
class Budget:
    max_usd: float
    ledger: GenerationLedger
    already_spent_usd: float = 0.0
    instance_spent_usd: float = 0.0
    reserved_usd: float = 0.0
    estimates: dict[str, float] = field(default_factory=lambda: dict(PRIOR_ESTIMATES_USD))
    _settled: dict[str, int] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def spent(self) -> float:
        return self.already_spent_usd + self.ledger.total_usd + self.instance_spent_usd

    def reserve(self, kind: str) -> float:
        with self._lock:
            estimate = self.estimates[kind]
            projected = self.spent() + self.reserved_usd + estimate
            if projected > self.max_usd:
                raise BudgetExceeded(
                    f"stopping before a {kind} call: ${self.spent():.2f} spent, ${self.reserved_usd:.2f} in flight, "
                    f"next about ${estimate:.2f} would pass the ${self.max_usd:.2f} cap (--max-usd)"
                )
            self.reserved_usd += estimate
            return estimate

    def settle(self, kind: str, estimate: float, instance_cost_usd: float | None = None) -> None:
        with self._lock:
            self.reserved_usd = max(0.0, self.reserved_usd - estimate)
            if instance_cost_usd is None:
                return
            self.instance_spent_usd += instance_cost_usd
            count = self._settled[kind] = self._settled.get(kind, 0) + 1
            mean = (self.estimates[kind] * (count - 1) + instance_cost_usd) / count
            self.estimates[kind] = max(mean, PRIOR_ESTIMATES_USD[kind] / 2)


class Unlimited:
    def reserve(self, kind: str) -> float:
        return 0.0

    def settle(self, kind: str, estimate: float, instance_cost_usd: float | None = None) -> None:
        return None

    def spent(self) -> float:
        return 0.0
