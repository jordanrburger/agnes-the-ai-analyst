---
name: merge-queue-babysit
description: Babysit your own PRs through the GitHub merge queue — notice when the queue ejected one, classify why (own defect, a PR queued ahead, an infra crash, a queue conflict, a single flake), and take the one action that class allows. Use when asked to babysit PRs, land my PRs, why did my PR leave the queue, or when a PR you queued was merge queue ejected.
---

# merge-queue-babysit

## Why this exists

The Claude Code desktop CI monitor wakes a session on three things: a CI
failure on the PR head, a conflict between the PR and `main`, and a review
comment. It never sees inside the merge queue. The queue runs CI on temporary
`gh-readonly-queue/main/pr-<N>-<sha>` branches, so the PR head stays green
while the queue removes the PR (`RemovedFromMergeQueueEvent`, reason
`failed_checks`). GitHub also turns auto-merge off, and the PR stays out of
the queue until someone acts. A conflict with a PR queued ahead of yours is
invisible too, because your PR is clean against `main`.

`.github/workflows/mq-ejection-comment.yml` runs `mq_triage.py triage <N>` on
every removal that is not a landing or a manual removal and comments the class,
the evidence and the next step on the PR, addressed to its author (one comment
per removal, updated in place when the workflow re-runs). The comment tells a
person; this skill's loop still reads the queue itself and does not wait for it.

`scripts/ci/mq_triage.py` reads what the monitor does not. This skill runs it
in a loop over your own PRs and acts on what it finds.

## The hard rule: own PRs only

A PR is **own** when the GitHub user `gh` runs as (`gh api user`) is its author,
or a commit on it carries that user as author or `Co-Authored-By`, matched by
login or by one of your email addresses. The script decides this and prints
`own (author)`, `own (Co-Authored-By)` or `not own` on every result.

For every other PR you are read-only:

- never dequeue it, push to it, comment on it, re-enqueue it, or approve it;
- never notify its author, and never message anyone else about it;
- when another PR caused your PR's ejection, the only action is to wait until
  that PR has left the queue (merged or removed), then re-enqueue your own PR.

What you find out about someone else's PR is reported to the user you work
for, in this session, and nowhere else.

## Run it

```bash
python3 scripts/ci/mq_triage.py own                 # your PRs in the queue or ejected from it
python3 scripts/ci/mq_triage.py triage <N>           # why the latest ejection happened, and the next step
python3 scripts/ci/mq_triage.py triage <N> --run <merge-group run id>   # a specific group instead
python3 scripts/ci/mq_triage.py --json triage <N>    # the same as JSON
```

`--email <address>` adds an address of yours when the token cannot read
`user/emails`. The tunables (workflows read, aggregator jobs skipped, the
history window, the re-enqueue caps, the pace) live in
`scripts/ci/mq_triage.json`; every key is required. The script is read-only.

