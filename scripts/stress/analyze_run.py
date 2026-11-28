from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Optional

DESCRIPTION = """\
Summarise one campaign run directory written by campaign/run.sh as one JSON object.

Load minutes are the whole minutes after the warm-up. With a restart they split
into the 10 minutes before the restart minute and every minute from it; without
one into the first and last 15 load minutes, so a latency that grows with time
shows. Per window:

ledger_*      the target's own outcome ledger (otlp_outcome_minutes): requests,
              refused as telemetry health counts it (busy, db_unavailable,
              inbox_full, client_gone_lost, too_large, undecodable), failed
              apart, worst minute, max slot wait
gen_*         otlp_ingest.py windows wholly inside the window's minutes: achieved
              rate, latency p50/p95/p99 medians and maxima, statuses, lost batches
heavy_*       concurrent_load.py heavy-queries minutes: rate, latency, statuses
mcp           streams opened and errors during load
caddy         Caddy access-log non-2xx answers per path class and status
              (caddy_log.py --summary); OTLP 5xx well above the ledger's refusals
              and failures are a reason to read the Caddy lines, not proof of
              who wrote them
containers    per container cores, throttled share of CFS periods, memory max,
              OOM kills and observed restarts over the load window
              (container_sampler.py); counters are summed per container lifetime
drain         telemetry health polls: projection lag, sessions behind, failed
              jobs; and the store-first inbox: pending rows, oldest pending age,
              failed rows
restart       admin restart acknowledgements and per-replica restart log lines,
              and the replica share of ledger requests per minute after it
complete      false when a record the run needs is missing or empty
"""

REFUSED = {"busy", "db_unavailable", "inbox_full", "client_gone_lost", "too_large", "undecodable"}
FAILED = {"failed"}
TICK_GAP_S = 60
STREAMS_KEPT = 0.95
SAMPLE_GAP_S = 60
MEASURED = re.compile(r"-(api\d+|gateway|worker|worker-light|caddy|postgres|redis)-\d+$")
PROCESSING = {"processed", "processing_undecodable", "processing_failed"}


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def floor_minute(value: datetime) -> datetime:
    return value.replace(second=0, microsecond=0)


def ceil_minute(value: datetime) -> datetime:
    floored = floor_minute(value)
    return floored if floored == value else floored + timedelta(minutes=1)


def median(values: Iterable[Optional[float]], digits: int = 1) -> Optional[float]:
    present = [v for v in values if v is not None]
    return round(statistics.median(present), digits) if present else None


def jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


class Run:
    def __init__(self, directory: Path) -> None:
        self.dir = directory
        lines = (directory / "timeline.txt").read_text().splitlines()
        header = lines[0].split()
        self.meta = dict(kv.split("=", 1) for kv in header[2:] if "=" in kv)
        launched = next(parse_ts(line.split("T0=")[1].split()[0]) for line in lines if "T0=" in line)
        run_rows = [r for r in jsonl(directory / "otlp.jsonl") if r.get("type") == "run" and r.get("started_at")]
        self.t0 = parse_ts(run_rows[0]["started_at"]) if run_rows else launched
        self.t0_source = "generator" if run_rows else "launch"
        duration = int(next(line.split("duration=")[1].split()[0] for line in lines if "duration=" in line))
        warm = duration - int(self.meta["load"])
        self.load_start = ceil_minute(self.t0 + timedelta(seconds=warm))
        self.load_end = floor_minute(self.t0 + timedelta(seconds=duration))
        self.restart = next((parse_ts(line.split()[0]) for line in lines if line.split()[1:2] == ["restart"]), None)
        self.minutes = []
        minute = self.load_start
        while minute < self.load_end:
            self.minutes.append(minute)
            minute += timedelta(minutes=1)
        if self.restart:
            restart_minute = floor_minute(self.restart)
            self.before = [m for m in self.minutes if m < restart_minute][-10:]
            self.after = [m for m in self.minutes if m >= restart_minute]
        else:
            self.before, self.after = self.minutes[:15], self.minutes[-15:]


