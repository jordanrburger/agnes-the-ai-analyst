from __future__ import annotations

import os
import shutil

import pytest

from app.services import server_resources as sr


@pytest.fixture(autouse=True)
def _fresh_cache():
    sr.invalidate_cache()
    yield
    sr.invalidate_cache()


@pytest.fixture
def fake_host(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    cgroup = tmp_path / "cgroup"
    proc.mkdir()
    cgroup.mkdir()
    (proc / "meminfo").write_text("MemTotal:       16000000 kB\nMemFree: 1 kB\nMemAvailable:    4000000 kB\n")
    monkeypatch.setattr(sr, "_PROC_ROOT", proc)
    monkeypatch.setattr(sr, "_CGROUP_ROOT", cgroup)
    data = tmp_path / "data"
    (data / "extracts" / "keboola" / "data").mkdir(parents=True)
    (data / "extracts" / "jira" / "data").mkdir(parents=True)
    (data / "extracts" / "keboola" / "data" / "a.parquet").write_bytes(b"x" * 3000)
    (data / "extracts" / "keboola" / "data" / "b.parquet").write_bytes(b"x" * 1000)
    (data / "extracts" / "keboola" / "extract.duckdb").write_bytes(b"x" * 99999)
    (data / "extracts" / "jira" / "data" / "c.parquet").write_bytes(b"x" * 500)
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.delenv("STATE_DIR", raising=False)
    return {"proc": proc, "cgroup": cgroup, "data": data}


def test_cgroup_v2_memory_and_cpu_quota(fake_host):
    cg = fake_host["cgroup"]
    (cg / "memory.max").write_text("2147483648\n")
    (cg / "memory.current").write_text("1073741824\n")
    (cg / "cpu.max").write_text("200000 100000\n")
    resources = sr.collect_resources()
    assert resources["memory"] == {
        "total_bytes": 16000000 * 1024,
        "available_bytes": 4000000 * 1024,
        "limit_bytes": 2147483648,
        "used_bytes": 1073741824,
    }
    assert resources["cpu"]["quota_cores"] == 2.0
    assert resources["cpu"]["logical_count"] == os.cpu_count()


def test_unlimited_cgroup_and_missing_files_are_null_not_errors(fake_host):
    cg = fake_host["cgroup"]
    (cg / "memory.max").write_text("max\n")
    (cg / "cpu.max").write_text("max 100000\n")
    (fake_host["proc"] / "meminfo").unlink()
    resources = sr.collect_resources()
    assert resources["memory"]["limit_bytes"] is None
    assert resources["memory"]["total_bytes"] is None
    assert resources["memory"]["available_bytes"] is None
    assert resources["cpu"]["quota_cores"] is None


def test_cgroup_v1_fallback(fake_host):
    v1_mem = fake_host["cgroup"] / "memory"
    v1_mem.mkdir()
    (v1_mem / "memory.limit_in_bytes").write_text("1073741824\n")
    (v1_mem / "memory.usage_in_bytes").write_text("536870912\n")
    v1_cpu = fake_host["cgroup"] / "cpu"
    v1_cpu.mkdir()
    (v1_cpu / "cpu.cfs_quota_us").write_text("-1\n")
    (v1_cpu / "cpu.cfs_period_us").write_text("100000\n")
    resources = sr.collect_resources()
    assert resources["memory"]["limit_bytes"] == 1073741824
    assert resources["memory"]["used_bytes"] == 536870912
    assert resources["cpu"]["quota_cores"] is None


def test_extracts_sum_parquet_per_source_largest_first(fake_host):
    extracts = sr.collect_resources()["extracts"]
    assert extracts["total_bytes"] == 4500
    assert extracts["sources"] == [
        {"source": "keboola", "bytes": 4000, "files": 2},
        {"source": "jira", "bytes": 500, "files": 1},
    ]


def test_missing_extracts_dir_is_empty_not_an_error(fake_host):
    shutil.rmtree(fake_host["data"] / "extracts")
    assert sr.collect_resources()["extracts"] == {"total_bytes": None, "sources": []}


def test_disk_status_thresholds_and_missing_data_dir(fake_host, monkeypatch):
    assert sr.disk_status(0.5) == "ok"
    assert sr.disk_status(0.09) == "warning"
    assert sr.disk_status(0.04) == "critical"
    assert sr.disk_status(None) is None
    disk = sr.collect_disk()
    assert disk["data"]["total_bytes"] > 0
    assert disk["status"] == sr.disk_status(disk["data"]["free_ratio"])
    monkeypatch.setenv("DATA_DIR", str(fake_host["data"] / "does-not-exist"))
    assert sr.collect_disk() == {"data": None, "state": None, "status": None}


def test_state_dir_reported_only_on_a_different_filesystem(fake_host, monkeypatch):
    assert sr.collect_disk()["state"] is None
    real_stat = os.stat
    state = fake_host["data"] / "state"
    state.mkdir()

    class _Stat:
        def __init__(self, inner, dev):
            self._inner = inner
            self.st_dev = dev

        def __getattr__(self, name):
            return getattr(self._inner, name)

    def fake_stat(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        return _Stat(result, 4242) if str(path) == str(state) else result

    monkeypatch.setattr(sr.os, "stat", fake_stat)
    assert sr.collect_disk()["state"]["path"] == str(state)


@pytest.mark.parametrize(
    ("status", "switch_on", "fires"),
    [("critical", True, True), ("warning", True, False), ("ok", True, False), ("critical", False, False)],
)
def test_data_disk_low_signal_only_below_five_percent_and_with_the_switch(monkeypatch, status, switch_on, fires):
    from app import switches
    from app.web.admin_signals import _resolve_data_disk_low

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: switch_on if name == "admin_server_resources" else real(name)
    )
    monkeypatch.setattr(
        sr,
        "collect_disk",
        lambda: {"data": {"free_ratio": 0.03, "free_bytes": 1}, "state": None, "status": status},
    )
    signal = _resolve_data_disk_low()
    assert (signal is not None) is fires
    if signal:
        assert signal.href == "/admin/tables"
        assert "3.0%" in signal.blurb
