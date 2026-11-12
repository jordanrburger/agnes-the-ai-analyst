---
name: agnes-build
description: "Build a plan in parallel. Decomposes a writing-plans plan into independent tasks (respecting sync-map coupling), implements each in its own git worktree via agnes-builder, integrates the results (migration serialized last), then runs /agnes-review on the unified diff. For genuinely entangled work it falls back to fewer/coarser tasks."
---

Codex version of the `/agnes-build` command.

1. Read `.claude/commands/agnes-build.md` at the repository root and follow it as your instructions.
2. The user's message that invoked this skill is the command's arguments (`$ARGUMENTS`).
3. For Claude tool names in it, use the Codex equivalents in `docs/codex-development.md`, section "What you get".
4. Where it calls for named agents, spawn the Codex subagents of those names. Invoking this skill is
   the explicit request to delegate.
