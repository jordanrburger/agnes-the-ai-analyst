from __future__ import annotations

import argparse
import dataclasses
import json
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

DEVIN_LOGINS = frozenset({"devin-ai-integration", "devin-ai-integration[bot]"})
DEVIN_STATUS_CONTEXT = "Devin Review"
DEVIN_ISSUES_RE = re.compile(r"found [1-9][0-9]* (new )?potential issue|Devin Review: [1-9][0-9]* security issue")
DEVIN_SECURITY_RE = re.compile(r"Devin Review: [1-9][0-9]* security issue")
DEVIN_VERDICT_RE = re.compile(
    r"Devin Review: No Issues Found|found [0-9]+ (new )?potential issue|Devin Review: [0-9]+ security issue"
)
DEVIN_OUT_OF_DATE = "This report is out of date"
DEVIN_ANALYSED_RE = re.compile(r"^Completed analysis")
DEVIN_RETRY_COMMAND = "/devin review"
DEVIN_TOO_LARGE_RE = re.compile(r"diff exceeds the size limit")
BRIDGE_WORKFLOW = "devin-clean-approves.yml"
BRIDGE_APPROVES = frozenset({"MEMBER", "OWNER"})
RELEASE_CUT_LABEL = "release-cut"
REQUIRED_CHECKS = ("test", "docker-build")
CI_WORKFLOW = "CI"
FAILED_OUTCOMES = frozenset({"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"})
DONE_OUTCOMES = frozenset({"SUCCESS", "SKIPPED", "NEUTRAL"})
WATCH_INTERVAL = timedelta(seconds=60)
WATCH_LIMIT = timedelta(minutes=60)
WATCH_FAILURES = 3
WATCH_GAVE_UP = (
    "\n--watch stopped: still WAIT [{state}] after 60 minutes. Do not start another watch. Tell the human you work "
    "for: 'PR #{n} has been waiting in {state} for over an hour.'"
)
HOOK_ATTEMPTS = 6
HOOK_RETRY_SECONDS = 4.0
READY_CREATE_RE = re.compile(r"\bgh\s+pr\s+create\b(?![^;&|]*\s(?:--draft|-d)\b)")
OPENED_READY_NOTE = (
    "You opened this PR ready, not as a draft: Devin, the approval and the merge queue can now land it with no "
    "further human step. If the person you work for has not shown they want this change shipped, run gh pr ready {n} "
    "--undo and ask them.\n"
)
PUSH_RE = re.compile(r"\bgit\s+push\b")
PR_COMMAND_RE = re.compile(r"\b(?:git\s+push|gh\s+pr\s+(?:create|ready|merge))\b")
PR_SEGMENT_SPLIT_RE = re.compile(r"&&|\|\||[;|\n]")
PR_ARGUMENT_RE = re.compile(r"^#?(\d+)$|/pull/(\d+)")
REDIRECT_RE = re.compile(r"^\d*(?:[<>]|&>)")
REDIRECT_ONLY_RE = re.compile(r"^\d*(?:>>?|<|&>)$")
GH_VALUE_FLAGS = frozenset(
    {
        "--body",
        "-b",
        "--body-file",
        "-F",
        "--subject",
        "-t",
        "--match-head-commit",
        "--author-email",
        "-A",
        "--repo",
        "-R",
    }
)

DEVIN_SETTLE = timedelta(seconds=120)
DEVIN_START_TIMEOUT = timedelta(minutes=10)
DEVIN_RETRY_TIMEOUT = timedelta(minutes=10)
DEVIN_ANALYSIS_TIMEOUT = timedelta(minutes=15)
CI_TIMEOUT = timedelta(minutes=60)
APPROVAL_TIMEOUT = timedelta(minutes=30)
BRIDGE_STALE_AFTER = timedelta(minutes=30)
QUEUE_PICKUP_TIMEOUT = timedelta(minutes=15)
QUEUE_TIMEOUT = timedelta(minutes=60)


class Verdict(StrEnum):
    WAIT = "WAIT"
    ACT = "ACT"
    ESCALATE = "ESCALATE"
    DONE = "DONE"


class State(StrEnum):
    MERGED = "merged"
    CLOSED = "closed"
    DRAFT_TO_SHIP = "draft-to-ship"
    DRAFT = "draft"
    CONFLICTS = "conflicts"
    CI_FAILED = "ci-failed"
    QUEUE_EJECTED_CHECKS = "queue-ejected-checks"
    QUEUE_EJECTED_CONFLICT = "queue-ejected-conflict"
    QUEUE_EJECTED_MANUAL = "queue-ejected-manual"
    CHANGES_REQUESTED = "changes-requested"
    DEVIN_RETRIED = "devin-retried"
    DEVIN_NOT_STARTED = "devin-not-started"
    DEVIN_ANALYSING = "devin-analysing"
    DEVIN_TOO_LARGE = "devin-diff-too-large"
    DEVIN_ERRORED = "devin-errored"
    DEVIN_SKIPPED = "devin-skipped"
    DEVIN_SETTLING = "devin-settling"
    DEVIN_FINDINGS_OPEN = "devin-findings-open"
    DEVIN_REPLY_UNRESOLVED = "devin-reply-unresolved"
    DEVIN_THREAD_RESOLVED_SILENTLY = "devin-thread-resolved-silently"
    DEVIN_SECURITY_VERDICT = "devin-security-verdict"
    DEVIN_VERDICT_UNTHREADED = "devin-verdict-unthreaded"
    APPROVAL_NEEDS_HUMAN = "approval-needs-human"
    RELEASE_CUT_TO_QUEUE = "release-cut-to-queue"
    RELEASE_CUT_ARMED = "release-cut-armed"
    RELEASE_CUT_CONFLICTS = "release-cut-conflicts"
    RELEASE_CUT_UNAPPROVED = "release-cut-unapproved"
    RELEASE_CUT_EJECTED = "release-cut-ejected"
    CI_PENDING = "ci-pending"
    BRIDGE_STALLED = "bridge-stalled"
    AWAITING_APPROVAL = "awaiting-approval"
    STACKED_ARMED = "stacked-armed"
    STACKED = "stacked"
    RETARGETED_NO_CI = "retargeted-no-ci"
    BASE_WITHOUT_PARENT = "base-without-parent"
    AUTO_MERGE_OFF = "auto-merge-off"
    IN_QUEUE = "in-queue"
    AWAITING_QUEUE = "awaiting-queue"
    UNRECOGNISED = "unrecognised"


@dataclass(frozen=True)
class Check:
    name: str
    outcome: str
    started_at: datetime | None
    completed_at: datetime | None


@dataclass(frozen=True)
class DevinStatus:
    state: str
    description: str
    created_at: datetime


