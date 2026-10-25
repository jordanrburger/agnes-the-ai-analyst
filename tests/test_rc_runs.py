from __future__ import annotations

import importlib.util
import io
import json
import sys
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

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


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_latest_successful_run_asks_for_the_newest_success_and_sends_the_token():
    seen = []

    def opener(request, timeout_s):
        url = urlsplit(request.full_url)
        seen.append((url.path, parse_qs(url.query), request.get_header("Authorization"), timeout_s))
        return FakeResponse(
            json.dumps({"workflow_runs": [{"id": 7, "html_url": "https://github.com/o/r/actions/runs/7"}]}).encode()
        )

    github = runs.GitHub("https://api.github.com", "tok", 9, opener)
    assert github.latest_successful_run("o/r", "rc-acceptance-baseline.yml", branch="main", event="workflow_dispatch")["id"] == 7
    assert seen == [
        (
            "/repos/o/r/actions/workflows/rc-acceptance-baseline.yml/runs",
            {"status": ["success"], "branch": ["main"], "event": ["workflow_dispatch"], "per_page": ["1"]},
            "Bearer tok",
            9,
        )
    ]


def test_latest_successful_run_is_none_without_a_success():
    github = runs.GitHub(
        "https://api.github.com", "t", 1, lambda request, timeout_s: FakeResponse(b'{"workflow_runs": []}')
    )
    assert github.latest_successful_run("o/r", "rc-acceptance-baseline.yml", branch="main", event="workflow_dispatch") is None


NOW = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)
JOB = "Run tests/remote on qa-baseline"
BASELINE = {
    "id": 7,
    "path": ".github/workflows/rc-acceptance-baseline.yml",
    "head_repository": {"full_name": "o/r"},
    "head_branch": "main",
    "event": "workflow_dispatch",
    "status": "completed",
    "conclusion": "success",
    "created_at": "2026-10-16T08:00:00Z",
}
JOBS = [{"name": JOB, "conclusion": "success"}]


def _unusable(run=BASELINE, jobs=JOBS):
    return runs.unusable_reason(
        run,
        jobs,
        repo="o/r",
        workflow="rc-acceptance-baseline.yml",
        branch="main",
        event="workflow_dispatch",
        job=JOB,
        max_age=timedelta(hours=24),
        now=NOW,
    )


def test_a_fresh_main_dispatch_whose_job_passed_is_a_baseline():
    assert _unusable() is None


@pytest.mark.parametrize(
    ("run", "jobs", "fragment"),
    [
        ({**BASELINE, "path": ".github/workflows/other.yml"}, JOBS, "not of 'rc-acceptance-baseline.yml'"),
        ({**BASELINE, "head_repository": {"full_name": "fork/r"}}, JOBS, "outside o/r"),
        ({**BASELINE, "head_branch": "feature/x"}, JOBS, "not 'main'"),
        ({**BASELINE, "event": "push"}, JOBS, "not 'workflow_dispatch'"),
        ({**BASELINE, "conclusion": "failure"}, JOBS, "did not complete successfully"),
        ({**BASELINE, "created_at": "2026-10-15T11:59:00Z"}, JOBS, "ago"),
        ({**BASELINE, "created_at": "2026-10-16T08:00:00"}, JOBS, "ago"),
        (BASELINE, [{"name": JOB, "conclusion": "failure"}], "no successful job"),
        (BASELINE, [{"name": "Other", "conclusion": "success"}], "no successful job"),
    ],
)
def test_a_run_that_is_not_a_trustworthy_baseline_is_refused(run, jobs, fragment):
    assert fragment in _unusable(run, jobs)


@pytest.mark.parametrize(
    ("status", "on_branch"), [("ahead", True), ("identical", True), ("behind", False), ("diverged", False)]
)
def test_a_commit_counts_as_on_the_branch_only_when_the_branch_contains_it(status, on_branch):
    seen = []

    def opener(request, timeout_s):
        seen.append(urlsplit(request.full_url).path)
        return FakeResponse(json.dumps({"status": status}).encode())

    github = runs.GitHub("https://api.github.com", "t", 1, opener)
    assert github.is_on_branch("o/r", "abc123", "main") is on_branch
    assert seen == ["/repos/o/r/compare/abc123...main"]


def test_github_client_maps_http_errors_without_the_token():
    def opener(request, timeout_s):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    github = runs.GitHub("https://api.github.com", "secret-token-value", 1, opener)
    with pytest.raises(runs.GitHubError) as caught:
        github.latest_successful_run("o/r", "rc-acceptance-baseline.yml", branch="main", event="workflow_dispatch")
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
