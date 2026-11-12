from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.switches import switch_value
from connectors.keboola.storage_api import DOWNLOAD_HEADROOM_FACTOR, GUNZIP_HEADROOM_FACTOR
from src import disk_guard_config

GIB = 2**30
WAIT_REASON_PREFIX = "waiting_for_disk"
WAIT_KIND_TRANSIENT = "transient"
ALERTED_AT_KEY = "alerted_at"
ALERT_LISTED_TABLES = 10

KEBOOLA_MATERIALIZE_FACTOR = 3.5
OTHER_MATERIALIZE_FACTOR = DOWNLOAD_HEADROOM_FACTOR

PATH_EXTENSION = "extension"
PATH_STORAGE_EXPORT = "storage_export"
PATH_LEGACY_DOWNLOAD = "legacy_download"
PATH_MATERIALIZE = "materialize"

_LOCAL_PATH_FACTORS = {
    PATH_EXTENSION: DOWNLOAD_HEADROOM_FACTOR,
    PATH_STORAGE_EXPORT: DOWNLOAD_HEADROOM_FACTOR,
    PATH_LEGACY_DOWNLOAD: GUNZIP_HEADROOM_FACTOR,
}
_CONCURRENT_PATHS = frozenset({PATH_LEGACY_DOWNLOAD})


@dataclass(frozen=True)
class DiskSnapshot:
    total_bytes: int
    free_bytes: int
    used_bytes: int = 0


@dataclass(frozen=True)
class DiskReading:
    total_bytes: int
    used_bytes: int
    free_bytes: int
    floor_bytes: int

    @property
    def status(self) -> str:
        return grade(self.free_bytes, self.floor_bytes)


@dataclass(frozen=True)
class LowDisk:
    free_bytes: int
    floor_bytes: int
    backoff_minutes: tuple[int, ...]
    max_wait_minutes: int
    need_bytes: int = 0
    available_bytes: int = 0

    @property
    def reason(self) -> str:
        if self.need_bytes > 0:
            return (
                f"{WAIT_REASON_PREFIX}: needs {gib_str(self.need_bytes)}, "
                f"{gib_str(self.available_bytes)} free above the floor"
            )
        return f"{WAIT_REASON_PREFIX}: {gib_str(self.free_bytes)} free, floor {gib_str(self.floor_bytes)}"


def gib_str(value: int) -> str:
    return f"{value / GIB:.1f} GiB"


@dataclass(frozen=True)
class DiskNeed:
    output_bytes: int = 0
    scratch_bytes: int = 0
    concurrent: bool = False

    @property
    def total_bytes(self) -> int:
        return self.output_bytes + self.scratch_bytes


NO_NEED = DiskNeed()


@dataclass
class DiskBudget:
    free_bytes: int
    floor_bytes: int
    backoff_minutes: tuple[int, ...]
    max_wait_minutes: int
    admitted_output_bytes: int = 0
    serial_scratch_bytes: int = 0
    concurrent_scratch_bytes: int = 0

    @property
    def headroom_bytes(self) -> int:
        return self.free_bytes - self.floor_bytes

    @property
    def committed_bytes(self) -> int:
        return self.admitted_output_bytes + self.serial_scratch_bytes + self.concurrent_scratch_bytes

    def _low(self, need_bytes: int = 0) -> LowDisk:
        return LowDisk(
            free_bytes=self.free_bytes,
            floor_bytes=self.floor_bytes,
            backoff_minutes=self.backoff_minutes,
            max_wait_minutes=self.max_wait_minutes,
            need_bytes=need_bytes,
            available_bytes=max(self.headroom_bytes - self.committed_bytes, 0),
        )

    def admit(self, need: DiskNeed = NO_NEED) -> LowDisk | None:
        if not decide(self.free_bytes, self.floor_bytes):
            return self._low()
        output = self.admitted_output_bytes + need.output_bytes
        serial = self.serial_scratch_bytes
        concurrent = self.concurrent_scratch_bytes
        if need.concurrent:
            concurrent += need.scratch_bytes
        else:
            serial = max(serial, need.scratch_bytes)
        if output + serial + concurrent > self.headroom_bytes:
            return self._low(need.total_bytes)
        self.admitted_output_bytes, self.serial_scratch_bytes, self.concurrent_scratch_bytes = (
            output,
            serial,
            concurrent,
        )
        return None


def enabled() -> bool:
    return bool(switch_value("disk_guard"))


def snapshot(path: str | os.PathLike[str]) -> DiskSnapshot | None:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return DiskSnapshot(total_bytes=usage.total, free_bytes=usage.free, used_bytes=usage.used)


def floor_bytes(total_bytes: int, floor_gib: float, floor_pct: float) -> int:
    return max(int(floor_gib * GIB), int(total_bytes * floor_pct / 100))


def decide(free_bytes: int, floor: int) -> bool:
    return free_bytes >= floor


def grade(free_bytes: int, floor: int) -> str:
    if free_bytes < floor:
        return "error"
    if free_bytes < 2 * floor:
        return "warning"
    return "ok"


