from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.switches import switch_value
from src import disk_guard_config

GIB = 2**30
WAIT_REASON_PREFIX = "waiting_for_disk"
WAIT_KIND_TRANSIENT = "transient"


@dataclass(frozen=True)
class DiskSnapshot:
    total_bytes: int
    free_bytes: int


@dataclass(frozen=True)
class LowDisk:
    free_bytes: int
    floor_bytes: int
    backoff_minutes: tuple[int, ...]
    max_wait_minutes: int

    @property
    def reason(self) -> str:
        return f"{WAIT_REASON_PREFIX}: {self.free_bytes / GIB:.1f} GiB free, floor {self.floor_bytes / GIB:.1f} GiB"


def enabled() -> bool:
    return bool(switch_value("disk_guard"))


def snapshot(path: str | os.PathLike[str]) -> DiskSnapshot | None:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return DiskSnapshot(total_bytes=usage.total, free_bytes=usage.free)


def floor_bytes(total_bytes: int, floor_gib: float, floor_pct: float) -> int:
    return max(int(floor_gib * GIB), int(total_bytes * floor_pct / 100))


def decide(free_bytes: int, floor: int) -> bool:
    return free_bytes >= floor


def next_wait(step: int, backoff_minutes: Iterable[int], max_wait_minutes: int) -> int:
    steps = list(backoff_minutes)
    return min(steps[min(max(step, 0), len(steps) - 1)], max_wait_minutes)


def _watched_paths(data_dir: str | os.PathLike[str], temp_root: str | None) -> list[str | os.PathLike[str]]:
    paths: list[str | os.PathLike[str]] = [data_dir]
    if temp_root:
        try:
            if os.stat(temp_root).st_dev != os.stat(data_dir).st_dev:
                paths.append(temp_root)
        except OSError:
            pass
    return paths


def begin_pass(data_dir: str | os.PathLike[str], temp_root: str | None = None) -> LowDisk | None:
    if not enabled():
        return None
    floor_gib = disk_guard_config.floor_gib()
    floor_pct = disk_guard_config.floor_pct()
    for path in _watched_paths(data_dir, temp_root):
        snap = snapshot(path)
        if snap is None:
            continue
        floor = floor_bytes(snap.total_bytes, floor_gib, floor_pct)
        if not decide(snap.free_bytes, floor):
            return LowDisk(
                free_bytes=snap.free_bytes,
                floor_bytes=floor,
                backoff_minutes=tuple(disk_guard_config.transient_backoff_minutes()),
                max_wait_minutes=disk_guard_config.max_wait_minutes(),
            )
    return None


def is_waiting(state_row: dict[str, Any] | None) -> bool:
    if not state_row or state_row.get("status") != "skipped":
        return False
    return str(state_row.get("error") or "").startswith(WAIT_REASON_PREFIX)


def waiting_keys(state_rows: Iterable[dict[str, Any]]) -> set[str]:
    return {row["table_id"] for row in state_rows if is_waiting(row)}


def wait_pending(state_row: dict[str, Any] | None, now: datetime) -> bool:
    if not state_row or state_row.get("status") != "skipped":
        return False
    until = state_row.get("wait_until")
    if until is None:
        return False
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return until > now


def _previous_wait(state_row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not is_waiting(state_row):
        return None
    raw = state_row.get("wait_state")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    return raw if isinstance(raw, dict) else None


def wait_record(state_row: dict[str, Any] | None, low: LowDisk, now: datetime) -> tuple[str, datetime, dict[str, Any]]:
    previous = _previous_wait(state_row)
    step = int(previous.get("step", -1)) + 1 if previous else 0
    since = str(previous.get("since") or now.isoformat()) if previous else now.isoformat()
    minutes = next_wait(step, low.backoff_minutes, low.max_wait_minutes)
    wait_state = {"step": step, "since": since, "kind": WAIT_KIND_TRANSIENT}
    return low.reason, now + timedelta(minutes=minutes), wait_state
