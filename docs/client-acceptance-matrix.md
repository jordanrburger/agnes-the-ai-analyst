# Client acceptance matrix

What has been shown to work, per client, for the capabilities a customer's
acceptance of multi-client support asks for. `P` in a customer brief means
"must be proven"; this page records what is proven, how, and what is not.
It is a record of evidence, not a capability declaration — that is
[`clients.md`](clients.md), generated from `src/clients.py`.

States: **proven** (a test or a recorded run shows it, linked), **partial**
(part of the row is proven, the rest is named), **not tested** (no run on
that client yet), **not Agnes** (the capability belongs to the organisation's
own working harness, not to what Agnes installs).

Last updated 2026-10-05, against `main` with #3445 (no session upload on
update/enable) and #3345 (unknown cost is not zero) merged.

| Capability | Claude Code CLI | Codex CLI | Codex desktop |
|---|---|---|---|
| Enable/update upload no session content | proven | proven | not tested |
| All Agnes marketplace skills installed globally | proven | proven | not tested |
| Agnes data and global connections | proven | proven | not tested |
| Second opinion and review panel | not Agnes | not Agnes | not Agnes |
| Global usage and hook metadata | partial | partial | not tested |
| Local prompt log and project switch | not Agnes | not Agnes | not Agnes |
| Functional protective events (pre-tool gate) | not Agnes | not tested | not tested |
| Local continuity and concurrency | partial | partial | not tested |

## Evidence

**Enable/update upload no session content.** `tests/test_no_session_upload_on_update.py`
runs `agnes update`, `agnes hook session-start --client codex|claude-code`
and every command of the Claude Code SessionStart hook entries against a
recording HTTP transport (`tests/_upload_recorder.py`) and asserts zero
requests to `/api/upload/sessions` and `/api/upload/local-md` and an
unchanged upload ledger; `tests/test_cli_global_scope.py` does the same for
`agnes global enable` with both clients. `scripts/dev/codex_e2e.py` (real
Codex CLI, scripted model) checks that init, global enable, update and every
Codex session start upload nothing. Uploading happens only in the SessionEnd
push, governed by the workspace policy `.claude/agnes/content-export.json`.

**Marketplace skills.** Codex CLI: `scripts/dev/codex_e2e.py` (served plugins
and the hooks plugin installed; a plugin skill loads from a nested non-git
folder); a run against a deployed instance installed the stack's eight
plugins. Claude Code: the existing global layer
(`tests/test_cli_global_scope.py`).

**Data and connections.** Codex CLI: on a deployed instance with a real model
(`gpt-6-luna`), the model answered data questions through the hosted MCP
(`catalog`, `schema`, `describe`) and the local `query` (scope `local`), with
the token supplied by `agnes mcp headers`, never stored in the client config.

**Usage and hook metadata.** Partial: per-turn token usage of uploaded Codex
sessions is read server-side (`services/session_processors`, checked by the
e2e harness) and a model without a price table reports cost as unknown, not
zero. Not built: the local metadata telemetry store and hook-event metadata
(ID, scope, event, result, duration) — a separate design.

**Protective events.** Agnes installs no pre-tool gate into an analyst
workspace by default; the gates in an organisation's harness are its own.
Measured fact for whoever ports them: Codex also executes a workspace's
`.claude/settings.json` hooks, but `$CLAUDE_PROJECT_DIR` is not set there and
Codex names its shell tool differently, so a Claude `PreToolUse` hook with a
`Bash` matcher cannot be assumed to gate Codex. Prove it per client.

**Continuity and concurrency.** Partial: two sessions do not double token
usage (usage is recorded once per turn on a stable id); `agnes update` holds a
single-instance lock, so the user-level and workspace SessionStart hooks
cannot run two updates at once; the user-level context hook steps aside in a
workspace that runs its own (`--user-scope`). Not shown by a run: that Claude
Code starts the identical user and workspace SessionStart command only once.
Handoff and project switching belong to the harness.

## Codex desktop

No run yet. The Codex desktop app shares `~/.codex` with the CLI, so the
configuration Agnes writes applies to it; whether it runs the hooks and
starts the MCP servers the same way is exactly what a run has to show.
