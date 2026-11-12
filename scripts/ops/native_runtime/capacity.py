from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import sys
from pathlib import Path


def timestamp(value):
    result = dt.datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Lifecycle timestamps must carry a timezone")
    return result


def summarize_intervals(intervals):
    events = collections.defaultdict(list)
    for chat, start, end in intervals:
        if end <= start:
            continue
        events[start].append((chat, 1))
        events[end].append((chat, -1))
    active = collections.Counter()
    seconds = collections.Counter()
    daily = collections.Counter()
    peak = 0
    previous = None
    for at, changes in sorted(events.items()):
        if previous is not None:
            count = sum(value > 0 for value in active.values())
            if count:
                seconds[count] += (at - previous).total_seconds()
                day = previous.astimezone(dt.UTC).date()
                last = (at - dt.timedelta(microseconds=1)).astimezone(dt.UTC).date()
                while day <= last:
                    daily[day.isoformat()] = max(daily[day.isoformat()], count)
                    day += dt.timedelta(days=1)
        for chat, delta in changes:
            active[chat] += delta
        count = sum(value > 0 for value in active.values())
        peak = max(peak, count)
        day = at.astimezone(dt.UTC).date().isoformat()
        daily[day] = max(daily[day], count)
        previous = at
    return {
        "record_count": len(intervals),
        "peak_chats": peak,
        "seconds_by_concurrency": {str(k): round(v, 3) for k, v in sorted(seconds.items())},
        "daily_peaks_utc": dict(sorted(daily.items())),
    }


def summarize(rows):
    sdk = []
    terminal = []
    pending = 0
    excluded = 0
    for row in rows:
        start = timestamp(row["created_at"])
        if row["status"] == "pending":
            pending += 1
            continue
        duration = row.get("duration_ms")
        if duration is not None and duration > 0:
            sdk.append((row["chat_id"], start, start + dt.timedelta(milliseconds=duration)))
        end = timestamp(row["db_updated_at"])
        if end > start:
            terminal.append((row["chat_id"], start, end))
        else:
            excluded += 1
    if not terminal:
        raise ValueError("No completed lifecycle intervals are available")
    terminal_stats = summarize_intervals(terminal)
    sdk_stats = summarize_intervals(sdk)
    observed_peak = max(terminal_stats["peak_chats"], sdk_stats["peak_chats"])
    return {
        "format": 2,
        "measurement": "turn_intervals",
        "sdk_intervals": sdk_stats,
        "terminal_intervals": terminal_stats,
        "pending_without_end": pending,
        "invalid_terminal_intervals": excluded,
        "observed_peak_chats": observed_peak,
        "measured_native_capacity": False,
        "limitations": [
            "Pending records lack an end and are excluded, not treated as continuously active.",
            "Terminal write times can include persistence delay or later message updates.",
            "SDK duration excludes some provisioning and persistence overhead.",
            "Deleted or unrecorded turns are absent; historical demand is not a capacity test.",
            "CPU, memory, paused sandboxes and future demand require a native load rehearsal.",
        ],
    }


def positive_integer(value, name):
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} must be an explicit positive integer")
    return value


