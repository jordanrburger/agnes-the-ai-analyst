from __future__ import annotations

import importlib
import io
import json
import sys
import urllib.error
from datetime import date, datetime, time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

RC_DIR = Path(__file__).resolve().parent.parent / "scripts" / "rc"
if str(RC_DIR) not in sys.path:
    sys.path.insert(0, str(RC_DIR))

gate = importlib.import_module("clock_gate")

WINDOW = gate.parse_window("00:30-02:59")
WORKFLOW = "rc-freeze.yml"
REPO = "keboola/agnes-the-ai-analyst"
CURRENT = 500
BRANCH = "main"


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _run(
    run_id: int,
    created: str,
    *,
    status="completed",
    conclusion="success",
    title="RC freeze (scheduled)",
    branch=BRANCH,
):
    return {
        "id": run_id,
        "created_at": created,
        "status": status,
        "conclusion": conclusion,
        "display_title": title,
        "head_branch": branch,
        "html_url": f"https://github.com/{REPO}/actions/runs/{run_id}",
    }


WORKED = [
    {"name": "Clock gate", "conclusion": "success"},
    {"name": "Freeze tonight's candidate", "conclusion": "success"},
]
GATED_OUT = [
    {"name": "Clock gate", "conclusion": "success"},
    {"name": "Freeze tonight's candidate", "conclusion": "skipped"},
]


class FakeGitHub:
    def __init__(self, runs=(), jobs=None):
        self.runs = list(runs)
        self.jobs = jobs or {}
        self.calls: list[tuple[str, str, dict]] = []

    def pages(self, path, key, params):
        self.calls.append((path, key, params))
        if path.endswith("/runs"):
            assert key == "workflow_runs"
            return self.runs
        assert key == "jobs"
        return self.jobs[int(path.split("/")[-2])]


def _decide(github, now: str, **work):
    return gate.decide(
        github, repo=REPO, workflow=WORKFLOW, window=WINDOW, now=_at(now), current_run_id=CURRENT, **work
    )


@pytest.mark.parametrize("text", ["0:30-02:59", "24:00-01:00", "00:60-01:00", "00:30", "00:30-00:30", " 00:30-02:59"])
def test_a_malformed_window_is_refused(text):
    with pytest.raises(gate.GateError):
        gate.parse_window(text)


@pytest.mark.parametrize(
    ("moment", "inside"),
    [
        (time(0, 29, 59), False),
        (time(0, 30, 0), True),
        pytest.param(time(2, 59, 59), True, id="the last minute is inside"),
        (time(3, 0, 0), False),
        (time(12, 0), False),
    ],
)
def test_window_edges(moment, inside):
    assert WINDOW.contains(moment) is inside


def test_a_window_may_cross_midnight():
    window = gate.parse_window("22:00-01:00")
    assert window.contains(time(23, 59))
    assert window.contains(time(0, 30))
    assert window.contains(time(1, 0, 59))
    assert not window.contains(time(1, 1))
    assert not window.contains(time(21, 59))


@pytest.mark.parametrize(
    ("now", "run"),
    [
        pytest.param("2026-10-01T22:29:59+00:00", False, id="00:29:59 CEST"),
        pytest.param("2026-10-01T22:30:00+00:00", True, id="00:30 CEST"),
        pytest.param("2026-10-02T00:59:59+00:00", True, id="02:59:59 CEST"),
        pytest.param("2026-10-02T01:00:00+00:00", False, id="03:00 CEST"),
        pytest.param("2026-12-01T23:29:00+00:00", False, id="00:29 CET"),
        pytest.param("2026-12-01T23:30:00+00:00", True, id="00:30 CET"),
        pytest.param("2026-12-02T01:59:00+00:00", True, id="02:59 CET"),
        pytest.param("2026-12-02T02:00:00+00:00", False, id="03:00 CET"),
    ],
)
def test_runs_only_inside_the_prague_window_in_both_seasons(now, run):
    github = FakeGitHub()
    decision = _decide(github, now)
    assert decision.run is run
    if not run:
        assert "outside the window 00:30-02:59" in decision.reason
        assert github.calls == []


