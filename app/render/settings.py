from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MIN_TIMEOUT_S = 10
MAX_TIMEOUT_S = 110
MAX_WAIT_MS = 30_000
DEFAULT_WAIT_MS = 15_000
MAX_VIEWPORTS = 3
GRANT_SLACK_S = 30
RUNNER_SLACK_S = 30


@dataclass(frozen=True)
class RenderSettings:
    max_concurrent: int
    max_queued: int
    max_per_caller: int
    timeout_seconds: int
    retention_minutes: int
    base_image: str

    @property
    def queue_limit_seconds(self) -> int:
        return max(120, 2 * self.timeout_seconds)


def _int(value: Any, default: int, low: int, high: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def settings() -> RenderSettings:
    from app.instance_config import get_value

    raw = get_value("render", default=None)
    section = raw if isinstance(raw, dict) else {}
    return RenderSettings(
        max_concurrent=_int(section.get("max_concurrent"), 2, 1, 16),
        max_queued=_int(section.get("max_queued"), 10, 0, 200),
        max_per_caller=_int(section.get("max_per_caller"), 2, 1, 20),
        timeout_seconds=_int(section.get("timeout_seconds"), 60, MIN_TIMEOUT_S, MAX_TIMEOUT_S),
        retention_minutes=_int(section.get("retention_minutes"), 60, 5, 7 * 24 * 60),
        base_image=str(section.get("base_image") or "").strip(),
    )


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_content_and_design_separation"))
