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
    browser_memory_mb: int
    browser_cpus: float
    browser_pids: int
    browser_tmp_mb: int
    capture_reserve_seconds: int = 10
    trace_max_elements: int = 500
    trace_max_bytes: int = 262144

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


def _float(value: Any, default: float, low: float, high: float) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def settings() -> RenderSettings:
    from app.instance_config import get_value

    raw = get_value("render", default=None)
    section = raw if isinstance(raw, dict) else {}
    return RenderSettings(
        max_concurrent=_int(section.get("max_concurrent"), 2, 1, 16),
        max_queued=_int(section.get("max_queued"), 10, 1, 200),
        max_per_caller=_int(section.get("max_per_caller"), 2, 1, 20),
        timeout_seconds=_int(section.get("timeout_seconds"), 60, MIN_TIMEOUT_S, MAX_TIMEOUT_S),
        retention_minutes=_int(section.get("retention_minutes"), 60, 5, 7 * 24 * 60),
        browser_memory_mb=_int(section.get("browser_memory_mb"), 1024, 256, 8192),
        browser_cpus=_float(section.get("browser_cpus"), 1.0, 0.25, 8.0),
        browser_pids=_int(section.get("browser_pids"), 512, 64, 4096),
        browser_tmp_mb=_int(section.get("browser_tmp_mb"), 256, 64, 4096),
        capture_reserve_seconds=_int(section.get("capture_reserve_seconds"), 10, 3, 30),
        trace_max_elements=_int(section.get("trace_max_elements"), 500, 1, 2000),
        trace_max_bytes=_int(section.get("trace_max_bytes"), 262144, 16384, 1048576),
    )


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_content_and_design_separation"))


@dataclass(frozen=True)
class PreviewSettings:
    enabled: bool
    timeout_seconds: int
    recycle_after_renders: int
    recycle_after_minutes: int
    backfill_per_hour: int


def preview_settings() -> PreviewSettings:
    from app.instance_config import get_value

    raw = get_value("render", default=None)
    section = raw if isinstance(raw, dict) else {}
    nested = section.get("previews")
    previews = nested if isinstance(nested, dict) else {}
    flag = previews.get("enabled")
    return PreviewSettings(
        enabled=flag if isinstance(flag, bool) else True,
        timeout_seconds=_int(previews.get("timeout_seconds"), 45, MIN_TIMEOUT_S, MAX_TIMEOUT_S),
        recycle_after_renders=_int(previews.get("recycle_after_renders"), 200, 1, 10_000),
        recycle_after_minutes=_int(previews.get("recycle_after_minutes"), 60, 1, 24 * 60),
        backfill_per_hour=_int(previews.get("backfill_per_hour"), 120, 0, 3600),
    )


def previews_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_static_previews")) and preview_settings().enabled
