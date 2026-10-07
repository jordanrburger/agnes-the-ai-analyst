from __future__ import annotations

import importlib
import io
import json
import sys
import urllib.error
from pathlib import Path
from urllib.parse import urlsplit

import pytest

RC_DIR = Path(__file__).resolve().parent.parent / "scripts" / "rc"
if str(RC_DIR) not in sys.path:
    sys.path.insert(0, str(RC_DIR))

alert = importlib.import_module("freeze_alert")
gh_api = importlib.import_module("gh_api")

REPO = "keboola/agnes-the-ai-analyst"
RUN_ID = 37391375469
RUN_URL = f"https://github.com/{REPO}/actions/runs/{RUN_ID}"
JOB = "Freeze tonight's candidate"
JOB_ID = 99887766
ALERT = "#E01E5A"
REFUSED = (
    "could not start rc-cut.yml in keboola/agnes-fleet: unable to determine default branch for "
    "keboola/agnes-fleet: GraphQL: Resource not accessible by personal access token "
    "(repository.defaultBranchRef); it has to exist on main of that repository and RC_CHAIN_TO_FLEET has to "
    "be allowed to run it; nothing was handed to fleet for night 2026-10-06"
)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _jobs(step_conclusion="failure"):
    return {
        "jobs": [
            {"id": 1, "name": "Clock gate", "conclusion": "success", "steps": []},
            {
                "id": JOB_ID,
                "name": JOB,
                "conclusion": "failure",
                "steps": [
                    {"name": "Keep the candidate", "conclusion": "success"},
                    {"name": "Start the fleet candidate cut", "conclusion": step_conclusion},
                ],
            },
        ]
    }


ANNOTATIONS = [
    {"annotation_level": "failure", "message": "Process completed with exit code 1."},
    {"annotation_level": "warning", "message": "Node 20 is deprecated"},
    {"annotation_level": "failure", "message": REFUSED},
]


def _github(answers):
    seen = []

    def opener(request, timeout_s):
        path = urlsplit(request.full_url).path
        seen.append(path)
        answer = answers[path]
        if isinstance(answer, Exception):
            raise answer
        return FakeResponse(json.dumps(answer).encode())

    return gh_api.GitHub("https://api.github.com", "tok", 5, opener), seen


def _answers(jobs=None, annotations=None):
    return {
        f"/repos/{REPO}/actions/runs/{RUN_ID}/jobs": _jobs() if jobs is None else jobs,
        f"/repos/{REPO}/check-runs/{JOB_ID}/annotations": ANNOTATIONS if annotations is None else annotations,
    }


def test_the_failed_step_and_its_error_line_are_read_from_the_run():
    github, seen = _github(_answers())
    failure = alert.read_failure(github, repo=REPO, run_id=RUN_ID, job_name=JOB, error_chars=500)
    assert failure == alert.Failure("Start the fleet candidate cut", REFUSED)
    assert seen[-1] == f"/repos/{REPO}/check-runs/{JOB_ID}/annotations"


def test_the_exit_code_annotation_is_the_last_resort():
    assert gh_api.error_line(ANNOTATIONS[:1], 500) == "Process completed with exit code 1."
    assert gh_api.error_line([], 500) == ""
    assert gh_api.error_line([{"annotation_level": "failure", "message": "two\nlines"}], 500) == "two lines"
    assert gh_api.error_line(ANNOTATIONS, 20) == REFUSED[:19] + "…"


def test_a_job_that_timed_out_without_a_failed_step_says_so():
    jobs = _jobs(step_conclusion="success")
    jobs["jobs"][1]["conclusion"] = "cancelled"
    github, _ = _github(_answers(jobs=jobs, annotations=[]))
    failure = alert.read_failure(github, repo=REPO, run_id=RUN_ID, job_name=JOB, error_chars=500)
    assert failure == alert.Failure("", "the job ended cancelled without a failed step")


def test_a_missing_job_is_reported():
    github, _ = _github(_answers(jobs={"jobs": []}))
    assert alert.read_failure(github, repo=REPO, run_id=RUN_ID, job_name=JOB, error_chars=500).error == (
        f"the job '{JOB}' is not in this run"
    )


def test_the_message_names_night_step_error_and_run():
    payload = alert.render(
        "2026-10-06", JOB, alert.Failure("Start the fleet candidate cut", REFUSED), RUN_URL, alert_colour=ALERT
    )
    assert payload["text"] == "⚠️ RC freeze 2026-10-06: the freeze failed at 'Start the fleet candidate cut'"
    assert "no candidate" not in payload["text"]
    assert "blocks" not in payload
    [attachment] = payload["attachments"]
    assert attachment["color"] == ALERT
    assert attachment["fallback"] == payload["text"]
    fields, error, run = attachment["blocks"]
    assert [item["text"] for item in fields["fields"]] == [
        "*Night*\n2026-10-06",
        "*Step*\nStart the fleet candidate cut",
    ]
    assert "Resource not accessible by personal access token" in error["text"]["text"]
    assert run["text"]["text"] == f"<{RUN_URL}|freeze run>"


def _main(tmp_path, monkeypatch, answers):
    github, _ = _github(answers)
    monkeypatch.setattr(alert, "GitHub", lambda api_url, token, timeout_s: github)
    monkeypatch.setenv("GH_TOKEN", "tok")
    out = tmp_path / "alert.json"
    code = alert.main(
        [
            "--repo", REPO, "--run-id", str(RUN_ID), "--run-url", RUN_URL, "--job", JOB, "--night", "2026-10-06",
            "--api-url", "https://api.github.com", "--token-env", "GH_TOKEN", "--timeout-s", "5", "--error-chars", "500",
            "--alert-colour", ALERT, "--slack-out", str(out),
        ]
    )  # fmt: skip
    return code, out


def test_cli_writes_the_payload(tmp_path, monkeypatch, capsys):
    code, out = _main(tmp_path, monkeypatch, _answers())
    assert code == alert.EXIT_OK
    payload = json.loads(out.read_text())
    assert "Resource not accessible" in json.dumps(payload)
    assert payload["attachments"][0]["color"] == ALERT
    assert "tok" not in capsys.readouterr().out


def test_cli_still_alerts_when_the_run_cannot_be_read(tmp_path, monkeypatch, capsys):
    refused = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
    code, out = _main(tmp_path, monkeypatch, {f"/repos/{REPO}/actions/runs/{RUN_ID}/jobs": refused})
    assert code == alert.EXIT_OK
    payload = json.loads(out.read_text())
    assert payload["text"].startswith("⚠️ RC freeze 2026-10-06: the freeze failed in 'Freeze tonight's candidate'")
    assert "could not be read (GitHub answered 403" in json.dumps(payload)
    assert "::warning::" in capsys.readouterr().out


def test_get_list_refuses_an_object():
    github, _ = _github({"/x": {"not": "a list"}})
    with pytest.raises(gh_api.GitHubError, match="no list of objects"):
        github.get_list("/x")
    github, _ = _github({"/y": [{"a": 1}]})
    assert github.get_list("/y") == [{"a": 1}]
