from __future__ import annotations

import importlib.util
import io
import json
import sys
import urllib.error
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


runs = _load("rc_runs_under_test", "scripts/rc/runs.py")

PRAGUE = ZoneInfo("Europe/Prague")
CHAIN = REPO_ROOT / "scripts" / "rc" / "rc_chain.yaml"


@pytest.mark.parametrize(
    ("moment", "night"),
    [
        pytest.param("2026-10-01T18:59:00Z", date(2026, 10, 1), id="20:59 Prague CEST"),
        pytest.param("2026-10-01T19:00:00Z", date(2026, 10, 2), id="21:00 Prague starts the next night"),
        pytest.param("2026-10-01T20:07:00Z", date(2026, 10, 2), id="the 22:07 baseline"),
        pytest.param("2026-10-02T03:47:00Z", date(2026, 10, 2), id="the 05:47 watchdog"),
        pytest.param("2026-12-01T20:00:00Z", date(2026, 12, 2), id="21:00 Prague CET"),
        pytest.param("2026-12-01T19:59:00Z", date(2026, 12, 1), id="20:59 Prague CET"),
    ],
)
def test_night_at_is_the_prague_date_three_hours_later(moment, night):
    assert runs.night_at(runs.parse_time(moment), PRAGUE, 3) == night


def test_night_start_is_21_00_prague_the_evening_before():
    assert runs.night_start(date(2026, 10, 2), PRAGUE, 3) == datetime(2026, 10, 1, 19, 0, tzinfo=UTC)
    assert runs.night_start(date(2026, 12, 2), PRAGUE, 3) == datetime(2026, 12, 1, 20, 0, tzinfo=UTC)


def test_night_in_the_run_name_wins_over_the_clock():
    run = {"display_title": "rc-nightly night=2026-10-02 stable-2026.10.3", "created_at": "2026-10-02T19:30:00Z"}
    assert runs.night_of_run(run, PRAGUE, 3) == date(2026, 10, 2)
    scheduled = {"display_title": "RC baseline", "created_at": "2026-10-01T20:07:00Z"}
    assert runs.night_of_run(scheduled, PRAGUE, 3) == date(2026, 10, 2)
    garbled = {"display_title": "night=2026-13-40", "created_at": "2026-10-01T20:07:00Z"}
    assert runs.night_of_run(garbled, PRAGUE, 3) == date(2026, 10, 2)


def test_the_committed_chain_loads():
    chain = runs.load_chain(CHAIN)
    assert chain.baseline.workflow == "rc-baseline.yml"
    assert [step.id for step in chain.steps] == ["rc-freeze", "rc-cut", "rc-qa apply", "rc-nightly"]
    assert chain.step("rc-qa apply").optional is True
    assert chain.steps[-1].job == "Semaphore"
    freeze = chain.step("rc-freeze")
    assert (freeze.job, freeze.job_step) == ("Freeze tonight's candidate", "Start the fleet candidate cut")
    assert freeze.missed == "no candidate reached fleet"
    assert chain.step("rc-cut").missed is None
    with pytest.raises(runs.RunsError, match="no step"):
        chain.step("nope")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[]", "must be a mapping"),
        ("gate_jobs: x\n", "gate_jobs"),
        ("gate_jobs: []\nchain: []\n", "non-empty"),
        (
            "gate_jobs: []\nbaseline: {id: b, repo: agnes, workflow: b.yml}\nchain: [{id: a, repo: gitlab, workflow: a.yml}]\n",
            "repo must be one of",
        ),
        (
            (
                "gate_jobs: []\nbaseline: {id: b, repo: agnes, workflow: b.yml}\n"
                "chain: [{id: a, repo: agnes, workflow: a.yml, optional: true}]\n"
            ),
            "last chain step cannot be optional",
        ),
        (
            "gate_jobs: []\nbaseline: {id: b, repo: agnes}\nchain: [{id: a, repo: agnes, workflow: a.yml}]\n",
            "'workflow'",
        ),
        (
            "gate_jobs: []\nbaseline: {id: b, repo: agnes, workflow: b.yml}\nchain: [{id: a, repo: agnes, workflow: a.yml, job_step: Cut}]\n",
            "only inside a named 'job'",
        ),
        (
            "gate_jobs: []\nbaseline: {id: b, repo: agnes, workflow: b.yml}\nchain: [{id: a, repo: agnes, workflow: a.yml, job: J, job_step: 3}]\n",
            "'job_step' must be a non-empty string",
        ),
        (
            "gate_jobs: []\nbaseline: {id: b, repo: agnes, workflow: b.yml}\nchain: [{id: a, repo: agnes, workflow: a.yml, job: J, job_step: ''}]\n",
            "'job_step' must be a non-empty string",
        ),
        (
            "gate_jobs: []\nbaseline: {id: b, repo: agnes, workflow: b.yml}\nchain: [{id: a, repo: agnes, workflow: a.yml, missed: ' '}]\n",
            "'missed' must be a non-empty string",
        ),
    ],
)
def test_malformed_chains_are_refused(tmp_path, text, message):
    path = tmp_path / "chain.yaml"
    path.write_text(text)
    with pytest.raises(runs.RunsError, match=message):
        runs.load_chain(path)