def test_the_night_is_named_by_its_morning_across_midnight():
    at_23_59_prague = _decide(FakeGitHub(), "2026-10-01T21:59:00+00:00")
    at_00_33_prague = _decide(FakeGitHub(), "2026-10-01T22:33:00+00:00")
    assert at_23_59_prague.night == at_00_33_prague.night == date(2026, 10, 2)


def test_runs_are_listed_from_the_start_of_the_night_before():
    github = FakeGitHub()
    _decide(github, "2026-10-01T22:33:00+00:00")
    path, _, params = github.calls[0]
    assert path == f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs"
    nine_pm_prague_two_evenings_before = ">=2026-09-30T19:00:00Z"
    assert params["created"] == nine_pm_prague_two_evenings_before
    assert "branch" not in params


PROMOTE_JOB = "Promote"
PROMOTED_THEN_ANNOUNCE_FAILED = [
    {"name": "Clock gate", "conclusion": "success"},
    {"name": "Read tonight's candidate", "conclusion": "success"},
    {"name": PROMOTE_JOB, "conclusion": "success"},
    {"name": "Announce and start fleet", "conclusion": "failure"},
]


def test_with_a_work_job_a_red_run_whose_job_succeeded_counts():
    github = FakeGitHub([_run(10, "2026-10-02T04:07:05Z", conclusion="failure")], {10: PROMOTED_THEN_ANNOUNCE_FAILED})
    decision = gate.decide(
        github,
        repo=REPO,
        workflow="promote-daily.yml",
        window=gate.parse_window("06:00-06:44"),
        now=_at("2026-10-02T04:19:00+00:00"),
        current_run_id=CURRENT,
        work_jobs=(PROMOTE_JOB,),
    )
    assert decision.run is False
    assert "already did the work for night 2026-10-02" in decision.reason


@pytest.mark.parametrize(
    "jobs",
    [
        pytest.param(
            [{"name": "Clock gate", "conclusion": "success"}, {"name": PROMOTE_JOB, "conclusion": "failure"}],
            id="the work job failed",
        ),
        pytest.param(
            [{"name": "Clock gate", "conclusion": "success"}, {"name": PROMOTE_JOB, "conclusion": "skipped"}],
            id="the work job was skipped",
        ),
        pytest.param(
            [{"name": "Clock gate", "conclusion": "success"}, {"name": "Other", "conclusion": "success"}],
            id="another job succeeded",
        ),
    ],
)
def test_with_a_work_job_only_that_job_succeeding_counts(jobs):
    github = FakeGitHub([_run(10, "2026-10-01T22:33:05Z", conclusion="failure")], {10: jobs})
    assert _decide(github, "2026-10-01T22:53:00+00:00", work_jobs=(PROMOTE_JOB,)).run is True


FREEZE_JOB = "Freeze tonight's candidate"
DISPATCH_STEP = "Start the fleet candidate cut"


def _freeze_job(dispatch: str | None, job: str = "failure") -> list[dict]:
    steps = [{"name": "Resolve the build behind the channel tag", "conclusion": "success"}]
    if dispatch is not None:
        steps.append({"name": DISPATCH_STEP, "conclusion": dispatch})
    return [{"name": "Clock gate", "conclusion": "success"}, {"name": FREEZE_JOB, "conclusion": job, "steps": steps}]


def test_with_a_work_step_a_run_that_dispatched_and_then_failed_counts():
    github = FakeGitHub([_run(10, "2026-10-01T22:33:05Z", conclusion="failure")], {10: _freeze_job("success")})
    decision = _decide(github, "2026-10-01T22:53:00+00:00", work_jobs=(FREEZE_JOB,), work_step=DISPATCH_STEP)
    assert decision.run is False
    assert "already did the work" in decision.reason


@pytest.mark.parametrize(
    "jobs",
    [
        pytest.param(_freeze_job("failure"), id="the dispatch failed"),
        pytest.param(_freeze_job("skipped"), id="the dispatch was skipped"),
        pytest.param(_freeze_job(None), id="the job never reached the dispatch"),
    ],
)
def test_with_a_work_step_a_run_that_did_not_dispatch_does_not_count(jobs):
    github = FakeGitHub([_run(10, "2026-10-01T22:33:05Z", conclusion="failure")], {10: jobs})
    assert _decide(github, "2026-10-01T22:53:00+00:00", work_jobs=(FREEZE_JOB,), work_step=DISPATCH_STEP).run is True