def ledger(run: Run) -> dict[str, Any]:
    path = run.dir / "ledger.csv"
    if not path.exists():
        return {}
    per_minute: dict[datetime, Counter[str]] = defaultdict(Counter)
    per_replica: dict[datetime, Counter[str]] = defaultdict(Counter)
    wait_max: Counter[datetime] = Counter()
    with path.open() as handle:
        for row in csv.DictReader(handle):
            if row["outcome"] in PROCESSING:
                continue
            minute = parse_ts(row["minute"] + ":00Z")
            count = int(row["requests"])
            per_minute[minute][row["outcome"]] += count
            per_replica[minute][row["replica"].split(":")[0]] += count
            wait_max[minute] = max(wait_max[minute], int(row["wait_ms_max"] or 0))

    def refused(minute: datetime) -> int:
        return sum(per_minute[minute][o] for o in REFUSED)

    def window(minutes: list[datetime]) -> dict[str, Any]:
        total = sum(sum(per_minute[m].values()) for m in minutes)
        worst = max(minutes, key=lambda m: refused(m) / max(1, sum(per_minute[m].values())), default=None)
        outcomes: Counter[str] = Counter()
        for m in minutes:
            outcomes.update(per_minute[m])
        return {
            "requests": total,
            "refused": sum(refused(m) for m in minutes),
            "failed": sum(outcomes[o] for o in FAILED),
            "busy": outcomes["busy"],
            "refused_pct": round(100.0 * sum(refused(m) for m in minutes) / max(1, total), 4),
            "worst_minute": worst.strftime("%H:%M") if worst else None,
            "worst_minute_pct": round(100.0 * refused(worst) / max(1, sum(per_minute[worst].values())), 3)
            if worst
            else None,
            "outcomes": dict(outcomes),
            "wait_ms_max": max((wait_max[m] for m in minutes), default=0),
        }

    result: dict[str, Any] = {
        "ledger_minutes_without_rows": [m.strftime("%H:%M") for m in run.minutes if not per_minute[m]],
        "ledger_all": window(run.minutes),
        "ledger_before": window(run.before),
        "ledger_after": window(run.after),
    }
    if run.restart:
        hostmap = replica_hosts(run.dir / "replicas.txt")
        shares = []
        for m in run.after:
            total = max(1, sum(per_replica[m].values()))
            shares.append({name: round(100.0 * per_replica[m][host] / total, 1) for name, host in hostmap.items()})
        result["replica_share_after_pct"] = shares
    return result


