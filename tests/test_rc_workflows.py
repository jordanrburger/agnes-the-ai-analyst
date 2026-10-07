from __future__ import annotations

import json
import re
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
CHAIN = yaml.safe_load((ROOT / "scripts" / "rc" / "rc_chain.yaml").read_text())
PRAGUE = ZoneInfo("Europe/Prague")
NAMES = ("rc-baseline.yml", "rc-nightly.yml", "rc-watchdog.yml")


def _workflow(name: str) -> dict:
    data = yaml.safe_load((WORKFLOWS / name).read_text())
    data["on"] = data.pop(True)
    return data


def _job_names(name: str) -> set[str]:
    return {job.get("name", key) for key, job in _workflow(name)["jobs"].items()}


def test_the_chain_names_jobs_that_exist():
    assert CHAIN["baseline"]["job"] in _job_names("rc-baseline.yml")
    nightly = next(step for step in CHAIN["chain"] if step["workflow"] == "rc-nightly.yml")
    assert nightly["job"] in _job_names("rc-nightly.yml")
    for name in ("rc-baseline.yml", "rc-watchdog.yml"):
        assert set(CHAIN["gate_jobs"]) <= _job_names(name), name


def _expand(field: str, top: int) -> list[int]:
    values: list[int] = []
    for part in field.split(","):
        if "-" in part:
            low, high = part.split("-")
            values.extend(range(int(low), int(high) + 1))
        else:
            values.append(int(part))
    assert all(0 <= value <= top for value in values)
    return values


def _cron_times(name: str) -> list[time]:
    times: list[time] = []
    for entry in _workflow(name)["on"]["schedule"]:
        minute, hour, dom, month, dow = entry["cron"].split()
        assert (dom, month, dow) == ("*", "*", "*"), "every night"
        times += [time(h, m) for h in _expand(hour, 23) for m in _expand(minute, 59)]
    return times


def _window(name: str) -> tuple[time, time]:
    start, end = _workflow(name)["env"]["RC_WINDOW"].split("-")
    return time.fromisoformat(start), time.fromisoformat(end)


@pytest.mark.parametrize("name", ["rc-baseline.yml", "rc-watchdog.yml"])
def test_crons_avoid_the_full_hour(name):
    assert all(moment.minute != 0 for moment in _cron_times(name))


@pytest.mark.parametrize("name", ["rc-baseline.yml", "rc-watchdog.yml"])
@pytest.mark.parametrize("day", [datetime(2026, 7, 15, tzinfo=UTC), datetime(2026, 12, 15, tzinfo=UTC)])
def test_crons_put_several_runs_inside_the_prague_window_in_both_seasons(name, day):
    start, end = _window(name)
    inside = []
    for moment in _cron_times(name):
        local = (day + timedelta(hours=moment.hour, minutes=moment.minute)).astimezone(PRAGUE).time()
        if start <= local <= end:
            inside.append(local)
    assert len(inside) >= 3, (name, day.date(), inside)


