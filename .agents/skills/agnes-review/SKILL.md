---
name: agnes-review
description: "Scope-gated PR/diff review. Detects which reviewers the diff touches, runs them as a Team in parallel, consolidates into one advisory report (file:line + severity, ≤15 findings). Read-only working tree; optionally posts ONE comment-only review when an open PR exists. Never approves, requests changes, merges, or edits."
---

Codex version of the `/agnes-review` command.

1. Read `.claude/commands/agnes-review.md` at the repository root and follow it as your instructions.
2. The user's message that invoked this skill is the command's arguments (`$ARGUMENTS`).
3. For Claude tool names in it, use the Codex equivalents in `docs/codex-development.md`, section "What you get".
4. Where it calls for named agents, spawn the Codex subagents of those names. Invoking this skill is
   the explicit request to delegate.