def memory_budget(
    inventory,
    *,
    sandbox_count,
    sandbox_memory_bytes,
    reserve_memory_bytes,
    sandbox_cpus,
    reserve_cpus,
    retired_container_names=(),
):
    positive_integer(sandbox_count, "sandbox_count")
    positive_integer(sandbox_memory_bytes, "sandbox_memory_bytes")
    positive_integer(reserve_memory_bytes, "reserve_memory_bytes")
    host_bytes = positive_integer(inventory["memory"]["MemTotal"], "host memory")
    host_cpus = positive_integer(inventory["cpu_count"], "host CPUs")
    if not isinstance(sandbox_cpus, (int, float)) or not 0 < sandbox_cpus <= host_cpus:
        raise ValueError("Sandbox CPU allocation must fit the host")
    if not isinstance(reserve_cpus, (int, float)) or not 0 < reserve_cpus <= host_cpus:
        raise ValueError("An explicit CPU reserve is required")
    names = [row["name"] for row in inventory["containers"]]
    retired = set(retired_container_names)
    if len(names) != len(set(names)) or retired - set(names):
        raise ValueError("Container identities must be unique; retirement must name observed containers")
    charged = []
    for row in inventory["containers"]:
        if row["name"] in retired:
            if row.get("status") not in {"exited", "dead", "created"} or row.get("restart_policy") != "no":
                raise ValueError("Retirement requires a stopped container with restart policy disabled")
            continue
        memory = positive_integer(row["memory_limit"], f"memory limit for {row['name']}")
        charged.append({"name": row["name"], "memory_limit": memory})
    existing_bytes = sum(row["memory_limit"] for row in charged)
    required = existing_bytes + reserve_memory_bytes + sandbox_count * sandbox_memory_bytes
    if required > host_bytes:
        raise ValueError("All-container memory limits plus sandbox capacity and host reserve exceed host RAM")
    if sandbox_count * sandbox_cpus + reserve_cpus > host_cpus:
        raise ValueError("Sandbox CPU capacity plus reserve exceeds host CPUs")
    return {
        "host_bytes": host_bytes,
        "host_memory_bytes": host_bytes,
        "host_cpus": host_cpus,
        "charged_containers": charged,
        "existing_container_caps_bytes": existing_bytes,
        "reserve_memory_bytes": reserve_memory_bytes,
        "sandbox_count": sandbox_count,
        "sandbox_cap_bytes": sandbox_memory_bytes,
        "sandbox_memory_bytes": sandbox_memory_bytes,
        "sandbox_cpus": sandbox_cpus,
        "reserve_cpus": reserve_cpus,
        "required_bytes": required,
        "headroom_bytes": host_bytes - required,
        "must_be_stopped": sorted(retired),
        "measured_concurrent_capacity": False,
    }


def summarize_allocations(rows, window_start, window_end):
    start, end = timestamp(window_start), timestamp(window_end)
    if end <= start:
        raise ValueError("Allocation observation window must be positive")
    intervals = []
    for row in rows:
        if row["state"] not in {"running", "paused", "stopped"}:
            raise ValueError("Unknown allocation state")
        left = timestamp(row["started_at"])
        right = timestamp(row["ended_at"]) if row.get("ended_at") else end
        if right < left:
            raise ValueError("Allocation interval ends before it starts")
        if row["state"] != "stopped" and left < end and right > start:
            intervals.append((row["sandbox_id"], max(left, start), min(right, end)))
    result = summarize_intervals(intervals)
    result["peak_allocated_sandboxes"] = result.pop("peak_chats")
    result["measurement"] = "sandbox_allocations"
    result["includes_paused"] = True
    result["window_start"] = start.isoformat()
    result["window_end"] = end.isoformat()
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Report turn demand or budget the complete Docker host; never infer sandbox capacity from turn durations"
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--intervals", type=str)
    source.add_argument("--inventory", type=str)
    parser.add_argument("--sandbox-count", type=int)
    parser.add_argument("--sandbox-memory-bytes", type=int)
    parser.add_argument("--reserve-memory-bytes", type=int)
    parser.add_argument("--sandbox-cpus", type=float)
    parser.add_argument("--reserve-cpus", type=float)
    parser.add_argument("--retired-container", action="append", default=[])
    args = parser.parse_args()
    if args.intervals:
        data = json.load(sys.stdin) if args.intervals == "-" else json.loads(Path(args.intervals).read_text())
        result = summarize(data["intervals"] if isinstance(data, dict) else data)
        if isinstance(data, dict):
            result.update({key: data[key] for key in ("collected_at", "window_start", "window_days") if key in data})
    else:
        result = memory_budget(
            json.load(sys.stdin) if args.inventory == "-" else json.loads(Path(args.inventory).read_text()),
            sandbox_count=args.sandbox_count,
            sandbox_memory_bytes=args.sandbox_memory_bytes,
            reserve_memory_bytes=args.reserve_memory_bytes,
            sandbox_cpus=args.sandbox_cpus,
            reserve_cpus=args.reserve_cpus,
            retired_container_names=args.retired_container,
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
