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
