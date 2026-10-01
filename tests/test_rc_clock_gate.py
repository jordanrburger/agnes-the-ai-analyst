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


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _run(run_id: int, created: str, *, status="completed", conclusion="success", title="RC freeze (scheduled)"):
    return {
        "id": run_id,
        "created_at": created,
        "status": status,
        "conclusion": conclusion,
        "display_title": title,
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


def _decide(github, now: str):
    return gate.decide(github, repo=REPO, workflow=WORKFLOW, window=WINDOW, now=_at(now), current_run_id=CURRENT)


# --- the window ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["0:30-02:59", "24:00-01:00", "00:60-01:00", "00:30", "00:30-00:30", " 00:30-02:59"])
def test_a_malformed_window_is_refused(text):
    with pytest.raises(gate.GateError):
        gate.parse_window(text)


@pytest.mark.parametrize(
    ("moment", "inside"),
    [
        (time(0, 29, 59), False),
        (time(0, 30, 0), True),
        (time(2, 59, 59), True),  # the last minute is part of the window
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


# --- the clock ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "run"),
    [
        ("2026-10-01T22:29:59+00:00", False),  # 00:29:59 CEST
        ("2026-10-01T22:30:00+00:00", True),  # 00:30 CEST
        ("2026-10-02T00:59:59+00:00", True),  # 02:59:59 CEST
        ("2026-10-02T01:00:00+00:00", False),  # 03:00 CEST
        ("2026-12-01T23:29:00+00:00", False),  # 00:29 CET
        ("2026-12-01T23:30:00+00:00", True),  # 00:30 CET
        ("2026-12-02T01:59:00+00:00", True),  # 02:59 CET
        ("2026-12-02T02:00:00+00:00", False),  # 03:00 CET
    ],
)
def test_runs_only_inside_the_prague_window_in_both_seasons(now, run):
    github = FakeGitHub()
    decision = _decide(github, now)
    assert decision.run is run
    if not run:
        assert "outside the window 00:30-02:59" in decision.reason
        assert github.calls == []  # outside the window GitHub is not even asked


def test_the_night_is_named_by_its_morning_across_midnight():
    before = _decide(FakeGitHub(), "2026-10-01T21:59:00+00:00")  # 23:59 Prague, outside
    after = _decide(FakeGitHub(), "2026-10-01T22:33:00+00:00")  # 00:33 Prague, inside
    assert before.night == after.night == date(2026, 10, 2)


def test_runs_are_listed_from_the_start_of_the_night_before():
    github = FakeGitHub()
    _decide(github, "2026-10-01T22:33:00+00:00")
    path, _, params = github.calls[0]
    assert path == f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs"
    # 21:00 Prague two evenings before: tonight began at 21:00 on 1 October, and a manual run
    # named for tonight may have been dispatched a day ahead.
    assert params["created"] == ">=2026-09-30T19:00:00Z"


def test_dst_fall_back_night_runs_once_across_both_02_hours():
    # 2026-10-25: 03:00 CEST becomes 02:00 CET, so 02:00-02:59 Prague happens twice.
    first_pass = _decide(FakeGitHub(), "2026-10-25T00:33:00+00:00")  # 02:33 CEST
    second_pass = _decide(FakeGitHub(), "2026-10-25T01:33:00+00:00")  # 02:33 CET
    assert first_pass.run and second_pass.run
    assert first_pass.night == second_pass.night == date(2026, 10, 25)
    done = FakeGitHub([_run(10, "2026-10-25T00:33:05Z")], {10: WORKED})
    repeat = _decide(done, "2026-10-25T01:33:00+00:00")
    assert repeat.run is False
    assert "already did the work for night 2026-10-25" in repeat.reason
    assert _decide(FakeGitHub(), "2026-10-25T02:00:00+00:00").run is False  # 03:00 CET


def test_dst_spring_forward_night_keeps_the_hour_before_the_jump():
    # 2027-03-28: 02:00 CET becomes 03:00 CEST, so the window ends at 01:59 CET.
    assert _decide(FakeGitHub(), "2027-03-27T23:33:00+00:00").run is True  # 00:33 CET
    last = _decide(FakeGitHub(), "2027-03-28T00:53:00+00:00")  # 01:53 CET
    assert last.run is True
    assert last.night == date(2027, 3, 28)
    assert _decide(FakeGitHub(), "2027-03-28T01:13:00+00:00").run is False  # 03:13 CEST


# --- what earlier runs did ----------------------------------------------------------------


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
        (_run(10, "2026-10-01T22:33:05Z"), GATED_OUT),  # its gate let nothing through
        (_run(10, "2026-10-01T22:33:05Z", conclusion="failure"), WORKED),  # the freeze failed
        (_run(10, "2026-10-01T22:33:05Z", conclusion="cancelled"), WORKED),
        (_run(10, "2026-09-30T22:33:05Z"), WORKED),  # yesterday's night
        (_run(10, "2026-10-01T22:33:05Z", title="RC freeze night=2026-10-01"), WORKED),  # named for yesterday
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


# --- the command line ---------------------------------------------------------------------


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
    assert _read(tmp_path / "output") == ""  # never run=true on an unknown state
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
        {"workflow_runs": [{"id": 10}]},  # a run without created_at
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
        ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "2026-10-01T22:33:00"],  # no offset
        ["--window", "00:30-02:59", "--workflow", WORKFLOW, "--now", "yesterday"],
        ["--window", "0030-0259", "--workflow", WORKFLOW],
        ["--window", "00:30-02:59", "--workflow", "../other.yml"],
    ],
)
def test_cli_refuses_bad_arguments(tmp_path, args):
    assert gate.main(args, _env(tmp_path)) == gate.EXIT_ERROR
    assert _read(tmp_path / "output") == ""