STEP = runs.Step(id="rc-cut", repo="fleet", workflow="rc-cut.yml")
JOB_STEP = runs.Step(id="rc-baseline", repo="agnes", workflow="rc-baseline.yml", job="Run tests/remote on qa-baseline")
DONE = {"status": "completed", "conclusion": "success"}


def test_did_work_needs_a_successful_run():
    assert runs.did_work({"status": "completed", "conclusion": "failure"}, [], STEP, ["Clock gate"]) is False
    assert runs.did_work({"status": "in_progress", "conclusion": None}, [], STEP, ["Clock gate"]) is False


def test_a_named_job_counts_even_when_another_job_failed_the_run():
    failed = {"status": "completed", "conclusion": "failure"}
    jobs = [{"name": "Run tests/remote", "conclusion": "failure"}, {"name": JOB_STEP.job, "conclusion": "success"}]
    assert runs.did_work(failed, jobs, JOB_STEP, ["Clock gate"]) is True
    jobs[1]["conclusion"] = "failure"
    assert runs.did_work(failed, jobs, JOB_STEP, ["Clock gate"]) is False
    running = {"status": "in_progress", "conclusion": None}
    assert runs.did_work(running, [{"name": JOB_STEP.job, "conclusion": "success"}], JOB_STEP, []) is False


def test_did_work_ignores_a_run_that_only_passed_its_gate():
    jobs = [{"name": "Clock gate", "conclusion": "success"}, {"name": "Cut", "conclusion": "skipped"}]
    assert runs.did_work(DONE, jobs, STEP, ["Clock gate"]) is False
    jobs[1]["conclusion"] = "success"
    assert runs.did_work(DONE, jobs, STEP, ["Clock gate"]) is True


def test_did_work_with_a_named_job():
    jobs = [
        {"name": "Clock gate", "conclusion": "success"},
        {"name": "Run tests/remote on qa-baseline", "conclusion": "skipped"},
    ]
    assert runs.did_work(DONE, jobs, JOB_STEP, ["Clock gate"]) is False
    jobs[1]["conclusion"] = "success"
    assert runs.did_work(DONE, jobs, JOB_STEP, ["Clock gate"]) is True


FREEZE_STEP = runs.Step(
    id="rc-freeze",
    repo="agnes",
    workflow="rc-freeze.yml",
    job="Freeze tonight's candidate",
    job_step="Start the fleet candidate cut",
)


def _freeze_jobs(cut):
    return [
        {"name": "Clock gate", "conclusion": "success"},
        {
            "name": FREEZE_STEP.job,
            "conclusion": "failure",
            "steps": [
                {"name": "Check out", "conclusion": "success"},
                {"name": FREEZE_STEP.job_step, "conclusion": cut},
                {"name": "Upload the candidate", "conclusion": "failure"},
            ],
        },
    ]


