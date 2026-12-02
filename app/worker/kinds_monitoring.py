from __future__ import annotations

from typing import Any


def run_monitoring(payload: dict, claim: Any) -> dict:
    from src.monitoring.runtime import run_evaluation

    return run_evaluation(payload, claim)
