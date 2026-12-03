---
name: prototype
description: "Enter prototype mode - put this checkout on a proto/<topic> branch without losing any work, start the local Agnes, and build the request as a clickable prototype in it. Use when a product owner or designer wants to see and click through an idea in the real Agnes rather than ship a production change."
---

Codex version of the `/prototype` command.

1. Read `.claude/commands/prototype.md` at the repository root and follow it as your instructions.
2. The user's message that invoked this skill is the command's arguments (`$ARGUMENTS`).
3. For Claude tool names in it, use the Codex equivalents in `docs/codex-development.md`, section "What you get".
4. Where it calls for named agents, spawn the Codex subagents of those names. Invoking this skill is
   the explicit request to delegate.