def test_a_named_step_counts_once_it_succeeded_even_when_its_job_went_red():
    failed = {"status": "completed", "conclusion": "failure"}
    assert runs.did_work(failed, _freeze_jobs("success"), FREEZE_STEP, ["Clock gate"]) is True
    assert runs.did_work(failed, _freeze_jobs("failure"), FREEZE_STEP, ["Clock gate"]) is False
    assert runs.did_work(failed, _freeze_jobs("skipped"), FREEZE_STEP, ["Clock gate"]) is False
    running = {"status": "in_progress", "conclusion": None}
    assert runs.did_work(running, _freeze_jobs("success"), FREEZE_STEP, ["Clock gate"]) is False


def test_a_named_step_counts_only_inside_its_named_job():
    jobs = [
        {
            "name": "Clock gate",
            "conclusion": "success",
            "steps": [{"name": FREEZE_STEP.job_step, "conclusion": "success"}],
        },
        {"name": FREEZE_STEP.job, "conclusion": "success"},
    ]
    assert runs.did_work(DONE, jobs, FREEZE_STEP, ["Clock gate"]) is False


class FakeGitHub:
    def __init__(self, runs_by_workflow, jobs_by_run):
        self.runs_by_workflow = runs_by_workflow
        self.jobs_by_run = jobs_by_run
        self.since = []

    def workflow_runs(self, repo, workflow, since):
        self.since.append(since)
        return self.runs_by_workflow[workflow]

    def run_jobs(self, repo, run_id):
        return self.jobs_by_run[run_id]


def _run(run_id, created, *, title="", status="completed", conclusion="success", event="schedule"):
    return {
        "id": run_id,
        "html_url": f"https://github.com/o/r/actions/runs/{run_id}",
        "display_title": title,
        "created_at": created,
        "status": status,
        "conclusion": conclusion,
        "event": event,
    }


def test_night_runs_keeps_tonight_only_and_reads_jobs_of_successful_runs():
    github = FakeGitHub(
        {
            "rc-baseline.yml": [
                _run(1, "2026-10-01T18:00:00Z"),
                _run(2, "2026-10-01T20:07:00Z"),
                _run(3, "2026-10-01T20:27:00Z"),
                _run(4, "2026-10-01T22:07:00Z", conclusion="failure"),
            ]
        },
        {
            4: [{"name": JOB_STEP.job, "conclusion": "failure"}],
            2: [{"name": "Clock gate", "conclusion": "success"}, {"name": JOB_STEP.job, "conclusion": "success"}],
            3: [{"name": "Clock gate", "conclusion": "success"}, {"name": JOB_STEP.job, "conclusion": "skipped"}],
        },
    )
    found = runs.night_runs(
        github, repo="o/r", step=JOB_STEP, gate_jobs=["Clock gate"], night=date(2026, 10, 2), tz=PRAGUE, offset_hours=3
    )
    assert [info.id for info in found] == [4, 3, 2]
    assert [info.worked for info in found] == [False, False, True]
    assert github.since == [datetime(2026, 10, 1, 19, 0, tzinfo=UTC)]
    assert runs.newest_worked(found).id == 2


def test_night_runs_reads_the_jobs_of_a_failed_run_when_the_step_names_a_job():
    step = runs.Step(id="rc-nightly", repo="agnes", workflow="rc-nightly.yml", job="Semaphore")
    github = FakeGitHub(
        {"rc-nightly.yml": [_run(9, "2026-10-01T23:30:00Z", conclusion="failure")]},
        {
            9: [
                {"name": "Run tests/remote on rc-qa", "conclusion": "failure"},
                {"name": "Semaphore", "conclusion": "success"},
            ]
        },
    )
    found = runs.night_runs(
        github, repo="o/r", step=step, gate_jobs=[], night=date(2026, 10, 2), tz=PRAGUE, offset_hours=3
    )
    assert [(info.id, info.conclusion, info.worked) for info in found] == [(9, "failure", True)]
    without_job = runs.Step(id="rc-cut", repo="fleet", workflow="rc-nightly.yml")
    found = runs.night_runs(
        github, repo="o/r", step=without_job, gate_jobs=[], night=date(2026, 10, 2), tz=PRAGUE, offset_hours=3
    )
    assert [info.worked for info in found] == [False]


