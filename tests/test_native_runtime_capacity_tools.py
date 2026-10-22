import importlib.util
from datetime import UTC
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "scripts/ops/native_runtime"
spec = importlib.util.spec_from_file_location("native_capacity_tools", TOOLS / "capacity.py")
capacity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capacity)


def test_budget_counts_data_apps_and_paused_allocations():
    inventory = {
        "memory": {"MemTotal": 16 * 1024**3},
        "cpu_count": 8,
        "containers": [
            {"name": "app", "memory_limit": 5 * 1024**3},
            {"name": "data-app", "memory_limit": 3 * 1024**3},
            {"name": "paused-sandbox", "memory_limit": 2 * 1024**3, "status": "paused"},
        ],
    }
    params = {
        "sandbox_count": 2,
        "sandbox_memory_bytes": 2 * 1024**3,
        "reserve_memory_bytes": 2 * 1024**3,
        "sandbox_cpus": 1,
        "reserve_cpus": 2,
    }
    assert capacity.memory_budget(inventory, **params)["headroom_bytes"] == 0
    with pytest.raises(ValueError, match="exceed host RAM"):
        capacity.memory_budget(inventory, **(params | {"sandbox_count": 3}))
    inventory["containers"][1]["memory_limit"] = 0
    with pytest.raises(ValueError, match="memory limit for data-app"):
        capacity.memory_budget(inventory, **params)


def test_allocation_count_survives_turn_end_and_pause():
    result = capacity.summarize_allocations(
        [
            {
                "sandbox_id": "a",
                "state": "running",
                "started_at": "2026-10-01T00:00:00Z",
                "ended_at": "2026-10-01T00:01:00Z",
            },
            {"sandbox_id": "a", "state": "paused", "started_at": "2026-10-01T00:01:00Z", "ended_at": None},
            {"sandbox_id": "b", "state": "running", "started_at": "2026-10-01T00:02:00Z", "ended_at": None},
        ],
        "2026-10-01T00:00:00Z",
        "2026-10-01T00:10:00Z",
    )
    assert result["peak_allocated_sandboxes"] == 2
    assert result["seconds_by_concurrency"] == {"1": 120.0, "2": 480.0}
    turns = capacity.summarize(
        [
            {
                "chat_id": "a",
                "status": "completed",
                "created_at": "2026-10-01T00:00:00Z",
                "db_updated_at": "2026-10-01T00:01:00Z",
            },
            {
                "chat_id": "b",
                "status": "completed",
                "created_at": "2026-10-01T00:02:00Z",
                "db_updated_at": "2026-10-01T00:03:00Z",
            },
        ]
    )
    assert turns["observed_peak_chats"] == 1
    assert "recommended_test_concurrency" not in turns


