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

import re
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
