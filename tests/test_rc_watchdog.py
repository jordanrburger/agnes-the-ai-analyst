from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


wd = _load("rc_watchdog_under_test", "scripts/rc/watchdog.py")
runs = wd.runs

CHAIN_PATH = REPO_ROOT / "scripts" / "rc" / "rc_chain.yaml"
CHAIN = runs.load_chain(CHAIN_PATH)
REPOS = {"agnes": "keboola/agnes-the-ai-analyst", "fleet": "keboola/agnes-fleet"}
URLS = {
    step.id: f"https://github.com/{REPOS[step.repo]}/actions/workflows/{step.workflow}"
    for step in (CHAIN.baseline, *CHAIN.steps)
}
NIGHT = date(2026, 10, 2)
ALERT = "#E01E5A"


def _info(run_id: int, hour: int, minute: int = 0, *, worked=True, status="completed", conclusion="success", day=2):
    return runs.RunInfo(
        id=run_id,
        url=f"https://github.com/x/actions/runs/{run_id}",
        created_at=datetime(2026, 10, day, hour, minute, tzinfo=UTC),
        status=status,
        conclusion=conclusion,
        night=NIGHT,
        event="workflow_dispatch",
        worked=worked,
    )


def _fetched(**overrides):
    base = {
        "rc-baseline": [_info(1, 20, 7, day=1)],
        "rc-freeze": [_info(2, 22, 37, day=1)],
        "rc-cut": [_info(3, 22, 45, day=1)],
        "rc-qa apply": [_info(4, 23, 10, day=1)],
        "rc-nightly": [_info(5, 23, 30, day=1)],
    }
    base.update(overrides)
    return base


def _report(fetched):
    states, stop = wd.walk(CHAIN.steps, REPOS, fetched)
    baseline = wd.state_of(CHAIN.baseline, REPOS["agnes"], fetched["rc-baseline"], None)
    semaphore = wd.state_of(CHAIN.steps[-1], REPOS["agnes"], fetched["rc-nightly"], None)
    return wd.Report(night="2026-10-02", baseline=baseline, chain=states, stop=stop, semaphore=semaphore)


def test_a_complete_night_raises_no_alert():
    report = _report(_fetched())
    assert report.alert is False
    assert report.stop is None
    assert wd.lines(report, URLS)[0] == "Tonight's semaphore and baseline both arrived."


def test_a_complete_night_renders_a_neutral_slack_message():
    payload = wd.render_slack(_report(_fetched()), URLS, "https://github.com/x/actions/runs/99", alert_colour=ALERT)
    assert payload["text"] == "RC watchdog 2026-10-02: Tonight's semaphore and baseline both arrived."
    [attachment] = payload["attachments"]
    assert "color" not in attachment


def test_a_missing_baseline_alone_alerts():
    report = _report(_fetched(**{"rc-baseline": []}))
    assert report.alert is True
    assert report.stop is None
    text = wd.lines(report, URLS)
    assert text[0] == "No successful rc-baseline run tonight."
    assert any("rc-baseline: no run of rc-baseline.yml in keboola/agnes-the-ai-analyst" in line for line in text)