def test_rehearsal_uses_native_residency_and_preserves_full_host_budget():
    import sys
    from datetime import datetime, timedelta

    sys.path.insert(0, str(TOOLS))
    try:
        from rehearsal_gate import CASES, digest, validate
    finally:
        sys.path.pop(0)
    now = datetime.now(UTC)
    config = {
        "mode": "native",
        "instance": "example",
        "application_image": "image@sha256:" + "a" * 64,
        "sandbox_tag": "agnes-chat-sandbox:native-" + "b" * 64,
        "sandbox_count": 3,
        "sandbox_memory_bytes": 1024**3,
        "sandbox_cpus": 1,
        "host_memory_bytes": 8 * 1024**3,
        "host_cpus": 8,
        "reserve_memory_bytes": 1024**3,
        "reserve_cpus": 2,
    }
    inventory = {
        "instance": "example",
        "collected_at": now.isoformat(),
        "memory": {"MemTotal": config["host_memory_bytes"]},
        "cpu_count": 8,
        "containers": [{"name": "app", "memory_limit": 2 * 1024**3}, {"name": "data-app", "memory_limit": 1024**3}],
    }
    budget = capacity.memory_budget(
        inventory,
        **{
            key: config[key]
            for key in ("sandbox_count", "sandbox_memory_bytes", "sandbox_cpus", "reserve_memory_bytes", "reserve_cpus")
        },
    )
    report = config | {
        "cases": [{"name": name, "passed": True, "evidence": "private-evidence.json"} for name in CASES],
        "host_budget_sha256": digest(budget),
    }
    observed = {
        "instance": "example",
        "collected_at": now.isoformat(),
        "window_start": (now - timedelta(minutes=10)).isoformat(),
        "window_end": now.isoformat(),
        "measurement": "sandbox_allocations",
        "runtime": "docker",
        "application_image": config["application_image"],
        "sandbox_tag": config["sandbox_tag"],
        "includes_paused": True,
        "coverage_complete": True,
        "source_evidence": "allocation-lifecycle.json",
        "peak_allocated_sandboxes": 3,
        "host_inventory": inventory,
        "allocation_intervals": [
            {
                "sandbox_id": name,
                "state": state,
                "started_at": (now - timedelta(minutes=start)).isoformat(),
                "ended_at": (now - timedelta(minutes=end)).isoformat(),
            }
            for name, state, start, end in (
                ("a", "running", 10, 8),
                ("a", "paused", 8, 7),
                ("a", "stopped", 7, 0),
                ("b", "running", 10, 0),
                ("c", "running", 10, 0),
                ("d", "running", 7, 0),
            )
        ],
    }
    report["allocation_evidence_sha256"] = digest(
        {key: value for key, value in observed.items() if key not in {"host_inventory", "collected_at"}}
    )
    assert validate(config, report, observed)["verified"]
    background = config | {"workspace_migration": "background"}
    with pytest.raises(ValueError, match="passing evidence"):
        validate(background, report, observed)
    background_report = report | {
        "cases": report["cases"] + [{"name": "background_import", "passed": True, "evidence": "background.json"}]
    }
    assert validate(background, background_report, observed)["verified"]
    background_report["cases"][-1]["passed"] = False
    with pytest.raises(ValueError, match="passing evidence"):
        validate(background, background_report, observed)
    with pytest.raises(ValueError, match="turn overlap is insufficient"):
        validate(config, report, observed | {"measurement": "turn_intervals"})
    for change in (
        {"runtime": "e2b"},
        {"peak_allocated_sandboxes": 2},
        {"allocation_intervals": observed["allocation_intervals"][:-1]},
        {"application_image": "different-image"},
    ):
        with pytest.raises(ValueError):
            validate(config, report, observed | change)
    for intervals in (
        [row for row in observed["allocation_intervals"] if row["sandbox_id"] != "b"],
        observed["allocation_intervals"] + [observed["allocation_intervals"][3] | {"sandbox_id": "overflow"}],
        [row for row in observed["allocation_intervals"] if row["state"] != "paused"],
    ):
        changed = observed | {"allocation_intervals": intervals}
        rebound = report | {
            "allocation_evidence_sha256": digest(
                {key: value for key, value in changed.items() if key not in {"host_inventory", "collected_at"}}
            )
        }
        with pytest.raises(ValueError):
            validate(config, rebound, changed)
    incomplete = report | {"cases": [case for case in report["cases"] if case["name"] != "paused_capacity_reclaim"]}
    with pytest.raises(ValueError):
        validate(config, incomplete, observed)
    inventory["containers"].append({"name": "new-app", "memory_limit": 3 * 1024**3})
    with pytest.raises(ValueError, match="exceed host RAM"):
        validate(config, report, observed)


def test_retirement_cannot_hide_a_live_or_restartable_container():
    inventory = {
        "memory": {"MemTotal": 8 * 1024**3},
        "cpu_count": 8,
        "containers": [
            {"name": "database", "memory_limit": 4 * 1024**3, "status": "running", "restart_policy": "unless-stopped"}
        ],
    }
    params = {
        "sandbox_count": 1,
        "sandbox_memory_bytes": 1024**3,
        "reserve_memory_bytes": 1024**3,
        "sandbox_cpus": 1,
        "reserve_cpus": 1,
        "retired_container_names": ["database"],
    }
    with pytest.raises(ValueError, match="Retirement requires"):
        capacity.memory_budget(inventory, **params)
    inventory["containers"][0]["status"] = "exited"
    with pytest.raises(ValueError, match="Retirement requires"):
        capacity.memory_budget(inventory, **params)