@dataclass(frozen=True)
class Thread:
    resolved: bool
    resolver: str | None
    opened_by: str
    last_by: str
    review_commit: str | None = None
    last_at: datetime | None = None
    id: str = ""


@dataclass(frozen=True)
class DevinVerdict:
    kind: str
    commit: str
    at: datetime


@dataclass(frozen=True)
class Removal:
    reason: str
    at: datetime


@dataclass(frozen=True)
class Signals:
    number: int
    state: str
    is_draft: bool
    author: str
    head_sha: str
    pushed_at: datetime
    mergeable: str
    review_decision: str | None
    auto_merge_since: datetime | None
    queued_since: datetime | None
    last_removal: Removal | None
    checks: tuple[Check, ...]
    devin_status: DevinStatus | None
    threads: tuple[Thread, ...]
    bridge_last_success_at: datetime | None
    devin_verdict: DevinVerdict | None = None
    devin_retry_at: datetime | None = None
    approved_at: datetime | None = None
    base_ref: str = "main"
    head_ref: str = ""
    default_branch: str = "main"
    parent_pr: int | None = None
    base_changed_at: datetime | None = None
    ci_run_at: datetime | None = None
    ship_intent: bool = False
    author_type: str = "User"
    author_association: str = "MEMBER"
    release_cut: bool = False
    queue_position: int | None = None
    queue_length: int | None = None
    queue_entry_state: str | None = None

    @property
    def bridge_skips_author(self) -> bool:
        return self.author_type != "User" or self.author_association not in BRIDGE_APPROVES

    @property
    def devin_on_head(self) -> DevinStatus | None:
        status = self.devin_status
        return status if status is not None and status.created_at >= self.pushed_at else None

    @property
    def devin_done_at(self) -> datetime:
        status = self.devin_on_head
        return status.created_at if status is not None else self.pushed_at

    @property
    def open_devin_threads(self) -> tuple[Thread, ...]:
        return tuple(t for t in self.threads if t.opened_by in DEVIN_LOGINS and not t.resolved)

    @property
    def silently_resolved_devin_threads(self) -> tuple[Thread, ...]:
        return tuple(
            t
            for t in self.threads
            if t.opened_by in DEVIN_LOGINS
            and t.resolved
            and t.resolver in (None, self.author)
            and t.last_by in DEVIN_LOGINS
        )

    @property
    def failed_checks(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.checks if c.outcome in FAILED_OUTCOMES)

    @property
    def required_pending(self) -> tuple[str, ...]:
        done = {c.name for c in self.checks if c.outcome in DONE_OUTCOMES}
        return tuple(name for name in REQUIRED_CHECKS if name not in done)

    @property
    def ci_deadline(self) -> datetime:
        started = {c.name: c.started_at for c in self.checks if c.started_at}
        floor = max(self.pushed_at, self.ci_run_at or self.pushed_at)
        return min(max(started.get(name) or floor, floor) + CI_TIMEOUT for name in self.required_pending)

    @property
    def devin_retried_at(self) -> datetime | None:
        retry = self.devin_retry_at
        return retry if retry is not None and retry >= self.pushed_at else None

    @property
    def unanswered_devin_verdict(self) -> DevinVerdict | None:
        verdict = self.devin_verdict
        if verdict is None or verdict.kind == "clean":
            return None
        if self.review_decision == "APPROVED" and self.approved_at is not None and self.approved_at > verdict.at:
            return None
        return verdict

    @property
    def devin_verdict_has_threads(self) -> bool:
        verdict = self.devin_verdict
        return verdict is not None and any(
            t.opened_by in DEVIN_LOGINS and t.review_commit == verdict.commit for t in self.threads
        )

    @property
    def ci_finished_at(self) -> datetime:
        stamps = [c.completed_at for c in self.checks if c.name in REQUIRED_CHECKS and c.completed_at]
        return max(stamps, default=self.pushed_at)

    @property
    def ejection(self) -> str | None:
        removal = self.last_removal
        if self.queued_since or self.is_draft or removal is None or removal.reason == "merged":
            return None
        return removal.reason if removal.at >= self.pushed_at else None


Predicate = Callable[[Signals, datetime], bool]


@dataclass(frozen=True)
class Rule:
    state: State
    verdict: Verdict
    applies: Predicate
    step: str
    deadline: Callable[[Signals], datetime] | None = None
    escalation: str = ""
    overdue: Verdict = Verdict.ESCALATE
    author_can_clear: bool = True


@dataclass(frozen=True)
class QueueSpot:
    position: int | None
    length: int | None
    state: str | None


@dataclass(frozen=True)
class Decision:
    pr: int
    head: str
    state: State
    verdict: Verdict
    step: str
    wait_until: datetime | None
    author_can_clear: bool = True
    queue: QueueSpot | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "pr": self.pr,
            "head": self.head,
            "state": str(self.state),
            "verdict": str(self.verdict),
            "step": self.step,
            "wait_until": self.wait_until.isoformat() if self.wait_until else None,
            "author_can_clear": self.author_can_clear,
            "queue": dataclasses.asdict(self.queue) if self.queue else None,
        }


def _devin_diff_too_large(s: Signals) -> bool:
    return s.devin_on_head is not None and bool(DEVIN_TOO_LARGE_RE.search(s.devin_on_head.description))


def _devin_is(state: str) -> Predicate:
    return lambda s, now: s.devin_on_head is not None and s.devin_on_head.state == state


def _bridge_stalled(s: Signals, now: datetime) -> bool:
    if s.review_decision == "APPROVED":
        return False
    return s.bridge_last_success_at is None or now - s.bridge_last_success_at > BRIDGE_STALE_AFTER


TELL = "Tell the human you work for: "