@pytest.mark.parametrize("job", [PROMOTE_JOB, "promote"])
def test_a_run_counts_under_any_name_its_work_job_has_had(job):
    jobs = [{"name": "Clock gate", "conclusion": "skipped"}, {"name": job, "conclusion": "success"}]
    github = FakeGitHub([_run(10, "2026-10-01T21:00:05Z", title="Promote :daily")], {10: jobs})
    assert _decide(github, "2026-10-01T22:53:00+00:00", work_jobs=(PROMOTE_JOB, "promote")).run is False
    assert _decide(github, "2026-10-01T22:53:00+00:00", work_jobs=("Other",)).run is True


def test_a_dispatch_from_another_branch_counts_because_fleet_got_it():
    feature = _run(10, "2026-10-01T22:35:05Z", title="RC freeze night=2026-10-02", branch="rc-testing")
    github = FakeGitHub([feature], {10: _freeze_job("success", job="success")})
    decision = _decide(github, "2026-10-01T22:53:00+00:00", work_jobs=(FREEZE_JOB,), work_step=DISPATCH_STEP)
    assert decision.run is False
    assert "already did the work for night 2026-10-02" in decision.reason


def test_a_run_on_another_branch_that_did_not_dispatch_does_not_count():
    feature = _run(10, "2026-10-01T22:35:05Z", title="RC freeze night=2026-10-02", branch="rc-testing")
    github = FakeGitHub([feature], {10: _freeze_job("failure")})
    assert _decide(github, "2026-10-01T22:53:00+00:00", work_jobs=(FREEZE_JOB,), work_step=DISPATCH_STEP).run is True


def test_an_unfinished_run_on_another_branch_holds_the_step_back():
    unfinished = _run(10, "2026-10-01T22:33:05Z", status="in_progress", conclusion=None, branch="rc-testing")
    decision = _decide(FakeGitHub([unfinished]), "2026-10-01T22:53:00+00:00")
    assert decision.run is False
    assert "still in_progress" in decision.reason


def test_a_named_night_ignores_the_clock_and_counts_any_branch():
    github = FakeGitHub(
        [_run(10, "2026-10-02T10:00:05Z", title="RC freeze night=2026-10-02", branch="rc-testing")],
        {10: _freeze_job("success")},
    )
    refused = gate.decide_night(
        github,
        repo=REPO,
        workflow=WORKFLOW,
        night=date(2026, 10, 2),
        current_run_id=CURRENT,
        work_jobs=(FREEZE_JOB,),
        work_step=DISPATCH_STEP,
    )
    assert refused.run is False
    assert refused.night == date(2026, 10, 2)
    assert github.calls[0][2]["created"] == ">=2026-09-30T19:00:00Z"
    other_night = gate.decide_night(
        github,
        repo=REPO,
        workflow=WORKFLOW,
        night=date(2026, 10, 1),
        current_run_id=CURRENT,
        work_jobs=(FREEZE_JOB,),
        work_step=DISPATCH_STEP,
    )
    assert other_night.run is True


def test_dst_fall_back_night_runs_once_across_both_02_hours():
    at_02_33_cest = _decide(FakeGitHub(), "2026-10-25T00:33:00+00:00")
    at_02_33_cet = _decide(FakeGitHub(), "2026-10-25T01:33:00+00:00")
    assert at_02_33_cest.run and at_02_33_cet.run
    assert at_02_33_cest.night == at_02_33_cet.night == date(2026, 10, 25)
    done_at_02_33_cest = FakeGitHub([_run(10, "2026-10-25T00:33:05Z")], {10: WORKED})
    repeat_at_02_33_cet = _decide(done_at_02_33_cest, "2026-10-25T01:33:00+00:00")
    assert repeat_at_02_33_cet.run is False
    assert "already did the work for night 2026-10-25" in repeat_at_02_33_cet.reason
    at_03_00_cet = _decide(FakeGitHub(), "2026-10-25T02:00:00+00:00")
    assert at_03_00_cet.run is False


