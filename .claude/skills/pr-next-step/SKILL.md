---
name: pr-next-step
description: Decide whether to wait, act or escalate on your own pull request — CI, Devin's review, the approval bridge, the merge queue — from observable signals, with a timeout for every wait. Use after every push, after opening or readying a PR, whenever you are about to wait on a PR, and when a PR has not moved and you do not know why.
allowed-tools: Bash, Read
---

# pr-next-step

A ready PR in this repo moves through a chain: CI runs, Devin reviews, the
approval bridge (`.github/workflows/devin-clean-approves.yml`) approves an
organization member's PR on Devin's verdict, armed auto-merge hands it to the
merge queue, the queue merges it. At every point the PR is in exactly one
state, and each state has one right move: **WAIT** for a named signal (with a
deadline), **ACT** with a named command, or **ESCALATE** to a named person
with a named message. Waiting without a signal and a deadline is never right.

## Run the classifier

```bash
python3 scripts/dev/pr_next_step.py <N>          # verdict, state, next step
python3 scripts/dev/pr_next_step.py <N> --json   # the same, for a script
python3 scripts/dev/pr_next_step.py <N> --ship   # the person wants this change shipped: a draft may go ready
python3 scripts/dev/pr_next_step.py <N> --watch  # re-check every minute until the state changes or it is not WAIT
```

You rarely start it by hand. A `PostToolUse` hook (`.claude/settings.json`,
and `.codex/hooks.json` through `scripts/codex_hook.py`) runs it after every
`git push`, `gh pr create`, `gh pr ready` and `gh pr merge`, and puts the
verdict in your context. A PR opened without `--draft` also gets a reminder
that it is now on its way to merge, and how to put it back in draft. When the verdict is WAIT, start `--watch` in the
background and let it wake you: it checks once a minute and exits as soon as
the state changes (`ci-pending` to `awaiting-queue` to `in-queue` each wake
you) or the verdict is ACT, ESCALATE or DONE, so it always ends. A new WAIT
means start it again. A WAIT with a deadline is watched until the deadline
passes, when it escalates or moves on (`devin-settling` moves on); one without
a deadline stops after 60 minutes in the same state and says so: do not start
another watch, tell the human. Do not end your turn on a WAIT without it.
In the merge queue every output shows the queue position, the queue length and
the entry state, and the watch also wakes when the entry state changes, when
the position gets worse (the queue was rebuilt) and when the PR reaches the
front; moving forward one place at a time does not wake you. After the
60-minute queue escalation, tell the human and start `--watch` again: it keeps
waiting on the queue. `--watch` is the only waiting tool you need: never write
your own loop over `gh pr view`, `gh pr checks` or `mergeQueueEntry`.
The hooks run the script with the repository's `.venv` Python when there is
one, since it needs Python 3.11 or newer.

It reads every signal below with `gh`, picks the first matching rule, and
prints `WAIT (until HH:MM UTC)`, `ACT`, `ESCALATE` or `DONE` with the next
step. Do what it says. When it says WAIT, start it again with `--watch` in
the background (see below) rather than polling it yourself; without
`--watch`, check again at the deadline it printed. When the deadline passes, the same command
returns that state's overdue verdict: ESCALATE, except `devin-not-started`,
which turns ACT (ask Devin once) and then escalates as `devin-retried`. Run in a checkout of the PR's branch, it also notes commits you have not
pushed yet; that is information, not a verdict. It never answers WAIT from data it could not read: a failed
`gh` call, an unknown PR number, more than 100 threads or checks, or an open
PR's head whose push it cannot find is `ESCALATE [signals-unavailable]` (exit
code 2). A merged or closed PR is answered from the PR alone, so a deleted
branch does not matter.

The rules are ordered: the first state that matches wins, so a red check
outranks a pending review, and anything that needs you outranks anything you
could wait for.

When auto-merge is armed and the next step is a fix (`conflicts`, `ci-failed`,
`changes-requested`, `devin-findings-open`, `devin-verdict-unthreaded`), the
step starts with `gh pr merge <N> --disable-auto`: disarm before you change
anything, so nothing merges half-fixed. The classifier leads you back to
`auto-merge-off` once the fix is through.