def test_night_runs_filters_by_event():
    step = runs.Step(id="apply", repo="fleet", workflow="instances.yml", job="Apply rc-qa", event="push")
    github = FakeGitHub(
        {
            "instances.yml": [
                _run(7, "2026-10-01T23:00:00Z", event="pull_request"),
                _run(8, "2026-10-01T23:10:00Z", event="push"),
            ]
        },
        {8: [{"name": "Apply rc-qa", "conclusion": "success"}]},
    )
    found = runs.night_runs(
        github, repo="o/f", step=step, gate_jobs=[], night=date(2026, 10, 2), tz=PRAGUE, offset_hours=3
    )
    assert [(info.id, info.worked) for info in found] == [(8, True)]


def test_an_optional_step_skips_runs_that_have_no_job_of_its_name():
    step = runs.Step(
        id="rc-qa apply", repo="fleet", workflow="instances.yml", job="Apply rc-qa", event="push", optional=True
    )
    github = FakeGitHub(
        {
            "instances.yml": [
                _run(10, "2026-12-05T04:41:00Z", event="push"),
                _run(11, "2026-12-05T04:43:00Z", event="push", status="in_progress", conclusion=""),
                _run(12, "2026-12-04T23:10:00Z", event="push", conclusion="failure"),
            ]
        },
        {
            10: [
                {"name": "Plan agnes-daily", "conclusion": "success"},
                {"name": "Apply agnes-daily", "conclusion": "success"},
            ],
            11: [{"name": "Find the instances to plan", "conclusion": None}],
            12: [{"name": "Apply rc-qa", "conclusion": "failure"}],
        },
    )
    found = runs.night_runs(
        github, repo="o/f", step=step, gate_jobs=[], night=date(2026, 12, 5), tz=PRAGUE, offset_hours=3
    )
    assert [(info.id, info.worked) for info in found] == [(12, False)]


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_github_client_paginates_and_sends_the_token():
    pages = {
        "1": {"workflow_runs": [{"id": i} for i in range(100)]},
        "2": {"workflow_runs": [{"id": 100}]},
    }
    seen = []

    def opener(request, timeout_s):
        url = urlsplit(request.full_url)
        query = parse_qs(url.query)
        seen.append((url.path, query, request.get_header("Authorization"), timeout_s))
        return FakeResponse(json.dumps(pages[query["page"][0]]).encode())

    github = runs.GitHub("https://api.github.com", "tok", 9, opener)
    found = github.workflow_runs("o/r", "rc-baseline.yml", datetime(2026, 10, 1, 19, 0, tzinfo=UTC))
    assert len(found) == 101
    assert seen[0][0] == "/repos/o/r/actions/workflows/rc-baseline.yml/runs"
    assert seen[0][1]["created"] == [">=2026-10-01T19:00:00Z"]
    assert seen[0][2] == "Bearer tok"
    assert seen[0][3] == 9
    assert len(seen) == 2


def test_github_client_maps_http_errors_without_the_token():
    def opener(request, timeout_s):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    github = runs.GitHub("https://api.github.com", "secret-token-value", 1, opener)
    with pytest.raises(runs.GitHubError) as caught:
        github.run_jobs("o/r", 5)
    assert caught.value.status == 404
    assert "secret-token-value" not in str(caught.value)


def test_github_client_refuses_http():
    with pytest.raises(runs.RunsError, match="https"):
        runs.GitHub("http://api.github.com", "t", 1)