@pytest.mark.parametrize(
    ("overrides", "stop_id", "status", "phrase"),
    [
        (
            {"rc-freeze": [], "rc-cut": [], "rc-qa apply": [], "rc-nightly": []},
            "rc-freeze",
            wd.MISSING,
            "no run of rc-freeze.yml",
        ),
        (
            {"rc-freeze": [_info(2, 22, 37, day=1, worked=False, conclusion="failure")], "rc-nightly": []},
            "rc-freeze",
            wd.FAILED,
            "ended failure",
        ),
        (
            {"rc-cut": "GitHub answered 401 for keboola/agnes-fleet; check the token that reads it", "rc-nightly": []},
            "rc-cut",
            wd.UNREADABLE,
            "401",
        ),
        (
            {"rc-qa apply": [_info(4, 23, 10, day=1, worked=False, conclusion="failure")], "rc-nightly": []},
            "rc-qa apply",
            wd.FAILED,
            "ended failure",
        ),
        (
            {"rc-nightly": [_info(5, 23, 30, day=1, worked=False, status="in_progress", conclusion="")]},
            "rc-nightly",
            wd.RUNNING,
            "still in_progress",
        ),
        (
            {"rc-nightly": [_info(5, 23, 30, day=1, worked=False, conclusion="success")]},
            "rc-nightly",
            wd.FAILED,
            "its job 'Semaphore' did not succeed",
        ),
    ],
)
def test_the_first_step_that_did_not_finish_is_named(overrides, stop_id, status, phrase):
    report = _report(_fetched(**overrides))
    assert report.alert is True
    assert report.stop.step.id == stop_id
    assert report.stop.status == status
    text = wd.lines(report, URLS)
    assert text[0] == f"The chain stopped at {stop_id}."
    assert any(phrase in line for line in text), text


def test_a_night_with_no_merge_skips_the_apply():
    report = _report(_fetched(**{"rc-qa apply": []}))
    assert report.alert is False


def test_no_apply_and_no_night_run_points_at_the_night_run_and_explains():
    report = _report(_fetched(**{"rc-qa apply": [], "rc-nightly": []}))
    assert report.stop.step.id == "rc-nightly"
    text = wd.lines(report, URLS)
    assert any("on a night with no merge the cut starts the night run itself" in line for line in text)


def test_a_step_only_counts_runs_after_the_step_before():
    report = _report(_fetched(**{"rc-cut": [_info(3, 22, 0, day=1)], "rc-nightly": []}))
    assert report.stop.step.id == "rc-cut"
    assert report.stop.status == wd.MISSING


def test_a_retried_freeze_does_not_hide_the_cut_its_first_run_started():
    freezes = [_info(6, 23, 0, day=1), _info(2, 22, 37, day=1)]
    report = _report(_fetched(**{"rc-freeze": freezes, "rc-qa apply": [], "rc-nightly": []}))
    assert [state.status for state in report.chain[:2]] == [wd.OK, wd.OK]
    assert report.chain[0].run.id == 2
    assert report.stop.step.id == "rc-nightly"
    assert report.stop.status == wd.MISSING


def test_a_night_run_started_by_hand_does_not_hide_a_missing_cut():
    report = _report(_fetched(**{"rc-cut": [], "rc-qa apply": []}))
    assert report.alert is True
    assert report.stop.step.id == "rc-cut"
    assert report.stop.status == wd.MISSING
    text = wd.lines(report, URLS)
    assert text[0] == "The chain stopped at rc-cut."
    assert "A semaphore did arrive, from a rc-nightly run the chain did not start" in text[-1]
    assert "https://github.com/x/actions/runs/5" in text[-1]


def test_gate_only_run_is_described():
    step = runs.Step(id="rc-freeze", repo="agnes", workflow="rc-freeze.yml")
    state = wd.StepState(step, REPOS["agnes"], wd.FAILED, _info(2, 22, worked=False, conclusion="success"))
    assert "only passed its clock gate" in wd.describe(state, "u")


def test_a_freeze_that_never_started_the_cut_is_described():
    step = CHAIN.step("rc-freeze")
    state = wd.StepState(step, REPOS["agnes"], wd.FAILED, _info(2, 22, worked=False, conclusion="failure"))
    assert wd.describe(state, "u") == (
        "rc-freeze: the run ended failure before the step 'Start the fleet candidate cut' of its job "
        "'Freeze tonight's candidate' succeeded (https://github.com/x/actions/runs/2)"
    )


