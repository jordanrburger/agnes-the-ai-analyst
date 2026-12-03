from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from scripts.ci import mq_triage as mq

DESCRIPTION = "Tell the author of a PR the merge queue removed why it left and what to do next."
MARKER = "<!-- mq-ejection-comment:{at} -->"
BOT_LOGIN = "github-actions[bot]"
MAX_FAILURES_LISTED = 5
MAX_EVIDENCE_LISTED = 8
MAX_LINE_CHARS = 300
TIMELINE_ATTEMPTS = 6
TIMELINE_WAIT_SECONDS = 5
FENCE = "~~~~"
RELEASE_CUT_LABEL = "release-cut"

CAUSES = {
    mq.OWN_DEFECT: "a defect in this PR",
    mq.CAUSED_BY_AHEAD: "a PR queued ahead of this one",
    mq.INFRA_CRASH: "an infrastructure crash (a crashed test worker or a killed test shard), not this PR's code",
    mq.QUEUE_CONFLICT: "a merge conflict with `main` plus the PRs queued ahead",
    mq.FLAKY_SINGLE: "a single flaky test failure that this PR's head passed elsewhere",
    mq.UNKNOWN: "not determined: the triage could not classify this removal",
}


@dataclass(frozen=True)
class LatestRemoval:
    at: str
    reason: str
    actor: str


def latest_removal(events: Sequence[dict]) -> LatestRemoval | None:
    queue = [e for e in events if e["__typename"] in ("AddedToMergeQueueEvent", "RemovedFromMergeQueueEvent")]
    if not queue:
        return None
    last = max(queue, key=lambda e: (e["createdAt"], e["__typename"] == "RemovedFromMergeQueueEvent"))
    if last["__typename"] != "RemovedFromMergeQueueEvent":
        return None
    return LatestRemoval(last["createdAt"], last.get("reason") or "", ((last.get("actor") or {}).get("login")) or "")


def skip_reason(removal: LatestRemoval | None, pr_state: str) -> str | None:
    if pr_state != "OPEN":
        return f"the PR is {pr_state.lower()}"
    if removal is None:
        return "the newest merge-queue event is not a removal"
    if removal.reason in mq.LANDED_REASONS:
        return f"the PR left the queue because it landed ({removal.reason})"
    if removal.reason in mq.MANUAL_REASONS:
        return f"@{removal.actor or 'unknown'} removed the PR by hand"
    return None


def _requeue(pr: int) -> str:
    return f"`gh pr edit {pr} --add-label queue-retry && gh pr merge {pr} --merge --auto`"


def _release_cut_step(report: mq.Report) -> str:
    verdict = report.verdict
    pr = report.pr
    queue = (
        f"queue it with `gh pr merge {pr} --merge --match-head-commit <approved sha>` only once every required check "
        "is green on its head (with checks pending that command arms auto-merge instead)"
    )
    intro = "This is a release cut: the steps for other PRs do not apply (`docs/RELEASING.md`). "
    partner = verdict.blocker or verdict.culprit
    if verdict.cls == mq.QUEUE_CONFLICT and partner is not None:
        return (
            intro + f"It conflicts with #{partner}, queued ahead of it: wait until #{partner} has left the queue, "
            "then check again; " + queue + "."
        )
    if verdict.cls == mq.QUEUE_CONFLICT and verdict.conflicts:
        return intro + (
            "It conflicts with `main`. Close a cut of an untagged version and re-dispatch `daily-cut.yml`, never "
            "resolve it by hand. Never close a back-merge of a released version: merge `main` into its branch, "
            "resolve there, and have a person approve it (*Cutting on a release branch*)."
        )
    if report.reason == "failed_checks":
        return intro + (
            "After failed checks, re-run CI on its head (`gh run rerun` on its latest CI run) and wait for "
            "`ejection-retest` to pass, or add the one-use `queue-retry` label when a PR queued ahead caused it; "
            "then " + queue + "."
        )
    return intro + "Once the cause is understood, " + queue + "."


