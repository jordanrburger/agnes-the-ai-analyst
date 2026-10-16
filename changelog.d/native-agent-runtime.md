### Added
- OpenAI Agents SDK as an opt-in native chat harness, with a server-managed
  OpenAI credential, explicit model selection, scoped tools and local session
  state. An explicit Vertex Chat Completions adapter uses server ADC.

### Changed
- Native Docker is the chat sandbox provider; Claude Agent SDK remains the
  default harness. Personal memory and filtered data context are prepared in
  the native session workspace. Agent model pins take precedence over the
  instance model on every turn.
- Fresh sandboxes install the exact staged CLI wheel without compiling every
  module up front; modules compile when first imported.

### Fixed
- Claude applies the configured Bash deadline and default MCP request timeout.
  Per-server MCP overrides still apply. Foreground commands
  moved to the background at their deadline are stopped; explicit background
  tasks retain their separate lifetime. Approval waiting remains separate.
- Releasing a live native sandbox stops its crash watchdog before destruction,
  preventing teardown from creating a replacement. Failed termination keeps
  the stored sandbox reference available for retry.
- Preparing an existing native conversation refreshes its managed marketplace
  and removes stale generated OpenAI skill metadata, while preserving private
  context, preview skills and agent-created files.
- Native marketplace delivery uses the session's effective plugin scope,
  including agents without custom instructions and shared conversations.
- Changed plugin access refuses the next message before a cached native
  runner can execute old plugin commands. A server-owned launch snapshot
  preserves this check across gateway restarts; history and files remain
  readable, with guidance to start a new conversation.
- Migration and changed-plugin refusals keep the conversation read-only,
  preserve drafts and saved messages, and stop misleading reconnect retries.
- Resuming a native conversation restores its saved agent persona and explicit
  authoring profile instead of falling back to the general chat instructions.
- Reconnecting a shared native conversation preserves its mounted directory
  and saved outputs while refreshing the current participants' shared scope.
- Known Kai conversation references are preserved during continuation and
  cleanup. Web, API, CLI, headless and Slack callers receive migration guidance
  instead of silently replacing the old workspace or retrying an unsupported
  resume. History and already-saved files remain readable.
- Sandbox discovery, orphan cleanup and capacity accounting are scoped to the
  instance's Docker networks. A same-name container on another instance's
  network is not replaced. Upgrade apps-runner together with the application.
- OpenAI budget refusals finish the UI turn without crashing the runner.
- Streaming and cached responses retain valid headers with newer Starlette
  versions, including the version used by the local integration fixture.
- Server launch commands bound active-request shutdown to ten seconds before
  application cleanup; Compose allows ninety seconds for the combined drain.
- Private SDK history is excluded from session file access. The sandbox's
  Node.js version meets the pinned Claude CLI's runtime requirement.

### Removed
- **BREAKING** Kai engine execution, its host API, sandbox gateway, engine
  database/migrator deployment, E2B-key controls and launch scripts. Existing
  deployments must migrate configuration and build the native sandbox before
  upgrading; stale Kai settings fail with migration guidance. Historical
  Agnes transcripts, external Keboola `kai-memory` integration and existing
  database directories/volumes are retained. See `docs/cloud-chat.md` for
  migration limits and the harness capability differences.
