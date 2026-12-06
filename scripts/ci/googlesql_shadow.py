"""Measure cross-run result reuse against the ten GoogleSQL cases that CI still executes."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib

TEST_FILE = "tests/test_bq_pushdown_googlesql_reading.py"
FUNCTION = "test_googlesql_reading_check_is_linear"
CLASSNAME = TEST_FILE[:-3].replace("/", ".")
ARTIFACT = "googlesql-shadow-v1-"
RECEIPT = "googlesql-shadow.json"
INPUTS = (
    "src/__init__.py",
    "src/googlesql_reading.py",
    "src/googlesql_lexer.py",
    "src/duckdb_sql_lexer.py",
    "app/api/query.py",
    "scripts/benchmarks/googlesql.py",
    TEST_FILE,
    "tests/__init__.py",
    "conftest.py",
    "tests/conftest.py",
    "tests/_process_state_guard.py",
    "tests/_googlesql_benchmark.py",
    "tests/quarantine.json",
    "scripts/ci/quarantine.py",
    "tests/_backend_pin.py",
    "tests/_system_db.py",
    "tests/db_pg/pgserver_reaper.py",
    "tests/fixtures/analyst_bootstrap.py",
    "tests/fixtures/chat_response_guard.py",
    "tests/brain_testing/hidden_reads.py",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "pytest.ini",
    ".test_durations",
    ".github/workflows/ci.yml",
    "scripts/ci/shard_files.py",
    "scripts/ci/install-from-lock.sh",
    "scripts/ci/rerun_report.py",
    "scripts/ci/queue_test_record.py",
    "scripts/dev/feature_trace.py",
    "scripts/ci/googlesql_shadow.py",
)
MAX_RECEIPTS = 5
MAX_BYTES = 24 * 1024
TTL = timedelta(days=3)
ROOT = Path(__file__).resolve().parents[2]


def now() -> datetime:
    return datetime.now(timezone.utc)


def timestamp(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("invalid timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp has no timezone")
    return parsed.astimezone(timezone.utc)


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def source_key() -> str:
    files = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in INPUTS}
    for path in ("scripts/__init__.py", "scripts/benchmarks/__init__.py"):
        files[path] = hashlib.sha256((ROOT / path).read_bytes()).hexdigest() if (ROOT / path).is_file() else "absent"
    return digest(files)


def read_optional(path: Path) -> str:
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        return ""


def cpu_quota(root: Path, hosted_image: bool) -> str:
    cgroup = root / "sys/fs/cgroup"
    quota = read_optional(cgroup / "cpu.max")
    if quota:
        return quota
    quota = read_optional(cgroup / "cpu/cpu.cfs_quota_us")
    period = read_optional(cgroup / "cpu/cpu.cfs_period_us")
    if quota or period:
        return f"{quota} {period}" if quota and period else ""
    if not hosted_image or read_optional(root / "proc/1/comm") != "systemd":
        return ""
    mountinfo = read_optional(root / "proc/self/mountinfo").splitlines()
    if not any(row.split()[3:5] == ["/", "/sys/fs/cgroup"] and " - cgroup2 " in row for row in mountinfo):
        return ""
    if "cpu" not in read_optional(cgroup / "cgroup.controllers").split():
        return ""
    groups = read_optional(root / "proc/self/cgroup").splitlines()
    if len(groups) != 1 or not groups[0].startswith("0::/"):
        return ""
    relative = Path(groups[0][len("0::/") :])
    if relative.is_absolute() or ".." in relative.parts:
        return ""
    limits = []
    for part in relative.parts:
        cgroup /= part
        limit = read_optional(cgroup / "cpu.max")
        if not limit:
            return ""
        limits.append(limit)
    return "/".join(["github-hosted-vm-root", *limits])


def runtime_key(root: Path = Path("/")) -> tuple[str | None, str]:
    cpu = read_optional(root / "proc/cpuinfo").split("\n\n")[0]
    cpu_fields = {
        "model name",
        "flags",
        "microcode",
        "Hardware",
        "Features",
        "CPU implementer",
        "CPU architecture",
        "CPU part",
        "CPU variant",
        "CPU revision",
    }
    cpu_model = [s for s in cpu.splitlines() if s.split(":", 1)[0].strip() in cpu_fields]
    os_release = read_optional(root / "etc/os-release")
    host = os.environ.get("RUNNER_ENVIRONMENT")
    image = ""
    if host == "self-hosted":
        configured = os.environ.get("GOOGLESQL_SHADOW_IMAGE_DIGEST", "")
        if re.fullmatch(r"sha256:[0-9a-f]{64}", configured):
            image = configured
    elif host == "github-hosted" and os.environ.get("ImageOS") and os.environ.get("ImageVersion"):
        image = f"{os.environ['ImageOS']}/{os.environ['ImageVersion']}"
    hosted_ubuntu = bool(
        host == "github-hosted"
        and image
        and os.environ.get("RUNNER_OS") == "Linux"
        and platform.system() == "Linux"
        and re.search(r'^ID="?ubuntu"?$', os_release, re.MULTILINE)
    )
    quota = cpu_quota(root, hosted_ubuntu)
    if not cpu_model or not quota or not hasattr(os, "sched_getaffinity"):
        return None, "unknown"
    with Path(sys.executable).open("rb") as binary:
        python_hash = hashlib.file_digest(binary, "sha256").hexdigest()
    import importlib.metadata
    import psutil

    packages = sorted((p.metadata["Name"], p.version) for p in importlib.metadata.distributions() if p.metadata["Name"])
    affinity = len(os.sched_getaffinity(0))
    key = digest(
        {
            "image": image,
            "arch": platform.machine(),
            "kernel": platform.release(),
            "os": os_release,
            "python": [sys.version, python_hash],
            "packages": packages,
            "cpu": [cpu_model, affinity, quota, psutil.cpu_count(logical=True)],
            "runner": os.environ.get("RUNNER_ENVIRONMENT"),
            "feature_trace": bool(os.environ.get("AGNES_FEATURE_TRACE")),
            "reruns": os.environ.get("EVENT") == "merge_group",
        }
    )
    return key, "image-and-runtime" if image else "measured-runtime"


def gh(repo: str, suffix: str) -> bytes:
    return subprocess.run(["gh", "api", f"repos/{repo}/{suffix}"], capture_output=True, timeout=5, check=True).stdout


READ_ERRORS = (
    OSError,
    EOFError,
    ValueError,
    KeyError,
    TypeError,
    RuntimeError,
    subprocess.SubprocessError,
    zipfile.BadZipFile,
    zlib.error,
)


def read_observation(repo: str, artifact_id: int) -> dict:
    raw = gh(repo, f"actions/artifacts/{artifact_id}/zip")
    if len(raw) > MAX_BYTES:
        raise ValueError("oversized observation")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if z.namelist() != [RECEIPT] or z.getinfo(RECEIPT).file_size > MAX_BYTES:
            raise ValueError("invalid observation archive")
        data = json.loads(z.read(RECEIPT))
    if not isinstance(data, dict):
        raise ValueError("invalid observation contents")
    return data


def load_receipt(repo: str, artifact: dict, key: str, cutoff: datetime) -> dict | None:
    if not isinstance(artifact, dict) or not isinstance(artifact.get("workflow_run"), dict):
        return None
    meta = artifact["workflow_run"]
    rid = meta.get("id")
    repo_id = int(os.environ["GITHUB_REPOSITORY_ID"])
    if (
        artifact.get("name") != ARTIFACT + key
        or artifact.get("expired")
        or type(rid) is not int
        or rid == int(os.environ["GITHUB_RUN_ID"])
        or meta.get("repository_id") != repo_id
        or meta.get("head_repository_id") != repo_id
    ):
        return None
    candidate = {"run": rid, "published": cutoff.isoformat(), "available": None, "runtime": None, "fresh": "unreadable"}
    try:
        published = timestamp(artifact["updated_at"])
        if not cutoff - TTL <= published <= cutoff:
            return None
        candidate["published"] = published.isoformat()
        run = json.loads(gh(repo, f"actions/runs/{rid}"))
        if (
            run["status"] != "completed"
            or run["path"] != ".github/workflows/ci.yml"
            or run["event"] not in {"pull_request", "merge_group", "push", "workflow_dispatch", "schedule"}
            or run["repository"]["id"] != repo_id
            or (run.get("head_repository") or {}).get("id") != repo_id
            or run["head_sha"] != meta["head_sha"]
            or not cutoff - TTL <= timestamp(run["updated_at"]) <= cutoff
        ):
            return None
        candidate["available"] = max(published, timestamp(run["updated_at"])).isoformat()
        if type(artifact["id"]) is not int or not 0 < artifact["size_in_bytes"] <= MAX_BYTES:
            raise ValueError("invalid artifact metadata")
        data = read_observation(repo, artifact["id"])
        if (
            data.get("schema") != 1
            or data.get("source") != key
            or data.get("run") != rid
            or type(data.get("attempt")) is not int
            or run["head_sha"] not in (data.get("sha"), data.get("run_head"))
        ):
            raise ValueError("observation provenance mismatch")
        if 0 < data["attempt"] < run["run_attempt"]:
            return None
        if data["attempt"] != run["run_attempt"]:
            raise ValueError("invalid observation attempt")
        runtime = data.get("runtime")
        if runtime is not None and (not isinstance(runtime, str) or not re.fullmatch(r"[a-f0-9]{64}", runtime)):
            raise ValueError("invalid runtime key")
        candidate["runtime"] = runtime
        if (
            data.get("fresh") not in {"pass", "fail", "inconclusive"}
            or data["fresh"] == "pass"
            and data.get("matched_ids") != 10
        ):
            raise ValueError("invalid observation result")
        return {
            **candidate,
            "fresh": data["fresh"] if run["conclusion"] == "success" else "invalidated",
            "scope": "default-branch"
            if run["event"] in {"push", "schedule", "workflow_dispatch"}
            and run["head_branch"] == os.environ.get("DEFAULT_BRANCH")
            else run["event"],
        }
    except READ_ERRORS as exc:
        return {**candidate, "error": type(exc).__name__}


def lookup(key: str) -> dict:
    cutoff = now()
    repo = os.environ["GITHUB_REPOSITORY"]
    entries = json.loads(gh(repo, f"actions/artifacts?name={ARTIFACT}{key}&per_page={MAX_RECEIPTS}"))["artifacts"]
    with ThreadPoolExecutor(max_workers=MAX_RECEIPTS) as pool:
        candidates = list(pool.map(lambda a: load_receipt(repo, a, key, cutoff), entries))
    return {"source": key, "cutoff": cutoff.isoformat(), "receipts": [c for c in candidates if c is not None]}


def prediction(
    key: str, runtime: str | None, history: dict, at: datetime | None = None
) -> tuple[str, str, dict | None]:
    if not runtime or history.get("source") != key or "receipts" not in history:
        return "unknown", "runtime or history unavailable", None
    instant = at or now()
    matches = [
        c
        for c in history["receipts"]
        if c["runtime"] in (None, runtime)
        and instant - TTL <= timestamp(c.get("published") or c["available"]) <= instant
        and (not c["available"] or timestamp(c["available"]) <= instant)
    ]
    passing = [c for c in matches if c["runtime"] == runtime and c["fresh"] == "pass"]
    newest = max(passing, key=lambda c: (c.get("published") or c["available"], c["available"]), default=None)
    blockers = [
        c
        for c in matches
        if c["fresh"] != "pass"
        and (
            newest is None
            or (c.get("published") or c["available"]) >= (newest.get("published") or newest["available"])
            or c["available"]
            and c["available"] >= newest["available"]
        )
    ]
    if blockers:
        latest = max(blockers, key=lambda c: c.get("published") or c["available"])
        if latest["fresh"] == "unreadable" or latest["runtime"] is None:
            return "unknown", "newer observation could not be verified", latest
        return "miss", "latest matching observation invalidated", latest
    if newest:
        return "hit", "prior positive observation", newest
    return "miss", "no eligible receipt in lookup window", None


def expected_names() -> set[str]:
    from scripts.benchmarks.googlesql import CASES

    return {f"{FUNCTION}[{unit.encode('unicode_escape').decode('ascii')}]" for unit, _, _ in CASES}


def planned_cases(entries: list[str]) -> set[str]:
    from scripts.ci.shard_files import assign_chunks, chunk_of, file_node_weights, parse_entry

    names = {f"{TEST_FILE}::{name}" for name in expected_names()}
    if TEST_FILE in entries or f"{TEST_FILE}::{FUNCTION}" in entries:
        return names
    selected = {entry for entry in entries if entry.startswith(f"{TEST_FILE}::{FUNCTION}[")}
    for entry in entries:
        if entry.startswith(TEST_FILE + "#"):
            parsed = parse_entry(entry)
            if parsed:
                _, index, count = parsed
                durations = json.loads((ROOT / ".test_durations").read_text())
                assignment = assign_chunks(file_node_weights(TEST_FILE, durations), count)
                selected.update(n for n in names if chunk_of(n, assignment, count) == index)
    return selected


def fresh_result(junit: Path, reruns: Path) -> tuple[str, int, float, float | None]:
    expected = expected_names()
    if len(expected) != 10 or not junit.exists():
        return "inconclusive", 0, 0.0, None
    root = ET.parse(junit)
    cases = [
        c
        for c in root.iter("testcase")
        if c.get("classname") == CLASSNAME and c.get("name", "").startswith(FUNCTION + "[")
    ]
    names = {c.get("name") for c in cases}
    matched = len(expected & names)
    rerun = reruns.is_file() and any(
        line.startswith(f"{TEST_FILE}::{FUNCTION}[") for line in reruns.read_text().splitlines()
    )
    failed = rerun or any(c.find("failure") is not None or c.find("error") is not None for c in cases)
    verdict = (
        "fail"
        if failed
        else "pass"
        if matched == len(cases) == len(names) == 10 and all(c.find("skipped") is None for c in cases)
        else "inconclusive"
    )
    times = [float(c.attrib["time"]) for c in cases]
    per_case = [c.findall("./properties/property[@name='googlesql_cpu_seconds']") for c in cases]
    cpu = [float(fields[0].attrib["value"]) for fields in per_case if len(fields) == 1]
    if not all(math.isfinite(v) and v >= 0 for v in times + cpu):
        raise ValueError("invalid case timing")
    return verdict, matched, sum(times), sum(cpu) if len(cpu) == len(cases) == 10 else None


def emit(name: str, value: str) -> None:
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as out:
        print(f"{name}={value}", file=out)


def collect_history(key: str, started: float) -> None:
    emit("source", key)
    try:
        history = lookup(key)
    except READ_ERRORS as exc:
        history = {"source": key, "error": type(exc).__name__}
    history["lookup_seconds"] = round(time.monotonic() - started, 4)
    emit("history", json.dumps(history, separators=(",", ":")))


def predict(key: str, work: Path, started: float) -> None:
    planned = planned_cases((work / "shard-files.txt").read_text().splitlines())
    if not planned:
        return
    emit("googlesql_selected", "true")
    try:
        runtime, strength = runtime_key()
    except (OSError, ValueError, ImportError):
        runtime, strength = None, "unknown"
    try:
        history = json.loads(os.environ.get("GOOGLESQL_HISTORY") or "{}")
    except ValueError:
        history = {}
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    run_head = (event.get("pull_request") or {}).get("head", {}).get("sha") or os.environ["GITHUB_SHA"]
    names = {f"{TEST_FILE}::{name}" for name in expected_names()}
    state, reason, donor = prediction(key, runtime, history)
    if planned != names:
        state, reason, donor = "unknown", "partial selection", None
    report = {
        "schema": 1,
        "source": key,
        "runtime": runtime,
        "cohort": strength,
        "prediction": state,
        "reason": reason,
        "donor": donor,
        "complete_plan": planned == names,
        "planned_ids": len(planned),
        "lookup_cutoff": history.get("cutoff"),
        "lookup_seconds": history.get("lookup_seconds"),
        "prediction_seconds": round(time.monotonic() - started, 4),
        "predicted_at": now().isoformat(),
        "run": int(os.environ["GITHUB_RUN_ID"]),
        "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
        "sha": os.environ["GITHUB_SHA"],
        "run_head": run_head,
    }
    (work / "googlesql-prediction.json").write_text(json.dumps(report))
    print(f"GoogleSQL shadow prediction {state} ({strength}, {reason})")


def observe(key: str, work: Path) -> None:
    report = json.loads((work / "googlesql-prediction.json").read_text())
    if (report["run"], report["attempt"], report["sha"], report["source"]) != (
        int(os.environ["GITHUB_RUN_ID"]),
        int(os.environ["GITHUB_RUN_ATTEMPT"]),
        os.environ["GITHUB_SHA"],
        key,
    ):
        raise ValueError("prediction belongs to a different attempt or source")
    try:
        result, count, seconds, cpu = fresh_result(work / "junit.xml", work / "reruns.txt")
        if (
            result == "pass"
            and os.environ.get("GITHUB_EVENT_NAME") == "merge_group"
            and not (work / "reruns.txt").is_file()
        ):
            result = "inconclusive"
    except (OSError, KeyError, ValueError, ET.ParseError):
        result, count, seconds, cpu = "inconclusive", 0, 0.0, None
    state = report["prediction"]
    comparison = state
    if state == "hit" and result == "fail":
        comparison = "false-green"
    elif result == "inconclusive" or not report["complete_plan"]:
        comparison = "inconclusive"
    potential = state == "hit" and result == "pass"
    report.update(
        fresh=result,
        matched_ids=count,
        comparison=comparison,
        case_seconds=round(seconds, 4),
        cpu_seconds=cpu,
        potential_case_seconds=round(seconds, 4) if potential else 0,
        potential_cpu_seconds=cpu if potential else 0,
    )
    (work / RECEIPT).write_text(json.dumps(report, separators=(",", ":")) + "\n")
    donor = report.get("donor") or {}
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as out:
        print(
            f"### GoogleSQL result-reuse shadow\n\nPrediction **{state}**, fresh **{result}** ({count}/10 IDs), comparison **{comparison}**. "
            f"Cohort `{report['cohort']}`, source run `{donor.get('run', 'none')}`. Potential case-seconds **{report['potential_case_seconds']:.2f}**. "
            f"Fresh CPU-seconds **{round(cpu, 2) if cpu is not None else 'unavailable'}**. Lookup {report['lookup_seconds']} s, prediction {report['prediction_seconds']} s.",
            file=out,
        )
    emit("observed", "true")
    emit("suffix", "" if report["complete_plan"] else "-partial-" + os.environ["GOOGLESQL_SHARD"])


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("command", choices=["lookup", "predict", "observe"])
    action = args.parse_args().command
    started = time.monotonic()
    key = source_key()
    if action == "lookup":
        collect_history(key, started)
    elif action == "predict":
        predict(key, Path(os.environ["RUNNER_TEMP"]), started)
    else:
        observe(key, Path(os.environ["RUNNER_TEMP"]))


if __name__ == "__main__":
    main()
