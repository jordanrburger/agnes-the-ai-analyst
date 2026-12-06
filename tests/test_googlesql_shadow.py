from datetime import datetime, timezone
import io
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

from scripts.ci import googlesql_shadow as shadow


def test_partial_selection_never_publishes_a_complete_benchmark(tmp_path, monkeypatch):
    nodes = sorted(f"{shadow.TEST_FILE}::{n}" for n in shadow.expected_names())
    (tmp_path / "shard-files.txt").write_text(nodes[-1] + "\n")
    output = tmp_path / "output"
    event = tmp_path / "event"
    event.write_text("{}")
    for k, v in {
        "GITHUB_OUTPUT": str(output),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_RUN_ID": "5",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_SHA": "a" * 40,
        "GOOGLESQL_SHARD": "3",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(shadow, "runtime_key", lambda: ("b" * 64, "measured-runtime"))
    shadow.predict("source", tmp_path, shadow.time.monotonic())
    shadow.observe("source", tmp_path)
    result = json.loads((tmp_path / shadow.RECEIPT).read_text())
    assert (result["prediction"], result["reason"], result["comparison"]) == (
        "unknown",
        "partial selection",
        "inconclusive",
    )
    assert result["potential_case_seconds"] == 0
    assert "suffix=-partial-3" in output.read_text()


def test_candidate_meta_and_latest_red_prevent_a_stale_warm_prediction(monkeypatch):
    now = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
    src, runtime, sha = "a" * 64, "b" * 64, "c" * 40
    date = "2026-12-06T11:00:00Z"
    run = {
        "id": 2,
        "status": "completed",
        "path": ".github/workflows/ci.yml",
        "event": "pull_request",
        "repository": {"id": 9},
        "head_repository": {"id": 9},
        "head_sha": sha,
        "head_branch": "feature",
        "updated_at": date,
        "run_attempt": 1,
        "conclusion": "success",
    }
    artifact = {
        "id": 3,
        "name": shadow.ARTIFACT + src,
        "expired": False,
        "updated_at": date,
        "size_in_bytes": 1000,
        "workflow_run": {"id": 2, "repository_id": 9, "head_repository_id": 9, "head_sha": sha},
    }
    receipt = {
        "schema": 1,
        "source": src,
        "runtime": runtime,
        "run": 2,
        "attempt": 1,
        "sha": sha,
        "fresh": "pass",
        "matched_ids": 10,
    }
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr(shadow.RECEIPT, json.dumps(receipt))
    monkeypatch.setenv("GITHUB_RUN_ID", "4")
    monkeypatch.setenv("GITHUB_REPOSITORY_ID", "9")
    monkeypatch.setattr(
        shadow, "gh", lambda repo, path: payload.getvalue() if path.endswith("/zip") else json.dumps(run).encode()
    )
    green = shadow.load_receipt("test/repo", artifact, src, now)
    assert shadow.prediction(src, runtime, {"source": src, "receipts": [green]}, now)[0] == "hit"
    run["conclusion"] = "failure"
    red = shadow.load_receipt("test/repo", artifact, src, now)
    assert shadow.prediction(src, runtime, {"source": src, "receipts": [red, green]}, now)[0] == "miss"
    run["updated_at"] = "2026-12-06T12:01:00Z"
    assert shadow.load_receipt("test/repo", artifact, src, now) is None
    run["updated_at"] = date
    artifact["workflow_run"]["head_repository_id"] = 10
    assert shadow.load_receipt("test/repo", artifact, src, now) is None


def test_false_green_uses_original_ids_and_separate_cpu_and_case_times(tmp_path: Path, monkeypatch):
    key = "a" * 64
    env = {
        "GITHUB_RUN_ID": "5",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_SHA": "d" * 40,
        "GITHUB_EVENT_NAME": "merge_group",
        "GITHUB_OUTPUT": str(tmp_path / "out"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    snapshot = {
        "source": key,
        "run": 5,
        "attempt": 1,
        "sha": env["GITHUB_SHA"],
        "prediction": "hit",
        "cohort": "measured-runtime",
        "complete_plan": True,
        "lookup_seconds": 0.1,
        "prediction_seconds": 0.2,
    }
    (tmp_path / "googlesql-prediction.json").write_text(json.dumps(snapshot))
    root = ET.Element("testsuite")
    for name in sorted(shadow.expected_names()):
        case = ET.SubElement(root, "testcase", classname=shadow.CLASSNAME, name=name, time="2.5")
        ET.SubElement(ET.SubElement(case, "properties"), "property", name="googlesql_cpu_seconds", value="1.25")
    junit = tmp_path / "junit.xml"
    ET.ElementTree(root).write(junit)
    reruns = tmp_path / "reruns.txt"
    reruns.write_text("")
    shadow.observe(key, tmp_path)
    out = json.loads((tmp_path / shadow.RECEIPT).read_text())
    assert (out["fresh"], out["matched_ids"], out["potential_case_seconds"], out["potential_cpu_seconds"]) == (
        "pass",
        10,
        25,
        12.5,
    )
    reruns.write_text(f"{shadow.TEST_FILE}::{next(iter(shadow.expected_names()))}\n")
    shadow.observe(key, tmp_path)
    out = json.loads((tmp_path / shadow.RECEIPT).read_text())
    assert (out["fresh"], out["comparison"], out["potential_case_seconds"]) == ("fail", "false-green", 0)


def test_mixed_lookup_keeps_newer_green_and_stops_at_uncertain_or_red_measurement(monkeypatch):
    src, cohort, sha = "a" * 64, "b" * 64, "c" * 40
    today = "2026-12-06T"
    cutoff = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)

    def stamp(hour):
        return f"{today}{hour:02}:00:00Z"

    def artifact(run, issued):
        return {
            "id": run,
            "name": shadow.ARTIFACT + src,
            "expired": False,
            "updated_at": stamp(issued),
            "size_in_bytes": 530,
            "workflow_run": {"id": run, "repository_id": 5, "head_repository_id": 5, "head_sha": sha},
        }

    entries = [artifact(11, 10), artifact(12, 9), artifact(13, 11), artifact(14, 8)]
    runs = {
        e["id"]: {
            "status": "completed",
            "path": ".github/workflows/ci.yml",
            "event": "pull_request",
            "repository": {"id": 5},
            "head_repository": {"id": 5},
            "head_sha": sha,
            "head_branch": "pr",
            "updated_at": e["updated_at"],
            "run_attempt": 1,
            "conclusion": "success",
        }
        for e in entries
    }
    runs[13]["run_attempt"] = 2
    unreadable = {12}

    def provider(repo, path):
        if path.startswith("actions/artifacts?"):
            return json.dumps({"artifacts": entries}).encode()
        rid = int(path.split("/")[2])
        return json.dumps(runs[rid]).encode()

    def observation(repo, rid):
        if rid in unreadable:
            raise OSError("unavailable")
        if rid == 14:
            return {"schema": 0}
        return {
            "schema": 1,
            "source": src,
            "runtime": cohort,
            "run": rid,
            "attempt": 1,
            "sha": sha,
            "fresh": "pass",
            "matched_ids": 10,
        }

    monkeypatch.setattr(shadow, "now", lambda: cutoff)
    monkeypatch.setattr(shadow, "gh", provider)
    monkeypatch.setattr(shadow, "read_observation", observation)
    monkeypatch.setenv("GITHUB_RUN_ID", "99")
    monkeypatch.setenv("GITHUB_REPOSITORY_ID", "5")
    monkeypatch.setenv("GITHUB_REPOSITORY", "test/repo")

    def forecast():
        return shadow.prediction(src, cohort, shadow.lookup(src), cutoff)

    state, _, donor = forecast()
    assert state == "hit" and donor["run"] == 11
    entries[1]["updated_at"] = stamp(11)
    assert forecast()[0] == "unknown"
    entries[1]["updated_at"] = stamp(9)
    runs[12]["updated_at"] = stamp(11)
    assert forecast()[0] == "unknown"
    unreadable.clear()
    runs[12]["conclusion"] = "failure"
    assert forecast()[0] == "miss"
    runs[12]["updated_at"] = stamp(10)
    assert forecast()[0] == "miss"
    runs[12]["updated_at"] = stamp(12)
    assert forecast()[0] == "miss"
    runs[12]["updated_at"] = "2026-12-06T12:00:01Z"
    assert forecast()[0] == "hit"


def test_cpu_quota_for_image_identified_hosted_vm_and_self_hosted_container(tmp_path, monkeypatch):
    import os

    def write(path, value):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value)

    write("proc/1/comm", "systemd")
    write("proc/self/mountinfo", "24 21 0:20 / /sys/fs/cgroup rw - cgroup2 cgroup rw")
    write("proc/self/cgroup", "0::/")
    write("sys/fs/cgroup/cgroup.controllers", "cpu cpuset memory")
    write("etc/os-release", 'ID="ubuntu"')
    write("proc/cpuinfo", "CPU implementer : 0x41\nCPU part : 0xd0c\nFeatures : aes crc32")
    monkeypatch.setenv("RUNNER_OS", "Linux")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setenv("ImageOS", "ubuntu24")
    monkeypatch.setenv("ImageVersion", "20261201.1")
    monkeypatch.setattr(shadow.platform, "system", lambda: "Linux")
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0, 1}, raising=False)
    initial, strength = shadow.runtime_key(tmp_path)
    assert initial and strength == "image-and-runtime"
    write("proc/cpuinfo", "CPU implementer : 0x41\nCPU part : 0xd40\nFeatures : aes crc32")
    assert shadow.runtime_key(tmp_path)[0] != initial
    write("proc/self/cgroup", "0::/system.slice/runner")
    assert shadow.runtime_key(tmp_path) == (None, "unknown")
    write("sys/fs/cgroup/system.slice/cpu.max", "200000 100000")
    write("sys/fs/cgroup/system.slice/runner/cpu.max", "max 100000")
    assert shadow.cpu_quota(tmp_path, True) == "github-hosted-vm-root/200000 100000/max 100000"
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "self-hosted")
    assert shadow.runtime_key(tmp_path) == (None, "unknown")
    write("sys/fs/cgroup/cpu/cpu.cfs_quota_us", "150000")
    assert shadow.runtime_key(tmp_path) == (None, "unknown")
    write("sys/fs/cgroup/cpu/cpu.cfs_period_us", "100000")
    assert shadow.runtime_key(tmp_path)[1] == "measured-runtime"
