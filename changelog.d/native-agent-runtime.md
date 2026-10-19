### Added
- Per-instance native chat with durable runtime generations and complete
  persisted transcript transfer, including tool/message parts, across repeated
  provider switches. Native mode makes no Kai file-recovery calls. Existing
  Kai workspaces require a complete operator-provided snapshot before cutover;
  missing, stale or invalid snapshots block migration while retaining source
  data. See the workspace-transfer runbook for supported files and recovery.
- A workspace preparation CLI validates complete source archives, records
  checksums, preserves the original archive and previous host files, and rolls
  back failed restorations. Automatic full Kai export and active restoration
  of custom managed configuration remain unsupported.

### Changed
- `docker` provider only: personal memory and filtered data context are
  prepared in the native session workspace; agent model pins take precedence
  over the instance model on every turn; fresh sandboxes install the exact
  staged CLI wheel without compiling every module up front. The `kai-agent`
  provider and its default are unchanged.
- `claude-agent-sdk` now requires 0.2.163 or newer (the runner relies on its
  hooks and task-stop API).

### Fixed
- `docker` provider: Claude applies the configured Bash deadline and default
  MCP request timeout, stops a foreground command the CLI moved to the
  background at its deadline, and keeps explicit background tasks and approval
  waits separate. Releasing a live sandbox stops its crash watchdog before
  destruction, so teardown no longer creates a replacement, and a failed
  termination keeps the stored sandbox reference for retry. Preparing an
  existing conversation refreshes its managed marketplace while preserving
  private context, preview skills and agent-created files; marketplace
  delivery uses the session's effective plugin scope; changed plugin access
  refuses the next message before a cached runner can execute old plugin
  commands, keeping the conversation read-only without losing drafts or saved
  messages; resuming restores the saved agent persona; reconnecting a shared
  conversation preserves its directory and outputs.
- The Files panel no longer lists or serves a symlink the sandbox planted to
  alias the native runtime's private state.
- Sandbox discovery, orphan cleanup and capacity accounting are scoped to the
  instance's Docker networks, so a same-name container on another instance's
  network is not replaced. Upgrade apps-runner together with the application.
- Private SDK history is excluded from session file access; the sandbox's
  Node.js version meets the pinned Claude CLI's requirement.