RULES: tuple[Rule, ...] = (
    Rule(
        State.MERGED,
        Verdict.DONE,
        lambda s, now: s.state == "MERGED",
        "Merged. Remove the worktree and the local branch.",
    ),
    Rule(
        State.CLOSED,
        Verdict.DONE,
        lambda s, now: s.state == "CLOSED",
        "Closed without merging. Nothing to do unless it was closed by mistake.",
    ),
    Rule(
        State.RELEASE_CUT_CONFLICTS,
        Verdict.ESCALATE,
        lambda s, now: s.release_cut and (s.mergeable == "CONFLICTING" or s.ejection == "merge_conflict"),
        "A release cut that conflicts with main is closed and re-dispatched, never resolved by hand. "
        + TELL
        + "'Release cut PR #{n} conflicts with main; close it and re-run daily-cut.yml.'",
        author_can_clear=False,
    ),
    Rule(
        State.CONFLICTS,
        Verdict.ACT,
        lambda s, now: s.mergeable == "CONFLICTING",
        "Conflicts with {base}: git fetch origin && git merge origin/{base}, resolve, push. Never rebase a PR that "
        "another PR is stacked on.",
    ),
    Rule(
        State.RELEASE_CUT_ARMED,
        Verdict.ACT,
        lambda s, now: s.release_cut and s.auto_merge_since is not None and s.queued_since is None,
        "A release cut with auto-merge armed. A cut is queued with gh pr merge, never by armed auto-merge, which a "
        "force-push would inherit. Disarm it: gh pr merge {n} --disable-auto",
        author_can_clear=False,
    ),
    Rule(
        State.RELEASE_CUT_UNAPPROVED,
        Verdict.WAIT,
        lambda s, now: s.release_cut and s.review_decision != "APPROVED",
        "A release cut is approved by release-cut-approve.yml, not by the Devin bridge, and its CI stays parked "
        "until that approval starts it. Wait for it.",
        deadline=lambda s: s.pushed_at + APPROVAL_TIMEOUT,
        escalation="Release cut PR #{n} is not approved 30 minutes after its last push. Look at gh run list "
        "--workflow release-cut-approve.yml --limit 3; without its RELEASE_CUT_APPROVE_TOKEN a person approves "
        "the cut and starts its CI. " + TELL + "'Release cut PR #{n} needs an approval.'",
        author_can_clear=False,
    ),
    Rule(
        State.STACKED_ARMED,
        Verdict.ACT,
        lambda s, now: s.parent_pr is not None and (s.auto_merge_since is not None or s.queued_since is not None),
        "Stacked on {parent} with auto-merge armed: it would merge into {base}, not {default}. "
        "Disarm it: gh pr merge {n} --disable-auto",
    ),
    Rule(
        State.RETARGETED_NO_CI,
        Verdict.ACT,
        lambda s, now: (
            not s.is_draft
            and s.base_ref == s.default_branch
            and s.base_changed_at is not None
            and s.base_changed_at > s.pushed_at
            and (s.ci_run_at is None or s.ci_run_at < s.base_changed_at)
        ),
        "Retargeted to {default} after your last push, and a base change starts no CI. Push to start it: "
        "git fetch origin && git merge origin/{default}, resolve, git push (merge, never rebase). If the merge "
        "leaves the head unchanged, run git commit --allow-empty -m 'Start CI after retarget', then git push as a "
        "separate command. Devin reviews "
        "this PR again after the retarget, so expect one more round of findings. Arm auto-merge only when this "
        "command says so after that push.",
    ),
    Rule(
        State.CI_FAILED,
        Verdict.ACT,
        lambda s, now: bool(s.failed_checks),
        "Red on your head: {failed}. Read it: gh pr checks {n}, then gh run view <run-id> --log-failed. "
        "Caused by your diff: fix and push. Also red on origin/main: say so in the PR body and re-run once "
        "with gh run rerun <run-id> --failed. Red again: escalate.",
    ),
    Rule(
        State.RELEASE_CUT_EJECTED,
        Verdict.ESCALATE,
        lambda s, now: s.release_cut and s.ejection is not None,
        "The merge queue took release cut #{n} out ({ejection}). Read the merge-group run: gh run list --workflow "
        "ci.yml --event merge_group --limit 5. A cut goes back in by gh pr merge, never by armed auto-merge: the release orchestrator "
        "(agnes-release) requeues a back-merge from release-branch-cut.yml itself, except after a manual or unknown "
        "removal, which is a person's decision like any other cut. "
        + TELL
        + "'Release cut PR #{n} left the merge queue ({ejection}); once the cause is understood, its required checks are "
        "green and, after a failed-checks ejection, an ejection-retest started after it passed (queueing without one "
        "makes the re-entry guard take it out and re-run its CI; the queue-retry label applies when another queued PR "
        "caused it), queue it with gh pr merge {n} --merge --match-head-commit <approved sha> (with checks "
        "pending, gh pr merge arms auto-merge instead).'",
        author_can_clear=False,
    ),
    Rule(
        State.QUEUE_EJECTED_CHECKS,
        Verdict.ACT,
        lambda s, now: s.ejection == "failed_checks",
        "The merge queue ejected it on failed checks. Read the merge-group run: "
        "gh run list --workflow ci.yml --event merge_group --limit 5. The ejection turned auto-merge off, and the "
        "queue re-entry guard lets the PR back in only once the ejection-retest check is green on its head (its CI "
        "re-runs the tests the queue left failed or unfinished). Your change: fix and push, and this command leads "
        "you back to arming it. Not your change: name the failing test in the PR body, add the queue-retry label "
        "and arm it again: gh pr edit {n} --add-label queue-retry && gh pr merge {n} --merge --auto",
    ),
    Rule(
        State.QUEUE_EJECTED_CONFLICT,
        Verdict.ACT,
        lambda s, now: s.ejection == "merge_conflict",
        "The merge queue ejected it on a conflict: git fetch origin && git merge origin/main, resolve, push.",
    ),
    Rule(
        State.QUEUE_EJECTED_MANUAL,
        Verdict.ESCALATE,
        lambda s, now: s.ejection is not None,
        "Someone removed it from the merge queue ({ejection}). Do not re-queue. "
        + TELL
        + "'PR #{n} was taken out of the merge queue; should it go back in?'",
    ),
    Rule(
        State.CHANGES_REQUESTED,
        Verdict.ACT,
        lambda s, now: s.review_decision == "CHANGES_REQUESTED",
        "A reviewer requested changes: gh pr view {n} --comments. Address them, push, ask that reviewer to re-review.",
    ),
    Rule(
        State.DRAFT_TO_SHIP,
        Verdict.ACT,
        lambda s, now: s.is_draft and s.ship_intent,
        "Draft, and you judged that the person you work for wants this change shipped. Once the change is "
        "complete and its lane is green: gh pr ready {n}. From then on the chain can merge it with no further "
        "human step.",
    ),
    Rule(
        State.DRAFT,
        Verdict.ESCALATE,
        lambda s, now: s.is_draft,
        "Draft: no Devin review, no approval, no queue. Marking it ready starts a chain that can end in a merge "
        "with no further human step, so it is the decision to ship. If what the person you work for asked for "
        "shows they want this change shipped, run this command again with --ship. If you cannot tell, leave it "
        "in draft and ask them: 'PR #{n} is complete. Shall I mark it ready? It then merges once Devin and CI "
        "are green.'",
    ),
    Rule(
        State.DEVIN_RETRIED,
        Verdict.WAIT,
        lambda s, now: s.devin_on_head is None and s.devin_retried_at is not None,
        "'" + DEVIN_RETRY_COMMAND + "' was requested for {head}. Wait for the 'Devin Review' status.",
        deadline=lambda s: (s.devin_retried_at or s.pushed_at) + DEVIN_RETRY_TIMEOUT,
        escalation="No 'Devin Review' status on {head} 10 minutes after '"
        + DEVIN_RETRY_COMMAND
        + "'. "
        + TELL
        + "'Devin has not analysed PR #{n} at {head}.'",
    ),
    Rule(
        State.DEVIN_NOT_STARTED,
        Verdict.WAIT,
        lambda s, now: s.devin_on_head is None,
        "No 'Devin Review' status on {head} yet. Wait for it.",
        deadline=lambda s: s.pushed_at + DEVIN_START_TIMEOUT,
        escalation="No 'Devin Review' status on {head} {age} after the push. Ask once: gh pr comment {n} --body '"
        + DEVIN_RETRY_COMMAND
        + "'",
        overdue=Verdict.ACT,
    ),
    Rule(
        State.DEVIN_ANALYSING,
        Verdict.WAIT,
        _devin_is("PENDING"),
        "Devin is analysing {head}. Wait for the 'Devin Review' status to turn success.",
        deadline=lambda s: s.devin_done_at + DEVIN_ANALYSIS_TIMEOUT,
        escalation="Devin has been analysing {head} for over 15 minutes. " + TELL + "'Devin is stuck on PR #{n}.'",
    ),
    Rule(
        State.DEVIN_TOO_LARGE,
        Verdict.ACT,
        lambda s, now: s.review_decision != "APPROVED" and _devin_diff_too_large(s),
        "Devin will not review {head}: the diff is over its size limit, and retrying or reopening the same diff "
        "changes nothing. Split PR #{n} into PRs that each pass CI and Devin and can merge on their own "
        "(CONTRIBUTING.md, 'Keep a PR small enough for Devin'), check the 'Devin Review' status of every part, "
        "then close this one. If you already made the diff smaller by changing the base and this status is from "
        "before that change, push a commit: Devin may not run again on the unchanged one. Cut along the branch's first-parent history so each part is an ancestor of the part "
        "above it (git merge-base --is-ancestor <lower head> <upper head>), or the stack does not shrink the diff; "
        "put every migration in the bottom part and open every part ready for review, since Devin does not review "
        "a draft. Do not ask for a manual approval instead. If no split builds on its own, tell the human you work "
        "for what you tried.",
    ),
    Rule(
        State.DEVIN_ERRORED,
        Verdict.ESCALATE,
        lambda s, now: not _devin_is("SUCCESS")(s, now) and not _devin_diff_too_large(s),
        "Devin's status on {head} is {devin_state} ({devin_description}). " + TELL + "'Devin failed on PR #{n}.'",
        author_can_clear=False,
    ),
    Rule(
        State.DEVIN_SKIPPED,
        Verdict.ESCALATE,
        lambda s, now: (
            s.review_decision != "APPROVED"
            and s.devin_on_head is not None
            and not DEVIN_ANALYSED_RE.search(s.devin_on_head.description)
        ),
        "Devin did not analyse {head} ({devin_description}), so the approval bridge will not approve it. "
        + TELL
        + "'Devin skipped the review of PR #{n}; it needs a person to review and approve it.'",
        author_can_clear=False,
    ),
    Rule(
        State.DEVIN_SETTLING,
        Verdict.WAIT,
        lambda s, now: now < s.devin_done_at + DEVIN_SETTLE,
        "Devin finished {head} moments ago ({devin_description}); its findings review can still land. Wait.",
        deadline=lambda s: s.devin_done_at + DEVIN_SETTLE,
    ),
    Rule(
        State.DEVIN_FINDINGS_OPEN,
        Verdict.ACT,
        lambda s, now: any(t.last_by in DEVIN_LOGINS for t in s.open_devin_threads),
        "{open} open Devin thread(s). Fix each finding and push (Devin resolves a thread it agrees is fixed), "
        "or reply in the thread why no change is needed and then resolve it yourself.",
    ),
    Rule(
        State.DEVIN_REPLY_UNRESOLVED,
        Verdict.ACT,
        lambda s, now: bool(s.open_devin_threads),
        "{open} open Devin thread(s) end with a reply. Devin does not answer a rebuttal. Where the reply is your "
        "reason why no change is needed, resolve the thread yourself: gh api graphql -f query='mutation"
        '{{resolveReviewThread(input:{{threadId:"<id>"}}){{thread{{isResolved}}}}}}\' for each of {open_ids}. Where a teammate '
        "asked something, answer it first. The approval bridge does not approve while a Devin thread is open.",
    ),
    Rule(
        State.DEVIN_THREAD_RESOLVED_SILENTLY,
        Verdict.ACT,
        lambda s, now: bool(s.silently_resolved_devin_threads),
        "{silently_resolved} Devin thread(s) were resolved by you with no reply after Devin's finding. Reply in "
        "each why no change is needed, or which commit fixed it, so a reader sees why it was closed.",
    ),
    Rule(
        State.DEVIN_SECURITY_VERDICT,
        Verdict.ESCALATE,
        lambda s, now: s.unanswered_devin_verdict is not None and s.unanswered_devin_verdict.kind == "security",
        "Devin's latest verdict lists security issues. The bridge never approves on it, and a resolved thread does "
        "not clear it. Ask a teammate on the PR to review the fix and approve.",
        author_can_clear=False,
    ),
    Rule(
        State.DEVIN_VERDICT_UNTHREADED,
        Verdict.ESCALATE,
        lambda s, now: s.unanswered_devin_verdict is not None and not s.devin_verdict_has_threads,
        "Devin's latest review lists issues but no Devin thread carries them. Read it (gh pr view {n} --comments), "
        "fix and push, or ask a teammate on the PR to review and approve.",
    ),
    Rule(
        State.STACKED,
        Verdict.WAIT,
        lambda s, now: s.parent_pr is not None,
        "Stacked on {parent} ({base}). CI does not run on a PR whose base is not {default}; verify with the "
        "impacted lane locally. Follow {parent} with this command: its verdict is this PR's deadline. When it "
        "merges, GitHub retargets this PR to {default}, which starts no CI: git fetch origin && git merge "
        "origin/{default}, resolve, git push (an empty commit if the merge changes nothing), then run this "
        "command again. Devin reviews it again after the "
        "retarget. Never rebase this PR while another is stacked on it, and arm auto-merge only after that push.",
    ),
    Rule(
        State.BASE_WITHOUT_PARENT,
        Verdict.ESCALATE,
        lambda s, now: s.base_ref != s.default_branch,
        "Targets {base}, and no open PR has {base} as its head, so nothing will retarget it. "
        + TELL
        + "'PR #{n} targets {base}; should it land there or be retargeted to {default}?'",
    ),
    Rule(
        State.AUTO_MERGE_OFF,
        Verdict.ACT,
        lambda s, now: not s.release_cut and s.auto_merge_since is None and s.queued_since is None,
        "Devin is done on {head} and its threads are settled. Arm auto-merge now: gh pr merge {n} --merge --auto. "
        "The queue takes it only once the required checks are green and it is approved.",
    ),
    Rule(
        State.CI_PENDING,
        Verdict.WAIT,
        lambda s, now: bool(s.required_pending),
        "Required checks not finished: {pending}. Wait.",
        deadline=lambda s: s.ci_deadline,
        escalation="A required check of {pending} is unfinished 60 minutes after it started. Look at gh pr checks {n}; a run "
        "stuck in queued or action_required needs a maintainer. " + TELL + "'CI is stuck on PR #{n}.'",
    ),
    Rule(
        State.APPROVAL_NEEDS_HUMAN,
        Verdict.ESCALATE,
        lambda s, now: s.review_decision != "APPROVED" and s.bridge_skips_author,
        "Devin is done and its threads are settled, but the bridge never approves a PR by {author} "
        "({author_kind}). Ask a teammate to review and approve it.",
        author_can_clear=False,
    ),
    Rule(
        State.BRIDGE_STALLED,
        Verdict.ESCALATE,
        _bridge_stalled,
        "The Devin approval bridge has had no successful scheduled run for over 30 minutes: it is not running, "
        "or every run fails (gh run list --workflow "
        + BRIDGE_WORKFLOW
        + " --limit 3). "
        + TELL
        + "'The Devin approval bridge is not running or keeps failing; PR #{n} waits on it.'",
        author_can_clear=False,
    ),
    Rule(
        State.AWAITING_APPROVAL,
        Verdict.WAIT,
        lambda s, now: s.review_decision != "APPROVED",
        "Devin is done and its threads are settled. devin-status-approves.yml starts the bridge two minutes after "
        "Devin's status, and the bridge also polls every 10 minutes; wait for its approval.",
        deadline=lambda s: s.devin_done_at + APPROVAL_TIMEOUT,
        escalation="No approval 30 minutes after Devin finished. Read the bridge's reason: gh run list --workflow "
        + BRIDGE_WORKFLOW
        + " --limit 1, then gh run view <run-id> --log | grep '#{n}:'. "
        + TELL
        + "'The bridge has not approved PR #{n}.'",
    ),
    Rule(
        State.RELEASE_CUT_TO_QUEUE,
        Verdict.ESCALATE,
        lambda s, now: s.release_cut and s.auto_merge_since is None and s.queued_since is None,
        "A release cut, approved and green. Queue it with gh pr merge {n} --merge --match-head-commit <approved sha> "
        "once the approval names the current head, never armed auto-merge. The release orchestrator (agnes-release) queues a back-merge from "
        "release-branch-cut.yml itself; a person queues any other cut: "
        + TELL
        + "'Release cut PR #{n} is ready; queue it with gh pr merge {n} --merge --match-head-commit <approved sha>.'",
        author_can_clear=False,
    ),
    Rule(
        State.IN_QUEUE,
        Verdict.WAIT,
        lambda s, now: s.queued_since is not None,
        "In the merge queue; it tests main + this PR and merges. Wait with --watch, never a queue loop of your own.",
        deadline=lambda s: (s.queued_since or s.pushed_at) + QUEUE_TIMEOUT,
        escalation="In the merge queue for over 60 minutes. "
        + TELL
        + "'PR #{n} is stuck in the merge queue.' Then keep waiting with --watch: it wakes when the queue moves "
        + "or the PR leaves it.",
    ),
    Rule(
        State.AWAITING_QUEUE,
        Verdict.WAIT,
        lambda s, now: s.auto_merge_since is not None,
        "Auto-merge is armed; the queue picks it up shortly. BEHIND is normal: do not merge main.",
        deadline=lambda s: (
            max(s.auto_merge_since or s.pushed_at, s.ci_finished_at, s.approved_at or s.pushed_at)
            + QUEUE_PICKUP_TIMEOUT
        ),
        escalation="Armed, approved and green, but not in the queue after 15 minutes. "
        + TELL
        + "'PR #{n} does not enter the merge queue.'",
    ),
)