def test_slack_and_summary_carry_the_links():
    report = _report(
        _fetched(**{"rc-cut": [_info(3, 22, 45, day=1, worked=False, conclusion="failure")], "rc-nightly": []})
    )
    payload = wd.render_slack(report, URLS, "https://github.com/x/actions/runs/99", alert_colour=ALERT)
    blob = json.dumps(payload)
    assert payload["text"] == "⚠️ RC watchdog 2026-10-02: The chain stopped at rc-cut."
    assert "blocks" not in payload
    [attachment] = payload["attachments"]
    assert attachment["color"] == ALERT
    assert attachment["fallback"] == payload["text"]
    assert "https://github.com/x/actions/runs/3" in blob
    assert "<https://github.com/x/actions/runs/99|watchdog run>" in blob
    summary = wd.render_summary(report, URLS, "https://github.com/x/actions/runs/99")
    assert summary.startswith("## RC watchdog 2026-10-02: the chain did not finish\n")


class FakeGitHub:
    def __init__(self, runs_by_workflow, jobs_by_run, errors=None, annotations=None):
        self.runs_by_workflow = runs_by_workflow
        self.jobs_by_run = jobs_by_run
        self.errors = errors or {}
        self.annotations = annotations or {}

    def workflow_runs(self, repo, workflow, since):
        if workflow in self.errors:
            raise self.errors[workflow]
        return self.runs_by_workflow.get(workflow, [])

    def run_jobs(self, repo, run_id):
        return self.jobs_by_run.get(run_id, [])

    def job_annotations(self, repo, job_id):
        answer = self.annotations.get(job_id, [])
        if isinstance(answer, Exception):
            raise answer
        return answer


def _run(run_id, created, *, title="", event="workflow_dispatch"):
    return {
        "id": run_id,
        "html_url": f"https://github.com/x/actions/runs/{run_id}",
        "display_title": title,
        "created_at": created,
        "status": "completed",
        "conclusion": "success",
        "event": event,
    }


def _freeze_job(cut="success", conclusion="success"):
    return {
        "name": "Freeze tonight's candidate",
        "conclusion": conclusion,
        "steps": [
            {"name": "Check out", "conclusion": "success"},
            {"name": "Start the fleet candidate cut", "conclusion": cut},
            {"name": "Upload the candidate", "conclusion": "skipped" if conclusion == "failure" else "success"},
        ],
    }


FREEZE_JOB = _freeze_job()


def test_cli_end_to_end_reports_a_missing_fleet_workflow(tmp_path, monkeypatch):
    agnes = FakeGitHub(
        {
            "rc-baseline.yml": [_run(1, "2026-10-01T20:07:00Z", event="schedule")],
            "rc-freeze.yml": [_run(2, "2026-10-01T22:37:00Z", event="schedule")],
        },
        {
            1: [
                {"name": "Clock gate", "conclusion": "success"},
                {"name": "Run tests/remote on qa-baseline", "conclusion": "success"},
            ],
            2: [{"name": "Clock gate", "conclusion": "success"}, FREEZE_JOB],
        },
    )
    fleet = FakeGitHub({}, {}, errors={"rc-cut.yml": runs.GitHubError(404, "/x")})
    monkeypatch.setenv("AGNES_TOKEN", "a")
    monkeypatch.setenv("FLEET_TOKEN", "f")
    monkeypatch.setattr(runs, "GitHub", lambda api_url, token, timeout_s: agnes if token == "a" else fleet)
    output = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    summary, slack_out = tmp_path / "summary.md", tmp_path / "slack.json"
    code = wd.main(
        [
            "--chain", str(CHAIN_PATH), "--night", "2026-10-02", "--tz", "Europe/Prague", "--night-offset-hours", "3",
            "--agnes-repo", REPOS["agnes"], "--fleet-repo", REPOS["fleet"], "--api-url", "https://api.github.com",
            "--server-url", "https://github.com", "--agnes-token-env", "AGNES_TOKEN", "--fleet-token-env", "FLEET_TOKEN",
            "--timeout-s", "5", "--error-chars", "500", "--run-url", "https://github.com/x/actions/runs/99", "--alert-colour", ALERT,
            "--summary-out", str(summary), "--slack-out", str(slack_out),
        ]
    )  # fmt: skip
    assert code == 0
    assert output.read_text() == "alert=true\n"
    text = summary.read_text()
    assert "The chain stopped at rc-cut." in text
    assert "the workflow rc-cut.yml does not exist in keboola/agnes-fleet" in text
    assert "rc-freeze: done (https://github.com/x/actions/runs/2)" in text


