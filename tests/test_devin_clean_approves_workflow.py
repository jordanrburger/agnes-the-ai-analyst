"""The Devin bridge approves an org member's PR exactly when Devin's findings are answered.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: tests/test_devin_clean_approves_workflow.py
Deps:   pytest, PyYAML, bash, jq, .github/workflows/devin-clean-approves.yml
Tested: —

Key responsibilities:
- Runs the workflow's own step script against a fake ``gh`` that serves one
  pull request's reviews, threads and compare status, and records every
  approval and dismissal the script would make.
- Pins the case that stranded PRs: Devin's latest verdict lists issues at the
  current head and the author answered every finding and resolved its thread
  without pushing (a description fix, a question) — nothing but an empty commit
  could ever approve it.
- Pins that such a verdict stays open while a finding thread is unresolved, or
  when the verdict claims more findings than it has resolved threads.

Design constraints:
- Only the head == reviewed commit and head "ahead" paths run here: the rebase
  path reads commit-status timestamps with GNU ``date -d``.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = REPO / ".github" / "workflows" / "devin-clean-approves.yml"

HEAD = "a" * 40
REVIEWED = "b" * 40
VERDICT_ID = 501
DEVIN = "devin-ai-integration[bot]"

pytestmark = pytest.mark.skipif(
    shutil.which("jq") is None or shutil.which("bash") is None,
    reason="needs bash and jq",
)

FAKE_GH = r"""#!/usr/bin/env bash
set -euo pipefail
jq_expr=""; method=""; args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --jq) jq_expr="$2"; shift 2 ;;
    -X) method="$2"; shift 2 ;;
    -f|-F|--repo|--body) args+=("$1=$2"); shift 2 ;;
    --paginate|--approve) args+=("$1"); shift ;;
    *) args+=("$1"); shift ;;
  esac
done
all="${args[*]}"
emit() { if [ -n "$jq_expr" ]; then jq -r "$jq_expr"; else cat; fi; }
case "$all" in
  "pr review"*--approve*) echo "APPROVE ${args[2]}" >> "$FAKE_LOG" ;;
  "api user"*) exit 1 ;;
  *collaborators*) echo '[]' | emit ;;
  *"/reviews?"*) cat "$FAKE_DIR/reviews.json" | emit ;;
  *dismissals*) echo "DISMISS $all" >> "$FAKE_LOG" ;;
  *"/compare/"*) cat "$FAKE_DIR/compare.json" | emit ;;
  *"/statuses?"*) echo '[]' | emit ;;
  *graphql*reviewThreads*) cat "$FAKE_DIR/threads.json" | emit ;;
  *graphql*) cat "$FAKE_DIR/pr.json" | emit ;;
  *) echo "fake gh: unhandled: $all" >&2; exit 2 ;;
esac
"""


def step_script() -> str:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return workflow["jobs"]["bridge"]["steps"][0]["run"]


def devin_review(review_id: int, body: str, commit: str) -> dict:
    return {
        "id": review_id,
        "user": {"login": DEVIN},
        "state": "COMMENTED",
        "body": body,
        "commit_id": commit,
    }


def thread(resolved: bool, review_id: int | None) -> dict:
    return {
        "isResolved": resolved,
        "comments": {
            "nodes": [
                {
                    "author": {"login": "devin-ai-integration"},
                    "pullRequestReview": {"databaseId": review_id},
                }
            ]
        },
    }


def run_bridge(
    tmp_path: Path,
    *,
    reviews: list[dict],
    threads: list[dict],
    compare_status: str = "ahead",
) -> list[str]:
    fake_dir = tmp_path / "fake"
    fake_bin = tmp_path / "bin"
    fake_dir.mkdir()
    fake_bin.mkdir()
    gh = fake_bin / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    pr = {
        "data": {
            "repository": {
                "pullRequest": {
                    "state": "OPEN",
                    "number": 7,
                    "isDraft": False,
                    "headRefOid": HEAD,
                    "author": {"login": "member", "__typename": "User"},
                    "headRepository": {"nameWithOwner": "acme/agnes"},
                }
            }
        }
    }
    (fake_dir / "pr.json").write_text(json.dumps(pr), encoding="utf-8")
    (fake_dir / "reviews.json").write_text(json.dumps(reviews), encoding="utf-8")
    (fake_dir / "compare.json").write_text(json.dumps({"status": compare_status}), encoding="utf-8")
    (fake_dir / "threads.json").write_text(
        json.dumps(
            {
                "data": {
                    "repository": {
                        "pullRequest": {
                            "reviewThreads": {
                                "totalCount": len(threads),
                                "nodes": threads,
                            }
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    log = tmp_path / "actions.log"
    log.touch()
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "FAKE_DIR": str(fake_dir),
        "FAKE_LOG": str(log),
        "GH_TOKEN": "fake",
        "ACTIONS_TOKEN": "fake",
        "TOKEN_KIND": "test",
        "REPO": "acme/agnes",
        "REF": "refs/heads/main",
        "DEFAULT_BRANCH": "main",
        "ONLY_PR": "7",
    }
    result = subprocess.run(
        ["bash", "-c", step_script()],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return log.read_text(encoding="utf-8").split()


ONE_ISSUE = "**Devin Review** found 1 new potential issue."


def test_a_clean_verdict_approves(tmp_path: Path) -> None:
    actions = run_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, "## ✅ Devin Review: No Issues Found", HEAD)],
        threads=[],
    )
    assert actions == ["APPROVE", "7"]


def test_resolved_findings_approve_once_the_head_moved_on(tmp_path: Path) -> None:
    actions = run_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, ONE_ISSUE, REVIEWED)],
        threads=[thread(True, VERDICT_ID)],
    )
    assert actions == ["APPROVE", "7"]


def test_resolved_findings_approve_at_the_reviewed_head(tmp_path: Path) -> None:
    actions = run_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, ONE_ISSUE, HEAD)],
        threads=[thread(True, VERDICT_ID)],
    )
    assert actions == ["APPROVE", "7"]


def test_an_open_finding_at_the_reviewed_head_blocks(tmp_path: Path) -> None:
    actions = run_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, ONE_ISSUE, HEAD)],
        threads=[thread(False, VERDICT_ID)],
    )
    assert actions == []


def test_findings_without_a_resolved_thread_each_block_at_the_reviewed_head(
    tmp_path: Path,
) -> None:
    actions = run_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, "**Devin Review** found 2 new potential issues.", HEAD)],
        threads=[thread(True, VERDICT_ID)],
    )
    assert actions == []


def test_a_resolved_thread_from_an_older_review_does_not_answer_the_head_verdict(
    tmp_path: Path,
) -> None:
    actions = run_bridge(
        tmp_path,
        reviews=[
            devin_review(400, ONE_ISSUE, REVIEWED),
            devin_review(VERDICT_ID, ONE_ISSUE, HEAD),
        ],
        threads=[thread(True, 400)],
    )
    assert actions == []
