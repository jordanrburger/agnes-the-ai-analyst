### Added
- Conversations survive a chat-provider switch. When an instance moves between
  the `kai-agent` engine and the `docker` provider (`chat.provider`), an
  existing conversation continues on the configured runtime with the same id,
  its full history and its saved files: the manager harvests what the old
  engine sandbox still exposes before letting it go, restores every harvested
  output into the new workspace, and seeds the new runtime with the persisted
  transcript (a transcript the bounded excerpt cannot carry is staged whole
  beside it). In the other direction a docker-born conversation reaches the
  engine under a stable alias of its id, and the engine workspace carries the
  conversation's `outputs/`. Audited as `chat.runtime_handoff`. Files that only
  ever existed inside an engine sandbox and were never written to `outputs/`
  cannot be recovered once that sandbox is gone.
- OpenAI Agents SDK as an opt-in harness for the `docker` provider
  (`chat.harness: openai-agents`, behind the `native_agent_runtime` switch):
  a server-held OpenAI key (`/api/admin/chat/openai-key`, `agnes admin
  openai-key`), the server-side OpenAI broker the sandbox relays model calls
  through, explicit model selection, scoped tools and local session state. An
  explicit Vertex Chat Completions adapter uses server ADC. Refused at boot on
  any other provider.

### Changed
- `docker` provider only: personal memory and filtered data context are
  prepared in the native session workspace; agent model pins take precedence
  over the instance model on every turn; fresh sandboxes install the exact
  staged CLI wheel without compiling every module up front. The `kai-agent`
  provider and its default are unchanged.
- `claude-agent-sdk` now requires 0.2.163 or newer (the runner relies on its
  hooks and task-stop API); `openai-agents` joins the server extra.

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
- OpenAI budget refusals finish the UI turn without crashing the runner;
  streaming and cached responses keep valid headers with newer Starlette
  versions; private SDK history is excluded from session file access; the
  sandbox's Node.js version meets the pinned Claude CLI's requirement.