@pytest.mark.parametrize("status", ["completed", "in_progress"])
def test_a_winter_no_merge_night_ignores_the_daily_release_push(tmp_path, monkeypatch, status):
    agnes = FakeGitHub(
        {
            "rc-baseline.yml": [_run(1, "2026-12-04T20:07:00Z", event="schedule")],
            "rc-freeze.yml": [_run(2, "2026-12-04T22:37:00Z", event="schedule")],
            "rc-nightly.yml": [_run(5, "2026-12-04T22:50:00Z")],
        },
        {
            1: [
                {"name": "Clock gate", "conclusion": "success"},
                {"name": "Run tests/remote on qa-baseline", "conclusion": "success"},
            ],
            2: [{"name": "Clock gate", "conclusion": "success"}, FREEZE_JOB],
            5: [{"name": "Semaphore", "conclusion": "success"}],
        },
    )
    release_push = {**_run(4, "2026-12-05T04:41:00Z", event="push"), "status": status}
    if status != "completed":
        release_push["conclusion"] = None
    fleet = FakeGitHub(
        {
            "rc-cut.yml": [_run(3, "2026-12-04T22:45:00Z", event="schedule")],
            "instances.yml": [release_push],
        },
        {
            3: [{"name": "Clock gate", "conclusion": "success"}, {"name": "Cut", "conclusion": "success"}],
            4: [
                {"name": "Find the instances to plan", "conclusion": "success"},
                {"name": "Plan agnes-daily", "conclusion": "success"},
                {"name": "Apply agnes-daily", "conclusion": "success" if status == "completed" else None},
            ],
        },
    )
    monkeypatch.setenv("AGNES_TOKEN", "a")
    monkeypatch.setenv("FLEET_TOKEN", "f")
    monkeypatch.setattr(runs, "GitHub", lambda api_url, token, timeout_s: agnes if token == "a" else fleet)
    output = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    summary, slack_out = tmp_path / "summary.md", tmp_path / "slack.json"
    code = wd.main(
        [
            "--chain", str(CHAIN_PATH), "--night", "2026-12-05", "--tz", "Europe/Prague", "--night-offset-hours", "3",
            "--agnes-repo", REPOS["agnes"], "--fleet-repo", REPOS["fleet"], "--api-url", "https://api.github.com",
            "--server-url", "https://github.com", "--agnes-token-env", "AGNES_TOKEN", "--fleet-token-env", "FLEET_TOKEN",
            "--timeout-s", "5", "--error-chars", "500", "--run-url", "https://github.com/x/actions/runs/99", "--alert-colour", ALERT,
            "--summary-out", str(summary), "--slack-out", str(slack_out),
        ]
    )  # fmt: skip
    assert code == 0
    assert output.read_text() == "alert=false\n"
    text = summary.read_text()
    assert "Tonight's semaphore and baseline both arrived." in text
    assert "rc-qa apply: no run of instances.yml in keboola/agnes-fleet for tonight" in text
    assert "rc-nightly: done (https://github.com/x/actions/runs/5)" in text
    assert "did not succeed" not in text


