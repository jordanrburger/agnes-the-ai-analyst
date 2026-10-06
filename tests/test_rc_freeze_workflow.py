from __future__ import annotations

import importlib
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
RC_DIR = ROOT / "scripts" / "rc"
if str(RC_DIR) not in sys.path:
    sys.path.insert(0, str(RC_DIR))

gate = importlib.import_module("clock_gate")

WORKFLOW_FILE = "rc-freeze.yml"
PYYAML_KEY_FOR_BARE_ON = True
FLEET_RC_CUT_REQUIRED_INPUTS = {"night", "candidate_tag", "candidate_digest", "candidate_commit"}


def _workflow() -> dict:
    data = yaml.safe_load((ROOT / ".github" / "workflows" / WORKFLOW_FILE).read_text())
    data["on"] = data.pop(PYYAML_KEY_FOR_BARE_ON)
    return data


WORKFLOW = _workflow()
JOBS = WORKFLOW["jobs"]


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


def _cron_times() -> list[tuple[int, int]]:
    times: list[tuple[int, int]] = []
    for entry in WORKFLOW["on"]["schedule"]:
        minute, hour, dom, month, dow = entry["cron"].split()
        assert (dom, month, dow) == ("*", "*", "*"), "every night"
        times += [(h, m) for h in _expand(hour, 23) for m in _expand(minute, 59)]
    return times


def test_crons_avoid_the_full_hour():
    assert all(minute != 0 for _, minute in _cron_times())


@pytest.mark.parametrize(
    "night",
    [
        pytest.param(date(2026, 7, 15), id="summer CEST"),
        pytest.param(date(2026, 12, 15), id="winter CET"),
        pytest.param(date(2026, 10, 25), id="clocks go back, 02:00-02:59 twice"),
        pytest.param(date(2027, 3, 28), id="clocks spring forward, no 02:00-02:59"),
    ],
)
def test_crons_put_several_runs_the_gate_accepts_inside_the_window(night):
    window = gate.parse_window(WORKFLOW["env"]["RC_WINDOW"])
    accepted = []
    for day in (night - timedelta(days=1), night):
        for hour, minute in _cron_times():
            moment = datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)
            local = moment.astimezone(gate.NIGHT_TZ)
            if gate.night_at(moment, gate.NIGHT_TZ, gate.NIGHT_OFFSET_HOURS) == night and window.contains(local.time()):
                accepted.append(local)
    assert len(accepted) >= 3, (night, accepted)


def test_the_window_is_the_freeze_window():
    assert WORKFLOW["env"]["RC_WINDOW"] == "00:30-02:59"


def test_the_gate_job_is_the_one_the_watchdog_skips_and_asks_about_this_workflow():
    assert JOBS["gate"]["name"] in gate.GATE_JOBS
    clock = next(step for step in JOBS["gate"]["steps"] if step.get("id") == "clock")
    assert clock["if"] == "github.event_name == 'schedule'"
    assert clock["run"] == (
        f'python3 scripts/rc/clock_gate.py --window "${{RC_WINDOW}}" --workflow {WORKFLOW_FILE} '
        '--work-job "${RC_WORK_JOB}" --work-step "${RC_WORK_STEP}"'
    )
    assert clock["env"] == {"GH_TOKEN": "${{ github.token }}"}


def test_a_freeze_counts_as_done_once_it_started_the_fleet_cut():
    env = JOBS["gate"]["env"]
    assert env["RC_WORK_JOB"] == JOBS["freeze"]["name"]
    assert env["RC_WORK_STEP"] == _freeze_steps()[-1]["name"]


DISPATCH_CALL = (
    'if ! answer="$(gh api --method POST "repos/${FLEET_REPO}/actions/workflows/${RC_CUT_WORKFLOW}/dispatches"'
)


def test_a_failed_dispatch_names_the_fleet_workflow_shows_what_gh_said_and_fails():
    script = _freeze_steps()[-1]["run"]
    assert script.index(DISPATCH_CALL) < script.index("::error::could not start ${RC_CUT_WORKFLOW} in ${FLEET_REPO}")
    error = script.split("::error::could not start", 1)[1]
    assert '2>&1)"; then' in script
    assert error.splitlines()[0].startswith(" ${RC_CUT_WORKFLOW} in ${FLEET_REPO}: ${answer//[$'\\r\\n']/ };")
    assert "exit 1" in error


def test_fleet_is_dispatched_through_the_rest_endpoint_on_a_configured_ref():
    script = _freeze_steps()[-1]["run"]
    assert DISPATCH_CALL in script
    assert '-f ref="${RC_CUT_REF}"' in script
    assert WORKFLOW["env"]["RC_CUT_REF"] == "main"
    assert "gh workflow run" not in script


def test_a_manual_run_names_its_night_and_checks_it():
    night = WORKFLOW["on"]["workflow_dispatch"]["inputs"]["night"]
    assert night["required"] is True
    assert "night={0}" in WORKFLOW["run-name"]
    manual = next(step for step in JOBS["gate"]["steps"] if step.get("id") == "manual")
    assert 'scripts/rc/candidate.py check --night "${NIGHT}"' in manual["run"]


def test_a_manual_run_is_refused_for_a_night_already_handed_to_fleet():
    manual = next(step for step in JOBS["gate"]["steps"] if step.get("id") == "manual")
    script = manual["run"]
    gate_call = (
        f'python3 scripts/rc/clock_gate.py --night "${{NIGHT}}" --workflow {WORKFLOW_FILE} \\\n'
        '  --work-job "${RC_WORK_JOB}" --work-step "${RC_WORK_STEP}"'
    )
    assert gate_call in script
    assert script.index("candidate.py check") < script.index("clock_gate.py")
    assert script.startswith("set -euo pipefail\n")
    assert "GITHUB_OUTPUT" not in script
    assert manual["env"] == {"GH_TOKEN": "${{ github.token }}", "NIGHT": "${{ inputs.night }}"}


