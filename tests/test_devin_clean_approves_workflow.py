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
if [ "$method" = "POST" ] && [[ "$all" =~ pulls/([0-9]+)/reviews ]]; then
  [[ "$all" == *"commit_id=$FAKE_HEAD"* ]] || { echo "fake gh: approval not pinned to the head" >&2; exit 3; }
  echo "APPROVE ${BASH_REMATCH[1]}" >> "$FAKE_LOG"
  echo '{"id": 900}' | emit
  exit 0
fi
case "$all" in
  "api user"*) exit 1 ;;
  *collaborators*) echo '[]' | emit ;;
  *"/reviews?"*)
    calls=$(( $(cat "$FAKE_DIR/review_calls" 2>/dev/null || echo 0) + 1 ))
    echo "$calls" > "$FAKE_DIR/review_calls"
    if [ -f "$FAKE_DIR/reviews_after.json" ] && [ "$calls" -ge "$(cat "$FAKE_DIR/switch_at")" ]; then
      cat "$FAKE_DIR/reviews_after.json" | emit
    else
      cat "$FAKE_DIR/reviews.json" | emit
    fi ;;
  *dismissals*)
    [[ "$all" =~ reviews/([0-9]+)/dismissals ]]
    if [ -n "${FAKE_FAIL_DISMISS:-}" ]; then echo "fake gh: dismissal refused" >&2; exit 1; fi
    echo "DISMISS ${BASH_REMATCH[1]}" >> "$FAKE_LOG" ;;
  *"/pulls/7") jq '{head: {sha: .data.repository.pullRequest.headRefOid}}' "$FAKE_DIR/pr.json" | emit ;;
  *"/statuses?"*) cat "$FAKE_DIR/statuses.json" | emit ;;
  *graphql*reviewThreads*) cat "$FAKE_DIR/threads.json" | emit ;;
  *graphql*) cat "$FAKE_DIR/pr.json" | emit ;;
  *) echo "fake gh: unhandled: $all" >&2; exit 2 ;;