@pytest.mark.parametrize(
    ("cut", "done", "described"),
    [
        ("success", True, ""),
        (
            "failure",
            False,
            (
                "rc-freeze: no candidate reached fleet: 1 run in the window failed at 'Start the fleet candidate cut' "
                "(latest: https://github.com/x/actions/runs/2)\n"
                "- rc-freeze run: ended failure at 'Start the fleet candidate cut' in job 'Freeze tonight's candidate' "
                "(https://github.com/x/actions/runs/2)"
            ),
        ),
        (
            "skipped",
            False,
            (
                "rc-freeze: no candidate reached fleet: 1 run in the window failed in job 'Freeze tonight's candidate' "
                "(latest: https://github.com/x/actions/runs/2)\n"
                "- rc-freeze run: ended failure in job 'Freeze tonight's candidate' "
                "(https://github.com/x/actions/runs/2)"
            ),
        ),
    ],
)
def test_a_freeze_counts_once_it_started_the_cut_even_if_it_went_red_later(tmp_path, monkeypatch, cut, done, described):
    freeze = {**_run(2, "2026-10-01T22:37:00Z", event="schedule"), "conclusion": "failure"}
    agnes = FakeGitHub(
        {
            "rc-baseline.yml": [_run(1, "2026-10-01T20:07:00Z", event="schedule")],
            "rc-freeze.yml": [freeze],
        },
        {
            1: [
                {"name": "Clock gate", "conclusion": "success"},
                {"name": "Run tests/remote on qa-baseline", "conclusion": "success"},
            ],
            2: [{"name": "Clock gate", "conclusion": "success"}, _freeze_job(cut=cut, conclusion="failure")],
        },
    )
    fleet = FakeGitHub({}, {})
    monkeypatch.setenv("AGNES_TOKEN", "a")
    monkeypatch.setenv("FLEET_TOKEN", "f")
    monkeypatch.setattr(runs, "GitHub", lambda api_url, token, timeout_s: agnes if token == "a" else fleet)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "gh_out"))
    summary, slack_out = tmp_path / "summary.md", tmp_path / "slack.json"
    code = wd.main(
        [
            "--chain", str(CHAIN_PATH), "--night", "2026-10-02", "--tz", "Europe/Prague", "--night-offset-hours", "3",
            "--agnes-repo", REPOS["agnes"], "--fleet-repo", REPOS["fleet"], "--api-url", "https://api.github.com",
            "--server-url", "https://github.com", "--agnes-token-env", "AGNES_TOKEN", "--fleet-token-env", "FLEET_TOKEN",
            "--timeout-s", "5", "--error-chars", "500", "--run-url", "https://github.com/x/actions/runs/99", "--alert-colour", ALERT,
            "--summary-out", str(summary), "--slack-out", str(slack_out),
        ]
    )  # fmt: skip
    assert code == 0
    text = summary.read_text()
    if done:
        assert "rc-freeze: done (https://github.com/x/actions/runs/2)" in text
        assert "The chain stopped at rc-cut." in text
    else:
        assert "The chain stopped at rc-freeze." in text
        assert f"- {described}\n" in text


