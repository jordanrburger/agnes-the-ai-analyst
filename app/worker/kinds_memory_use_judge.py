from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def run_memory_use_judge(payload: dict) -> dict[str, Any]:
    from app.instance_config import get_memory_config
    from app.switches import switch_value
    from src.corporate_memory import use_judge

    if not switch_value("memory_use_judge") or get_memory_config() is None:
        raise RuntimeError("memory-use-judge needs corporate_memory_v2 and the memory_use_judge switch on")
    return use_judge.run(int(payload["days"]), datetime.now(UTC), float(payload["max_usd"]))