FALLBACK = Rule(
    State.UNRECOGNISED,
    Verdict.ESCALATE,
    lambda s, now: True,
    "No rule matches PR #{n}. Do not wait. " + TELL + "'pr_next_step does not recognise PR #{n}.'",
    author_can_clear=False,
)


def _context(s: Signals, now: datetime) -> dict[str, object]:
    status = s.devin_on_head
    return {
        "n": s.number,
        "base": s.base_ref,
        "default": s.default_branch,
        "parent": f"PR #{s.parent_pr}" if s.parent_pr else "",
        "head": s.head_sha[:9],
        "failed": ", ".join(s.failed_checks),
        "pending": ", ".join(s.required_pending),
        "ejection": s.ejection,
        "open": len(s.open_devin_threads),
        "open_ids": ", ".join(t.id or "?" for t in s.open_devin_threads),
        "silently_resolved": len(s.silently_resolved_devin_threads),
        "devin_state": status.state if status else "",
        "devin_description": status.description if status else "",
        "age": f"{int((now - s.pushed_at).total_seconds() // 60)} min",
        "author": s.author,
        "author_kind": "a bot" if s.author_type != "User" else "an outside collaborator",
    }


REPAIR_STATES = frozenset(
    {
        State.CONFLICTS,
        State.CI_FAILED,
        State.CHANGES_REQUESTED,
        State.DEVIN_FINDINGS_OPEN,
        State.DEVIN_VERDICT_UNTHREADED,
    }
)
DISARM_FIRST = (
    "Auto-merge is armed. Before you change anything, disarm it: gh pr merge {n} --disable-auto. "
    "This command leads you back to arming it once the fix is through. Then: "
)