def test_latest_artifact_skips_expired_ones():
    payload = {
        "artifacts": [
            {"id": 1, "expired": False, "created_at": "2026-09-30T03:00:00Z", "workflow_run": {"id": 10}},
            {"id": 2, "expired": True, "created_at": "2026-10-01T03:00:00Z", "workflow_run": {"id": 11}},
            {"id": 3, "expired": False, "created_at": "2026-10-01T02:00:00Z", "workflow_run": {"id": 12}},
        ]
    }
    github = runs.GitHub(
        "https://api.github.com", "t", 1, lambda request, timeout_s: FakeResponse(json.dumps(payload).encode())
    )
    assert github.latest_artifact("o/r", "rc-last-green")["id"] == 3


def test_latest_artifact_reads_every_page():
    def artifact(n, *, expired):
        return {"id": n, "expired": expired, "created_at": f"2026-07-{1 + n % 28:02d}T03:00:00Z"}

    pages = {
        "1": {"artifacts": [artifact(n, expired=True) for n in range(100)]},
        "2": {"artifacts": [{"id": 500, "expired": False, "created_at": "2026-06-30T03:00:00Z"}]},
    }
    seen = []

    def opener(request, timeout_s):
        query = parse_qs(urlsplit(request.full_url).query)
        seen.append((query["name"], query["page"]))
        return FakeResponse(json.dumps(pages[query["page"][0]]).encode())

    github = runs.GitHub("https://api.github.com", "t", 1, opener)
    assert github.latest_artifact("o/r", "rc-last-green")["id"] == 500
    assert seen == [(["rc-last-green"], ["1"]), (["rc-last-green"], ["2"])]


def test_cli_find_writes_the_newest_worked_run(tmp_path, monkeypatch):
    output = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("TOKEN", "t")
    github = FakeGitHub(
        {"rc-baseline.yml": [_run(2, "2026-10-01T20:07:00Z", title="rc-baseline night=2026-10-02")]},
        {2: [{"name": JOB_STEP.job, "conclusion": "success"}]},
    )
    monkeypatch.setattr(runs, "GitHub", lambda api_url, token, timeout_s: github)
    code = runs.main(
        [
            "find", "--repo", "o/r", "--api-url", "https://api.github.com", "--token-env", "TOKEN", "--timeout-s", "5",
            "--chain", str(CHAIN), "--step", "rc-baseline", "--night", "2026-10-02", "--tz", "Europe/Prague",
            "--night-offset-hours", "3",
        ]
    )  # fmt: skip
    assert code == 0
    assert output.read_text().splitlines() == [
        "found=true",
        "run_id=2",
        "run_url=https://github.com/o/r/actions/runs/2",
    ]


def test_cli_without_a_token_fails_clearly(monkeypatch, capsys):
    monkeypatch.delenv("TOKEN", raising=False)
    code = runs.main(
        [
            "artifact",
            "--repo",
            "o/r",
            "--api-url",
            "https://api.github.com",
            "--token-env",
            "TOKEN",
            "--timeout-s",
            "5",
            "--name",
            "x",
        ]
    )
    assert code == runs.EXIT_ERROR
    assert "TOKEN holds no token" in capsys.readouterr().out


GATE = ["Clock gate"]


def test_view_jobs_names_the_failed_job_and_step():
    jobs = _freeze_jobs("failure")
    jobs[1]["id"] = 4242
    view = runs.view_jobs(jobs, GATE)
    assert view == runs.JobsView(
        in_window=True,
        gate_only=False,
        failed_job=FREEZE_STEP.job,
        failed_step=FREEZE_STEP.job_step,
        failed_job_id=4242,
    )