def test_the_freeze_runs_only_when_the_gate_says_so():
    freeze = JOBS["freeze"]
    assert freeze["needs"] == "gate"
    assert freeze["if"] == "needs.gate.outputs.run == 'true'"
    assert freeze["env"]["NIGHT"] == "${{ needs.gate.outputs.night }}"


def _freeze_steps() -> list[dict]:
    return JOBS["freeze"]["steps"]


def test_a_missing_fleet_token_fails_before_any_work():
    steps = _freeze_steps()
    check = steps[1]
    assert check["env"] == {"RC_CHAIN_TO_FLEET": "${{ secrets.RC_CHAIN_TO_FLEET }}"}
    assert "RC_CHAIN_TO_FLEET is not set" in check["run"]
    assert "exit 1" in check["run"]


def test_the_candidate_is_kept_as_the_rc_candidate_artifact():
    upload = next(step for step in _freeze_steps() if str(step.get("uses", "")).startswith("actions/upload-artifact@"))
    assert upload["with"]["name"] == "rc-candidate"
    assert upload["with"]["path"].endswith("/candidate.json")
    assert upload["with"]["if-no-files-found"] == "error"


def test_fleet_is_dispatched_last_with_exactly_its_inputs_and_the_chain_token():
    steps = _freeze_steps()
    dispatch = steps[-1]
    assert dispatch["env"]["GH_TOKEN"] == "${{ secrets.RC_CHAIN_TO_FLEET }}"
    script = dispatch["run"]
    assert DISPATCH_CALL in script
    assert set(re.findall(r'-f "inputs\[(\w+)\]=', script)) == FLEET_RC_CUT_REQUIRED_INPUTS
    shapes_checked_at = script.index("scripts/rc/candidate.py check")
    sent_at = script.index("gh api")
    assert shapes_checked_at < sent_at
    assert WORKFLOW["env"]["FLEET_REPO"] == "keboola/agnes-fleet"
    assert WORKFLOW["env"]["RC_CUT_WORKFLOW"] == "rc-cut.yml"
    ids = [step.get("id") for step in steps]
    assert ids.index("candidate") < len(steps) - 1


def test_the_candidate_step_reads_the_channel_tag_from_this_repositorys_image():
    step = next(step for step in _freeze_steps() if step.get("id") == "candidate")
    assert "scripts/rc/candidate.py freeze" in step["run"]
    assert '--image "ghcr.io/${GITHUB_REPOSITORY}"' in step["run"]
    assert '--channel "${RC_SOURCE_CHANNEL}"' in step["run"]
    assert WORKFLOW["env"]["RC_SOURCE_CHANNEL"] == "rapid"


def test_permissions_are_minimal():
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert JOBS["gate"]["permissions"] == {"contents": "read", "actions": "read"}
    assert JOBS["freeze"]["permissions"] == {"contents": "read", "packages": "read"}
    assert JOBS["alert"]["permissions"] == {"contents": "read", "actions": "read", "checks": "read"}


def test_inputs_and_secrets_reach_shells_only_through_the_environment():
    for key, job in JOBS.items():
        for step in job.get("steps", []):
            script = step.get("run", "")
            assert not re.search(r"\$\{\{\s*(inputs|secrets|needs|steps|vars|github)\.", script), (
                f"{key}:{step.get('name')}"
            )


def test_every_job_has_a_timeout():
    for key, job in JOBS.items():
        assert isinstance(job.get("timeout-minutes"), int), key


def test_checkouts_keep_no_credentials():
    for job in JOBS.values():
        for step in job["steps"]:
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False


def test_one_freeze_at_a_time():
    assert WORKFLOW["concurrency"] == {"group": "rc-freeze", "cancel-in-progress": False}


def test_a_failed_freeze_alerts_but_a_clock_gate_skip_does_not():
    alert = JOBS["alert"]
    assert set(alert["needs"]) == {"gate", "freeze"}
    assert alert["if"] == (
        "always() && needs.gate.outputs.run == 'true' "
        "&& (needs.freeze.result == 'failure' || needs.freeze.result == 'cancelled')"
    )
    assert alert["env"]["NIGHT"] == "${{ needs.gate.outputs.night }}"
    assert alert["env"]["RC_FREEZE_JOB"] == JOBS["freeze"]["name"]


def test_the_alert_reuses_the_slack_helper_with_the_semaphore_webhook():
    write, send = JOBS["alert"]["steps"][1:]
    assert "python3 scripts/rc/freeze_alert.py" in write["run"]
    assert write["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert '--slack-out "${RESULTS}/alert.json"' in write["run"]
    assert '--error-chars "${RC_ERROR_CHARS}"' in write["run"]
    assert int(WORKFLOW["env"]["RC_ERROR_CHARS"]) > 0
    assert send["env"] == {"RC_SEMAPHORE_SLACK_WEBHOOK": "${{ secrets.RC_SEMAPHORE_SLACK_WEBHOOK }}"}
    assert send["run"] == (
        'python3 scripts/rc/slack_message.py --payload "${RESULTS}/alert.json" '
        '--webhook-env RC_SEMAPHORE_SLACK_WEBHOOK --timeout-s "${RC_SLACK_TIMEOUT_S}"'
    )
    assert "if" not in send