def test_dst_spring_forward_night_keeps_the_hour_before_the_jump():
    at_00_33_cet = _decide(FakeGitHub(), "2027-03-27T23:33:00+00:00")
    at_01_53_cet = _decide(FakeGitHub(), "2027-03-28T00:53:00+00:00")
    at_03_13_cest = _decide(FakeGitHub(), "2027-03-28T01:13:00+00:00")
    assert at_00_33_cet.run is True
    assert at_01_53_cet.run is True
    assert at_01_53_cet.night == date(2027, 3, 28)
    assert at_03_13_cest.run is False


def test_already_ran_tonight_holds_the_step_back():
    github = FakeGitHub([_run(10, "2026-10-01T22:33:05Z")], {10: WORKED})
    decision = _decide(github, "2026-10-01T22:53:00+00:00")
    assert decision.run is False
    assert f"https://github.com/{REPO}/actions/runs/10" in decision.reason


def test_a_manual_run_named_for_tonight_counts():
    github = FakeGitHub([_run(10, "2026-10-01T17:05:00Z", title="RC freeze night=2026-10-02")], {10: WORKED})
    assert _decide(github, "2026-10-01T22:33:00+00:00").run is False


@pytest.mark.parametrize(
    ("run", "jobs"),
    [
        pytest.param(_run(10, "2026-10-01T22:33:05Z"), GATED_OUT, id="its gate let nothing through"),
        pytest.param(_run(10, "2026-10-01T22:33:05Z", conclusion="failure"), WORKED, id="the freeze failed"),
        pytest.param(_run(10, "2026-10-01T22:33:05Z", conclusion="cancelled"), WORKED, id="cancelled"),
        pytest.param(_run(10, "2026-09-30T22:33:05Z"), WORKED, id="yesterday's night"),
        pytest.param(
            _run(10, "2026-10-01T22:33:05Z", title="RC freeze night=2026-10-01"), WORKED, id="named for yesterday"
        ),
    ],
)
def test_runs_that_did_not_do_tonights_work_do_not_count(run, jobs):
    assert _decide(FakeGitHub([run], {10: jobs}), "2026-10-01T22:53:00+00:00").run is True


def test_an_earlier_unfinished_run_holds_the_step_back_but_a_later_one_does_not():
    earlier = FakeGitHub([_run(10, "2026-10-01T22:33:05Z", status="in_progress", conclusion=None)])
    decision = _decide(earlier, "2026-10-01T22:53:00+00:00")
    assert decision.run is False
    assert "still in_progress" in decision.reason
    later = FakeGitHub([_run(CURRENT + 1, "2026-10-01T22:53:30Z", status="queued", conclusion=None)])
    assert _decide(later, "2026-10-01T22:53:00+00:00").run is True


def test_the_current_run_is_not_its_own_earlier_run():
    github = FakeGitHub([_run(CURRENT, "2026-10-01T22:53:00Z", status="in_progress", conclusion=None)])
    assert _decide(github, "2026-10-01T22:53:10+00:00").run is True


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _env(tmp_path: Path) -> dict[str, str]:
    return {
        "GH_TOKEN": "t0ken-value",
        "GITHUB_API_URL": "https://api.github.com",
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_RUN_ID": str(CURRENT),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }


def _serve(monkeypatch, answers):
    seen: list[str] = []

    def fake_urlopen(request, timeout):
        seen.append(request.full_url)
        assert request.headers["Authorization"] == "Bearer t0ken-value"
        parts = urlsplit(request.full_url)
        answer = answers(parts.path, parse_qs(parts.query))
        if isinstance(answer, Exception):
            raise answer
        return _Response(json.dumps(answer).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    return seen


def _read(path: Path) -> str:
    return path.read_text() if path.exists() else ""


def test_cli_writes_night_run_and_a_one_line_reason(tmp_path, monkeypatch, capsys):
    def answers(path, query):
        if path.endswith("/runs"):
            return {"workflow_runs": [_run(10, "2026-10-01T22:33:05Z")]}
        return {"jobs": WORKED}

    _serve(monkeypatch, answers)
    env = _env(tmp_path)
    code = gate.main(["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "2026-10-02T00:53:00+02:00"], env)
    assert code == 0
    assert _read(tmp_path / "output") == "night=2026-10-02\nrun=false\n"
    summary = _read(tmp_path / "summary")
    assert summary.count("\n") == 1 and summary.startswith("Clock gate: run=false, because ")
    assert "t0ken-value" not in capsys.readouterr().out + summary


def test_cli_lets_a_first_run_through(tmp_path, monkeypatch):
    _serve(monkeypatch, lambda path, query: {"workflow_runs": []})
    code = gate.main(
        ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "2026-10-01T22:33:00Z"], _env(tmp_path)
    )
    assert code == 0
    assert _read(tmp_path / "output") == "night=2026-10-02\nrun=true\n"


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.HTTPError("https://api.github.com/x", 502, "Bad Gateway", {}, None),
        urllib.error.HTTPError("https://api.github.com/x", 401, "Unauthorized", {}, None),
        urllib.error.URLError("connection refused"),
        TimeoutError(),
    ],
)
def test_cli_fails_loudly_when_github_cannot_be_read(tmp_path, monkeypatch, capsys, failure):
    _serve(monkeypatch, lambda path, query: failure)
    code = gate.main(
        ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "2026-10-01T22:33:00Z"], _env(tmp_path)
    )
    assert code == gate.EXIT_ERROR
    assert _read(tmp_path / "output") == ""
    out = capsys.readouterr().out
    assert out.startswith("::error::clock gate: ")
    assert "t0ken-value" not in out


