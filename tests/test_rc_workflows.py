from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
NAME = "rc-regression.yml"
NAMES = (NAME,)
UPLOAD = "actions/upload-artifact@"
TEST_JOBS = ("upgrade", "suite", "suite-exclusive", "rerun")
CANDIDATE_CHECKOUT_JOBS = ("readiness", "align", "upgrade", "suite", "suite-exclusive", "rerun")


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
    assert set(inputs) == {"candidate_tag", "candidate_digest", "candidate_commit"}
    assert all(spec["required"] is True for spec in inputs.values())
    assert workflow["run-name"] == "Release regression ${{ inputs.candidate_tag }}"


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
    assert jobs["upgrade"]["needs"] == ["readiness"]
    assert set(jobs["suite"]["needs"]) == {"readiness", "align"}
    assert "suite" in jobs["suite-exclusive"]["needs"]
    assert {"suite", "suite-exclusive"} <= set(jobs["rerun"]["needs"])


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
    assert _jobs()["rerun"]["env"]["AGNES_RC_RUN_ID"].endswith("-rerun")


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
def test_permissions_are_read_only_except_where_a_job_says_why(name):
    workflow = _workflow(name)
    assert workflow["permissions"] == {"contents": "read"}
    allowed = {"upgrade": {"id-token": "write"}}
    for key, job in workflow["jobs"].items():
        for scope, level in (job.get("permissions") or {}).items():
            if allowed.get(key, {}).get(scope) == level:
                continue
            assert level == "read", f"{name}:{key} asks for {scope}: {level}"


def test_only_the_upgrade_job_authenticates_to_the_registry():
    for key, job in _jobs().items():
        uses = [str(step.get("uses", "")) for step in job["steps"]]
        authenticates = any(item.startswith("google-github-actions/auth@") for item in uses)
        assert authenticates == (key == "upgrade"), key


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


def test_the_upgrade_purges_the_seed_and_the_tests_under_their_own_run_ids():
    scripts = " ".join(step.get("run", "") for step in _steps("upgrade"))
    assert "-upg-seed" in scripts
    assert "-upg-fast" in scripts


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


def test_the_upgrade_record_is_scanned_before_it_is_uploaded():
    steps = _steps("upgrade")
    record = _index(steps, lambda step: step.get("id") == "record")
    upload = _index(steps, lambda step: str(step.get("uses", "")).startswith(UPLOAD))
    assert record < upload
    assert "scan_secrets.py --redact-in-place" in steps[record]["run"]
    assert 'rm -f "${OUT}/s2/upgrade.json"' in steps[record]["run"]


def test_every_artifact_is_named_for_its_stage():
    for key in _jobs():
        for step in _uploads(key):
            name = step["with"]["name"]
            assert name.startswith("rc-regression-") or name == "rc-last-green", f"{key}: {name}"


def test_the_stage_artifacts_carry_the_layout_the_semaphore_reads():
    assert _uploads("readiness")[0]["with"]["name"] == "rc-regression-s0"
    assert _uploads("align")[0]["with"]["name"] == "rc-regression-s1"
    assert _uploads("upgrade")[0]["with"]["name"] == "rc-regression-s2"
    assert _uploads("suite")[0]["with"]["name"] == "rc-regression-s3-${{ matrix.instance }}-${{ matrix.shard.shard }}"
    assert _uploads("suite-exclusive")[0]["with"]["name"] == (
        "rc-regression-s3-${{ matrix.instance }}-${{ matrix.shard.shard }}"
    )
    assert _uploads("rerun")[0]["with"]["name"] == "rc-regression-s4-${{ matrix.instance }}"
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


def test_the_upgrade_starts_from_the_exact_previous_release_and_ends_on_the_candidate_digest():
    text = (WORKFLOWS / NAME).read_text()
    for moving in (":stable", ":daily", ":rapid", ":latest", ":standard"):
        assert moving not in text, moving
    refs = next(step for step in _steps("upgrade") if step.get("id") == "refs")
    assert '/agnes"' in refs["run"]
    assert "${repo}:v${PREV_VERSION}" in refs["run"]
    assert "${repo}@${CANDIDATE_DIGEST}" in refs["run"]
    assert _jobs()["upgrade"]["env"]["PREV_VERSION"] == "${{ needs.readiness.outputs.prev_version }}"
    prev = next(step for step in _steps("readiness") if step.get("id") == "prev")
    assert "version-qa-baseline.json" in prev["run"]
    assert '.version // ""' in prev["run"]