esac
"""


def bridge_step() -> dict:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return workflow["jobs"]["bridge"]["steps"][0]


def step_script() -> str:
    return bridge_step()["run"]


def devin_review(review_id: int, body: str, commit: str) -> dict:
    return {
        "id": review_id,
        "user": {"login": DEVIN},
        "state": "COMMENTED",
        "body": body,
        "commit_id": commit,
    }


def thread(resolved: bool, review_id: int | None, finding: bool = True) -> dict:
    marker = '<!-- devin-review-comment {"id": "BUG_0001", "kind": "bug"} -->\n' if finding else ""
    return {
        "isResolved": resolved,
        "comments": {
            "nodes": [
                {
                    "author": {"login": "devin-ai-integration"},
                    "body": f"{marker}A remark.",
                    "pullRequestReview": {"databaseId": review_id},
                }
            ]
        },
    }


DEVIN_ANALYSED_HEAD = [
    {
        "context": "Devin Review",
        "state": "success",
        "description": "Completed analysis in 1m 15s",
        "updated_at": "2020-01-01T00:00:00Z",
        "creator": {"type": "Bot", "login": DEVIN},
    }
]


def run_bridge(
    tmp_path: Path,
    *,
    reviews: list[dict],
    threads: list[dict],
    statuses: list[dict] | None = None,
    reviews_after: list[dict] | None = None,
    switch_at_review_call: int = 0,
    fail_dismissal: bool = False,
    expected_returncode: int = 0,
) -> list[str]:
    fake_dir = tmp_path / "fake"
    fake_bin = tmp_path / "bin"
    fake_dir.mkdir(parents=True)
    fake_bin.mkdir(parents=True)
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
    if reviews_after is not None:
        (fake_dir / "reviews_after.json").write_text(json.dumps(reviews_after), encoding="utf-8")
        (fake_dir / "switch_at").write_text(str(switch_at_review_call), encoding="utf-8")
    (fake_dir / "statuses.json").write_text(
        json.dumps(DEVIN_ANALYSED_HEAD if statuses is None else statuses), encoding="utf-8"
    )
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
        "FAKE_HEAD": HEAD,
        "GH_TOKEN": "fake",
        "ACTIONS_TOKEN": "fake",
        "TOKEN_KIND": "test",
        "REPO": "acme/agnes",
        "REF": "refs/heads/main",
        "DEFAULT_BRANCH": "main",
        "ONLY_PR": "7",
        "DEVIN_ANALYSED_RE": bridge_step()["env"]["DEVIN_ANALYSED_RE"],
    }
    if fail_dismissal:
        env["FAKE_FAIL_DISMISS"] = "1"
    result = subprocess.run(
        ["bash", "-c", step_script()],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == expected_returncode, result.stdout + result.stderr
    if expected_returncode:
        assert "::error::" in result.stdout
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


CLEAN = "## ✅ Devin Review: No Issues Found"
SECURITY = "Devin Review: 1 security issue"


def test_a_verdict_that_changes_before_the_approval_is_not_approved(tmp_path: Path) -> None:
    clean = devin_review(VERDICT_ID, CLEAN, HEAD)
    actions = run_bridge(
        tmp_path,
        reviews=[clean],
        threads=[],
        reviews_after=[clean, devin_review(VERDICT_ID + 1, SECURITY, HEAD)],
        switch_at_review_call=2,
    )
    assert actions == []


def test_a_verdict_that_changes_during_the_approval_dismisses_it(tmp_path: Path) -> None:
    clean = devin_review(VERDICT_ID, CLEAN, HEAD)
    actions = run_bridge(
        tmp_path,
        reviews=[clean],
        threads=[],
        reviews_after=[clean, devin_review(VERDICT_ID + 1, SECURITY, HEAD)],
        switch_at_review_call=3,
    )
    assert actions == ["APPROVE", "7", "DISMISS", "900"]


def test_an_approval_that_cannot_be_dismissed_fails_the_run(tmp_path: Path) -> None:
    clean = devin_review(VERDICT_ID, CLEAN, HEAD)
    actions = run_bridge(
        tmp_path,
        reviews=[clean],
        threads=[],
        reviews_after=[clean, devin_review(VERDICT_ID + 1, SECURITY, HEAD)],
        switch_at_review_call=3,
        fail_dismissal=True,
        expected_returncode=1,
    )
    assert actions == ["APPROVE", "7"]


def test_a_resolved_thread_that_is_not_a_finding_does_not_answer_one(tmp_path: Path) -> None:
    actions = run_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, ONE_ISSUE, HEAD)],
        threads=[thread(True, VERDICT_ID, finding=False)],
    )
    assert actions == []


def test_a_newer_clean_verdict_before_the_approval_still_approves(tmp_path: Path) -> None:
    clean = devin_review(VERDICT_ID, CLEAN, HEAD)
    actions = run_bridge(
        tmp_path,
        reviews=[clean],
        threads=[],
        reviews_after=[clean, devin_review(VERDICT_ID + 1, CLEAN, HEAD)],
        switch_at_review_call=2,
    )
    assert actions == ["APPROVE", "7"]


def test_a_newer_clean_verdict_during_the_approval_keeps_it(tmp_path: Path) -> None:
    clean = devin_review(VERDICT_ID, CLEAN, HEAD)
    actions = run_bridge(
        tmp_path,
        reviews=[clean],
        threads=[],
        reviews_after=[clean, devin_review(VERDICT_ID + 1, CLEAN, HEAD)],
        switch_at_review_call=3,
    )
    assert actions == ["APPROVE", "7"]


def test_a_newer_clean_verdict_about_an_older_commit_does_not_cover_the_head(
    tmp_path: Path,
) -> None:
    clean = devin_review(VERDICT_ID, CLEAN, HEAD)
    actions = run_bridge(
        tmp_path,
        reviews=[clean],
        threads=[],
        reviews_after=[clean, devin_review(VERDICT_ID + 1, CLEAN, REVIEWED)],
        switch_at_review_call=2,
    )
    assert actions == []


def our_approval(commit: str) -> dict:
    return {"id": 777, "user": {"login": "github-actions[bot]"}, "state": "APPROVED", "body": "", "commit_id": commit}


def test_a_thread_the_author_resolved_approves(tmp_path: Path) -> None:
    resolved = thread(True, VERDICT_ID)
    resolved["resolvedBy"] = {"login": "member"}
    actions = run_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, ONE_ISSUE, HEAD)],
        threads=[resolved],
    )
    assert actions == ["APPROVE", "7"]


def test_a_push_after_the_approval_dismisses_it_until_devin_analyses_the_new_head(tmp_path: Path) -> None:
    actions = run_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, CLEAN, REVIEWED), our_approval(REVIEWED)],
        threads=[],
        statuses=[],
    )
    assert actions == ["DISMISS", "777"]


def test_it_re_approves_once_devin_analysed_the_new_head(tmp_path: Path) -> None:
    dismissed = {**our_approval(REVIEWED), "state": "DISMISSED"}
    actions = run_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, ONE_ISSUE, REVIEWED), dismissed],
        threads=[thread(True, VERDICT_ID)],
    )
    assert actions == ["APPROVE", "7"]


@pytest.mark.parametrize("description", ["Full review skipped: trial expired and no credits remaining", ""])
def test_a_status_without_an_analysis_never_approves(tmp_path: Path, description: str) -> None:
    skipped = [{**DEVIN_ANALYSED_HEAD[0], "description": description}]
    clean = run_bridge(
        tmp_path / "clean", reviews=[devin_review(VERDICT_ID, CLEAN, REVIEWED)], threads=[], statuses=skipped
    )
    resolved = run_bridge(
        tmp_path / "resolved",
        reviews=[devin_review(VERDICT_ID, ONE_ISSUE, REVIEWED)],
        threads=[thread(True, VERDICT_ID)],
        statuses=skipped,
    )
    approved = run_bridge(
        tmp_path / "approved",
        reviews=[devin_review(VERDICT_ID, CLEAN, REVIEWED), our_approval(REVIEWED)],
        threads=[],
        statuses=skipped,
    )
    approved_at_head = run_bridge(
        tmp_path / "approved_at_head",
        reviews=[devin_review(VERDICT_ID, CLEAN, HEAD), our_approval(HEAD)],
        threads=[],
        statuses=skipped,
    )
    assert clean == []
    assert resolved == []
    assert approved == ["DISMISS", "777"]
    assert approved_at_head == ["DISMISS", "777"]
