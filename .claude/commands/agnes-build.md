---
description: Build a plan in parallel. Decomposes a writing-plans plan into independent tasks (respecting sync-map coupling), implements each in its own git worktree via agnes-builder, integrates the results (migration serialized last), then runs /agnes-review on the unified diff. For genuinely entangled work it falls back to fewer/coarser tasks.
allowed-tools: Task, Bash, Read, Grep, Glob, TeamCreate, TeamDelete, TaskCreate, TaskUpdate, TaskList, TaskGet, SendMessage
argument-hint: "<path to a writing-plans plan, or a task description>"
---

# /agnes-build — parallel build team

Orchestrate a parallel implementation. `$ARGUMENTS` is a plan path or a task
description. Plan one PR per requested task in this repository. Builders return
commits for the coordinator to integrate. Keep implementation waves, review fixes
and acceptance on that PR. Split only when a later step requires the earlier
change to be deployed and verified first. Name the deployment and the observation
that unblocks the next step in the plan. The other reason to split is
[a diff Devin cannot review](../../CONTRIBUTING.md#keep-a-pr-small-enough-for-devin).

## 1. Decompose

Spawn `agnes-decomposer` (`subagent_type=agnes-decomposer`) with the plan/description
+ a pointer to `CONTRIBUTING.md`. It returns a JSON task graph (independent tasks,
`migration_task_id`, merge-magnet bullets handled out-of-band).

If the decomposer returns a single task (work didn't parallelize), just run it
inline via `agnes-builder` and skip the team — don't pay orchestration overhead.
With no integrator, that builder writes its own `changelog.d/` fragment and
applies its own doc notes, as in a standalone run.

## 2. Build in parallel worktrees

```
TeamCreate(team_name="agnes-build", description="Parallel build")
```

For each task, spawn an `agnes-builder` via the Task tool with
`subagent_type=agnes-builder`, `team_name="agnes-build"`, `isolation="worktree"`,
`run_in_background=true`. Prompt = the task's full record from the decomposer
(title, files, `changelog_bullet_hint`, `doc_notes`), the worktree's absolute
path, the union of every task's `doc_notes` target files (reserved for the
integrator), and these rules: "Your first command prints `pwd` and
`git branch --show-current`; stop and report if either is wrong. Commit your
work in this worktree. Leave `CHANGELOG.md`, the root `CLAUDE.md`, `changelog.d/`
and every reserved `doc_notes` target untouched; report your changelog bullet and
doc notes instead." Honor `depends_on` (don't start a task until its deps finish). If the
harness's worktree isolation proves unreliable, pre-create the worktrees and
follow the `agnes-autonomous-runs` skill.

**Worktree isolation is what makes this safe** — each builder edits its own copy,
so parallel file writes can't collide. The cost is that the diffs are in separate
worktrees and must be integrated (next step).

## 3. Integrate

When all builders finish, spawn `agnes-integrator`
(`subagent_type=agnes-integrator`) with the task graph, each worktree's
path/branch/commit, and each builder's final report (its changelog bullet and
doc note). It applies tasks in dependency order, lands the migration task
LAST, writes the `changelog.d/` fragment from the builders' reported bullets,
applies the doc note from each builder report to its target home (root
`CLAUDE.md` only when routing changes), and STOPS on any non-merge-magnet
conflict (reporting the colliding tasks). If it stops, surface that to the user —
the decomposer under-coupled; do not force-merge.

## 4. Review

Run `/agnes-review` on the unified diff (the integrated result on the target
branch), giving it the explicit base ref of this wave. Relay its advisory report.
With several waves, review after every wave. Before the PR is ready, verify the
requested scenario on the integrated candidate as described in the verification
skill linked from the root project instructions.

## 5. Clean up

`TeamDelete(team_name="agnes-build")`. Teardown is mandatory: remove every
integrated worktree and its branch after each wave, and leave nothing in the
shared checkout. Keep only the worktrees the integrator flagged unresolved, and
name them for the user. Long unattended runs: see the `agnes-autonomous-runs`
skill.

## Honest limitations

- Cross-worktree integration is the hard part; if tasks share non-magnet files the
  integrator will stop rather than guess. Prefer coarser tasks over racy ones.
- Several migration tasks per run are fine: each revision is made with `scripts/dev/new_migration.py`, but schema changes to the same table stay in one task.
- This orchestrates `agnes-builder`, which is itself disciplined (test policy, parity,
  CHANGELOG) — the build team does not relax those rules.
