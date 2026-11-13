from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

_CACHE_TTL_SECONDS = 30
_CGROUP_V1_UNLIMITED = 1 << 60

_PROC_ROOT = Path("/proc")
_CGROUP_ROOT = Path("/sys/fs/cgroup")

_cache_lock = threading.Lock()
_cache_value: dict[str, Any] | None = None
_cache_at: float = 0.0


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except (OSError, ValueError):
        return None


def _read_int(path: Path) -> int | None:
    text = _read_text(path)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def disk_usage(path: Path) -> dict[str, Any]:
    usage = shutil.disk_usage(path)
    return {
        "path": str(path),
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "free_ratio": (usage.free / usage.total) if usage.total else None,
    }


def _best_effort_disk(path: Path) -> dict[str, Any] | None:
    try:
        return disk_usage(path)
    except OSError:
        return None


def _data_disk() -> tuple[dict[str, Any] | None, int | None, str | None]:
    from src import disk_guard
    from src.db import _get_data_dir

    data_dir = _get_data_dir()
    try:
        reading = disk_guard.reading(data_dir)
    except Exception:
        reading = None
    if reading is None:
        return _best_effort_disk(data_dir), None, None
    usage = {
        "path": str(data_dir),
        "total_bytes": reading.total_bytes,
        "used_bytes": reading.used_bytes,
        "free_bytes": reading.free_bytes,
        "free_ratio": (reading.free_bytes / reading.total_bytes) if reading.total_bytes else None,
    }
    return usage, reading.floor_bytes, reading.status


def _device(path: Path) -> int | None:
    try:
        return os.stat(path).st_dev
    except OSError:
        return None


def collect_disk() -> dict[str, Any]:
    from src.db import _get_data_dir, _get_state_dir

    data_dir = _get_data_dir()
    state_dir = _get_state_dir()
    data, floor_bytes, status = _data_disk()
    state = None
    data_dev, state_dev = _device(data_dir), _device(state_dir)
    if data_dev is not None and state_dev is not None and data_dev != state_dev:
        state = _best_effort_disk(state_dir)
    return {
        "data": data,
        "state": state,
        "floor_bytes": floor_bytes,
        "status": status,
    }


def collect_extracts() -> dict[str, Any]:
    from src.db import _get_data_dir

    root = _get_data_dir() / "extracts"
    sources: list[dict[str, Any]] = []
    incomplete: list[bool] = []
    try:
        with os.scandir(root) as it:
            entries = sorted((e for e in it if e.is_dir(follow_symlinks=False)), key=lambda e: e.name)
    except OSError:
        return {"total_bytes": None, "sources": []}
    for entry in entries:
        size = 0
        files = 0
        for dirpath, _dirs, names in os.walk(entry.path, onerror=lambda _error, _bad=incomplete: _bad.append(True)):
            for name in names:
                if not name.endswith(".parquet"):
                    continue
                try:
                    size += os.stat(os.path.join(dirpath, name)).st_size
                except OSError:
                    incomplete.append(True)
                    continue
                files += 1
        sources.append({"source": entry.name, "bytes": size, "files": files})
    sources.sort(key=lambda s: (-s["bytes"], s["source"]))
    return {"total_bytes": None if incomplete else sum(s["bytes"] for s in sources), "sources": sources}


def _meminfo_bytes(field: str) -> int | None:
    text = _read_text(_PROC_ROOT / "meminfo")
    if text is None:
        return None
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if key != field:
            continue
        parts = rest.split()
        if not parts:
            return None
        try:
            value = int(parts[0])
        except ValueError:
            return None
        return value * 1024 if len(parts) > 1 and parts[1].lower() == "kb" else value
    return None


def _cgroup_memory() -> tuple[int | None, int | None]:
    limit_text = _read_text(_CGROUP_ROOT / "memory.max")
    if limit_text is not None:
        try:
            limit = int(limit_text)
        except ValueError:
            limit = None
        return limit, _read_int(_CGROUP_ROOT / "memory.current")
    v1 = _CGROUP_ROOT / "memory"
    limit = _read_int(v1 / "memory.limit_in_bytes")
    if limit is not None and limit >= _CGROUP_V1_UNLIMITED:
        limit = None
    return limit, _read_int(v1 / "memory.usage_in_bytes")


def collect_memory() -> dict[str, Any]:
    limit, current = _cgroup_memory()
    return {
        "total_bytes": _meminfo_bytes("MemTotal"),
        "available_bytes": _meminfo_bytes("MemAvailable"),
        "limit_bytes": limit,
        "used_bytes": current,
    }


def _cpu_quota_cores() -> float | None:
    text = _read_text(_CGROUP_ROOT / "cpu.max")
    if text is not None:
        parts = text.split()
        if len(parts) == 2 and parts[0] != "max":
            try:
                quota, period = int(parts[0]), int(parts[1])
            except ValueError:
                return None
            return round(quota / period, 2) if period > 0 else None
        return None
    v1 = _CGROUP_ROOT / "cpu"
    quota = _read_int(v1 / "cpu.cfs_quota_us")
    period = _read_int(v1 / "cpu.cfs_period_us")
    if quota is None or period is None or quota <= 0 or period <= 0:
        return None
    return round(quota / period, 2)


def _load_average() -> tuple[float | None, float | None, float | None]:
    try:
        one, five, fifteen = os.getloadavg()
    except (OSError, AttributeError):
        return None, None, None
    return round(one, 2), round(five, 2), round(fifteen, 2)


def collect_cpu() -> dict[str, Any]:
    one, five, fifteen = _load_average()
    return {
        "logical_count": os.cpu_count(),
        "quota_cores": _cpu_quota_cores(),
        "load_1m": one,
        "load_5m": five,
        "load_15m": fifteen,
    }


def collect_resources(*, force: bool = False) -> dict[str, Any]:
    global _cache_value, _cache_at
    with _cache_lock:
        if not force and _cache_value is not None and (time.monotonic() - _cache_at) < _CACHE_TTL_SECONDS:
            return _cache_value
        _cache_value = {
            "disk": collect_disk(),
            "extracts": collect_extracts(),
            "memory": collect_memory(),
            "cpu": collect_cpu(),
        }
        _cache_at = time.monotonic()
        return _cache_value


def invalidate_cache() -> None:
    global _cache_value, _cache_at
    with _cache_lock:
        _cache_value = None
        _cache_at = 0.0