def test_cli_fails_loudly_when_the_jobs_cannot_be_read(tmp_path, monkeypatch):
    def answers(path, query):
        if path.endswith("/runs"):
            return {"workflow_runs": [_run(10, "2026-10-01T22:33:05Z")]}
        return urllib.error.HTTPError("https://api.github.com/x", 500, "boom", {}, None)

    _serve(monkeypatch, answers)
    code = gate.main(
        ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "2026-10-01T22:53:00Z"], _env(tmp_path)
    )
    assert code == gate.EXIT_ERROR
    assert _read(tmp_path / "output") == ""


@pytest.mark.parametrize(
    "answer",
    [
        ["not", "an", "object"],
        {"message": "no workflow_runs key"},
        pytest.param({"workflow_runs": [{"id": 10}]}, id="a run without created_at"),
    ],
)
def test_cli_fails_loudly_on_an_unexpected_answer(tmp_path, monkeypatch, answer):
    _serve(monkeypatch, lambda path, query: answer)
    code = gate.main(
        ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "2026-10-01T22:33:00Z"], _env(tmp_path)
    )
    assert code == gate.EXIT_ERROR
    assert _read(tmp_path / "output") == ""


def test_cli_pages_through_every_run(tmp_path, monkeypatch):
    def answers(path, query):
        if path.endswith("/runs"):
            page = int(query["page"][0])
            if page == 1:
                return {"workflow_runs": [_run(i, "2026-10-01T19:30:00Z", conclusion="failure") for i in range(100)]}
            return {"workflow_runs": [_run(200, "2026-10-01T22:33:05Z")]}
        return {"jobs": WORKED}

    seen = _serve(monkeypatch, answers)
    code = gate.main(
        ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "2026-10-01T22:53:00Z"], _env(tmp_path)
    )
    assert code == 0
    assert _read(tmp_path / "output").endswith("run=false\n")
    assert sum("/runs?" in url for url in seen) == 2


@pytest.mark.parametrize("missing", ["GH_TOKEN", "GITHUB_OUTPUT", "GITHUB_RUN_ID"])
def test_cli_fails_fast_without_its_environment(tmp_path, capsys, missing):
    env = _env(tmp_path)
    del env[missing]
    code = gate.main(["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "2026-10-01T22:33:00Z"], env)
    assert code == gate.EXIT_ERROR
    assert missing in capsys.readouterr().out


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(
            ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "2026-10-01T22:33:00"],
            id="--now without offset",
        ),
        ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "yesterday"],
        ["--window", "0030-0259", "--workflow", WORKFLOW],
        ["--window", "00:30-02:59", "--workflow", "../other.yml"],
        pytest.param(
            ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--work-step", DISPATCH_STEP],
            id="--work-step without --work-job",
        ),
        pytest.param(["--window", "00:30-02:59", "--workflow", WORKFLOW, "--work-job", " "], id="blank --work-job"),
        pytest.param(
            ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--work-job", FREEZE_JOB, "--work-job", ""],
            id="one blank --work-job of two",
        ),
        pytest.param(["--night", "2026-10-2", "--workflow", WORKFLOW], id="--night not YYYY-MM-DD"),
        pytest.param(["--night", "2026-02-30", "--workflow", WORKFLOW], id="--night not a calendar date"),
        pytest.param(
            ["--night", "2026-10-02", "--workflow", WORKFLOW, "--now", "2026-10-01T22:33:00Z"], id="--night with --now"
        ),
    ],
)
def test_cli_refuses_bad_arguments(tmp_path, args):
    assert gate.main(args, _env(tmp_path)) == gate.EXIT_ERROR
    assert _read(tmp_path / "output") == ""


