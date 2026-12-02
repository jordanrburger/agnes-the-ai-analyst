from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from functools import cache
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
if [ "$FAKE_GH_ESCAPE_FLAG" = "false" ] && [[ "$all" == *"--allow-escape-sequences"* ]]; then
  echo 'unknown flag: --allow-escape-sequences' >&2
  exit 1
fi
emit() { if [ -n "$jq_expr" ]; then jq -r "$jq_expr"; else cat; fi; }
if [ "$method" = "POST" ] && [[ "$all" =~ pulls/([0-9]+)/reviews ]]; then
  [[ "$all" == *"commit_id=$FAKE_HEAD"* ]] || { echo "fake gh: approval not pinned to the head" >&2; exit 3; }
  echo "APPROVE ${BASH_REMATCH[1]}" >> "$FAKE_LOG"
  echo '{"id": 900}' | emit
  exit 0
fi
case "$all" in
  "api --help")
    if [ "$FAKE_GH_ESCAPE_FLAG" = "true" ]; then echo '--allow-escape-sequences'; else echo 'gh api options'; fi ;;
  "api user"*) exit 1 ;;
  *actions/runs/*/attempts/*/jobs*) cat "$FAKE_DIR/proof_jobs.json" | emit ;;
  *actions/runs/*/attempts/*) cat "$FAKE_DIR/proof_attempt.json" | emit ;;
  *actions/runs/*) cat "$FAKE_DIR/proof_run.json" | emit ;;
  *actions/jobs/*/logs*)
    if [ "$FAKE_GH_ESCAPE_FLAG" = "true" ] && [[ "$all" != *"--allow-escape-sequences"* ]] && LC_ALL=C grep -q $'\033' "$FAKE_DIR/proof_logs.txt"; then
      echo 'the response contains terminal escape sequences; pass --allow-escape-sequences to output it anyway' >&2
      exit 1
    fi
    cat "$FAKE_DIR/proof_logs.txt" ;;
  *contents/.github/workflows/devin-clean-approves.yml*)
    if [[ "$all" == *"ref=cccccccccccccccccccccccccccccccccccccccc"* ]]; then
      echo '{"sha":"ffffffffffffffffffffffffffffffffffffffff"}' | emit
    else
      cat "$FAKE_DIR/proof_source.json" | emit
    fi ;;
  *compare/*) cat "$FAKE_DIR/proof_compare.json" | emit ;;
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
  *"/pulls/7") jq '.data.repository.pullRequest | {
    state:(.state|ascii_downcase),draft:.isDraft,
    head:{sha:.headRefOid,repo:{id:.headRepository.databaseId}},
    base:{ref:.baseRefName,repo:{id:1205096772}},
    user:{type:.author.__typename,id:.author.databaseId,node_id:.author.id,login:(.author.login+"[bot]")}
  }' "$FAKE_DIR/pr.json" | emit ;;
  *"/statuses?"*) cat "$FAKE_DIR/statuses.json" | emit ;;
  *"/activity?"*) cat "$FAKE_DIR/proof_activity.json" | emit ;;
  */commits/*) cat "$FAKE_DIR/proof_commit.json" | emit ;;
  *graphql*reviewThreads*)
    calls=$(( $(cat "$FAKE_DIR/thread_calls" 2>/dev/null || echo 0) + 1 ))
    echo "$calls" > "$FAKE_DIR/thread_calls"
    if [ -f "$FAKE_DIR/threads_after.json" ] && [ "$calls" -ge "$(cat "$FAKE_DIR/thread_switch_at")" ]; then
      cat "$FAKE_DIR/threads_after.json" | emit
    else
      cat "$FAKE_DIR/threads.json" | emit
    fi ;;
  *graphql*) cat "$FAKE_DIR/pr.json" | emit ;;
  *) echo "fake gh: unhandled: $all" >&2; exit 2 ;;
esac
"""


@cache
def system_date_parses_iso() -> bool:
    probe = ["date", "-u", "-d", "2020-01-01T00:00:00Z", "+%s"]
    return subprocess.run(probe, capture_output=True, check=False).returncode == 0


GNU_DATE_SHIM = f"""#!{sys.executable}
import datetime, os, sys
args = sys.argv[1:]
if len(args) != 4 or args[:2] != ["-u", "-d"] or args[3] != "+%s":
    os.execv({shutil.which("date")!r}, ["date", *args])
moment = datetime.datetime.fromisoformat(args[2])
print(int((moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)).timestamp()))
"""


def bridge_step() -> dict:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return next(step for step in workflow["jobs"]["bridge"]["steps"] if "run" in step)


def step_script() -> str:
    return bridge_step()["run"]


def devin_review(review_id: int, body: str, commit: str) -> dict:
    return {
        "id": review_id,
        "user": {"login": DEVIN, "id": 158243242, "type": "Bot"},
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
        "creator": {"type": "Bot", "login": DEVIN, "id": 158243242},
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
    pr_changes: dict | None = None,
    repo: str = "acme/agnes",
    token_kind: str = "test",
    thread_total_count: int | None = None,
    threads_after: list[dict] | None = None,
    switch_at_thread_call: int = 0,
    approval_proof: dict | None = None,
    gh_escape_flag_supported: bool = True,
    renumber_bot_id: str = "",
) -> list[str]:
    fake_dir = tmp_path / "fake"
    fake_bin = tmp_path / "bin"
    fake_dir.mkdir(parents=True)
    fake_bin.mkdir(parents=True)
    for name, value in (approval_proof or {}).items():
        if name == "logs":
            (fake_dir / "proof_logs.txt").write_text(value, encoding="utf-8")
        else:
            (fake_dir / f"proof_{name}.json").write_text(json.dumps(value), encoding="utf-8")
    gh = fake_bin / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    if not system_date_parses_iso():
        date = fake_bin / "date"
        date.write_text(GNU_DATE_SHIM, encoding="utf-8")
        date.chmod(date.stat().st_mode | stat.S_IEXEC)
    pr = {
        "data": {
            "repository": {
                "pullRequest": {
                    "state": "OPEN",
                    "number": 7,
                    "isDraft": False,
                    "headRefOid": HEAD,
                    "baseRefName": "main",
                    "author": {"login": "member", "__typename": "User"},
                    "headRepository": {"nameWithOwner": repo, "databaseId": 1205096772},
                }
            }
        }
    }
    pr["data"]["repository"]["pullRequest"].update(pr_changes or {})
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
                                "totalCount": len(threads) if thread_total_count is None else thread_total_count,
                                "nodes": threads,
                            }
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    if threads_after is not None:
        after = {
            "data": {
                "repository": {
                    "pullRequest": {"reviewThreads": {"totalCount": len(threads_after), "nodes": threads_after}}
                }
            }
        }
        (fake_dir / "threads_after.json").write_text(json.dumps(after), encoding="utf-8")
        (fake_dir / "thread_switch_at").write_text(str(switch_at_thread_call), encoding="utf-8")
    log = tmp_path / "actions.log"
    log.touch()
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "FAKE_DIR": str(fake_dir),
        "FAKE_LOG": str(log),
        "FAKE_HEAD": HEAD,
        "FAKE_GH_ESCAPE_FLAG": str(gh_escape_flag_supported).lower(),
        "GH_TOKEN": "fake",
        "ACTIONS_TOKEN": "fake",
        "TOKEN_KIND": token_kind,
        "REPO": repo,
        "REF": "refs/heads/main",
        "DEFAULT_BRANCH": "main",
        "ONLY_PR": "7",
        "DEVIN_ANALYSED_RE": bridge_step()["env"]["DEVIN_ANALYSED_RE"],
        "BRIDGE_RUN_ID": "123456",
        "BRIDGE_RUN_ATTEMPT": "1",
        "BRIDGE_WORKFLOW_SHA": "c" * 40,
        "RENUMBER_BOT_ID": renumber_bot_id,
    }
    if fail_dismissal:
        env["FAKE_FAIL_DISMISS"] = "1"
    result = subprocess.run(
        ["bash", "-c", step_script()],
        env=env,
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    (fake_dir / "stdout.txt").write_text(result.stdout, encoding="utf-8")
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


@pytest.mark.parametrize(
    ("pusher", "verdict", "verdict_id", "resolved", "expected"),
    [
        ("Bot", CLEAN, VERDICT_ID, True, []),
        ("User", CLEAN, VERDICT_ID, True, ["DISMISS", "777"]),
        ("Bot", ONE_ISSUE, VERDICT_ID, True, []),
        ("Bot", ONE_ISSUE, VERDICT_ID, False, ["DISMISS", "777"]),
        ("Bot", CLEAN, 900, True, ["DISMISS", "777"]),
        ("Bot", SECURITY, VERDICT_ID, True, ["DISMISS", "777"]),
    ],
)
def test_a_migration_renumber_bot_push_keeps_the_approval_of_the_head_it_merged_main_into(
    tmp_path: Path, pusher: str, verdict: str, verdict_id: int, resolved: bool, expected: list[str]
) -> None:
    proof = {
        "activity": [{"before": REVIEWED, "after": HEAD, "activity_type": "push", "actor": {"id": 42, "type": pusher}}],
        "commit": {"parents": [{"sha": REVIEWED}, {"sha": "d" * 40}]},
        "compare": {"status": "ahead", "files": [{"filename": "migrations/HEAD"}]},
    }
    actions = run_bridge(
        tmp_path,
        reviews=[devin_review(verdict_id, verdict, REVIEWED), our_approval(REVIEWED)],
        threads=[thread(resolved, verdict_id)],
        statuses=[],
        approval_proof=proof,
        renumber_bot_id="42",
    )
    assert actions == expected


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


RUNTIME_AUTHOR = {
    "login": "keboola-development-runtime",
    "__typename": "Bot",
    "databaseId": 348476270,
    "id": "BOT_kgDOFMVTbg",
}


def run_runtime_bridge(tmp_path: Path, **kwargs) -> list[str]:
    pr_changes = {"author": RUNTIME_AUTHOR, **kwargs.pop("pr_changes", {})}
    return run_bridge(
        tmp_path,
        pr_changes=pr_changes,
        repo="keboola/agnes-the-ai-analyst",
        token_kind=kwargs.pop("token_kind", "Actions token (fallback; configure DEVIN_BRIDGE_TOKEN)"),
        **kwargs,
    )


@pytest.mark.parametrize("resolved_findings", [False, True])
def test_runtime_approval_emits_a_head_and_review_bound_receipt(tmp_path: Path, resolved_findings: bool) -> None:
    actions = run_runtime_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, ONE_ISSUE if resolved_findings else CLEAN, HEAD)],
        threads=[thread(True, VERDICT_ID)] if resolved_findings else [],
    )
    assert actions == ["APPROVE", "7"]
    records = [
        line.removeprefix("DEVIN_BRIDGE_APPROVAL ")
        for line in (tmp_path / "fake/stdout.txt").read_text().splitlines()
        if line.startswith("DEVIN_BRIDGE_APPROVAL ")
    ]
    assert len(records) == 1
    assert json.loads(records[0]) == {
        "repository": "keboola/agnes-the-ai-analyst",
        "pull_request": 7,
        "head": HEAD,
        "run_id": 123456,
        "run_attempt": 1,
        "workflow_sha": "c" * 40,
        "verdict_id": VERDICT_ID,
        "author_id": 348476270,
        "review_id": 900,
        "verdict_fingerprint": verdict_fingerprint(
            devin_review(VERDICT_ID, ONE_ISSUE if resolved_findings else CLEAN, HEAD)
        ),
    }


@pytest.mark.parametrize(
    "change",
    [
        {"pr_changes": {"author": {**RUNTIME_AUTHOR, "databaseId": 1}}},
        {"pr_changes": {"author": {**RUNTIME_AUTHOR, "id": "BOT_OTHER"}}},
        {"pr_changes": {"author": {**RUNTIME_AUTHOR, "login": "another-bot"}}},
        {"pr_changes": {"headRepository": {"nameWithOwner": "fork/agnes", "databaseId": 1}}},
        {"pr_changes": {"baseRefName": "release"}},
        {"token_kind": "dedicated bot token"},
        {"statuses": []},
        {"statuses": [{**DEVIN_ANALYSED_HEAD[0], "description": "Full review skipped"}]},
        {"statuses": [{**DEVIN_ANALYSED_HEAD[0], "creator": {"type": "Bot", "login": DEVIN, "id": 1}}]},
        {"reviews": [{**devin_review(VERDICT_ID, CLEAN, HEAD), "user": {"login": DEVIN, "type": "Bot", "id": 1}}]},
        {"threads": [thread(False, VERDICT_ID)]},
        {"thread_total_count": 101},
        {"reviews": [devin_review(VERDICT_ID, SECURITY, HEAD)]},
        {
            "reviews": [devin_review(VERDICT_ID, "**Devin Review** found 2 potential issues.", HEAD)],
            "threads": [thread(True, VERDICT_ID)],
        },
    ],
)
def test_runtime_identity_and_review_evidence_fail_closed(tmp_path: Path, change: dict) -> None:
    actions = run_runtime_bridge(
        tmp_path, **{"reviews": [devin_review(VERDICT_ID, CLEAN, HEAD)], "threads": [], **change}
    )
    assert actions == []
    assert "DEVIN_BRIDGE_APPROVAL " not in (tmp_path / "fake/stdout.txt").read_text()


def test_runtime_resolution_that_changes_during_approval_dismisses_it(tmp_path: Path) -> None:
    actions = run_runtime_bridge(
        tmp_path,
        reviews=[devin_review(VERDICT_ID, CLEAN, HEAD)],
        threads=[],
        threads_after=[thread(False, VERDICT_ID)],
        switch_at_thread_call=3,
    )
    assert actions == ["APPROVE", "7", "DISMISS", "900"]
    assert "DEVIN_BRIDGE_APPROVAL " not in (tmp_path / "fake/stdout.txt").read_text()


def test_runtime_approval_from_an_older_head_is_replaced(tmp_path: Path) -> None:
    previous = {
        **our_approval(REVIEWED),
        "user": {"login": "github-actions[bot]", "type": "Bot", "id": 41898282},
        "body": "<!-- runtime-devin-bridge {} -->",
    }
    actions = run_runtime_bridge(tmp_path, reviews=[devin_review(VERDICT_ID, CLEAN, HEAD), previous], threads=[])
    assert actions == ["DISMISS", "777", "APPROVE", "7"]


@pytest.mark.parametrize("switch_at", [2, 3])
def test_runtime_receipt_cannot_claim_a_verdict_that_changed(tmp_path: Path, switch_at: int) -> None:
    clean = devin_review(VERDICT_ID, CLEAN, HEAD)
    actions = run_runtime_bridge(
        tmp_path,
        reviews=[clean],
        threads=[],
        reviews_after=[clean, devin_review(VERDICT_ID + 1, CLEAN, HEAD)],
        switch_at_review_call=switch_at,
    )
    assert actions == ([] if switch_at == 2 else ["APPROVE", "7", "DISMISS", "900"])
    assert "DEVIN_BRIDGE_APPROVAL " not in (tmp_path / "fake/stdout.txt").read_text()


def verdict_fingerprint(review: dict) -> str:
    payload = {
        "id": review["id"],
        "body": review.get("body") or "",
        "commit_id": review.get("commit_id") or "",
        "state": review.get("state") or "",
        "actor_id": review["user"]["id"],
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def runtime_prior_approval(verdict: dict) -> tuple[dict, dict]:
    provenance = {
        "repository": "keboola/agnes-the-ai-analyst",
        "pull_request": 7,
        "head": HEAD,
        "run_id": 123456,
        "run_attempt": 1,
        "workflow_sha": "d" * 40,
        "verdict_id": verdict["id"],
        "author_id": 348476270,
        "verdict_fingerprint": verdict_fingerprint(verdict),
    }
    previous = {
        **our_approval(HEAD),
        "user": {"login": "github-actions[bot]", "type": "Bot", "id": 41898282},
        "body": "<!-- runtime-devin-bridge " + json.dumps(provenance) + " -->",
    }
    run = {
        "id": 123456,
        "run_attempt": 1,
        "repository": {"id": 1205096772},
        "workflow_id": 352406962,
        "path": ".github/workflows/devin-clean-approves.yml",
        "head_branch": "main",
        "head_sha": "d" * 40,
        "event": "workflow_dispatch",
        "status": "completed",
        "conclusion": "success",
    }
    receipt = {**provenance, "review_id": previous["id"]}
    proof = {
        "run": run,
        "attempt": run,
        "jobs": {
            "jobs": [
                {
                    "id": 1001,
                    "name": "bridge",
                    "run_id": 123456,
                    "run_attempt": 1,
                    "status": "completed",
                    "conclusion": "success",
                }
            ]
        },
        "source": {"sha": "f" * 40},
        "compare": {"status": "ahead"},
        "logs": "2026-10-27T06:00:00.0000000Z DEVIN_BRIDGE_APPROVAL " + json.dumps(receipt) + "\n",
    }
    return previous, proof


@pytest.mark.parametrize(
    "proof_change",
    [
        "valid",
        "ansi-log",
        "legacy-plain-log",
        "legacy-ansi-log",
        "running-attempt",
        "new-verdict",
        "edited-verdict",
        "failed-attempt",
        "new-attempt",
        "missing-log",
        "echo-only",
        "wrong-review",
        "wrong-source",
    ],
)
def test_runtime_reuses_only_a_current_verifiable_receipt(tmp_path: Path, proof_change: str) -> None:
    verdict = devin_review(VERDICT_ID, CLEAN, HEAD)
    previous, proof = runtime_prior_approval(verdict)
    if proof_change in {"ansi-log", "legacy-ansi-log"}:
        proof["logs"] = "2026-10-27T05:59:59Z \x1b[36;1mworkflow source\x1b[0m\n" + proof["logs"]
    elif proof_change == "running-attempt":
        proof["run"] = {**proof["run"], "status": "in_progress", "conclusion": None}
    elif proof_change == "new-verdict":
        verdict = devin_review(VERDICT_ID + 1, CLEAN, HEAD)
    elif proof_change == "edited-verdict":
        verdict = {**verdict, "body": CLEAN + "\nUpdated analysis."}
    elif proof_change == "failed-attempt":
        proof["attempt"] = {**proof["attempt"], "conclusion": "failure"}
    elif proof_change == "new-attempt":
        proof["run"] = {**proof["run"], "run_attempt": 2}
    elif proof_change == "missing-log":
        proof.pop("logs")
    elif proof_change == "echo-only":
        proof["logs"] = "2026-10-27T06:00:00Z printf 'DEVIN_BRIDGE_APPROVAL %s'\n"
    elif proof_change == "wrong-review":
        proof["logs"] = proof["logs"].replace('"review_id": 777', '"review_id": 888')
    elif proof_change == "wrong-source":
        proof["source"] = {"sha": "e" * 40}
    actions = run_runtime_bridge(
        tmp_path,
        reviews=[verdict, previous],
        threads=[],
        approval_proof=proof,
        gh_escape_flag_supported=not proof_change.startswith("legacy-"),
    )
    assert actions == (
        []
        if proof_change in {"valid", "ansi-log", "legacy-plain-log", "legacy-ansi-log", "running-attempt"}
        else ["DISMISS", "777", "APPROVE", "7"]
    )


@pytest.mark.parametrize("switch_at", [2, 3])
def test_runtime_rechecks_edited_same_id_verdicts(tmp_path: Path, switch_at: int) -> None:
    verdict = devin_review(VERDICT_ID, CLEAN, HEAD)
    actions = run_runtime_bridge(
        tmp_path,
        reviews=[verdict],
        threads=[],
        reviews_after=[{**verdict, "body": SECURITY}],
        switch_at_review_call=switch_at,
    )
    assert actions == ([] if switch_at == 2 else ["APPROVE", "7", "DISMISS", "900"])
    assert "DEVIN_BRIDGE_APPROVAL " not in (tmp_path / "fake/stdout.txt").read_text()