def next_step(report: mq.Report, release_cut: bool = False) -> str:
    verdict = report.verdict
    verb, _, detail = verdict.action.partition(": ")
    pr = report.pr
    if release_cut:
        return _release_cut_step(report)
    if verb == "fix" and report.state == "queued":
        return (
            "Fix it in this PR. It is in the queue again on the failing head; the queue re-entry guard takes it back "
            "out. Reproduce on this PR merged with `main`, fix, push, and queue the new head once `Devin Review` and "
            "`ejection-retest` are green on it."
        )
    if verb == "fix":
        return (
            "Fix it in this PR: reproduce on this PR merged with `main` (a detached worktree), fix, push. Queue the "
            "new head once `Devin Review` and `ejection-retest` are green on it (`python3 scripts/dev/pr_next_step.py "
            f"{pr}` says when)."
        )
    if verb == "wait" and verdict.cls == mq.QUEUE_CONFLICT:
        return (
            f"Wait: #{verdict.blocker} is still in the queue. Once it has left, rebase this PR on `main`, push with "
            "`--force-with-lease`, and queue it again once `Devin Review` is on the new head."
        )
    if verb == "wait":
        return (
            f"Nothing to fix in this PR. Wait until #{verdict.culprit} has left the queue (it lands, or its author "
            f"fixes it), then queue this PR again: {_requeue(pr)}"
        )
    if verb == "reenqueue":
        return f"Queue it again ({detail}): {_requeue(pr)}"
    if verb == "rebase":
        return (
            "Rebase this PR on `main`, push with `--force-with-lease`, and queue it again once `Devin Review` is on "
            "the new head."
        )
    if verb == "review":
        return (
            "The removed group tested an earlier head of this PR. Queue the current head once `Devin Review` is on it; "
            "do not re-queue on the strength of this removal."
        )
    if verb == "report" and verdict.cls == mq.UNKNOWN and report.runs:
        return (
            "The triage could not tell why. Read the failed merge-group run below before you queue the PR again; "
            f"`python3 scripts/ci/mq_triage.py triage {pr}` prints the same triage locally."
        )
    if verb == "report" and verdict.cls == mq.UNKNOWN:
        return (
            "The triage could not tell why, and found no merge-group run for this removal. Look for it with "
            "`gh run list --workflow ci.yml --event merge_group --limit 10` before you queue the PR again; "
            f"`python3 scripts/ci/mq_triage.py triage {pr}` prints the same triage locally."
        )
    if verb == "report":
        return (
            f"Do not queue it again yet: {detail}. The same failure keeps removing it; look for a tracking issue of "
            "this crash signature and tell the team."
        )
    return detail or verdict.action


def _when(stamp: str) -> str:
    return datetime.fromisoformat(stamp).astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _clean(text: str) -> str:
    line = " ".join(text.replace(FENCE[:3], "'''").split())
    return line if len(line) <= MAX_LINE_CHARS else line[: MAX_LINE_CHARS - 3] + "..."


def render_comment(report: mq.Report, marker: str, repo: str, server: str, release_cut: bool = False) -> str:
    verdict = report.verdict
    cause = CAUSES.get(verdict.cls, CAUSES[mq.UNKNOWN])
    if verdict.cls == mq.CAUSED_BY_AHEAD and verdict.culprit is not None:
        cause = f"#{verdict.culprit}, queued ahead of this one"
    if verdict.cls == mq.QUEUE_CONFLICT and verdict.culprit is not None:
        cause = f"a merge conflict with #{verdict.culprit}, queued ahead of this one"
    lines = [
        marker,
        f"@{report.author} the merge queue removed this PR at {_when(report.removed_at)} (`{report.reason}`).",
        "",
        f"**Cause:** {cause}. Class `{verdict.cls}`, confidence {verdict.confidence}.",
        "",
        f"**Next step:** {next_step(report, release_cut)}",
    ]
    if report.runs:
        links = ", ".join(f"[{run}]({server}/{repo}/actions/runs/{run})" for run in report.runs)
        group = " + ".join(f"#{n}" for n in report.group) or "-"
        lines += ["", f"**Merge-group runs:** {links} (group: `main` + {group})"]
    if report.failures:
        shown = report.failures[:MAX_FAILURES_LISTED]
        lines += ["", f"Failures, earliest first ({len(shown)} of {len(report.failures)}):", FENCE]
        lines += [_clean(f"{f.job} / {f.step} [{f.kind}] {f.signature} {f.detail}") for f in shown]
        lines.append(FENCE)
    if verdict.evidence:
        lines += ["", "Evidence:", FENCE]
        lines += [_clean(line) for line in verdict.evidence[:MAX_EVIDENCE_LISTED]]
        lines.append(FENCE)
    lines += [
        "",
        f"<sub>Posted by `mq-ejection-comment.yml` from `scripts/ci/mq_triage.py triage {report.pr}`. "
        "The `merge-queue-babysit` skill says what each class allows.</sub>",
    ]
    return "\n".join(lines)


