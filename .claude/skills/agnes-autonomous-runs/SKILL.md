---
name: agnes-autonomous-runs
description: Rules for long autonomous or multi-agent sessions in this repo — polling external channels, coordinating with other agents on one issue, spawning builder and reviewer sub-agents in worktrees, machine load, long-lived branches. Use when running unattended for hours, orchestrating parallel sub-agents, or sharing an issue or branch with another agent.
---

# Autonomous and multi-agent runs

These rules cover what goes wrong only when a session runs for hours, drives
parallel sub-agents, or shares an issue or branch with another agent.

## What is canonical elsewhere

Read these first. Where a rule below also lives in one of them, this skill
only points to it.

- `CONTRIBUTING.md` → *Landing a PR*: how a PR actually lands (merge queue,
  approval, enqueue policy), and the rule that waiting on a gate is a `BLOCKER`
  with a named owner, re-pinged every two hours.
- `CONTRIBUTING.md` → *Test lanes*: the smoke lane is the local gate, a broad
  local run stops before collection, and a red is unproven until it reproduces
  on an idle machine.
- `CONTRIBUTING.md` → [Parallel worktrees](../../../CONTRIBUTING.md#parallel-worktrees)
  and [Commits and attribution](../../../CONTRIBUTING.md#commits-and-attribution).
- The `verify-agnes-change` skill: the gates, and quoting the lane summary line.
- `/agnes-build` and its agents: decomposition, per-task worktrees,
  integration, review and teardown.

## Polling external channels

- A `/loop` or cron job fires only while the session is idle, so a busy session
  never polls. Watch issue comments, reviews and CI with a persistent monitor
  that runs a wall-clock loop, or the harness's CI monitor where it offers one.
  Observe one event from it before relying on it.
- Do not claim a polling cadence you have not observed working.
- At the start of every work wave read all comments since your last read
  (`?since=<timestamp>`), not a fixed tail; a tail slice silently drops the
  comment that changed the plan. When replying after a silence, state the
  timestamp of the last comment you read.

## Coordinating with people and other agents

- Claim a work item in writing on the issue before starting it, and re-read the
  issue for other claims first. Announce planned heads-down periods.
- Before escalating on someone's silence, send a one-line probe ("still on
  this?") and wait a short window. Silence alone is not a reason to start
  duplicate work.
- Answer every open question addressed to you, even with "no decision yet".
- When you comment on a person's behalf, say that an agent is acting for them.
- State which host you run on in the coordination thread. Agents sharing a host
  budget CPU together: check `uptime` before starting a lane, and stop lanes
  the moment a worker stalls.
- A blocker outside a PR that has not moved for two hours gets the same
  treatment as a PR gate: name the gate, the person who can open it and a
  deadline, and raise it again with the human.

## Spawning sub-agents

The coordinator integrates worker commits and review fixes into one PR per
requested task in a repository. A second PR needs a deployment dependency
(record what must be deployed and verified before its implementation can
proceed) or [a diff Devin cannot review](../../../CONTRIBUTING.md#keep-a-pr-small-enough-for-devin).

- If the harness's worktree isolation is unreliable, create worktrees yourself
  with `scripts/dev/worktree-spawn.sh <branch> <base>`, pass the absolute path
  in the prompt and require `cd <path> &&` on every command. After spawning a
  batch, check your own worktree's branch too.
- Outside `/agnes-build`, apply the same first-command `pwd` and branch check
  as its builder prompt ([agnes-build](../../commands/agnes-build.md), step 2).
- Outside `/agnes-build`, apply the same no-destructive-git rule as
  [agnes-builder](../../agents/agnes-builder.md) rule 9; hand over a fresh
  branch at the right commit instead.
- Builder prompts add, beyond `/agnes-build`'s defaults: a hard list of files
  not to touch, environment quirks stated up front (missing linters, lock-file
  drift, missing tools), "quote the pytest summary line verbatim", and a
  required "could not do" section in the report.
- Outside `/agnes-build`, apply the same review after every wave, with the
  wave's base ref ([agnes-build](../../commands/agnes-build.md), step 4).
- Fan research out first to read-only agents that write reports, and verify
  yourself any claim an agent marks as unverified before it enters a
  deliverable.
- Outside `/agnes-build`, apply the same open-PR check before splitting work
  ([agnes-decomposer](../../agents/agnes-decomposer.md), *Check open PRs first*).
- After two API overload errors on the same task, re-dispatch it on a different
  model tier instead of retrying.
- An agent that ended its turn waiting for a background job does not wake on
  its own; resume it by message with a concrete next step.
- Outside `/agnes-build`, apply the same teardown after each wave
  ([agnes-build](../../commands/agnes-build.md), step 5).
- Prefer `run_in_background` to `sleep N;` prefixes, which the harness blocks
  or defers.

## Long-lived branches

- Land the branch on `main` in parts while each part is still small enough to
  review: `CONTRIBUTING.md` →
  [Keep a PR small enough for Devin](../../../CONTRIBUTING.md#keep-a-pr-small-enough-for-devin).
- One writer per branch, named in the PR body. Do not push to a branch another
  agent is mid-commit on, not even an empty commit to trigger CI; use
  `gh run rerun` or ask.
- Update a branch from `main` only to resolve an actual conflict or pick up a
  change you depend on. For PR branches the merge queue tests against `main`
  (`CONTRIBUTING.md` →
  [Landing a PR](../../../CONTRIBUTING.md#landing-a-pr--the-merge-queue-is-the-gate-not-the-review-badge)).
- When a branch must take `main`, merge rather than rebase published commits.
- Write a conflict-resolution script the second time the same conflict appears.
- When the branch and `main` disagree on UI that has already landed on `main`,
  `main` wins.
- After a merge that changes `pyproject.toml` or `uv.lock`, reinstall with the
  install line in `CONTRIBUTING.md` → *Dependencies* before trusting a local
  lane. In a worktree made by the spawn script the `.venv` is shared with the
  main checkout, so coordinate with other sessions before reinstalling.
- Do not spend review agents on someone else's PR unless asked. If you do, post
  the result where that PR's reviewer will see it.
