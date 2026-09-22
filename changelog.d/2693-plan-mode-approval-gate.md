### Fixed
- **Cloud chat no longer approves the agent's own plan.** Under the `docker`
  chat provider `ExitPlanMode` now suspends on a real human decision and the
  approval card carries the plan text; a deny leaves the session in plan mode so
  the agent revises and asks again. Under `permission_mode="bypassPermissions"`
  the CLI answered that tool's built-in "ask" with "yes", so the agent heard
  "User has approved your plan" milliseconds after proposing one, with no card
  ever drawn. A plan too long for the card is refused rather than shown
  truncated — approving half a plan is not approving it. "Allow for this
  session" is deliberately not offered for a plan and is never reported as
  though it were, and a plan card gets a longer clock than a command card
  (`chat.approval_timeout_seconds` raised to a two-minute floor), since a plan
  has to be read before it can be judged. The `kai-agent` engine raises its own
  approval events and is unchanged.

### Changed
- **The chat approval gate now sees every tool call.** One catch-all
  `PreToolUse` matcher replaces the `Bash` + `mcp__*` patterns, and a table
  (`_BUILTIN_GATES` in `app/chat/runner.py`) says which gate owns each tool.
  Every builtin the sandbox CLI offers today keeps the behaviour it has:
  `Read`, `Write`, `Edit`, `WebFetch` and the rest still run unasked and still
  never pay for a file-hook subprocess, and `Bash` and MCP are byte-for-byte
  unchanged. Nothing that works today starts asking. Builtins the image does not
  expose yet are classified in advance where the answer is not in doubt — reads,
  other names for already-ungated tools, the model's own plan list — so a CLI
  upgrade does not start asking about them; anything that runs code, writes or
  reaches outward still asks on first sight. With approvals switched off
  (`chat.approvals_enabled: false`) `EnterPlanMode` is refused at the door
  rather than the exit being auto-allowed, so the agent is never trapped in a
  plan mode it cannot leave.