def test_cli_without_the_fleet_token_fails_clearly(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_TOKEN", "a")
    monkeypatch.delenv("FLEET_TOKEN", raising=False)
    code = wd.main(
        [
            "--chain", str(CHAIN_PATH), "--night", "2026-10-02", "--tz", "Europe/Prague", "--night-offset-hours", "3",
            "--agnes-repo", "a/b", "--fleet-repo", "c/d", "--api-url", "https://api.github.com",
            "--server-url", "https://github.com", "--agnes-token-env", "AGNES_TOKEN", "--fleet-token-env", "FLEET_TOKEN",
            "--timeout-s", "5", "--error-chars", "500", "--run-url", "u", "--alert-colour", ALERT, "--summary-out", str(tmp_path / "s"), "--slack-out", str(tmp_path / "k"),
        ]
    )  # fmt: skip
    assert code == wd.EXIT_ERROR
    assert "FLEET_TOKEN holds no token" in capsys.readouterr().out


AGNES_RUNS = "https://github.com/keboola/agnes-the-ai-analyst/actions/runs"
FAILED_FREEZES = (
    (37384021164, "2026-10-05T22:41:00Z"),
    (37385603806, "2026-10-05T23:02:00Z"),
    (37388260417, "2026-10-05T23:37:00Z"),
    (37389849838, "2026-10-05T23:58:00Z"),
    (37391375469, "2026-10-06T00:19:00Z"),
)
GATE_SKIP = (37402413815, "2026-10-06T02:05:00Z")
REFUSED = (
    "could not start rc-cut.yml in keboola/agnes-fleet: unable to determine default branch for "
    "keboola/agnes-fleet: GraphQL: Resource not accessible by personal access token "
    "(repository.defaultBranchRef); it has to exist on main of that repository and RC_CHAIN_TO_FLEET has to "
    "be allowed to run it; nothing was handed to fleet for night 2026-10-06"
)


def _job_id(run_id):
    return run_id + 1


def _agnes_run(run_id, created, conclusion):
    return {
        **_run(run_id, created, title="RC freeze (scheduled)", event="schedule"),
        "html_url": f"{AGNES_RUNS}/{run_id}",
        "conclusion": conclusion,
    }


def _dispatch_refused_job(run_id=0):
    return {
        "id": _job_id(run_id),
        "name": "Freeze tonight's candidate",
        "conclusion": "failure",
        "steps": [
            {"name": "Resolve the build behind the channel tag", "conclusion": "success"},
            {"name": "Keep the candidate", "conclusion": "success"},
            {"name": "Start the fleet candidate cut", "conclusion": "failure"},
        ],
    }


def _refused_annotations(message=REFUSED):
    return [
        {"annotation_level": "failure", "message": message},
        {"annotation_level": "failure", "message": "Process completed with exit code 1."},
    ]


def _gate_skip_jobs():
    return [
        {"name": "Clock gate", "conclusion": "success"},
        {"name": "Freeze tonight's candidate", "conclusion": "skipped", "steps": []},
    ]


def _watch(tmp_path, monkeypatch, freeze_runs, freeze_jobs, annotations=None, error_chars="500"):
    agnes = FakeGitHub(
        {
            "rc-baseline.yml": [_run(1, "2026-10-05T20:07:00Z", event="schedule")],
            "rc-freeze.yml": freeze_runs,
        },
        {
            1: [
                {"name": "Clock gate", "conclusion": "success"},
                {"name": "Run tests/remote on qa-baseline", "conclusion": "success"},
            ],
            **freeze_jobs,
        },
        annotations=annotations,
    )
    monkeypatch.setenv("AGNES_TOKEN", "a")
    monkeypatch.setenv("FLEET_TOKEN", "f")
    monkeypatch.setattr(runs, "GitHub", lambda api_url, token, timeout_s: agnes if token == "a" else FakeGitHub({}, {}))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "gh_out"))
    summary, slack_out = tmp_path / "summary.md", tmp_path / "slack.json"
    code = wd.main(
        [
            "--chain", str(CHAIN_PATH), "--night", "2026-10-06", "--tz", "Europe/Prague", "--night-offset-hours", "3",
            "--agnes-repo", REPOS["agnes"], "--fleet-repo", REPOS["fleet"], "--api-url", "https://api.github.com",
            "--server-url", "https://github.com", "--agnes-token-env", "AGNES_TOKEN", "--fleet-token-env", "FLEET_TOKEN",
            "--timeout-s", "5", "--error-chars", error_chars, "--run-url", "https://github.com/x/actions/runs/99", "--alert-colour", ALERT,
            "--summary-out", str(summary), "--slack-out", str(slack_out),
        ]
    )  # fmt: skip
    assert code == 0
    return summary.read_text(), json.loads(slack_out.read_text())


