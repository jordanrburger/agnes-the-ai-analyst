from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
NAMES = ("rc-acceptance-baseline.yml", "rc-acceptance.yml")


def _workflow(name: str) -> dict:
    data = yaml.safe_load((WORKFLOWS / name).read_text())
    data["on"] = data.pop(True)
    return data


@pytest.mark.parametrize("name", NAMES)
def test_the_rc_suites_run_only_when_dispatched(name):
    assert set(_workflow(name)["on"]) == {"workflow_dispatch"}


def test_acceptance_dispatch_contract_is_the_candidate_build():
    acceptance = _workflow("rc-acceptance.yml")
    inputs = acceptance["on"]["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"candidate_tag", "candidate_digest", "candidate_commit"}
    assert all(spec["required"] is True for spec in inputs.values())
    assert acceptance["run-name"] == "RC acceptance ${{ inputs.candidate_tag }}"


def test_the_semaphore_is_last_and_always_runs():
    jobs = _workflow("rc-acceptance.yml")["jobs"]
    semaphore = jobs["semaphore"]
    assert semaphore["if"] == "always()"
    assert set(semaphore["needs"]) == set(jobs) - {"semaphore"}


def test_the_acceptance_run_tests_the_candidate_commit():
    steps = _workflow("rc-acceptance.yml")["jobs"]["tests"]["steps"]
    checkouts = [step for step in steps if str(step.get("uses", "")).startswith("actions/checkout@")]
    assert any(step.get("with", {}).get("ref") == "${{ inputs.candidate_commit }}" for step in checkouts)
    pytest_step = next(step for step in steps if step.get("id") == "pytest")
    assert pytest_step["working-directory"] == "candidate"
    assert pytest_step["timeout-minutes"] == "${{ fromJSON(env.RC_TEST_TIMEOUT_MINUTES) }}"
    ids = [step.get("id") for step in steps]
    assert ids.index("version") < ids.index("install") < ids.index("pytest")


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


def test_the_pyyaml_pin_matches_the_lock():
    lock = (ROOT / "uv.lock").read_text()
    locked = re.search(r'name = "pyyaml"\nversion = "([^"]+)"', lock).group(1)
    assert _workflow("rc-acceptance.yml")["env"]["RC_PYYAML_VERSION"] == locked


def _steps(name: str, job: str) -> list[dict]:
    return _workflow(name)["jobs"][job]["steps"]


def _index(steps: list[dict], predicate) -> int:
    return next(position for position, step in enumerate(steps) if predicate(step))


@pytest.mark.parametrize(("name", "job"), [("rc-acceptance.yml", "tests"), ("rc-acceptance-baseline.yml", "tests")])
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
    steps = _steps("rc-acceptance.yml", "semaphore")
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
    assert {name.split(":")[0] for name, _ in _rc_run_scripts()} == set(NAMES)


def test_no_cross_repo_gh_workflow_run_without_a_ref():
    for name, script in _rc_run_scripts():
        for call in re.findall(r"gh workflow run[^\n;|&]*", script):
            if "--repo" in call or "-R " in call:
                assert "--ref" in call, f"{name}: {call}"


STACK_COMPOSE = ROOT / "tests" / "remote" / "stack" / "docker-compose.yml"
PRIVATE_REGISTRY_PREFIX = "europe-west1-docker.pkg.dev/agnes-fleet-control/"


def test_the_ephemeral_stack_names_no_public_registry_image():
    services = yaml.safe_load(STACK_COMPOSE.read_text())["services"]
    for name, service in services.items():
        image = service["image"]
        assert "build" not in service, name
        required_input = re.fullmatch(r"\$\{[A-Z_]+:\?[^}]+\}", image)
        assert required_input or image.startswith(PRIVATE_REGISTRY_PREFIX), f"{name}: {image}"


def test_the_ephemeral_stack_seed_matches_the_seeded_admin():
    environment = yaml.safe_load(STACK_COMPOSE.read_text())["services"]["agnes"]["environment"]
    seed = (ROOT / "scripts" / "seed_e2e_user.py").read_text()
    assert f'E2E_USER_EMAIL = "{environment["SEED_ADMIN_EMAIL"]}"' in seed
    assert f'E2E_USER_PASSWORD = "{environment["SEED_ADMIN_PASSWORD"]}"' in seed
    assert "LOCAL_DEV_MODE" not in environment