def classify(s: Signals, *, now: datetime) -> Decision:
    decision = _classify(s, now=now)
    if s.queued_since is None:
        return decision
    return dataclasses.replace(decision, queue=QueueSpot(s.queue_position, s.queue_length, s.queue_entry_state))


def _classify(s: Signals, *, now: datetime) -> Decision:
    rule = next((r for r in RULES if r.applies(s, now)), FALLBACK)
    context = _context(s, now)
    deadline = rule.deadline(s) if rule.deadline else None
    if deadline is not None and now > deadline and rule.escalation:
        return Decision(
            s.number,
            s.head_sha,
            rule.state,
            rule.overdue,
            rule.escalation.format(**context),
            None,
            rule.author_can_clear and rule.overdue != Verdict.ESCALATE,
        )
    step = rule.step.format(**context)
    if rule.state in REPAIR_STATES and (s.auto_merge_since is not None or s.queued_since is not None):
        step = DISARM_FIRST.format(n=s.number) + step
    return Decision(s.number, s.head_sha, rule.state, rule.verdict, step, deadline, rule.author_can_clear)


class SignalsUnavailable(RuntimeError):
    pass


QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef { name }
    pullRequest(number: $number) {
      number state isDraft closedAt baseRefName headRefName headRefOid mergeable reviewDecision
      author { login __typename }
      authorAssociation
      labels(first: 50) { pageInfo { hasNextPage } nodes { name } }
      autoMergeRequest { enabledAt }
      mergeQueueEntry { enqueuedAt position state mergeQueue { entries { totalCount } } }
      reviewThreads(first: 100) {
        pageInfo { hasNextPage }
        nodes {
          id
          isResolved
          resolvedBy { login }
          first: comments(first: 1) { nodes { author { login } pullRequestReview { commit { oid } } } }
          last: comments(last: 1) { nodes { author { login } createdAt } }
        }
      }
      reviews(last: 100) { nodes { author { login } state body submittedAt commit { oid } } }
      comments(last: 100) { pageInfo { hasPreviousPage } nodes { body createdAt } }
      timelineItems(last: 20, itemTypes: [REMOVED_FROM_MERGE_QUEUE_EVENT]) {
        nodes { ... on RemovedFromMergeQueueEvent { createdAt reason } }
      }
      baseChanges: timelineItems(last: 1, itemTypes: [AUTOMATIC_BASE_CHANGE_SUCCEEDED_EVENT, BASE_REF_CHANGED_EVENT]) {
        nodes {
          ... on AutomaticBaseChangeSucceededEvent { createdAt }
          ... on BaseRefChangedEvent { createdAt }
        }
      }
      commits(last: 1) { nodes { commit { oid statusCheckRollup { contexts(first: 100) {
        pageInfo { hasNextPage }
        nodes {
          __typename
          ... on CheckRun {
            name status conclusion startedAt completedAt
            checkSuite { workflowRun { createdAt workflow { name } } }
          }
          ... on StatusContext { context state description createdAt creator { login } }
        }
      } } } } }
    }
  }
}
"""


def _ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _ts_required(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _login(node: dict | None) -> str | None:
    return node.get("login") if node else None


def _checks(contexts: list[dict]) -> tuple[tuple[Check, ...], DevinStatus | None]:
    latest: dict[str, Check] = {}
    devin: DevinStatus | None = None
    for node in contexts:
        if node["__typename"] == "StatusContext":
            if node["context"] == DEVIN_STATUS_CONTEXT:
                if _login(node.get("creator")) in DEVIN_LOGINS:
                    devin = DevinStatus(node["state"], node.get("description") or "", _ts_required(node["createdAt"]))
                continue
            created = _ts(node["createdAt"])
            check = Check(node["context"], node["state"], created, created)
        else:
            outcome = node["conclusion"] if node["status"] == "COMPLETED" else node["status"]
            check = Check(node["name"], outcome, _ts(node.get("startedAt")), _ts(node.get("completedAt")))
        previous = latest.get(check.name)
        if previous is None or _newer(check.started_at, previous.started_at):
            latest[check.name] = check
    return tuple(latest.values()), devin


def _newer(candidate: datetime | None, current: datetime | None) -> bool:
    return candidate is not None and (current is None or candidate > current)


def _devin_verdict(reviews: list[dict]) -> DevinVerdict | None:
    verdicts = [
        r
        for r in reviews
        if _login(r.get("author")) in DEVIN_LOGINS
        and DEVIN_OUT_OF_DATE not in (r.get("body") or "")
        and DEVIN_VERDICT_RE.search(r.get("body") or "")
    ]
    if not verdicts:
        return None
    latest = verdicts[-1]
    body = latest["body"]
    kind = "security" if DEVIN_SECURITY_RE.search(body) else "issues" if DEVIN_ISSUES_RE.search(body) else "clean"
    return DevinVerdict(kind, (latest.get("commit") or {}).get("oid") or "", _ts_required(latest["submittedAt"]))


def parse_signals(
    pr: dict,
    *,
    pushed_at: datetime,
    bridge_last_success_at: datetime | None,
    default_branch: str = "main",
    parent_pr: int | None = None,
) -> Signals:
    threads_page = pr["reviewThreads"]
    commit = pr["commits"]["nodes"][0]["commit"]
    rollup = commit.get("statusCheckRollup") or {"contexts": {"nodes": [], "pageInfo": {"hasNextPage": False}}}
    if (
        threads_page["pageInfo"]["hasNextPage"]
        or rollup["contexts"]["pageInfo"]["hasNextPage"]
        or pr["labels"]["pageInfo"]["hasNextPage"]
    ):
        raise SignalsUnavailable("more than 100 review threads or checks, or 50 labels; read them by hand")
    checks, devin = _checks(rollup["contexts"]["nodes"])
    removals = [n for n in pr["timelineItems"]["nodes"] if n]
    last_removal = Removal(removals[-1]["reason"], _ts_required(removals[-1]["createdAt"])) if removals else None
    base_changes = [n for n in pr["baseChanges"]["nodes"] if n]
    ci_runs = [
        _ts_required(run["createdAt"])
        for node in rollup["contexts"]["nodes"]
        if (run := (node.get("checkSuite") or {}).get("workflowRun"))
        and (run.get("workflow") or {}).get("name") == CI_WORKFLOW
    ]
    reviews = pr["reviews"]["nodes"]
    entry = pr.get("mergeQueueEntry") or {}
    approvals = [_ts_required(r["submittedAt"]) for r in reviews if r["state"] == "APPROVED" and r.get("submittedAt")]
    comments = pr["comments"]
    if comments["pageInfo"]["hasPreviousPage"] and (
        not comments["nodes"] or _ts_required(comments["nodes"][0]["createdAt"]) >= pushed_at
    ):
        raise SignalsUnavailable("more than 100 comments since the last push; look for '/devin review' by hand")
    retries = [
        _ts_required(c["createdAt"])
        for c in comments["nodes"]
        if (c.get("body") or "").strip().startswith(DEVIN_RETRY_COMMAND)
    ]
    threads = tuple(
        Thread(
            id=t.get("id") or "",
            resolved=t["isResolved"],
            resolver=_login(t.get("resolvedBy")),
            opened_by=_login(t["first"]["nodes"][0]["author"]) or "",
            last_by=_login(t["last"]["nodes"][0]["author"]) or "",
            last_at=_ts(t["last"]["nodes"][0].get("createdAt")),
            review_commit=((t["first"]["nodes"][0].get("pullRequestReview") or {}).get("commit") or {}).get("oid"),
        )
        for t in threads_page["nodes"]
        if t["first"]["nodes"]
    )
    return Signals(
        number=pr["number"],
        state=pr["state"],
        is_draft=pr["isDraft"],
        author=_login(pr["author"]) or "",
        head_sha=pr["headRefOid"],
        pushed_at=pushed_at,
        mergeable=pr["mergeable"],
        review_decision=pr.get("reviewDecision"),
        auto_merge_since=_ts((pr.get("autoMergeRequest") or {}).get("enabledAt")),
        queued_since=_ts(entry.get("enqueuedAt")),
        queue_position=entry.get("position"),
        queue_length=((entry.get("mergeQueue") or {}).get("entries") or {}).get("totalCount"),
        queue_entry_state=entry.get("state"),
        last_removal=last_removal,
        checks=checks,
        devin_status=devin,
        threads=threads,
        bridge_last_success_at=bridge_last_success_at,
        devin_verdict=_devin_verdict(reviews),
        devin_retry_at=max(retries, default=None),
        approved_at=max(approvals, default=None),
        base_ref=pr["baseRefName"],
        head_ref=pr["headRefName"],
        default_branch=default_branch,
        parent_pr=parent_pr,
        base_changed_at=_ts_required(base_changes[-1]["createdAt"]) if base_changes else None,
        ci_run_at=max(ci_runs, default=None),
        author_type=(pr["author"] or {}).get("__typename") or "User",
        author_association=pr["authorAssociation"],
        release_cut=any(label["name"] == RELEASE_CUT_LABEL for label in pr["labels"]["nodes"]),
    )


def terminal_signals(pr: dict) -> Signals:
    return Signals(
        number=pr["number"],
        state=pr["state"],
        is_draft=pr["isDraft"],
        author=_login(pr["author"]) or "",
        head_sha=pr["headRefOid"],
        pushed_at=_ts_required(pr["closedAt"]),
        mergeable=pr["mergeable"],
        review_decision=pr.get("reviewDecision"),
        auto_merge_since=None,
        queued_since=None,
        last_removal=None,
        checks=(),
        devin_status=None,
        threads=(),
        bridge_last_success_at=None,
    )


def _gh(*args: str) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise SignalsUnavailable(f"gh {' '.join(args[:2])} failed: {proc.stderr.strip()}")
    return proc.stdout


def pushed_at_of(activity: list[dict], head_sha: str) -> datetime:
    for event in activity:
        if event.get("after") == head_sha:
            return _ts_required(event["timestamp"])
    raise SignalsUnavailable(f"no push of {head_sha[:9]} in the branch activity; is the branch in a fork?")


def bridge_last_success(repo: str) -> datetime | None:
    runs = json.loads(
        _gh(
            "run",
            "list",
            "-R",
            repo,
            "--workflow",
            BRIDGE_WORKFLOW,
            "--event",
            "schedule",
            "--status",
            "success",
            "--limit",
            "1",
            "--json",
            "createdAt",
        )
    )
    return _ts(runs[0]["createdAt"]) if runs else None


def collect(repo: str, number: int) -> Signals:
    owner, name = repo.split("/", 1)
    data = json.loads(
        _gh(
            "api",
            "graphql",
            "-f",
            f"query={QUERY}",
            "-F",
            f"owner={owner}",
            "-F",
            f"name={name}",
            "-F",
            f"number={number}",
        )
    )
    repository = (data.get("data") or {}).get("repository") or {}
    pr = repository.get("pullRequest")
    if pr is None:
        raise SignalsUnavailable(f"no pull request #{number} in {repo}")
    if pr["state"] != "OPEN":
        return terminal_signals(pr)
    activity = json.loads(_gh("api", f"repos/{repo}/activity?ref=refs/heads/{pr['headRefName']}&per_page=30"))
    pushed_at = pushed_at_of(activity, pr["headRefOid"])
    bridge_last_success_at = bridge_last_success(repo)
    default_branch = repository["defaultBranchRef"]["name"]
    parent_pr = None
    if pr["baseRefName"] != default_branch:
        parents = json.loads(
            _gh("pr", "list", "-R", repo, "--head", pr["baseRefName"], "--state", "open", "--json", "number")
        )
        parent_pr = parents[0]["number"] if parents else None
    signals = parse_signals(
        pr,
        pushed_at=pushed_at,
        bridge_last_success_at=bridge_last_success_at,
        default_branch=default_branch,
        parent_pr=parent_pr,
    )
    return signals


def unpushed_commits(head_ref: str, head_sha: str) -> int:
    branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, check=False)
    if branch.returncode != 0 or branch.stdout.strip() != head_ref:
        return 0
    count = subprocess.run(
        ["git", "rev-list", "--count", f"{head_sha}..HEAD"], capture_output=True, text=True, check=False
    )
    return int(count.stdout.strip()) if count.returncode == 0 else 0


def render(decision: Decision, *, as_json: bool, unpushed: int = 0) -> str:
    if as_json:
        return json.dumps({**decision.as_dict(), "unpushed_commits": unpushed})
    until = f" (until {decision.wait_until:%H:%M} UTC)" if decision.wait_until else ""
    text = f"{decision.verdict}{until} [{decision.state}] PR #{decision.pr} at {decision.head[:9]}"
    if decision.queue:
        text += f", queue position {decision.queue.position} of {decision.queue.length} ({decision.queue.state})"
    text += f"\n{decision.step}"
    if unpushed:
        text += f"\nNote: this checkout has {unpushed} commit(s) on {decision.head[:9]}'s branch that are not pushed."
    return text


def _queue_moved(before: Signals | None, after: Signals) -> bool:
    if before is None or before.queued_since is None or after.queued_since is None:
        return False
    return (
        after.queue_entry_state != before.queue_entry_state
        or (after.queue_position or 0) > (before.queue_position or 0)
        or (after.queue_position == 1 and before.queue_position != 1)
    )


def watch(
    collect_signals: Callable[[], Signals],
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
    interval: timedelta = WATCH_INTERVAL,
    limit: timedelta = WATCH_LIMIT,
) -> tuple[Decision, Signals, bool]:
    started = clock()
    first: Decision | None = None
    previous: Signals | None = None
    failures = 0
    while True:
        try:
            signals = collect_signals()
        except SignalsUnavailable:
            failures += 1
            if failures >= WATCH_FAILURES:
                raise
            sleep(interval.total_seconds())
            continue
        failures = 0
        now = clock()
        decision = classify(signals, now=now)
        if first is None:
            first = decision
            if decision.verdict != Verdict.WAIT and decision.state != State.IN_QUEUE:
                return decision, signals, False
        elif (decision.state, decision.verdict) != (first.state, first.verdict) or _queue_moved(previous, signals):
            return decision, signals, False
        previous = signals
        if now - started >= limit and (decision.wait_until is None or now > decision.wait_until):
            return decision, signals, decision.verdict == Verdict.WAIT
        sleep(interval.total_seconds())


def _hook_command(payload: dict) -> str:
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return command if isinstance(command, str) else ""


def _tokens(segment: str) -> list[str]:
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _positional(args: list[str]) -> str | None:
    skip = False
    for token in args:
        if skip:
            skip = False
            continue
        if REDIRECT_RE.match(token):
            skip = bool(REDIRECT_ONLY_RE.match(token))
            continue
        if token.startswith("-"):
            skip = "=" not in token and token in GH_VALUE_FLAGS
            continue
        return token
    return None


def _named_pr(token: str) -> tuple[int | None, str | None]:
    match = PR_ARGUMENT_RE.search(token)
    if match:
        return int(match.group(1) or match.group(2)), None
    return None, token


def _head_option(args: list[str]) -> str | None:
    for j, token in enumerate(args):
        if token.startswith("--head="):
            return token.split("=", 1)[1]
        if token in ("--head", "-H") and j + 1 < len(args):
            return args[j + 1]
    return None


def pr_target(command: str) -> tuple[int | None, str | None]:
    target: tuple[int | None, str | None] = (None, None)
    for segment in PR_SEGMENT_SPLIT_RE.split(command):
        tokens = _tokens(segment)
        for i in range(len(tokens) - 2):
            if tokens[i : i + 2] != ["gh", "pr"]:
                continue
            verb, rest = tokens[i + 2], tokens[i + 3 :]
            if verb in ("ready", "merge"):
                positional = _positional(rest)
                target = _named_pr(positional) if positional else (None, None)
            elif verb == "create":
                target = (None, _head_option(rest))
    return target


def _branch_pr(cwd: str | None, head: str | None = None) -> int | None:
    proc = subprocess.run(
        ["gh", "pr", "view", *([head] if head else []), "--json", "number", "-q", ".number"],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )
    number = proc.stdout.strip()
    return int(number) if proc.returncode == 0 and number.isdigit() else None


def hook_context(
    payload: dict,
    *,
    branch_pr: Callable[[str | None, str | None], int | None] = _branch_pr,
    decide: Callable[[int], str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    command = _hook_command(payload)
    if not PR_COMMAND_RE.search(command):
        return None
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    named, head = pr_target(command)
    number = named if named is not None else branch_pr(cwd, head)
    if number is None:
        return None
    expected_head = _local_head(cwd) if PUSH_RE.search(command) else None
    run = decide or (lambda n: _decide_text(n, cwd, expected_head))
    for attempt in range(HOOK_ATTEMPTS):
        try:
            note = OPENED_READY_NOTE.format(n=number) if READY_CREATE_RE.search(command) else ""
            return "pr_next_step after `" + command.strip()[:120] + "`:\n" + note + run(number)
        except SignalsUnavailable:
            if attempt + 1 < HOOK_ATTEMPTS:
                sleep(HOOK_RETRY_SECONDS)
    return (
        f"pr_next_step could not read PR #{number} yet. Run python3 scripts/dev/pr_next_step.py {number} "
        "before you wait on it."
    )


def _local_head(cwd: str | None) -> str | None:
    try:
        proc = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False, cwd=cwd)
    except OSError:
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def _decide_text(number: int, cwd: str | None, expected_head: str | None = None) -> str:
    repo = _repo(cwd)
    signals = collect(repo, number)
    if expected_head and signals.state == "OPEN" and signals.head_sha != expected_head:
        raise SignalsUnavailable(f"GitHub still shows {signals.head_sha[:9]} as the head, not {expected_head[:9]}")
    decision = classify(signals, now=datetime.now(UTC))
    text = render(decision, as_json=False, unpushed=unpushed_commits(signals.head_ref, signals.head_sha))
    return text + _watch_hint(decision)


def _repo(cwd: str | None = None) -> str:
    proc = subprocess.run(
        ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )
    if proc.returncode != 0:
        raise SignalsUnavailable(f"gh repo view failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def _watch_hint(decision: Decision) -> str:
    if decision.verdict != Verdict.WAIT:
        return ""
    return (
        f"\nTo wait, run python3 scripts/dev/pr_next_step.py {decision.pr} --watch in the background: it checks "
        "every minute and exits when the state changes, there is something to do or the wait runs out; on a new WAIT, start it again. Do not end your turn "
        "without it."
    )


def run_hook(stream=sys.stdin) -> int:
    try:
        payload = json.load(stream)
        context = hook_context(payload) if isinstance(payload, dict) else None
    except Exception:  # noqa: BLE001
        return 0
    if context:
        output = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context}}
        sys.stdout.write(json.dumps(output) + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read a pull request's CI, Devin, approval and merge-queue signals and say whether to "
        "WAIT, ACT or ESCALATE, and the exact next step."
    )
    parser.add_argument("pr", type=int, nargs="?")
    parser.add_argument("--repo", default=None, help="owner/name; defaults to the current checkout's repository")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--ship",
        action="store_true",
        help="the person you work for has shown they want this change shipped; a draft then gets ACT gh pr ready",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="re-check every minute until the state changes or the verdict is not WAIT; a WAIT with a deadline is "
        "watched past it, one without for at most 60 minutes",
    )
    parser.add_argument(
        "--hook", action="store_true", help="read a PostToolUse hook payload on stdin and print the hook output"
    )
    args = parser.parse_args(argv)
    if args.hook:
        return run_hook()
    if args.pr is None:
        parser.error("the PR number is required")
    try:
        repo = args.repo or _repo()

        def read() -> Signals:
            return dataclasses.replace(collect(repo, args.pr), ship_intent=args.ship)

        gave_up = False
        if args.watch:
            decision, signals, gave_up = watch(read)
        else:
            signals = read()
            decision = classify(signals, now=datetime.now(UTC))
    except SignalsUnavailable as exc:
        message = f"ESCALATE [signals-unavailable] PR #{args.pr}\nCould not read the PR's signals ({exc}). Do not wait."
        print(
            json.dumps({"pr": args.pr, "verdict": "ESCALATE", "state": "signals-unavailable", "step": str(exc)})
            if args.json
            else message
        )
        return 2
    text = render(decision, as_json=args.json, unpushed=unpushed_commits(signals.head_ref, signals.head_sha))
    if args.json:
        print(json.dumps({**json.loads(text), "watch_gave_up": gave_up}) if args.watch else text)
    elif gave_up:
        print(text + WATCH_GAVE_UP.format(n=decision.pr, state=decision.state))
    else:
        print(text + _watch_hint(decision))
    return 0


if __name__ == "__main__":
    sys.exit(main())
