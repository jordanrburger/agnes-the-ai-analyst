"""The frontend-gates workflow can become a required check without stalling the queue.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: tests/test_frontend_gates_workflow.py
Deps:   pytest, PyYAML, .github/workflows/frontend-gates.yml
Tested: —

Key responsibilities:
- The gates workflow runs on ``merge_group``, so the check exists on the merge
  queue's synthetic commit.
- It never cancels a run that is not a pull-request run.

Design constraints:
- Scoped to this one workflow on purpose. Most ``pull_request`` workflows here
  are deliberately not required checks (``lint-workflows``, ``infra-validate``,
  ``macos-desktop``), so a repo-wide rule would be noise; ``ci.yml`` carries
  the same two properties and the same reasoning in its own comments.
"""

from __future__ import annotations

import os
import re
import subprocess
from fnmatch import fnmatch
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = REPO / ".github" / "workflows" / "frontend-gates.yml"


@pytest.fixture(scope="module")
def workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def triggers(workflow: dict) -> dict:
    # PyYAML resolves the bare key `on:` to the boolean True (YAML 1.1 truthiness).
    return workflow.get(True, workflow.get("on")) or {}


def test_gates_workflow_runs_on_merge_group(workflow) -> None:
    """A required check that skips `merge_group` is a queue that never merges.

    The queue tests a synthetic merge commit and only workflows listening for that event
    run on it. A required check with no run on that commit is not a red check — it is an
    absent one, which the queue waits on until it times the entry out. The trigger is
    harmless before the check is required, which is the point of adding it first.
    """
    assert "merge_group" in triggers(workflow), (
        "frontend-gates.yml does not run on `merge_group`: the moment an admin adds it to the "
        "required checks, every merge-queue entry waits forever for a check that never runs. "
        "Add a bare `merge_group:` trigger, as .github/workflows/ci.yml does."
    )


def test_gates_workflow_cancels_only_pull_request_runs(workflow) -> None:
    """Cancelling a merge-queue run reports the required check as failed, and the entry is dropped.

    Superseding a PR head is the only case where the in-flight run is genuinely worthless;
    a `main` push and a merge-group commit each answer for a commit of their own.
    """
    cancel = workflow.get("concurrency", {}).get("cancel-in-progress")
    assert cancel is not True and "pull_request" in str(cancel), (
        f"frontend-gates.yml cancels in-progress runs unconditionally (cancel-in-progress: {cancel!r}). "
        "A cancelled merge-queue run is a failed required check and the queue drops the PR. "
        "Scope it: cancel-in-progress: ${{ github.event_name == 'pull_request' }}"
    )


def test_failure_artifact_collects_the_log_serve_sh_actually_writes(workflow) -> None:
    """The server log is the one artifact a red CI run cannot be diagnosed without.

    It is also the one that silently stops being uploaded: the workflow names a path and
    `serve.sh` names another, and nothing fails when they drift apart — the upload step
    is `if-no-files-found: ignore`, by design, since the other three paths are optional.
    """
    serve = (REPO / "web" / "gates" / "serve.sh").read_text(encoding="utf-8")
    log = re.search(r'^LOG="\$OUT/(?P<name>.+)"$', serve, re.MULTILINE)
    assert log, "serve.sh no longer defines LOG relative to $OUT; update this guard with it"
    written = log.group("name").replace("$PORT", "8000")

    # The failure upload, not the advisory pixel report that is uploaded on every run.
    upload = next(
        step for job in workflow["jobs"].values() for step in job["steps"]
        if str(step.get("uses", "")).startswith("actions/upload-artifact")
        and "failure()" in str(step.get("if", ""))
    )
    paths = [line.strip() for line in upload["with"]["path"].splitlines() if line.strip()]
    assert any(fnmatch(f"web/gates/output/{written}", p) for p in paths), (
        f"the gates upload {paths} but serve.sh writes web/gates/output/{written} — "
        "a failed run would ship no server log"
    )


def _gates_decision(tmp_path: Path, change: dict[str, str | None], rename: tuple[str, str] | None = None) -> str:
    def git(*args: str) -> str:
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True, env=env).stdout.strip()

    git("init", "-q")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "page.tsx").write_text("export const page = 1\n" * 20)
    (tmp_path / "README.md").write_text("x\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    if rename:
        git("mv", *rename)
    for path, content in change.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(content or "")
    git("add", "-A")
    git("commit", "-qm", "head")
    step = next(s for s in yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["decide"]["steps"] if s.get("id") == "paths")
    output = tmp_path / "out"
    env = {**os.environ, "EVENT": "merge_group", "MQ_BASE": base, "MQ_HEAD": git("rev-parse", "HEAD"), "GITHUB_OUTPUT": str(output)}
    subprocess.run(["bash", "-c", step["run"]], cwd=tmp_path, check=True, env=env, capture_output=True)
    return output.read_text().strip()


@pytest.mark.parametrize(
    ("change", "rename", "expected"),
    [
        pytest.param({"README.md": "y\n"}, None, "run=false", id="docs-only-skips"),
        pytest.param({"web/page.tsx": "export const page = 2\n"}, None, "run=true", id="web-change-runs"),
        pytest.param({"src/engine.py": "x = 1\n"}, None, "run=true", id="backend-change-runs"),
        pytest.param({"uv.lock": "x\n"}, None, "run=true", id="dependency-change-runs"),
        pytest.param({}, ("web/page.tsx", "page.tsx"), "run=true", id="rename-out-of-web-runs"),
    ],
)
def test_frontend_gates_run_when_what_the_server_serves_changes(tmp_path: Path, change, rename, expected) -> None:
    assert _gates_decision(tmp_path, change, rename) == expected