def test_cli_passes_the_work_job_and_step_to_the_gate(tmp_path, monkeypatch):
    def answers(path, query):
        if path.endswith("/runs"):
            assert "branch" not in query
            return {"workflow_runs": [_run(10, "2026-10-01T22:33:05Z", conclusion="failure")]}
        return {"jobs": _freeze_job("success")}

    _serve(monkeypatch, answers)
    args = ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "2026-10-01T22:53:00Z"]
    code = gate.main([*args, "--work-job", FREEZE_JOB, "--work-step", DISPATCH_STEP], _env(tmp_path))
    assert code == 0
    assert _read(tmp_path / "output") == "night=2026-10-02\nrun=false\n"


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["--workflow", WORKFLOW], id="neither --window nor --night"),
        pytest.param(["--window", "00:30-02:59", "--night", "2026-10-02", "--workflow", WORKFLOW], id="both"),
    ],
)
def test_cli_needs_exactly_one_of_window_and_night(tmp_path, args):
    with pytest.raises(SystemExit):
        gate.main(args, _env(tmp_path))
    assert _read(tmp_path / "output") == ""


def test_cli_counts_each_work_job_name_given(tmp_path, monkeypatch):
    def answers(path, query):
        if path.endswith("/runs"):
            return {"workflow_runs": [_run(10, "2026-10-01T21:00:05Z", title="Promote :daily")]}
        return {"jobs": [{"name": "promote", "conclusion": "success"}]}

    _serve(monkeypatch, answers)
    args = ["--window", "06:00-06:44", "--workflow", "promote-daily.yml", "--now", "2026-10-02T04:19:00Z"]
    code = gate.main([*args, "--work-job", PROMOTE_JOB, "--work-job", "promote"], _env(tmp_path))
    assert code == 0
    assert _read(tmp_path / "output") == "night=2026-10-02\nrun=false\n"


def test_cli_with_a_night_lets_a_first_freeze_of_that_night_through(tmp_path, monkeypatch):
    _serve(monkeypatch, lambda path, query: {"workflow_runs": []})
    args = ["--night", "2026-10-02", "--workflow", WORKFLOW, "--work-job", FREEZE_JOB, "--work-step", DISPATCH_STEP]
    assert gate.main(args, _env(tmp_path)) == 0
    assert _read(tmp_path / "output") == "night=2026-10-02\nrun=true\n"
    assert _read(tmp_path / "summary").startswith("Clock gate: run=true, because ")


def test_cli_with_a_night_refuses_one_already_handed_to_fleet_from_any_branch(tmp_path, monkeypatch, capsys):
    def answers(path, query):
        if path.endswith("/runs"):
            return {"workflow_runs": [_run(10, "2026-10-01T22:33:05Z", branch="rc-testing")]}
        return {"jobs": _freeze_job("success", job="success")}

    _serve(monkeypatch, answers)
    args = ["--night", "2026-10-02", "--workflow", WORKFLOW, "--work-job", FREEZE_JOB, "--work-step", DISPATCH_STEP]
    assert gate.main(args, _env(tmp_path)) == gate.EXIT_REFUSED
    assert _read(tmp_path / "output") == ""
    out = capsys.readouterr().out
    assert out.startswith("::error::clock gate: refused, because ")
    assert f"https://github.com/{REPO}/actions/runs/10" in out
    assert "t0ken-value" not in out