## The states

| State | Verdict | How it is observed | What to do |
|---|---|---|---|
| `merged` | DONE | `state == MERGED` | Remove the worktree and the local branch. |
| `closed` | DONE | `state == CLOSED` | Nothing, unless it was closed by mistake. |
| `conflicts` | ACT | `mergeable == CONFLICTING` | `git fetch origin && git merge origin/<base>`, resolve, push; for a stacked PR the base is the parent's branch. Never rebase a PR that another PR is stacked on. |
| `ci-failed` | ACT | any check on the head is FAILURE, ERROR, CANCELLED, TIMED_OUT, ACTION_REQUIRED or STARTUP_FAILURE | See *Red CI* below. Auto-merge never gets past a red required check, so arming it or waiting for approval does nothing. |
| `release-cut-ejected` | ESCALATE | a `release-cut` PR the merge queue took out for any reason but a conflict | Read the merge-group run. A cut goes back in by `gh pr merge <N> --merge --match-head-commit <approved sha>` once its required checks are green and, after a failed-checks ejection, an `ejection-retest` started after it passed (queueing without one makes the re-entry guard take it out and re-run its CI; `queue-retry` applies as for any PR) (with checks pending, `gh pr merge` arms auto-merge instead), never armed auto-merge: the release orchestrator (`agnes-release`) requeues a back-merge from `release-branch-cut.yml` itself, except after a manual or unknown removal; for those and any other cut, tell the human you work for. |
| `queue-ejected-checks` | ACT | last `RemovedFromMergeQueueEvent.reason == failed_checks`, after the last push | Read the merge-group run (`gh run list --workflow ci.yml --event merge_group --limit 5`). The ejection turns auto-merge off (seen on #3796, Agent guidance: wait, act or escalate on a PR). Your change: fix and push; the classifier leads you back to arming it. Not your change: name the failing test in the PR body and arm it again: `gh pr merge <N> --merge --auto`. |
| `queue-ejected-conflict` | ACT | reason `merge_conflict` | Merge `origin/main`, resolve, push. |
| `queue-ejected-manual` | ESCALATE | any other reason | Someone took it out on purpose. Do not re-queue; ask the human you work for. |
| `changes-requested` | ACT | `reviewDecision == CHANGES_REQUESTED` | Address the human review, push, ask that reviewer to re-review. |
| `draft-to-ship` | ACT | `isDraft`, run with `--ship` | You judged that the person you work for wants this change shipped. Once it is complete and the lane is green: `gh pr ready <N>`. |
| `draft` | ESCALATE | `isDraft`, run without `--ship` | A draft gets no Devin review, no approval, no queue. Marking it ready is the decision to ship: after it, the chain can merge with no further human step. Run `gh pr ready <N>` only when the change is complete, the changelog fragment is in, the lane is green, and the person you work for has shown they want this change shipped. That is about their intent, not a phrase: "fix this and get it merged" shows it, "try something" or "let me look first" does not. If it does, run the classifier again with `--ship`. If you cannot tell from what they asked for, leave it in draft and ask them. |
| `devin-retried` | WAIT 10 min | no `Devin Review` status on the head, and a `/devin review` comment newer than the last push | Wait. Nothing 10 min after the comment: escalate. |
| `devin-not-started` | WAIT 10 min | no `Devin Review` status on the head created after the last push | Wait. After 10 min the verdict turns ACT: ask once, `gh pr comment <N> --body '/devin review'` (the state then becomes `devin-retried`). |
| `devin-analysing` | WAIT 15 min | `Devin Review` is `pending` ("Analyzing your changes") | Wait. Seen: 1–8 min. After 15 min: escalate. |
| `devin-diff-too-large` | ACT | `Devin Review` says `diff exceeds the size limit`, and the PR is not approved | Split the PR into a stack ([how](../../../CONTRIBUTING.md#keep-a-pr-small-enough-for-devin)): each part an ancestor of the part above it, every migration in the bottom part, every part ready for review, not a draft. If you already shrank the diff by changing the base and the status predates that change, push a commit. Reopening the same diff does not help, and a manual approval is not the fallback: only the person you work for chooses it, after hearing what a split costs. |
| `devin-errored` | ESCALATE | `Devin Review` is neither pending nor success, and not an approved PR over the size limit (that one goes on to the merge states) | Tell the human you work for. |
| `devin-skipped` | ESCALATE | `Devin Review` is success but Devin did not analyse the head (e.g. "Full review skipped: … no credits"), and the PR is not approved | The bridge will not approve it. Tell the human you work for: a person has to review and approve the PR. |
| `devin-settling` | WAIT 2 min | `Devin Review` turned success less than 120 s ago | Devin posts a findings review just before it flips the status; give it the same 120 s the bridge does. |
| `devin-findings-open` | ACT | an unresolved thread opened by Devin whose last comment is Devin's | Fix the finding and push, or reply in the thread why no change is needed and then resolve it yourself. |
| `devin-reply-unresolved` | ACT | an unresolved Devin thread ends with a reply | Devin does not answer a rebuttal. Where the reply is your reason why no change is needed, resolve the thread yourself; the step names each thread id. Where a teammate asked something, answer it first. |
| `devin-thread-resolved-silently` | ACT | a Devin thread resolved by the PR author (or an unknown account) whose last comment is still Devin's finding | Reply in the thread why no change is needed, or which commit fixed it, so a reader sees why it was closed. |
| `devin-security-verdict` | ESCALATE | Devin's latest verdict says `Devin Review: N security issue`, and no current approval came after it | The bridge never approves on a security verdict, and resolving threads does not clear it. Ask a teammate to review the fix and approve. |
| `devin-verdict-unthreaded` | ESCALATE | Devin's latest verdict lists issues, no Devin thread comes from a review at that commit, and no current approval came after it | The findings are not where the thread rules can see them. Read the review, fix and push, or ask a teammate to review and approve. |
| `auto-merge-off` | ACT | Devin done on the head, its threads settled, not a release cut, auto-merge not armed | `gh pr merge <N> --merge --auto`. It comes before the CI and approval waits: the queue takes an armed PR only once the required checks are green and it is approved, so arming it now loses nothing, and a session that ends during those waits leaves it armed instead of waiting overnight (#4239, slice 5: freshness). The Devin states before it keep an old approval from letting in a head Devin has not seen. |
| `ci-pending` | WAIT 60 min | required `test` or `docker-build` not finished | Wait. `test` takes 6–29 min; shards time out at 45. The 60 min count from each pending required check's own start (before it starts, from the push or from the creation of the latest `CI` run on the head, whichever is later, so a run a retarget or `gh pr ready` started gets its own hour), so a re-run gets its own hour and a stalled check is not hidden by one that started later. After that: escalate (a run parked in `queued` or `action_required` needs a maintainer). |
| `approval-needs-human` | ESCALATE | not approved, and the author is a bot or not an organization member (GraphQL `author.__typename` is not `User`, or `authorAssociation` is not `MEMBER`/`OWNER`) | The bridge never approves such a PR, so do not wait for it. Ask a teammate to review and approve. A release cut never gets here: `release-cut-unapproved` comes first. |
| `bridge-stalled` | ESCALATE | not approved and the bridge's newest *successful* scheduled run is over 30 min old | The bridge is a 10-minute cron; it has stopped or every run fails. Tell the human you work for. |
| `awaiting-approval` | WAIT 30 min | Devin done, its threads settled, not yet approved | The bridge approves on its next poll (seen: 8–19 min). After 30 min: read its log for your PR (below), then escalate. |
| `release-cut-conflicts` | ESCALATE | a `release-cut` PR conflicts with `main`, or the merge queue ejected it on a conflict | A conflicting cut is closed and re-dispatched, never resolved by hand. Tell the human you work for. |
| `release-cut-armed` | ACT | a `release-cut` PR has auto-merge armed and is not queued | A cut is queued by hand only once its checks are green and its approval names the current head, never by armed auto-merge, which a force-push would inherit. Disarm it: `gh pr merge <N> --disable-auto`. |
| `release-cut-unapproved` | WAIT 30 min | a `release-cut` PR, not approved | `release-cut-approve.yml` approves a cut, not the Devin bridge, and only that approval starts the cut's CI, which GitHub parks (`action_required`) for a bot-opened PR. So this comes before the CI states: a parked check is not red CI. After 30 min from the last push: look at its runs; without its `RELEASE_CUT_APPROVE_TOKEN` a person approves the cut and starts its CI. |
| `stacked-armed` | ACT | the PR sits on another open PR's branch and auto-merge is armed (or it is queued) | Auto-merge would merge it into the parent's branch. Disarm it: `gh pr merge <N> --disable-auto`. |
| `stacked` | WAIT | the PR's base is another open PR's head branch | CI does not run on it (`ci.yml` runs on PRs to `main` and `integration` only), so verify with the impacted lane locally. Follow the parent with this command; its verdict is this PR's deadline. When the parent merges, GitHub retargets this PR to `main`; that starts no CI (`ci.yml` has no `edited` trigger), so the next state is `retargeted-no-ci`. |
| `retargeted-no-ci` | ACT | not a draft (marking a draft ready starts its CI), the base is the default branch, the last base change (`AutomaticBaseChangeSucceededEvent` or `BaseRefChangedEvent`) is newer than the last push, and no run of the `CI` workflow on the head was created after that base change | `git fetch origin && git merge origin/main`, resolve, `git push` (merge, never rebase); if the merge leaves the head unchanged, commit an empty commit (`git commit --allow-empty`) and push it as a separate command, since a push of an unchanged head starts nothing. Devin starts a new review of the unchanged commit on the retarget (14 of 22 retargets, 21-30 Nov 2026), and again after the push: plan one more round of findings. Arm auto-merge only when the classifier says so after the push. |
| `base-without-parent` | ESCALATE | the base is not the default branch and no open PR has it as its head | Nothing will retarget it. Ask the human you work for whether it should land on that base or be retargeted to `main`. |
| `release-cut-to-queue` | ESCALATE | the PR carries the `release-cut` label, is approved and green, and is neither armed nor queued | A cut is queued with `gh pr merge <N> --merge --match-head-commit <approved sha>` once the approval names the current head, never armed auto-merge, which a force-push would inherit. The release orchestrator (`agnes-release`) queues a back-merge from `release-branch-cut.yml` itself; for any other cut, tell the human you work for. |
| `in-queue` | WAIT 60 min | `mergeQueueEntry` present | The queue tests `main` + your PR and merges. Seen: 13–54 min. After 60 min: escalate, then keep watching. |
| `awaiting-queue` | WAIT 15 min | auto-merge armed, approved and green, not in the queue | The queue picks it up. After 15 min: escalate. |
| `unrecognised` | ESCALATE | no rule matched | Do not wait. Hand the command's output to the human you work for. |

`BEHIND` (main moved on) is not a state: the queue tests your PR on top of
`main`. Never merge `main` into a PR because `main` moved; merge it only for
`conflicts` and `retargeted-no-ci`.

## What the signals mean

**Devin's done signal is its commit status, not a review.** Devin
(`devin-ai-integration[bot]`; GraphQL shows `devin-ai-integration`) analyses
every push and reports on the commit status `Devin Review`. It posts a
*review* only when it has new findings. When it accepts a fix it replies
`✅ Resolved` and resolves its own thread, and posts no new review. So "a
Devin review whose `commit_id` is the head" may never come. Done means: a
`Devin Review` status `success`, created by Devin, on the current head,
created after the last push. A success from before your latest push does not
count.

**"Completed analysis in 2s"** means Devin saw no new diff (a rebase, or a
re-push of the same patch). No review follows, and `/devin review` changes
nothing. It is done, not skipped.

**Disagreeing with a finding.** Devin never answers a rebuttal, so a thread
you dispute stays open until someone resolves it. The rule in this repo: reply
in the thread why no change is needed, then resolve it yourself; the approval
bridge counts the thread as addressed. Waiting for a teammate to resolve it
would hold the PR for nothing. What is not fine is resolving a finding with no
reply at all: nobody reading the PR can then see why it was closed (the gap
behind issue #3619, Devin approval bridge lets the PR author self-approve by
resolving Devin's threads). `devin-thread-resolved-silently` catches that.
Read it with:

```bash
gh api graphql -f query='query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){pullRequest(number:$n){
  reviewThreads(first:100){nodes{isResolved resolvedBy{login} comments(first:1){nodes{author{login}}}}}}}}' \
  -F o=keboola -F r=agnes-the-ai-analyst -F n=<N>
```

**Fixing a finding.** Most findings after Devin's first run are not things
it missed: they are defects in the code written to fix an earlier finding, or
the rest of a root cause the fix covered at only one site. Each one costs a
push and another run. Before you push a fix:

- fix the class, not the line: find every other occurrence of the same
  mistake in the diff (other call sites, the other branch, the error path, the
  DuckDB/Postgres sibling, the REST/CLI/MCP surfaces, both page heads) and fix
  them in the same push;
- check what the replaced code guaranteed (a guard, a deadline, a cap, a
  cancellation, an invariant) and that the fix keeps it;
- bring the PR description, docs, changelog fragment and glossary in line
  with what the fix changed;
- a test you add for the fix follows the test policy and the fix adds no code
  comments, or Devin flags them next;
- push all fixes of one run together, once, so Devin analyses them in one
  run.

**Devin's review and the approval bridge are two different things.** Devin
(the app) analyses a push, posts findings and resolves its own threads. The
bridge (`devin-clean-approves.yml`, a cron in this repo) only reads what Devin
left — the latest verdict and whether every Devin thread is resolved — and
approves or dismisses. The `devin-*` states are about Devin; `bridge-stalled`,
`approval-needs-human` and `awaiting-approval` are about the bridge.

**The bridge's approval** is a review `APPROVED` by `github-actions[bot]`
whose body starts "Approved for an organization member's pull request on
Devin's verdict". It holds only for a head Devin has analysed: a push
dismisses it, and the bridge approves again once Devin's `Devin Review`
status on the new head is `success` and at least 120 s old; a later Devin
review that lists issues dismisses it too. So after a push, `awaiting-approval`
is the normal state until Devin and the bridge have caught up. The Devin
states still come before `auto-merge-off`, so the classifier does not depend
on the bridge having already dismissed an old approval. Why the bridge has not approved:

```bash
gh run list --workflow devin-clean-approves.yml --limit 1
gh run view <run-id> --log | grep '#<N>:'
```

A PR by a bot or an outside collaborator is never approved by the bridge; it
needs a human approval, which is `approval-needs-human`. The bridge itself
decides membership from the repository's outside collaborators;
`authorAssociation` gives the same answer and only routes the PR to a person.

**Ejection reasons** are only in GraphQL (`RemovedFromMergeQueueEvent.reason`);
the REST timeline shows `removed_from_merge_queue` with no reason.

## Red CI

1. `gh pr checks <N>`, then `gh run view <run-id> --log-failed` for each red job.
2. Caused by your diff: fix it and push. This is the common case; do it first.
3. Also red on `origin/main` (check in a detached worktree at `origin/main`,
   never with a bare `git stash`): say so in the PR body and re-run once,
   `gh run rerun <run-id> --failed`. Red again: escalate. Do not wait for
   someone else to fix `main` without telling anyone.
4. A shard log that stops part-way (for example at an enormous parametrize id)
   hides every failure after that point. Do not conclude from the last
   visible line; read the job's summary, or run that shard's tests locally.
5. A `CANCELLED` row on the head is a run that was superseded or stopped:
   re-run it.

## Commands that never end

A local server, `tail -f`, `gh run watch` or a monitor may never exit, so waiting for
it to finish is waiting forever. Start it detached, poll a readiness check
with a deadline (`curl --retry` with a max time, or a loop with a count), and
stop it when done. The same applies to the waits above: every wait has a
deadline, and the deadline's verdict is ESCALATE. `pr_next_step.py --watch`
is the exception that is safe to wait on: it ends by itself.

## Escalating

Escalate to the human you work for, and on the PR when a teammate has to act.
Name the PR, the state, what you saw and the one action you need:

```bash
gh pr comment <N> --body "Waiting on: <gate>. Seen: <signal>. Needed: <one action> from <who>."
```

A gate waiting on a person is a blocker with an owner, not a wait: re-ping
that person every two hours until it moves (`CONTRIBUTING.md`, Landing a PR).