`triage` prints the removal, the group composition (the PRs queued ahead,
rebuilt from the merge-group commit's first-parent chain), every real failure
in queue order (pytest short summary, worker crashes with the crash frames,
vitest and Playwright failures), the class with its evidence and confidence,
and `Next step:`. The next step already applies the own-PR rule, the caps and
whether the PR is in the queue again.

Run it as a self-paced loop: `/loop /merge-queue-babysit` with no interval.
Each turn, run `own`, then `triage` for every row that is `ejected`, act, and
schedule the next turn one queue cycle later: `queue_cycle_minutes` in the
config (20, the slowest tenth of green merge-group CI runs; the median is about
16). The ruleset (`docs/RELEASING.md` → *Landing PRs through the merge queue*:
up to five entries per group, 60 min check timeout) bounds one group at an
hour. Polling faster than a cycle sees nothing new. Stop the loop when `own`
lists nothing.

## What to do per class

Act only when the row says `own` and the PR is out of the queue.

When the ejected group tested an earlier head than the PR has now, the class
describes that earlier head and `Next step` says `review`: do not re-enqueue on
the strength of it. Queue the current head once Devin's status is on it, as in
step 4 below.

- **`own_defect`** — the failure follows your PR across groups, or the
  failing test is in your diff.
  1. Do not dequeue it yourself. If someone re-enqueued it on the failing
     head, the queue re-entry guard takes it back out within a minute.
  2. Reproduce on the PR merged with `origin/main` in a detached worktree
     (`git worktree add --detach <dir> origin/main`, then merge the PR head
     there). Never a bare `git stash`: the stash stack is shared across
     worktrees (CLAUDE.md).
  3. Fix in a worktree, run the lane CLAUDE.md requires before a push
     (`.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`,
     plus the failing test by path), push.
  4. Re-arm auto-merge (`gh pr merge <N> --merge --auto`) only once Devin's
     `Devin Review` status and a green `ejection-retest` check are on the new
     head (the queue re-entry guard takes the PR back out without the second): the push dismissed the bridge's
     approval, and arming early can queue an unreviewed head (CLAUDE.md,
     `docs/RELEASING.md`). `python3 scripts/dev/pr_next_step.py <N>` says when.
- **`caused_by_ahead`** — the failure follows PR X, queued ahead of yours.
  Do nothing to X. Wait until X has left the queue (`Next step: wait`), then
  re-enqueue yours with the one-shot label the queue re-entry guard honours:
  `gh pr edit <N> --add-label queue-retry && gh pr merge <N> --merge --auto`.
- **`infra_crash`** — a worker crash, a `Fatal Python error`, or a test shard
  killed with no test summary. Re-enqueue while `Next step` says `reenqueue`
  (up to `infra_reenqueue_cap` CI removals on the same head), with
  `gh pr edit <N> --add-label queue-retry` first or after `ejection-retest` is
  green on the head. When the same
  crash signature recurs across PRs, or the cap is reached, stop looping:
  search for a tracking issue first, per CLAUDE.md → *Issue economy* (open
  issues, issues closed in the last 180 days, open PRs; search by the
  signature's frames), and tell the user, in this session, the signature, the
  groups it hit and the issue if one exists. File nothing yourself; if the
  user wants an issue, `agnes-backlog` files it.
- **`queue_conflict`** — the queue could not merge your PR onto `main` plus
  the PRs ahead of it; the script names the PR and the files. If that PR is
  still in the queue, wait for it to land. Then rebase yours on `origin/main`
  in a worktree and push with `--force-with-lease`. Resolve only a trivial
  conflict where both sides appended to the same place, by keeping both
  sides; anything else, stop and report to the user. Re-enqueue once Devin's
  status is on the rebased head, as above. The check runs against the queue as
  it is now: a PR that entered after the removal is named as the one to wait
  for, never as the cause of the removal.
- **`flaky_single`** — one assertion, usually timing based, that no other
  group shows and your diff does not touch, while the same head passed it on
  its own CI or in a green group. A first failure without such a pass is
  `unknown`: reproduce it before anything else. Re-enqueue once
  (`flaky_reenqueue_cap`). If it fails again, the next triage reclassifies it.
- **`unknown`** — report it to the user with the evidence. Take no action.
  Triage looks past manual removals (a person's, or the queue re-entry
  guard's) to the ejection before them; a PR whose only removals are manual
  has no ejection to act on.

## What it reads

- The queue: `mergeQueue(branch: "main")` entries, and per PR the
  `ADDED_TO_MERGE_QUEUE_EVENT`, `REMOVED_FROM_MERGE_QUEUE_EVENT` and
  `AUTO_MERGE_DISABLED_EVENT` timeline items.
- The group: the removal's `beforeCommit` is the merge-group head commit; the
  `merge_group` runs of the configured workflows on that commit are the
  group's CI.
- The history: the merge groups in a window around the removal, their
  compositions and failure signatures. A failure present in every group that
  holds PR X, while X never passed in a green group at that head, follows X.
- Removal reasons seen on GitHub (the field is an undocumented string):
  `merged`, `already_merged`, `failed_checks`, `checks_timed_out`,
  `merge_conflict`, `invalid_merge_commit`, `manual`. Anything else is
  `unknown`.