def replica_hosts(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    pairs = (line.split() for line in path.read_text().splitlines())
    return {p[0]: p[1] for p in pairs if len(p) == 2}


def generator(run: Run) -> dict[str, Any]:
    windows = [w for w in jsonl(run.dir / "otlp.jsonl") if w.get("type") == "window" and w.get("phase") == "load"]

    def window(minutes: list[datetime]) -> dict[str, Any]:
        if not minutes:
            chosen: list[dict[str, Any]] = []
        else:
            low, high = minutes[0], minutes[-1] + timedelta(minutes=1)
            chosen = [
                w
                for w in windows
                if low <= run.t0 + timedelta(seconds=w["window_start_s"])
                and run.t0 + timedelta(seconds=w["window_start_s"] + w.get("window_seconds", 60)) <= high
            ]
        statuses: Counter[str] = Counter()
        for w in chosen:
            statuses.update(w["statuses"])
        latency = [w["latency_ms"] for w in chosen]
        return {
            "windows": len(chosen),
            "achieved_rpm_med": median(w["achieved_rpm"] for w in chosen),
            "p50_med": median(lat["p50"] for lat in latency),
            "p95_med": median(lat["p95"] for lat in latency),
            "p95_max": max((lat["p95"] or 0 for lat in latency), default=None),
            "p99_med": median(lat["p99"] for lat in latency),
            "p99_max": max((lat["p99"] or 0 for lat in latency), default=None),
            "statuses": dict(statuses),
            "lost_batches": sum(w["batches"]["lost"] for w in chosen),
            "timeout_share_max": max((w.get("timeout_share") or 0 for w in chosen), default=0),
        }

    if not windows:
        return {}
    low, high = run.load_start, run.load_end
    first_index = int((low - run.t0).total_seconds() // 60)
    last_index = math.ceil((high - run.t0).total_seconds() / 60) - 1
    present = {int(w["window_start_s"] // 60) for w in windows}
    missing_windows = [i for i in range(max(0, first_index), last_index + 1) if i not in present]
    result: dict[str, Any] = {
        "gen_missing_windows": missing_windows,
        "gen_all": window(run.minutes),
        "gen_before": window(run.before),
        "gen_after": window(run.after),
    }
    summaries = [r for r in jsonl(run.dir / "otlp.jsonl") if r.get("type") == "step_summary"]
    if summaries:
        last = summaries[-1]
        result["gen_step_summary"] = {
            k: last.get(k)
            for k in (
                "achieved_rpm",
                "statuses",
                "refusal_reasons",
                "batches",
                "latency_ms",
                "client_limited",
                "refused_share",
                "unserved_share",
                "client_timeout_share",
            )
        }
        run_rows = [r for r in jsonl(run.dir / "otlp.jsonl") if r.get("type") == "run"]
        result["gen_interrupted"] = bool(last.get("interrupted")) or any(r.get("interrupted") for r in run_rows)
    return result


def heavy_ok_per_minute(run: Run) -> float:
    minutes = run.before if run.restart else run.minutes
    wanted = {m.timestamp() for m in minutes}
    ok = sum(
        v
        for r in jsonl(run.dir / "heavy.jsonl")
        if r["minute"] in wanted
        for k, v in r["statuses"].items()
        if k.startswith("2")
    )
    return ok / max(1, len(minutes))


def heavy(run: Run) -> dict[str, Any]:
    rows = jsonl(run.dir / "heavy.jsonl")
    if not rows:
        return {}

    def window(minutes: list[datetime]) -> dict[str, Any]:
        wanted = {m.timestamp() for m in minutes}
        chosen = [r for r in rows if r["minute"] in wanted]
        statuses: Counter[str] = Counter()
        for r in chosen:
            statuses.update(r["statuses"])
        return {
            "minutes": len(chosen),
            "rate_med": median(sum(r["statuses"].values()) for r in chosen),
            "p50_med_s": median((r["p50"] for r in chosen), 2),
            "p95_med_s": median((r["p95"] for r in chosen), 2),
            "p95_max_s": round(max((r["p95"] or 0 for r in chosen), default=0), 2),
            "ok_rate_med": median(sum(v for k, v in r["statuses"].items() if k.startswith("2")) for r in chosen),
            "ok_minutes": sum(1 for r in chosen if any(k.startswith("2") for k in r["statuses"])),
            "statuses": dict(statuses),
        }

    return {"heavy_all": window(run.minutes), "heavy_before": window(run.before), "heavy_after": window(run.after)}


def mcp(run: Run) -> dict[str, Any]:
    rows = jsonl(run.dir / "mcp.jsonl")
    if not rows:
        return {}
    low, high = run.load_start.timestamp(), run.load_end.timestamp()
    errors = [r for r in rows if r.get("ev") == "error"]
    ticks = sorted((r for r in rows if r.get("ev") == "tick" and low <= r.get("t", 0) <= high), key=lambda r: r["t"])
    return {
        "mcp": {
            "opened": sum(1 for r in rows if r.get("ev") == "open"),
            "errors_in_load": sum(1 for r in errors if low <= r.get("t", 0) <= high),
            "error_kinds": sorted({f"{r.get('status')}/{r.get('err')}" for r in errors}),
            "non_200_opens": sum(1 for r in rows if r.get("ev") == "open" and r.get("status") != 200),
            "open_ok_min_in_load": min((t.get("open_ok", 0) for t in ticks), default=0),
            "open_ok_min_before_restart": min(
                (t.get("open_ok", 0) for t in ticks if run.restart is None or t["t"] < run.restart.timestamp()),
                default=0,
            ),
            "ticks_cover_load": bool(ticks)
            and ticks[0]["t"] <= low + TICK_GAP_S
            and ticks[-1]["t"] >= high - TICK_GAP_S
            and all(b["t"] - a["t"] < TICK_GAP_S for a, b in zip(ticks, ticks[1:])),
        }
    }


def caddy(run: Run) -> dict[str, Any]:
    path = run.dir / "caddy-summary.txt"
    if not path.exists():
        return {}
    by_status: dict[str, Counter[str]] = defaultdict(Counter)
    gateway_by_minute: dict[str, Counter[str]] = defaultdict(Counter)
    access: Counter[str] = Counter()
    covered: dict[str, set[str]] = defaultdict(set)
    in_load = {m.strftime("%Y-%m-%dT%H:%M") for m in run.minutes}
    for line in path.read_text().splitlines():
        parts = line.split("\t")
        if len(parts) != 4:
            continue
        minute, kind, status, count = parts
        if minute not in in_load:
            continue
        if status == "total":
            access[kind] += int(count)
            covered[kind].add(minute)
            continue
        by_status[kind][status] += int(count)
        if status in ("502", "503", "504"):
            gateway_by_minute[kind][minute] += int(count)
    return {
        "caddy": {
            "load_minutes_only": True,
            "access_entries": dict(access),
            "load_minutes_without_otlp_access": sorted(in_load - covered["/api/otlp"]),
            "non_2xx_by_status": {k: dict(v) for k, v in by_status.items()},
            "gateway_errors_by_minute": {k: dict(sorted(v.items())) for k, v in gateway_by_minute.items()},
        }
    }


def started_at(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value[:26].rstrip("Z") + "+00:00")
    except ValueError:
        return None


def lifetime_delta(rows: list[dict[str, Any]], name: str, key: str, window_start: datetime) -> int:
    return lifetime_span(rows, name, key, window_start)[0]


def lifetime_span(rows: list[dict[str, Any]], name: str, key: str, window_start: datetime) -> tuple[int, float]:
    total = 0
    earliest = rows[0]["t"]
    previous: Optional[dict[str, Any]] = None
    for row in rows:
        current = row["c"].get(name)
        if current is None:
            continue
        if previous is not None and previous["started"] == current["started"]:
            total += max(0, current[key] - previous[key])
        else:
            began = started_at(current["started"])
            if began is not None and began >= window_start:
                total += current[key]
                earliest = min(earliest, began.timestamp())
        previous = current
    return total, earliest


def containers(run: Run) -> dict[str, Any]:
    low, high = run.load_start.timestamp(), run.load_end.timestamp()
    every_row = jsonl(run.dir / "sampler.jsonl")
    rows = [r for r in every_row if low <= r["t"] <= high]
    before_load = [r for r in every_row if r["t"] < low]
    if len(rows) < 3:
        return {}
    measured = sorted(
        {n for r in rows for n, c in r["c"].items() if MEASURED.search(n) and c["status"] == "running"}
        | set(replica_hosts(run.dir / "replicas.txt"))
    )
    covers = bool(measured)
    for name in measured:
        times = [r["t"] for r in rows if name in r["c"] and r["c"][name]["status"] == "running"]
        if not times:
            covers = False
            continue
        covers = (
            covers
            and times[0] <= low + SAMPLE_GAP_S
            and times[-1] >= high - SAMPLE_GAP_S
            and all(b - a < SAMPLE_GAP_S for a, b in zip(times, times[1:]))
        )
    names = measured
    result: dict[str, Any] = {}
    for name in names:
        own = [r for r in rows if name in r["c"] and r["c"][name]["status"] == "running"]
        every_state = [r["c"][name] for r in rows if name in r["c"]]
        if not own:
            result[name] = {"running_samples": 0, "oom_killed_flag": any(s["oom_killed"] for s in every_state)}
            continue
        samples = [r["c"][name] for r in own]
        periods = lifetime_delta(own, name, "nr_periods", run.load_start)
        usage, usage_from = lifetime_span(own, name, "usage_usec", run.load_start)
        lifetimes = {s["started"] for s in samples}
        previous_lifetime = next(
            (
                r["c"][name]["started"]
                for r in reversed(before_load)
                if name in r["c"]
                and r["c"][name]["started"] != samples[0]["started"]
                and not r["c"][name]["started"].startswith("0001-")
            ),
            None,
        )
        first_began = started_at(samples[0]["started"])
        if previous_lifetime is not None and first_began is not None and first_began >= run.load_start:
            lifetimes.add(previous_lifetime)
        result[name] = {
            "cgroup": all(s.get("cgroup", True) for s in samples),
            "cores": round(usage / 1e6 / max(1.0, own[-1]["t"] - usage_from), 2),
            "throttled_share": round(lifetime_delta(own, name, "nr_throttled", run.load_start) / periods, 3)
            if periods > 0
            else None,
            "mem_gib_max": round(max(s["mem"] for s in samples) / 2**30, 2),
            "mem_gib_end": round(samples[-1]["mem"] / 2**30, 2),
            "oom_kill_events": lifetime_delta(own, name, "oom_kill_events", run.load_start),
            "oom_killed_flag": any(s["oom_killed"] for s in every_state),
            "running_samples": len(own),
            "not_running_samples": len(every_state) - len(own),
            "observed_restarts": len(lifetimes) - 1,
        }
    loads = [float(r["host_load"][0]) for r in rows if "host_load" in r]
    available = [r["host_mem_avail_kb"] for r in rows if r.get("host_mem_avail_kb")]
    return {
        "containers": result,
        "sampler_covers_load": covers,
        "host_load_max": max(loads, default=None),
        "host_mem_avail_gib_min": round(min(available) / 2**20, 1) if available else None,
    }


def drain(run: Run) -> dict[str, Any]:
    end = run.load_end + timedelta(minutes=3)
    polls = [r for r in jsonl(run.dir / "health.jsonl") if run.load_start <= parse_ts(r["t"]) <= end]
    if not polls:
        return {}
    fresh = [p["freshness"] for p in polls if isinstance(p.get("freshness"), dict)]
    inbox = [p["inbox"] for p in polls if isinstance(p.get("inbox"), dict)]
    gap = 2 * int(run.meta.get("health_seconds", "60")) + 30
    good = sorted(
        parse_ts(p["t"]).timestamp()
        for p in polls
        if isinstance(p.get("freshness"), dict)
        and isinstance(p.get("inbox"), dict)
        and parse_ts(p["t"]) <= run.load_end
    )
    low, high = run.load_start.timestamp(), run.load_end.timestamp()
    covers = bool(good) and good[0] <= low + gap and good[-1] >= high - gap
    covers = covers and all(b - a <= gap for a, b in zip(good, good[1:]))
    return {
        "drain": {
            "polls": len(polls),
            "covers_load": covers,
            "failed_polls": len(polls) - len(fresh),
            "inbox_failed_polls": len(polls) - len(inbox),
            "lag_s_max": max((f.get("lag_seconds") or 0 for f in fresh), default=None),
            "sessions_behind_max": max((f.get("sessions_behind") or 0 for f in fresh), default=None),
            "queued_jobs_max": max((f.get("queued_jobs") or 0 for f in fresh), default=None),
            "failed_jobs_max": max((f.get("failed_jobs_in_period") or 0 for f in fresh), default=None),
            "behind_any": any(f.get("behind") for f in fresh),
            "inbox_polls": len(inbox),
            "inbox_pending_rows_max": max((i.get("pending_rows") or 0 for i in inbox), default=None),
            "inbox_oldest_pending_age_s_max": max(
                (i.get("oldest_pending_age_seconds") or 0 for i in inbox), default=None
            ),
            "inbox_failed_rows_max": max((i.get("failed") or 0 for i in inbox), default=None),
        }
    }


def restart(run: Run) -> dict[str, Any]:
    result: dict[str, Any] = {}
    requests_path = run.dir / "restarts.json"
    if requests_path.exists() and requests_path.stat().st_size:
        try:
            listing = json.loads(requests_path.read_text())
        except ValueError:
            listing = {}
        accepted = (
            (run.dir / "restart-request.txt").read_text().strip() if (run.dir / "restart-request.txt").exists() else ""
        )
        matching = [r for r in listing.get("requests") or [] if str(r.get("id")) == accepted]
        result["restart_request_id"] = accepted or None
        if matching:
            acks = matching[0].get("acks") or []
            result["restart_acks"] = [(a.get("acknowledged_at"), a.get("process_id"), a.get("outcome")) for a in acks]
            result["restart_restarting"] = len({a.get("process_id") for a in acks if a.get("outcome") == "restarting"})
    log_path = run.dir / "restart-log.txt"
    if log_path.exists():
        lines = []
        for line in log_path.read_text().splitlines():
            container, _, rest = line.partition(" ")
            try:
                record = json.loads(rest)
            except ValueError:
                continue
            lines.append((str(record.get("time", "")), container, str(record.get("message", ""))[:120]))
        result["restart_log"] = sorted(lines)
    return result


def analyze(directory: Path) -> dict[str, Any]:
    run = Run(directory)
    out: dict[str, Any] = {
        "run": directory.name,
        "meta": run.meta,
        "load_start": run.load_start.isoformat(),
        "load_end": run.load_end.isoformat(),
        "load_minutes": len(run.minutes),
        "restart": run.restart.isoformat() if run.restart else None,
        "t0_source": run.t0_source,
    }
    for section in (ledger, generator, heavy, mcp, caddy, containers, drain, restart):
        out.update(section(run))
    missing = [k for k in ("ledger_all", "gen_all", "gen_step_summary", "caddy", "containers", "drain") if k not in out]
    if "ledger_all" in out and not out["ledger_all"]["requests"]:
        missing.append("ledger_requests")
    if "drain" in out and out["drain"]["polls"] == out["drain"]["failed_polls"]:
        missing.append("health_samples")
    if "drain" in out and not out["drain"]["covers_load"]:
        missing.append("health_coverage")
    if out.get("gen_interrupted"):
        missing.append("generator_interrupted")
    try:
        snapshot = json.loads((run.dir / "health-1h.json").read_text())
    except (OSError, ValueError):
        snapshot = None
    if not (isinstance(snapshot, dict) and isinstance(snapshot.get("freshness"), dict)):
        missing.append("health_snapshot")
    collection_errors = run.dir / "collection-errors.txt"
    if collection_errors.exists() and collection_errors.read_text().strip():
        missing.extend(f"collect:{line}" for line in collection_errors.read_text().split())
    for window in ("gen_all", "gen_before", "gen_after"):
        if window in out and not out[window]["windows"]:
            missing.append(f"{window}_windows")
    if not out.get("containers"):
        missing.append("container_samples")
    if "drain" in out and not out["drain"]["inbox_polls"]:
        missing.append("inbox_samples")
    heavy_rate = float(run.meta.get("heavy_rate", "0"))
    if heavy_rate and out.get("heavy_all", {}).get("ok_minutes", 0) < 0.9 * len(run.minutes):
        missing.append("heavy_minutes")
    if heavy_rate and heavy_ok_per_minute(run) < 0.9 * heavy_rate:
        missing.append("heavy_ok_rate")
    if out.get("gen_missing_windows"):
        missing.append("gen_window_coverage")
    if run.t0_source != "generator":
        missing.append("generator_start")
    if "ledger_all" in out and out.get("ledger_minutes_without_rows"):
        missing.append("ledger_minute_coverage")
    streams = int(run.meta.get("streams", "0"))
    if streams and not (
        out.get("mcp", {}).get("open_ok_min_before_restart", 0) >= STREAMS_KEPT * streams
        and out["mcp"].get("ticks_cover_load")
    ):
        missing.append("mcp_streams_in_load")
    if "caddy" in out and out["caddy"]["load_minutes_without_otlp_access"]:
        missing.append("caddy_access_entries")
    if run.meta.get("restart", "none") == "none" and any(
        c.get("not_running_samples") or c.get("observed_restarts") or not c.get("running_samples")
        for n, c in out.get("containers", {}).items()
        if "-api" in n
    ):
        missing.append("unplanned_replica_downtime")
    if "containers" in out and not out.get("sampler_covers_load"):
        missing.append("sampler_coverage")
    if "containers" in out and any(not c.get("cgroup", False) for c in out["containers"].values()):
        missing.append("cgroup_counters")
    restart_spec = run.meta.get("restart", "none")
    if restart_spec.startswith("admin:"):
        restarting = out.get("restart_restarting", 0)
        expected = int(run.meta.get("replicas", "0")) if restart_spec.startswith("admin:api@") else 1
        if not expected or restarting < expected:
            missing.append("restart_acks")
        out["restart_expected_min"] = expected
    out["missing"] = missing
    out["complete"] = not missing
    return out


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dirs", nargs="+", type=Path, help="one or more run directories")
    args = parser.parse_args(argv)
    complete = True
    for directory in args.run_dirs:
        result = analyze(directory)
        complete = complete and result["complete"]
        print(json.dumps(result, default=str))
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