def test_view_jobs_tells_a_clock_gate_skip_from_a_run_the_gate_let_in():
    skipped = [{"name": "Clock gate", "conclusion": "success"}, {"name": FREEZE_STEP.job, "conclusion": "skipped"}]
    assert runs.view_jobs(skipped, GATE) == runs.JobsView(
        in_window=False, gate_only=True, failed_job="", failed_step=""
    )
    gate_failed = [{"name": "Clock gate", "conclusion": "failure", "steps": [{"name": "Ask", "conclusion": "failure"}]}]
    assert runs.view_jobs(gate_failed, GATE) == runs.JobsView(
        in_window=False, gate_only=False, failed_job="Clock gate", failed_step="Ask"
    )
    assert runs.view_jobs([{"name": "Cut", "conclusion": "success"}], GATE).gate_only is False


@pytest.mark.parametrize(
    ("status", "conclusion", "failed"),
    [
        ("completed", "failure", True),
        ("completed", "cancelled", True),
        ("completed", "timed_out", True),
        ("completed", "success", False),
        ("completed", "skipped", False),
        ("in_progress", "", False),
    ],
)
def test_a_run_counts_as_failed_only_when_it_finished_red(status, conclusion, failed):
    info = runs.RunInfo(
        id=1,
        url="u",
        created_at=datetime(2026, 10, 5, 22, 41, tzinfo=UTC),
        status=status,
        conclusion=conclusion,
        night=date(2026, 10, 6),
        event="schedule",
        worked=False,
    )
    assert info.failed is failed


def test_night_runs_records_where_each_run_failed_and_which_only_passed_the_gate():
    github = FakeGitHub(
        {
            "rc-freeze.yml": [
                _run(21, "2026-10-05T22:41:00Z", conclusion="failure"),
                _run(22, "2026-10-06T02:05:00Z"),
                _run(23, "2026-10-06T02:25:00Z", status="in_progress", conclusion=None),
            ]
        },
        {
            21: _freeze_jobs("failure"),
            22: [{"name": "Clock gate", "conclusion": "success"}, {"name": FREEZE_STEP.job, "conclusion": "skipped"}],
        },
    )
    found = runs.night_runs(
        github, repo="o/r", step=FREEZE_STEP, gate_jobs=GATE, night=date(2026, 10, 6), tz=PRAGUE, offset_hours=3
    )
    by_id = {info.id: info for info in found}
    assert (by_id[21].failed, by_id[21].in_window, by_id[21].failed_job, by_id[21].failed_step) == (
        True,
        True,
        FREEZE_STEP.job,
        FREEZE_STEP.job_step,
    )
    assert (by_id[22].failed, by_id[22].gate_only, by_id[22].worked) == (False, True, False)
    assert (by_id[23].failed, by_id[23].gate_only) == (False, False)


def test_night_runs_reads_the_jobs_of_a_failed_run_of_a_step_without_a_job():
    github = FakeGitHub(
        {"rc-cut.yml": [_run(31, "2026-10-05T22:45:00Z", conclusion="failure")]},
        {31: [{"name": "Cut", "conclusion": "failure", "steps": [{"name": "Tag", "conclusion": "failure"}]}]},
    )
    found = runs.night_runs(
        github, repo="o/f", step=STEP, gate_jobs=GATE, night=date(2026, 10, 6), tz=PRAGUE, offset_hours=3
    )
    assert [(info.failed_job, info.failed_step, info.worked) for info in found] == [("Cut", "Tag", False)]


def test_job_annotations_reads_the_check_run_of_the_job():
    seen = []

    def opener(request, timeout_s):
        seen.append(urlsplit(request.full_url).path)
        return FakeResponse(json.dumps([{"annotation_level": "failure", "message": "boom"}]).encode())

    github = runs.GitHub("https://api.github.com", "t", 1, opener)
    assert github.job_annotations("o/r", 77) == [{"annotation_level": "failure", "message": "boom"}]
    assert seen == ["/repos/o/r/check-runs/77/annotations"]


def test_job_annotations_refuses_an_object():
    github = runs.GitHub("https://api.github.com", "t", 1, lambda request, timeout_s: FakeResponse(b'{"a": 1}'))
    with pytest.raises(runs.RunsError, match="no list of objects"):
        github.job_annotations("o/r", 77)
