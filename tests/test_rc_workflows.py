from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
NAME = "rc-regression.yml"
DAILY = "rc-regression-daily.yml"
NAMES = (NAME, DAILY)
BROWSERS = "rc-ui-browsers.yml"
UPLOAD = "actions/upload-artifact@"
TEST_JOBS = ("suite", "suite-exclusive", "rerun", "rerun-exclusive")
CANDIDATE_CHECKOUT_JOBS = ("readiness", "align", "suite", "suite-exclusive", "rerun", "rerun-exclusive")


@functools.cache
def _workflow(name: str = NAME) -> dict:
    data = yaml.safe_load((WORKFLOWS / name).read_text())
    data["on"] = data.pop(True)
    return data


def _jobs() -> dict:
    return _workflow()["jobs"]


def _steps(job: str) -> list[dict]:
    return _jobs()[job]["steps"]


def _index(steps: list[dict], predicate) -> int:
    return next(position for position, step in enumerate(steps) if predicate(step))


def _uploads(job: str) -> list[dict]:
    return [step for step in _steps(job) if str(step.get("uses", "")).startswith(UPLOAD)]


def test_the_old_acceptance_workflows_are_gone():
    assert not (WORKFLOWS / "rc-acceptance.yml").exists()
    assert not (WORKFLOWS / "rc-acceptance-baseline.yml").exists()


def test_the_release_regression_runs_only_when_dispatched():
    assert set(_workflow()["on"]) == {"workflow_dispatch"}