def test_the_upgrade_goes_previous_seed_swap_diff_in_that_order():
    steps = _steps("upgrade")
    order = ["up", "mint", "seed", "before", "swap", "after", "diff", "pytest"]
    positions = [_index(steps, lambda step, i=i: step.get("id") == i) for i in order]
    assert positions == sorted(positions)
    seed = steps[positions[order.index("seed")]]
    assert "_seed --keep" in seed["run"]
    pytest_step = steps[positions[order.index("pytest")]]
    assert '"remote_fast or disposable"' in pytest_step["run"]
    assert pytest_step["env"]["AGNES_RC_DISPOSABLE"] == "1"


def test_the_stack_credentials_are_generated_in_the_job_masked_and_never_uploaded():
    text = (WORKFLOWS / NAME).read_text()
    assert not re.search(r"AGNES_RC_(PG_PASSWORD|JWT_SECRET|VAULT_KEY|ADMIN_PASSWORD|RUNNER_TOKEN)", text)
    job = _jobs()["upgrade"]
    assert "${{ secrets." not in json.dumps(job)
    mint = next(step for step in job["steps"] if step.get("id") == "mint")
    assert "::add-mask::" in mint["run"]
    assert "> /dev/null" in mint["run"]
    for step in job["steps"]:
        if str(step.get("uses", "")).startswith(UPLOAD):
            assert step["with"]["path"] == "${{ env.OUT }}"
    assert "RC_STACK_ENV" not in job["env"]
    stack = (ROOT / "scripts" / "rc" / "stack.sh").read_text()
    write_state = stack[stack.index("write_state() {") : stack.index("require_state() {")]
    assert write_state.index("::add-mask::") < write_state.index('> "${STATE_FILE}"')
    assert "GITHUB_ACTIONS" in write_state


def test_the_images_come_from_the_private_registries():
    job = _jobs()["upgrade"]
    assert job["env"]["AGNES_RC_POSTGRES_IMAGE"] == "${{ vars.RC_STACK_POSTGRES_IMAGE }}"
    refs = next(step for step in job["steps"] if step.get("id") == "refs")
    assert "-docker.pkg.dev/" in refs["run"]
    login = next(step for step in job["steps"] if str(step.get("uses", "")).startswith("docker/login-action@"))
    assert login["with"]["registry"] == "${{ vars.AR_LOCATION }}-docker.pkg.dev"
    text = (WORKFLOWS / NAME).read_text()
    assert "docker.io" not in text
    assert "ghcr.io" not in text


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
    assert "restart pending on rc-qa" in compare["run"]
    assert "restart pending on qa-baseline" in compare["run"]
    assert "restart" not in " ".join(step.get("run", "") for step in steps if step.get("id") != "compare").replace(
        "restart pending", ""
    )


def test_the_candidate_is_pulled_before_the_swap_and_a_pull_failure_is_not_an_upgrade_failure():
    steps = _steps("upgrade")
    pull = _index(steps, lambda step: step.get("id") == "pull")
    assert pull < _index(steps, lambda step: step.get("id") == "up")
    assert "continue-on-error" not in steps[pull]
    assert "docker pull" in steps[pull]["run"]
    record = next(step for step in steps if step.get("id") == "record")
    assert "steps.before.outcome == 'success'" in record["if"]


def test_the_upgrade_tests_time_out_before_the_job_does():
    job = _jobs()["upgrade"]
    pytest_step = next(step for step in job["steps"] if step.get("id") == "pytest")
    env = _workflow()["env"]
    assert pytest_step["timeout-minutes"] == "${{ fromJSON(env.RC_UPGRADE_TEST_TIMEOUT_MINUTES) }}"
    assert int(env["RC_UPGRADE_TEST_TIMEOUT_MINUTES"]) < job["timeout-minutes"]


def test_a_bad_junit_still_reaches_the_semaphore_and_slack():
    steps = _steps("semaphore")
    scan = next(step for step in steps if step.get("id") == "report_scan")
    assert "|| rm -f semaphore/candidate-junit.xml" in scan["run"]
    assert next(step for step in steps if step.get("id") == "verdict")["if"] == "always()"
    checkout = steps[0]
    assert checkout["with"]["persist-credentials"] is False