def reading(path: str | os.PathLike[str]) -> DiskReading | None:
    snap = snapshot(path)
    if snap is None:
        return None
    floor = floor_bytes(snap.total_bytes, disk_guard_config.floor_gib(), disk_guard_config.floor_pct())
    return DiskReading(
        total_bytes=snap.total_bytes,
        used_bytes=snap.used_bytes,
        free_bytes=snap.free_bytes,
        floor_bytes=floor,
    )


def estimate_need_bytes(
    source_type: str | None,
    path: str | None,
    *,
    storage_size_bytes: int | None = None,
    last_size_bytes: int | None = None,
) -> DiskNeed:
    if path == PATH_MATERIALIZE:
        factor = KEBOOLA_MATERIALIZE_FACTOR if (source_type or "keboola") == "keboola" else OTHER_MATERIALIZE_FACTOR
        basis = last_size_bytes
    elif path in _LOCAL_PATH_FACTORS:
        factor = _LOCAL_PATH_FACTORS[path]
        basis = storage_size_bytes or last_size_bytes
    else:
        return NO_NEED
    if not basis or basis <= 0:
        return NO_NEED
    return DiskNeed(
        output_bytes=basis,
        scratch_bytes=int(basis * (factor - 1)),
        concurrent=path in _CONCURRENT_PATHS,
    )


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


def begin_budget(data_dir: str | os.PathLike[str], temp_root: str | None = None) -> DiskBudget | None:
    if not enabled():
        return None
    tightest: DiskBudget | None = None
    for path in _watched_paths(data_dir, temp_root):
        current = reading(path)
        if current is None:
            continue
        budget = DiskBudget(
            free_bytes=current.free_bytes,
            floor_bytes=current.floor_bytes,
            backoff_minutes=tuple(disk_guard_config.transient_backoff_minutes()),
            max_wait_minutes=disk_guard_config.max_wait_minutes(),
        )
        if tightest is None or budget.headroom_bytes < tightest.headroom_bytes:
            tightest = budget
    return tightest


def begin_pass(data_dir: str | os.PathLike[str], temp_root: str | None = None) -> LowDisk | None:
    budget = begin_budget(data_dir, temp_root)
    return budget.admit() if budget is not None else None


def is_waiting(state_row: dict[str, Any] | None) -> bool:
    if not state_row or state_row.get("status") != "skipped":
        return False
    return str(state_row.get("error") or "").startswith(WAIT_REASON_PREFIX)


def waiting_keys(state_rows: Iterable[dict[str, Any]]) -> set[str]:
    return {row["table_id"] for row in state_rows if is_waiting(row)}


def waiting_count(state_rows: Iterable[dict[str, Any]]) -> int:
    if not enabled():
        return 0
    return len(waiting_keys(state_rows))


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
    if previous and previous.get(ALERTED_AT_KEY):
        wait_state[ALERTED_AT_KEY] = previous[ALERTED_AT_KEY]
    return low.reason, now + timedelta(minutes=minutes), wait_state


def waiting_rows(state_rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in state_rows if is_waiting(row)]


def _aware(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def alerted_at(state_row: dict[str, Any]) -> datetime | None:
    previous = _previous_wait(state_row)
    return _aware(previous.get(ALERTED_AT_KEY)) if previous else None


def last_alert(rows: Iterable[dict[str, Any]], process_last: datetime | None = None) -> datetime | None:
    stamps = [stamp for stamp in (alerted_at(row) for row in rows) if stamp is not None]
    if process_last is not None:
        stamps.append(process_last)
    return max(stamps) if stamps else None


def alert_due(
    rows: list[dict[str, Any]], now: datetime, reminder_hours: int, process_last: datetime | None = None
) -> bool:
    if not rows:
        return False
    last = last_alert(rows, process_last)
    return last is None or now - last >= timedelta(hours=reminder_hours)


def with_alert(state_row: dict[str, Any], stamp: datetime) -> dict[str, Any]:
    wait_state = dict(_previous_wait(state_row) or {})
    wait_state[ALERTED_AT_KEY] = stamp.isoformat()
    return wait_state


def alert_text(rows: list[dict[str, Any]], *, reminder: bool) -> tuple[str, str]:
    names = sorted(str(row["table_id"]) for row in rows)
    detail = str(sorted(rows, key=lambda row: row["table_id"])[0].get("error") or "")
    detail = detail.removeprefix(WAIT_REASON_PREFIX).lstrip(": ")
    noun = "table waits" if len(names) == 1 else "tables wait"
    title = f"{len(names)} {noun} for disk" + (f": {detail}" if detail else "")
    listed = ", ".join(names[:ALERT_LISTED_TABLES])
    if len(names) > ALERT_LISTED_TABLES:
        listed += f" and {len(names) - ALERT_LISTED_TABLES} more"
    body = f"Waiting: {listed}. They retry by themselves and sync once there is space."
    return (f"Reminder: {title}" if reminder else title), body