def test_dispatch_contract_is_the_candidate_build():
    workflow = _workflow()
    inputs = workflow["on"]["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"candidate_tag", "candidate_digest", "candidate_commit", "target"}
    assert all(spec["required"] is True for spec in inputs.values())
    assert inputs["target"]["options"] == ["rc-qa", "daily"]
    assert inputs["target"]["default"] == "rc-qa"
    assert workflow["run-name"] == "Release regression ${{ inputs.candidate_tag }} on ${{ inputs.target }}"


def test_one_run_at_a_time_owns_both_instances():
    concurrency = _workflow()["concurrency"]
    assert concurrency["group"].startswith("rc-instance-rc-qa")
    assert "qa-baseline" in concurrency["group"]
    assert concurrency["cancel-in-progress"] is False


def test_the_semaphore_is_last_and_always_runs():
    jobs = _jobs()
    semaphore = jobs["semaphore"]
    assert semaphore["if"] == "always()"
    assert set(semaphore["needs"]) == set(jobs) - {"semaphore"}


def test_the_stages_are_ordered():
    jobs = _jobs()
    assert jobs["align"]["needs"] == ["readiness"]
    assert set(jobs["suite"]["needs"]) == {"readiness", "align"}
    assert "suite" in jobs["suite-exclusive"]["needs"]
    assert {"suite", "suite-exclusive"} <= set(jobs["rerun"]["needs"])
    assert "rerun" in jobs["rerun-exclusive"]["needs"]


def test_every_test_runs_the_candidates_code():
    for job in CANDIDATE_CHECKOUT_JOBS:
        checkouts = [step for step in _steps(job) if str(step.get("uses", "")).startswith("actions/checkout@")]
        assert any(
            step.get("with", {}).get("ref") == "${{ inputs.candidate_commit }}"
            and step["with"].get("path") == "candidate"
            for step in checkouts
        ), job


def test_the_shards_come_from_the_shard_definition_and_run_in_parallel_per_instance():
    jobs = _jobs()
    suite = jobs["suite"]["strategy"]
    assert suite["fail-fast"] is False
    assert suite["matrix"]["instance"] == ["candidate", "baseline"]
    assert suite["matrix"]["shard"] == "${{ fromJSON(needs.readiness.outputs.shards) }}"
    exclusive = jobs["suite-exclusive"]["strategy"]
    assert exclusive["matrix"]["instance"] == ["candidate", "baseline"]
    assert exclusive["matrix"]["shard"] == "${{ fromJSON(needs.readiness.outputs.exclusive) }}"
    plan = next(step for step in _steps("readiness") if step.get("id") == "plan")
    assert "shards.py matrix" in plan["run"]
    assert "shards.py exclusive" in plan["run"]


def test_the_exclusive_shards_run_after_every_parallel_shard_even_when_one_failed():
    job = _jobs()["suite-exclusive"]
    assert "suite" in job["needs"]
    assert "!cancelled()" in job["if"]


def test_every_shard_has_its_own_run_id_with_role_and_shard():
    for job in ("suite", "suite-exclusive"):
        run_id = _jobs()[job]["env"]["AGNES_RC_RUN_ID"]
        assert "github.run_id" in run_id
        assert "github.run_attempt" in run_id
        assert "'cand'" in run_id
        assert "'base'" in run_id
        assert "matrix.shard.shard" in run_id
    for job in ("rerun", "rerun-exclusive"):
        assert _jobs()[job]["env"]["AGNES_RC_RUN_ID"].endswith("-rerun${{ matrix.shard.shard }}")


@pytest.mark.parametrize("job", ["suite", "suite-exclusive", "rerun", "rerun-exclusive"])
@pytest.mark.parametrize("instance", ["candidate", "baseline"])
def test_every_run_id_the_jobs_seed_under_is_one_the_purge_accepts(job, instance):
    from tests.remote._config import RUN_PREFIX_RE

    role = "cand" if instance == "candidate" else "base"
    template = _jobs()[job]["env"]["AGNES_RC_RUN_ID"]
    run_id = (
        template.replace("${{ github.run_id }}", "42408133883")
        .replace("${{ github.run_attempt }}", "1")
        .replace("${{ matrix.instance == 'candidate' && 'cand' || 'base' }}", role)
        .replace("${{ matrix.shard.shard }}", "content")
    )
    passes = ("1", "2") if job.startswith("rerun") else ("",)
    for suffix in passes:
        assert RUN_PREFIX_RE.match(f"rcqa-{run_id}{suffix}-"), run_id + suffix


def test_the_reruns_follow_the_shards_and_the_exclusive_ones_run_alone_after_them():
    jobs = _jobs()
    assert jobs["rerun"]["strategy"]["matrix"]["shard"] == "${{ fromJSON(needs.readiness.outputs.shards) }}"
    assert jobs["rerun-exclusive"]["strategy"]["matrix"]["shard"] == (
        "${{ fromJSON(needs.readiness.outputs.exclusive) }}"
    )
    for job in ("rerun", "rerun-exclusive"):
        assert jobs[job]["env"]["RESULT_DIR"] == "rc-out/s4/rerun/${{ matrix.instance }}/${{ matrix.shard.shard }}"
        download = next(step for step in _steps(job) if step.get("name") == "Download the candidate's shard results")
        names = [step.get("name") for step in _steps(job)]
        assert names.index("Install PyYAML") < names.index("List the failures of the candidate in this shard")
        assert download["with"]["pattern"] == "rc-regression-s3-candidate-${{ matrix.shard.shard }}"


@pytest.mark.parametrize("job", ["rerun", "rerun-exclusive"])
def test_each_rerun_pass_seeds_under_its_own_run_id_and_the_purge_clears_both(job):
    steps = {step.get("id"): step for step in _steps(job)}
    assert steps["pass1"]["env"]["AGNES_RC_RUN_ID"] == "${{ env.AGNES_RC_RUN_ID }}1"
    assert steps["pass2"]["env"]["AGNES_RC_RUN_ID"] == "${{ env.AGNES_RC_RUN_ID }}2"
    purge = next(step for step in _steps(job) if step.get("name") == "Remove what the re-run left on the instance")
    assert "for pass in 1 2" in purge["run"]
    assert 'AGNES_RC_RUN_ID="${AGNES_RC_RUN_ID}${pass}"' in purge["run"]


@pytest.mark.parametrize("job", ["rerun", "rerun-exclusive"])
def test_the_second_rerun_pass_needs_a_first_pass_that_finished(job):
    pass2 = next(step for step in _steps(job) if step.get("id") == "pass2")
    assert pass2["if"].startswith("steps.pass1.outcome == 'success' && ")


def test_the_candidate_is_run_with_the_final_scope():
    for job in ("suite", "suite-exclusive"):
        pytest_step = next(step for step in _steps(job) if step.get("id") == "pytest")
        assert pytest_step["working-directory"] == "candidate"
        assert pytest_step["timeout-minutes"] == "${{ fromJSON(env.RC_TEST_TIMEOUT_MINUTES) }}"
        assert pytest_step["env"]["AGNES_RC_LLM"] == "${{ env.RC_LLM }}"
        assert pytest_step["env"]["AGNES_RC_VOLUME"] == "${{ env.RC_VOLUME }}"
        assert '-m "${SHARD_MARKERS}"' in pytest_step["run"]
    env = _workflow()["env"]
    assert env["RC_LLM"] == "1"
    assert env["RC_VOLUME"] == "heavy"
    assert env["RC_UI_BROWSERS"] == "chromium,firefox,webkit"


def test_the_codex_shard_installs_the_pinned_cli():
    install = next(step for step in _steps("suite") if step.get("name") == "Install the Codex CLI")
    assert install["if"] == "matrix.shard.shard == 'codex'"
    assert "@openai/codex@${RC_CODEX_VERSION}" in install["run"]
    assert _workflow()["env"]["RC_CODEX_VERSION"] == "0.159.0"


@pytest.mark.parametrize("name", NAMES)
def test_permissions_are_read_only(name):
    workflow = _workflow(name)
    assert workflow["permissions"] == {"contents": "read"}
    allowed_writes = {"actions"} if name == DAILY else set()
    for key, job in workflow["jobs"].items():
        for scope, level in (job.get("permissions") or {}).items():
            assert level == "read" or scope in allowed_writes, f"{name}:{key} asks for {scope}: {level}"


@pytest.mark.parametrize("name", NAMES)
def test_inputs_and_secrets_reach_shells_only_through_the_environment(name):
    for key, job in _workflow(name)["jobs"].items():
        for step in job.get("steps", []):
            script = step.get("run", "")
            assert "${{" not in script, f"{name}:{key}:{step.get('name')}"


@pytest.mark.parametrize("name", NAMES)
def test_every_job_has_a_timeout(name):
    for key, job in _workflow(name)["jobs"].items():
        assert isinstance(job.get("timeout-minutes"), int), f"{name}:{key}"


def test_the_pyyaml_pin_matches_the_lock():
    lock = (ROOT / "uv.lock").read_text()
    locked = re.search(r'name = "pyyaml"\nversion = "([^"]+)"', lock).group(1)
    assert _workflow()["env"]["RC_PYYAML_VERSION"] == locked


def test_every_job_that_runs_tests_purges_what_it_seeded_even_after_a_failure():
    for job in TEST_JOBS:
        purges = [step for step in _steps(job) if "tests.remote._purge" in step.get("run", "")]
        assert purges, job
        for step in purges:
            assert str(step["if"]).startswith("always()"), f"{job}:{step.get('name')}"
            assert step["continue-on-error"] is True


@pytest.mark.parametrize("job", TEST_JOBS)
def test_a_report_is_redacted_and_deleted_when_it_cannot_be_cleared_before_upload(job):
    steps = _steps(job)
    scan = _index(steps, lambda step: step.get("id") == "scan")
    upload = _index(steps, lambda step: str(step.get("uses", "")).startswith(UPLOAD))
    assert scan < upload
    assert steps[scan]["if"] == "always()"
    script = steps[scan]["run"]
    assert "scan_secrets.py --redact-in-place" in script
    assert 'rm -f "${report}"' in script
    assert "status=leaked" in script
    assert script.index("--redact-in-place") < script.index("rm -f")


def test_every_artifact_is_named_for_its_stage():
    for key in _jobs():
        for step in _uploads(key):
            name = step["with"]["name"]
            assert name.startswith("rc-regression-") or name == "rc-last-green", f"{key}: {name}"


def test_the_stage_artifacts_carry_the_layout_the_semaphore_reads():
    assert _uploads("readiness")[0]["with"]["name"] == "rc-regression-s0"
    assert _uploads("align")[0]["with"]["name"] == "rc-regression-s1"
    assert _uploads("suite")[0]["with"]["name"] == "rc-regression-s3-${{ matrix.instance }}-${{ matrix.shard.shard }}"
    assert _uploads("suite-exclusive")[0]["with"]["name"] == (
        "rc-regression-s3-${{ matrix.instance }}-${{ matrix.shard.shard }}"
    )
    for job in ("rerun", "rerun-exclusive"):
        assert _uploads(job)[0]["with"]["name"] == "rc-regression-s4-${{ matrix.instance }}-${{ matrix.shard.shard }}"
    download = next(step for step in _steps("semaphore") if step.get("id") == "stages_artifact")
    assert download["with"]["pattern"] == "rc-regression-*"
    assert download["with"]["merge-multiple"] is True


def test_the_semaphore_posts_once_and_tells_telemetry_the_regression_suite():
    scripts = [
        step.get("run", "")
        for job in _jobs().values()
        for step in job["steps"]
        if "slack_message.py" in step.get("run", "")
    ]
    assert len(scripts) == 1
    assert [
        key for key, job in _jobs().items() if any("slack_message.py" in s.get("run", "") for s in job["steps"])
    ] == ["semaphore"]
    steps = _steps("semaphore")
    telemetry = next(step for step in steps if str(step.get("uses", "")).startswith("keboola/test-telemetry-action@"))
    assert telemetry["with"]["suite"] == "rc-regression"
    assert telemetry["if"] == "always()"


def test_last_green_is_kept_only_for_a_green_verdict():
    keep = next(step for step in _steps("semaphore") if step.get("name") == "Keep the last green digest")
    assert keep["with"]["name"] == "rc-last-green"
    assert "steps.verdict.outputs.verdict == 'GREEN'" in keep["if"]
    assert "inputs.target == 'rc-qa'" in keep["if"]


def test_telemetry_gets_per_test_rows_only_after_its_own_scan_passed():
    steps = _steps("semaphore")
    scan = _index(steps, lambda step: step.get("id") == "report_scan")
    telemetry = _index(steps, lambda step: str(step.get("uses", "")).startswith("keboola/test-telemetry-action@"))
    assert scan < telemetry
    scan_step = steps[scan]
    assert scan_step["if"] == "always()"
    lines = scan_step["run"].splitlines()
    clean_line = next(i for i, line in enumerate(lines) if "status=clean" in line)
    assert "scripts/rc/scan_secrets.py semaphore/candidate-junit.xml; then" in lines[clean_line - 1]
    assert sum("status=clean" in line for line in lines) == 1
    inputs = steps[telemetry]["with"]
    assert inputs["report-path"] == "semaphore/candidate-junit.xml"
    assert inputs["artifacts-safe"] == "${{ steps.report_scan.outputs.status == 'clean' }}"
    assert "hashFiles" not in json.dumps(steps[telemetry])


def test_the_summary_is_scanned_before_it_is_shown():
    step = next(step for step in _steps("semaphore") if step.get("name") == "Write the run summary")
    assert "scan_secrets.py semaphore/summary.md" in step["run"]
    assert "rm -f semaphore/summary.md" in step["run"]


def _rc_run_scripts():
    for path in sorted(WORKFLOWS.glob("rc-*.yml")):
        for key, job in _workflow(path.name)["jobs"].items():
            for step in job.get("steps", []):
                if "run" in step:
                    yield f"{path.name}:{key}:{step.get('name')}", step["run"].replace("\\\n", " ")


def test_the_rc_workflows_are_scanned():
    assert {name.split(":")[0] for name, _ in _rc_run_scripts()} == {*NAMES, BROWSERS}


def test_the_regression_and_the_browser_workflow_name_the_same_repository():
    assert _workflow(NAME)["env"]["RC_BROWSER_REPOSITORY"] == _workflow(BROWSERS)["env"]["RC_BROWSER_REPOSITORY"]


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


def test_every_matrix_shard_key_the_workflow_reads_exists_in_the_shard_matrix():
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("rc_shards_under_test", ROOT / "scripts" / "rc" / "shards.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["rc_shards_under_test"] = module
    spec.loader.exec_module(module)
    rows = module.entries(module.load_shards(), exclusive=False) + module.entries(module.load_shards(), exclusive=True)
    keys = set(rows[0])
    used = set(re.findall(r"matrix\.shard\.([a-z_]+)", (WORKFLOWS / NAME).read_text()))
    assert used
    assert used <= keys, used - keys


def test_the_runner_context_is_not_used_where_a_job_cannot_read_it():
    workflow = _workflow()
    assert "runner." not in json.dumps(workflow.get("env", {}))
    for key, job in workflow["jobs"].items():
        for field in ("env", "if", "timeout-minutes", "strategy", "runs-on", "concurrency", "name"):
            assert "runner." not in json.dumps(job.get(field, "")), f"{key}.{field}"


def test_the_shards_come_from_the_candidates_tree_and_are_checked_in_readiness():
    steps = _steps("readiness")
    carries = _index(steps, lambda step: step.get("id") == "carries")
    assert "tests/remote/shards.yaml" in steps[carries]["run"]
    assert _index(steps, lambda step: step.get("name") == "Check out the candidate's tests") < carries
    assert carries < _index(steps, lambda step: step.get("id") == "plan")
    record = next(step for step in steps if step.get("name") == "Record the readiness")
    assert '"${CARRIES}"' in record["run"] and '!= "skipped"' in record["run"]
    plan = next(step for step in steps if step.get("id") == "plan")
    assert "candidate/tests/remote/shards.yaml" in plan["run"]
    check = next(step for step in steps if step.get("id") == "shard_check")
    assert check["working-directory"] == "candidate"
    assert "shards.py check" in check["run"]
    colour = next(step for step in _steps("semaphore") if step.get("id") == "verdict")
    assert "stages/shards.yaml" in colour["run"]


def test_a_pending_restart_is_named_in_the_alignment_record_and_nothing_is_restarted():
    steps = _steps("align")
    compare = next(step for step in steps if step.get("id") == "compare")
    assert '"profile applied, restart pending on " + $target' in compare["run"]
    assert "restart pending on qa-baseline" in compare["run"]
    assert "restart" not in " ".join(step.get("run", "") for step in steps if step.get("id") != "compare").replace(
        "restart pending", ""
    )


def test_a_bad_junit_still_reaches_the_semaphore_and_slack():
    steps = _steps("semaphore")
    scan = next(step for step in steps if step.get("id") == "report_scan")
    assert "|| rm -f semaphore/candidate-junit.xml" in scan["run"]
    assert next(step for step in steps if step.get("id") == "verdict")["if"] == "always()"
    checkout = steps[0]
    assert checkout["with"]["persist-credentials"] is False


def test_no_job_can_mint_an_identity_token():
    workflow = _workflow()
    assert "id-token" not in (workflow.get("permissions") or {})
    for key, job in workflow["jobs"].items():
        assert "id-token" not in (job.get("permissions") or {}), key


def test_the_baseline_must_not_run_the_candidate_and_its_tests_come_from_its_build():
    steps = _steps("readiness")
    prev = next(step for step in steps if step.get("id") == "prev")
    assert '"${build_tag}" == "${CANDIDATE_TAG}"' in prev["run"]
    assert "gh run view" in prev["run"]
    previous = next(step for step in steps if step.get("id") == "previous_checkout")
    assert previous["with"]["ref"] == "${{ steps.prev.outputs.ref }}"


FINISHED_SHARD = '{"pytest_exit": "1", "scan": "clean"}'


def _rerun_junit(path: Path, outcomes: dict[str, str]) -> None:
    bodies = {"passed": "", "failed": '<failure message="boom">x</failure>'}
    cases = "".join(
        f'<testcase classname="tests.remote.test_x" name="{name}">{bodies[outcome]}</testcase>'
        for name, outcome in outcomes.items()
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'<testsuites><testsuite name="s">{cases}</testsuite></testsuites>')


@functools.cache
def _bash_has_mapfile() -> bool:
    return subprocess.run(["bash", "-c", "type mapfile"], capture_output=True, check=False).returncode == 0


def _run_step(job: str, step_id: str, cwd: Path, instance: str) -> str:
    script = next(step for step in _steps(job) if step.get("id") == step_id)["run"]
    if "mapfile" in script and not _bash_has_mapfile():
        pytest.skip("the step uses mapfile, which needs bash 4 or newer on PATH; macOS ships bash 3.2")
    bin_dir = cwd / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("python", "python3"):
        (bin_dir / name).write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        (bin_dir / name).chmod(0o755)
    pytest_stub = bin_dir / "pytest"
    pytest_stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "${GITHUB_WORKSPACE}/pytest-args.txt"\n')
    pytest_stub.chmod(0o755)
    output = cwd / "github-output.txt"
    output.write_text("")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_WORKSPACE": str(cwd),
        "GITHUB_OUTPUT": str(output),
        "INSTANCE": instance,
        "SHARD": "api",
    }
    subprocess.run(["bash", "-e", "-c", script], cwd=cwd, env=env, check=True)
    return output.read_text()


@pytest.mark.parametrize("job", ["rerun", "rerun-exclusive"])
@pytest.mark.parametrize(
    ("instance", "first_pass", "second_pass"),
    [
        ("candidate", ["test_a", "test_b", "test_c"], ["test_b", "test_c"]),
        ("baseline", ["test_a", "test_c"], ["test_a"]),
    ],
)
def test_reruns_skip_the_nodes_whose_outcome_is_already_settled(tmp_path, job, instance, first_pass, second_pass):
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    shard = tmp_path / "shard-results" / "s3"
    _rerun_junit(
        shard / "candidate" / "api" / "junit.xml", {"test_a": "failed", "test_b": "failed", "test_c": "failed"}
    )
    (shard / "candidate" / "api" / "outcome.json").write_text(FINISHED_SHARD)
    _rerun_junit(shard / "baseline" / "api" / "junit.xml", {"test_a": "passed", "test_b": "failed", "test_c": "passed"})
    (shard / "baseline" / "api" / "outcome.json").write_text('{"pytest_exit": "1", "scan": "clean"}')
    listed = _run_step(job, "failed", tmp_path, instance)
    nodes = (tmp_path / "failed-nodes.txt").read_text().split()
    assert nodes == [f"tests/remote/test_x.py::{name}" for name in first_pass]
    assert f"count={len(first_pass)}" in listed
    _rerun_junit(tmp_path / "passes" / "pass-1.xml", {"test_a": "passed", "test_b": "failed", "test_c": "failed"})
    assert "exit=0" in _run_step(job, "pass2", tmp_path, instance)
    assert (tmp_path / "pytest-args.txt").read_text().split()[: len(second_pass)] == [
        f"tests/remote/test_x.py::{name}" for name in second_pass
    ]


@pytest.mark.parametrize("job", ["rerun", "rerun-exclusive"])
@pytest.mark.parametrize("outcome", [None, '{"pytest_exit": "", "scan": "clean"}'])
def test_an_unfinished_baseline_shard_settles_nothing_and_every_candidate_failure_reruns(tmp_path, job, outcome):
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    shard = tmp_path / "shard-results" / "s3"
    _rerun_junit(shard / "candidate" / "api" / "junit.xml", {"test_a": "failed", "test_b": "failed"})
    (shard / "candidate" / "api" / "outcome.json").write_text(FINISHED_SHARD)
    _rerun_junit(shard / "baseline" / "api" / "junit.xml", {"test_a": "failed"})
    if outcome is not None:
        (shard / "baseline" / "api" / "outcome.json").write_text(outcome)
    assert "count=2" in _run_step(job, "failed", tmp_path, "baseline")


@pytest.mark.parametrize("job", ["rerun", "rerun-exclusive"])
@pytest.mark.parametrize(("instance", "settled"), [("candidate", "passed"), ("baseline", "failed")])
def test_a_first_pass_that_settles_everything_skips_the_second_and_still_finishes(tmp_path, job, instance, settled):
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    _rerun_junit(tmp_path / "shard-results" / "s3" / "candidate" / "api" / "junit.xml", {"test_a": "failed"})
    (tmp_path / "shard-results" / "s3" / "candidate" / "api" / "outcome.json").write_text(FINISHED_SHARD)
    _run_step(job, "failed", tmp_path, instance)
    _rerun_junit(tmp_path / "passes" / "pass-1.xml", {"test_a": settled})
    assert "exit=0" in _run_step(job, "pass2", tmp_path, instance)
    assert not (tmp_path / "pytest-args.txt").exists()
    assert not (tmp_path / "passes" / "pass-2.xml").exists()


@pytest.mark.parametrize("job", ["rerun", "rerun-exclusive"])
@pytest.mark.parametrize("instance", ["candidate", "baseline"])
def test_an_unfinished_candidate_shard_reruns_nothing(tmp_path, job, instance):
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    shard = tmp_path / "shard-results" / "s3" / "candidate" / "api"
    _rerun_junit(shard / "junit.xml", {"test_a": "failed"})
    (shard / "outcome.json").write_text('{"pytest_exit": "2", "scan": "clean"}')
    assert "count=0" in _run_step(job, "failed", tmp_path, instance)