def _last_night(annotations):
    freeze_runs = [_agnes_run(run_id, created, "failure") for run_id, created in FAILED_FREEZES]
    freeze_runs.append(_agnes_run(*GATE_SKIP, "success"))
    freeze_jobs = {
        run_id: [{"name": "Clock gate", "conclusion": "success"}, _dispatch_refused_job(run_id)]
        for run_id, _ in FAILED_FREEZES
    }
    freeze_jobs[GATE_SKIP[0]] = _gate_skip_jobs()
    return freeze_runs, freeze_jobs, annotations


def test_last_nights_five_refused_dispatches_are_named_with_their_cause_not_the_later_gate_skip(tmp_path, monkeypatch):
    annotations = {_job_id(run_id): _refused_annotations() for run_id, _ in FAILED_FREEZES}
    text, payload = _watch(tmp_path, monkeypatch, *_last_night(annotations))
    assert "The chain stopped at rc-freeze." in text
    freeze_lines = [line for line in text.splitlines() if line.startswith("- rc-freeze")]
    assert freeze_lines[0] == (
        "- rc-freeze: no candidate reached fleet: 5 runs in the window failed at 'Start the fleet candidate cut': "
        f"{REFUSED} (latest: {AGNES_RUNS}/37391375469)"
    )
    assert freeze_lines[0].count("Resource not accessible by personal access token") == 1
    assert freeze_lines[1:] == [
        "- rc-freeze run: ended failure at 'Start the fleet candidate cut' in job 'Freeze tonight's candidate' "
        f"({AGNES_RUNS}/{run_id})"
        for run_id, _ in reversed(FAILED_FREEZES)
    ]
    assert str(GATE_SKIP[0]) not in text
    assert "ended success" not in text
    blob = json.dumps(payload)
    assert "Resource not accessible by personal access token" in blob
    assert f"{AGNES_RUNS}/37391375469" in blob


def test_an_unreadable_annotation_falls_back_to_the_failing_step(tmp_path, monkeypatch):
    refused = runs.GitHubError(403, "/check-runs")
    annotations = {_job_id(run_id): refused for run_id, _ in FAILED_FREEZES}
    text, _ = _watch(tmp_path, monkeypatch, *_last_night(annotations))
    assert (
        "- rc-freeze: no candidate reached fleet: 5 runs in the window failed at 'Start the fleet candidate cut' "
        f"(latest: {AGNES_RUNS}/37391375469)\n"
    ) in text


def test_the_quoted_error_is_cut_to_the_configured_length(tmp_path, monkeypatch):
    annotations = {_job_id(run_id): _refused_annotations() for run_id, _ in FAILED_FREEZES}
    text, _ = _watch(tmp_path, monkeypatch, *_last_night(annotations), error_chars="40")
    line = next(line for line in text.splitlines() if line.startswith("- rc-freeze:"))
    assert f": {REFUSED[:39]}… (latest: {AGNES_RUNS}/37391375469)" in line


def test_different_errors_are_counted_separately(tmp_path, monkeypatch):
    annotations = {_job_id(run_id): _refused_annotations() for run_id, _ in FAILED_FREEZES[:3]}
    annotations.update({_job_id(run_id): _refused_annotations("HTTP 502") for run_id, _ in FAILED_FREEZES[3:]})
    text, _ = _watch(tmp_path, monkeypatch, *_last_night(annotations))
    line = next(line for line in text.splitlines() if line.startswith("- rc-freeze:"))
    assert line == (
        "- rc-freeze: no candidate reached fleet: 5 runs in the window failed: "
        "2 at 'Start the fleet candidate cut': HTTP 502; "
        f"3 at 'Start the fleet candidate cut': {REFUSED} (latest: {AGNES_RUNS}/37391375469)"
    )