def render_failed_triage(pr: int, author: str, removal: LatestRemoval, marker: str, run_url: str, error: str) -> str:
    return "\n".join(
        [
            marker,
            f"@{author} the merge queue removed this PR at {_when(removal.at)} (`{removal.reason}`).",
            "",
            f"**Cause:** not determined: the automatic triage failed ([workflow run]({run_url})).",
            "",
            f"**Next step:** run `python3 scripts/ci/mq_triage.py triage {pr}` and follow its `Next step` before you "
            "queue the PR again.",
            "",
            FENCE,
            _clean(error),
            FENCE,
        ]
    )


def _gh(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, input=stdin).stdout


def upsert_comment(repo: str, pr: int, body: str, marker: str, gh: Callable[..., str] = _gh) -> str:
    out = gh("api", "--paginate", f"repos/{repo}/issues/{pr}/comments?per_page=100", "--jq", ".[] | {id, body, user}")
    for line in out.splitlines():
        comment = json.loads(line)
        if (comment.get("user") or {}).get("login") == BOT_LOGIN and marker in (comment.get("body") or ""):
            gh(
                "api",
                "-X",
                "PATCH",
                f"repos/{repo}/issues/comments/{comment['id']}",
                "--input",
                "-",
                stdin=json.dumps({"body": body}),
            )
            return f"updated comment {comment['id']}"
    gh("api", "-X", "POST", f"repos/{repo}/issues/{pr}/comments", "--input", "-", stdin=json.dumps({"body": body}))
    return "posted a new comment"


def _pull_request(gh: mq.GitHub, number: int) -> tuple[dict, list[dict]]:
    pr = gh.graphql(mq._PR_QUERY, owner=gh.owner, name=gh.name, number=number)["repository"]["pullRequest"]
    return pr, mq.timeline_events(gh, number, pr["timelineItems"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--run-url", default="", help="the workflow run, linked when the triage fails")
    parser.add_argument("--server", default="https://github.com")
    parser.add_argument("--event-reason", default="", help="the dequeued webhook's reason, logged only")
    parser.add_argument("--dry-run", action="store_true", help="print the comment instead of posting it")
    args = parser.parse_args(argv)

    gh = mq.GitHub(args.repo)
    pr, events = _pull_request(gh, args.pr)
    removal = latest_removal(events)
    for _ in range(TIMELINE_ATTEMPTS - 1):
        if removal is not None:
            break
        time.sleep(TIMELINE_WAIT_SECONDS)
        pr, events = _pull_request(gh, args.pr)
        removal = latest_removal(events)
    print(f"#{args.pr}: dequeued event reason {args.event_reason!r}; newest timeline removal {removal}")
    skip = skip_reason(removal, pr["state"])
    if skip is not None:
        print(f"#{args.pr}: no comment ({skip})")
        return 0
    assert removal is not None
    author = (pr.get("author") or {}).get("login") or ""
    marker = MARKER.format(at=removal.at)
    cfg = mq.load_config(mq.CONFIG_PATH)
    try:
        report = mq.triage(gh, args.pr, None, mq.Identity(author, frozenset()), cfg, mq.REPO_ROOT)
        labels = gh.rest_lines(f"repos/{args.repo}/issues/{args.pr}/labels?per_page=100", ".[]")
        release_cut = any(label.get("name") == RELEASE_CUT_LABEL for label in labels)
        body = render_comment(report, marker, args.repo, args.server, release_cut)
        status = 0
    except (RuntimeError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", None) or str(error)
        body = render_failed_triage(args.pr, author, removal, marker, args.run_url, detail)
        status = 1
    if args.dry_run:
        print(body)
        return status
    print(f"#{args.pr}: {upsert_comment(args.repo, args.pr, body, marker)}")
    return status


if __name__ == "__main__":
    sys.exit(main())
