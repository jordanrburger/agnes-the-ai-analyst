from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from capacity import memory_budget, positive_integer, summarize_allocations, timestamp
from configure_runtime import workspace_migration_mode

CASES = {
    "kai_to_native_history_files",
    "native_to_kai_history_files",
    "native_after_reboot",
    "configured_concurrent_turns",
    "concurrent_admission_limit",
    "disabled_provider_unchanged",
    "docker_daemon_recovery",
    "shared_data_apps_memory_budget",
    "paused_capacity_reclaim",
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def validate(config, report, capacity):
    migration_mode = workspace_migration_mode(config)
    if config["mode"] != "native":
        return {"required": False}
    for key in ("sandbox_count", "sandbox_memory_bytes", "host_memory_bytes", "host_cpus", "reserve_memory_bytes"):
        positive_integer(config[key], key)
    if not report or any(
        report.get(key) != config[key]
        for key in (
            "application_image",
            "sandbox_tag",
            "sandbox_count",
            "sandbox_memory_bytes",
            "sandbox_cpus",
            "host_memory_bytes",
            "host_cpus",
            "reserve_memory_bytes",
            "reserve_cpus",
        )
    ):
        raise ValueError("Rehearsal must match the exact release, sandbox allocation and host resources")
    cases = report.get("cases", [])
    expected_cases = CASES | ({"background_import"} if migration_mode == "background" else set())
    if (
        len(cases) != len(expected_cases)
        or {case["name"] for case in cases} != expected_cases
        or any(case.get("passed") is not True or not case.get("evidence") for case in cases)
    ):
        raise ValueError(
            "Both handoffs, workload, admission, daemon recovery and shared-host budget require passing evidence"
        )
    now = datetime.now(UTC)
    collected = timestamp(capacity["collected_at"])
    window_start = timestamp(capacity["window_start"])
    window_end = timestamp(capacity["window_end"])
    peak = capacity.get("peak_allocated_sandboxes")
    if (
        capacity.get("instance") != config["instance"]
        or capacity.get("measurement") != "sandbox_allocations"
        or capacity.get("runtime") != "docker"
        or capacity.get("application_image") != config["application_image"]
        or capacity.get("sandbox_tag") != config["sandbox_tag"]
        or capacity.get("includes_paused") is not True
        or capacity.get("coverage_complete") is not True
        or not capacity.get("source_evidence")
        or not 0 <= (now - collected).total_seconds() <= 86400
        or not window_start < window_end <= collected
        or (collected - window_start).total_seconds() > 86400
        or (collected - window_end).total_seconds() > 86400
        or type(peak) is not int
        or peak != config["sandbox_count"]
    ):
        raise ValueError(
            "Fresh exact-release native allocation evidence including paused sandboxes is required; turn overlap is insufficient"
        )
    intervals = capacity.get("allocation_intervals")
    if not isinstance(intervals, list) or not intervals:
        raise ValueError("Native rehearsal requires observed container lifecycle intervals")
    for states in ({"running", "paused", "stopped"}, {"running"}, {"paused"}):
        measured = summarize_allocations(
            [row for row in intervals if row["state"] in states],
            capacity["window_start"],
            capacity["window_end"],
        )
        expected = config["sandbox_count"] if "running" in states else None
        if expected is not None and measured["peak_allocated_sandboxes"] != expected:
            raise ValueError(
                "Native rehearsal must reach the configured concurrency without exceeding its allocation limit"
            )
        if expected is None and measured["peak_allocated_sandboxes"] < 1:
            raise ValueError("Native rehearsal must observe retained paused allocations")
    if any(row["state"] not in {"running", "paused", "stopped"} for row in intervals):
        raise ValueError("Unknown native allocation state")
    evidence = {key: value for key, value in capacity.items() if key not in {"host_inventory", "collected_at"}}
    if report.get("allocation_evidence_sha256") != digest(evidence):
        raise ValueError("Rehearsal must bind the exact native allocation evidence")
    inventory = capacity["host_inventory"]
    if (
        inventory.get("instance") != config["instance"]
        or not 0 <= (now - timestamp(inventory["collected_at"])).total_seconds() <= 86400
    ):
        raise ValueError("Fresh host inventory must match the target instance")
    if inventory["memory"]["MemTotal"] != config["host_memory_bytes"] or inventory["cpu_count"] != config["host_cpus"]:
        raise ValueError("The target host differs from the rehearsed resources")
    budget = memory_budget(
        inventory,
        sandbox_count=config["sandbox_count"],
        sandbox_memory_bytes=config["sandbox_memory_bytes"],
        reserve_memory_bytes=config["reserve_memory_bytes"],
        sandbox_cpus=config["sandbox_cpus"],
        reserve_cpus=config["reserve_cpus"],
        retired_container_names=config.get("retired_container_names", []),
    )
    if report.get("host_budget_sha256") != digest(budget):
        raise ValueError("The rehearsal must cover this exact host container budget")
    return {"required": True, "verified": True, "memory_budget": budget}


def main():
    parser = argparse.ArgumentParser(
        description="Validate exact-release rehearsal and complete sandbox allocation evidence"
    )
    parser.add_argument("--configuration", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--capacity", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            validate(
                json.loads(args.configuration.read_text()),
                json.loads(args.report.read_text()),
                json.loads(args.capacity.read_text()),
            )
        )
    )


if __name__ == "__main__":
    main()