def test_a_night_of_clock_gate_skips_says_no_run_inside_the_window_happened(tmp_path, monkeypatch):
    skips = [(37400000001, "2026-10-05T20:53:00Z"), GATE_SKIP]
    text, _ = _watch(
        tmp_path,
        monkeypatch,
        [_agnes_run(run_id, created, "success") for run_id, created in skips],
        {run_id: _gate_skip_jobs() for run_id, _ in skips},
    )
    assert "The chain stopped at rc-freeze." in text
    assert (
        "- rc-freeze: no run inside the window happened; 2 runs of rc-freeze.yml in "
        f"keboola/agnes-the-ai-analyst tonight stopped at the clock gate (latest: {AGNES_RUNS}/{GATE_SKIP[0]})\n"
    ) in text


def test_a_run_that_started_the_cut_still_wins_over_earlier_failures(tmp_path, monkeypatch):
    first, second = FAILED_FREEZES[0], FAILED_FREEZES[1]
    started = _dispatch_refused_job()
    started["steps"][-1]["conclusion"] = "success"
    started["steps"].append({"name": "Summarize", "conclusion": "failure"})
    text, _ = _watch(
        tmp_path,
        monkeypatch,
        [_agnes_run(*first, "failure"), _agnes_run(*second, "failure"), _agnes_run(*GATE_SKIP, "success")],
        {
            first[0]: [{"name": "Clock gate", "conclusion": "success"}, _dispatch_refused_job()],
            second[0]: [{"name": "Clock gate", "conclusion": "success"}, started],
            GATE_SKIP[0]: _gate_skip_jobs(),
        },
    )
    assert f"- rc-freeze: done ({AGNES_RUNS}/{second[0]})\n" in text
    assert "The chain stopped at rc-cut." in text


def test_a_long_failure_list_keeps_every_run_link_in_slack():
    many = tuple(
        runs.RunInfo(
            id=1000 + n,
            url=f"https://github.com/keboola/agnes-the-ai-analyst/actions/runs/{1000 + n}",
            created_at=datetime(2026, 10, 1, 22, n, tzinfo=UTC),
            status="completed",
            conclusion="failure",
            night=NIGHT,
            event="workflow_dispatch",
            worked=False,
            in_window=True,
            failed_job="Freeze tonight's candidate",
            failed_step="Start the fleet candidate cut",
        )
        for n in range(40)
    )
    report = _report(_fetched(**{"rc-freeze": list(many), "rc-cut": [], "rc-qa apply": [], "rc-nightly": []}))
    payload = wd.render_slack(report, URLS, "https://github.com/x/actions/runs/99", alert_colour=ALERT)
    texts = [block["text"]["text"] for block in payload["attachments"][0]["blocks"]]
    assert all(len(text) <= 3000 for text in texts)
    assert not any(text.endswith("…") for text in texts)
    blob = "\n".join(texts)
    for run in many:
        assert run.url in blob


def test_a_failure_list_beyond_the_block_cap_keeps_the_watchdog_link():
    long_url = "https://github.com/keboola/agnes-the-ai-analyst/actions/runs/" + "9" * 2800
    many = tuple(
        runs.RunInfo(
            id=5000 + n,
            url=f"{long_url}{n}",
            created_at=datetime(2026, 10, 1, 21, 0, tzinfo=UTC).replace(minute=n % 60, second=n // 60),
            status="completed",
            conclusion="failure",
            night=NIGHT,
            event="workflow_dispatch",
            worked=False,
        )
        for n in range(60)
    )
    report = _report(_fetched(**{"rc-freeze": list(many), "rc-cut": [], "rc-qa apply": [], "rc-nightly": []}))
    payload = wd.render_slack(report, URLS, "https://github.com/x/actions/runs/99", alert_colour=ALERT)
    blocks = payload["attachments"][0]["blocks"]
    assert len(blocks) == 50
    assert all(len(block["text"]["text"]) <= 3000 for block in blocks)
    assert blocks[-1]["text"]["text"] == "<https://github.com/x/actions/runs/99|watchdog run>"
    assert "more sections in the watchdog run's summary" in blocks[-2]["text"]["text"]
    assert payload["attachments"][0]["color"] == ALERT