def test_nightly_dispatch_contract_is_exactly_what_fleet_sends():
    nightly = _workflow("rc-nightly.yml")
    assert set(nightly["on"]) == {"workflow_dispatch"}
    inputs = nightly["on"]["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"night", "candidate_tag", "candidate_digest", "candidate_commit"}
    assert all(spec["required"] is True for spec in inputs.values())
    assert "night=${{ inputs.night }}" in nightly["run-name"]


@pytest.mark.parametrize("name", ["rc-baseline.yml", "rc-watchdog.yml"])
def test_manual_runs_name_their_night(name):
    workflow = _workflow(name)
    assert workflow["on"]["workflow_dispatch"]["inputs"]["night"]["required"] is True
    assert "night={0}" in workflow["run-name"]


def test_the_semaphore_is_last_and_always_runs():
    jobs = _workflow("rc-nightly.yml")["jobs"]
    semaphore = jobs["semaphore"]
    assert semaphore["if"] == "always()"
    assert set(semaphore["needs"]) == set(jobs) - {"semaphore"}


def test_the_night_run_tests_the_candidate_commit():
    steps = _workflow("rc-nightly.yml")["jobs"]["tests"]["steps"]
    checkouts = [step for step in steps if str(step.get("uses", "")).startswith("actions/checkout@")]
    assert any(step.get("with", {}).get("ref") == "${{ inputs.candidate_commit }}" for step in checkouts)
    pytest_step = next(step for step in steps if step.get("id") == "pytest")
    assert pytest_step["working-directory"] == "candidate"
    assert pytest_step["timeout-minutes"] == "${{ fromJSON(steps.budget.outputs.minutes) }}"
    ids = [step.get("id") for step in steps]
    assert ids.index("version") < ids.index("install") < ids.index("budget") < ids.index("pytest")


@pytest.mark.parametrize("name", NAMES)
def test_permissions_are_read_only(name):
    workflow = _workflow(name)
    assert workflow["permissions"] == {"contents": "read"}
    for key, job in workflow["jobs"].items():
        for scope, level in (job.get("permissions") or {}).items():
            assert level == "read", f"{name}:{key} asks for {scope}: {level}"


@pytest.mark.parametrize("name", NAMES)
def test_inputs_and_secrets_reach_shells_only_through_the_environment(name):
    for key, job in _workflow(name)["jobs"].items():
        for step in job.get("steps", []):
            script = step.get("run", "")
            assert not re.search(r"\$\{\{\s*(inputs|secrets|needs|steps|vars)\.", script), (
                f"{name}:{key}:{step.get('name')}"
            )


@pytest.mark.parametrize("name", NAMES)
def test_every_job_has_a_timeout(name):
    for key, job in _workflow(name)["jobs"].items():
        assert isinstance(job.get("timeout-minutes"), int), f"{name}:{key}"


@pytest.mark.parametrize("name", ["rc-nightly.yml", "rc-watchdog.yml"])
def test_the_pyyaml_pin_matches_the_lock(name):
    lock = (ROOT / "uv.lock").read_text()
    locked = re.search(r'name = "pyyaml"\nversion = "([^"]+)"', lock).group(1)
    assert _workflow(name)["env"]["RC_PYYAML_VERSION"] == locked


def _steps(name: str, job: str) -> list[dict]:
    return _workflow(name)["jobs"][job]["steps"]


def _index(steps: list[dict], predicate) -> int:
    return next(position for position, step in enumerate(steps) if predicate(step))


@pytest.mark.parametrize(("name", "job"), [("rc-nightly.yml", "tests"), ("rc-baseline.yml", "tests")])
def test_a_report_the_scan_did_not_clear_is_withheld_before_upload(name, job):
    steps = _steps(name, job)
    scan = _index(steps, lambda step: step.get("id") == "scan")
    upload = _index(
        steps,
        lambda step: (
            str(step.get("uses", "")).startswith("actions/upload-artifact@") and "junit.xml" in step["with"]["path"]
        ),
    )
    withhold = [
        step
        for step in steps[scan + 1 : upload]
        if step.get("if") == "always() && steps.scan.outputs.status != 'clean'"
        and 'rm -f "${RESULTS}/junit.xml"' in step.get("run", "")
    ]
    assert withhold, f"{name}:{job} uploads junit.xml without proof the scan cleared it"


def test_telemetry_gets_per_test_rows_only_after_its_own_scan_passed():
    steps = _steps("rc-nightly.yml", "semaphore")
    scan = _index(steps, lambda step: step.get("id") == "report_scan")
    telemetry = _index(steps, lambda step: str(step.get("uses", "")).startswith("keboola/test-telemetry-action@"))
    assert scan < telemetry
    scan_step = steps[scan]
    assert scan_step["if"] == "always()"
    lines = scan_step["run"].splitlines()
    clean_line = next(i for i, line in enumerate(lines) if "status=clean" in line)
    assert "scripts/rc/scan_secrets.py tests-artifact/junit.xml; then" in lines[clean_line - 1]
    assert sum("status=clean" in line for line in lines) == 1
    inputs = steps[telemetry]["with"]
    assert inputs["report-path"] == "tests-artifact/junit.xml"
    assert inputs["artifacts-safe"] == "${{ steps.report_scan.outputs.status == 'clean' }}"
    assert "hashFiles" not in json.dumps(steps[telemetry])


def _rc_run_scripts():
    for path in sorted(WORKFLOWS.glob("rc-*.yml")):
        for key, job in _workflow(path.name)["jobs"].items():
            for step in job.get("steps", []):
                if "run" in step:
                    yield f"{path.name}:{key}:{step.get('name')}", step["run"].replace("\\\n", " ")


def test_the_rc_workflows_are_scanned():
    assert {name.split(":")[0] for name, _ in _rc_run_scripts()} >= {"rc-freeze.yml", *NAMES}


def test_no_cross_repo_gh_workflow_run_without_a_ref():
    for name, script in _rc_run_scripts():
        for call in re.findall(r"gh workflow run[^\n;|&]*", script):
            if "--repo" in call or "-R " in call:
                assert "--ref" in call, f"{name}: {call}"


def test_the_watchdog_may_read_annotations_and_quotes_a_bounded_error():
    workflow = _workflow("rc-watchdog.yml")
    watch = workflow["jobs"]["watch"]
    assert watch["permissions"]["checks"] == "read"
    step = next(step for step in watch["steps"] if step.get("id") == "watch")
    assert '--error-chars "${RC_ERROR_CHARS}"' in step["run"]
    assert int(workflow["env"]["RC_ERROR_CHARS"]) > 0


def _run_of(name: str, script: str) -> str:
    for job in _workflow(name)["jobs"].values():
        for step in job["steps"]:
            if script in step.get("run", ""):
                return step["run"]
    raise AssertionError(f"{name} never runs {script}")


def test_the_slack_bars_are_configured_per_workflow():
    nightly = _workflow("rc-nightly.yml")["env"]
    assert (nightly["RC_SLACK_GREEN"], nightly["RC_SLACK_AMBER"], nightly["RC_SLACK_RED"]) == (
        "#2EB67D",
        "#ECB22E",
        "#E01E5A",
    )
    semaphore = _run_of("rc-nightly.yml", "scripts/rc/semaphore.py")
    for flag, env in (
        ("--slack-green", "RC_SLACK_GREEN"),
        ("--slack-amber", "RC_SLACK_AMBER"),
        ("--slack-red", "RC_SLACK_RED"),
    ):
        assert f'{flag} "${{{env}}}"' in semaphore
    assert '--commit-url "${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/commit/${CANDIDATE_COMMIT}"' in semaphore
    for name, script in (
        ("rc-watchdog.yml", "scripts/rc/watchdog.py"),
        ("rc-freeze.yml", "scripts/rc/freeze_alert.py"),
    ):
        assert _workflow(name)["env"]["RC_SLACK_ALERT"] == "#E01E5A"
        assert '--alert-colour "${RC_SLACK_ALERT}"' in _run_of(name, script)


@pytest.mark.parametrize("name", ["rc-baseline.yml", "rc-nightly.yml"])
def test_the_nightly_lanes_leave_out_the_codex_suite(name):
    markers = _workflow(name)["env"]["RC_PYTEST_MARKERS"]
    assert markers == "remote and not codex"
