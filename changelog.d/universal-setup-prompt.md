### Added
- **Universal setup prompt for any coding agent.** A new analyst no longer
  follows a five-step, Claude-Code-only terminal guide: `/home` asks which
  agent they use (Claude Code, Codex, Cursor, Gemini CLI, opencode, VS Code
  Copilot, …) and which folder to use (default `~/Agnes`), then shows one
  two-line prompt — "Set up <brand> from <server> in <folder> using
  <server>/llms.txt …" plus a single-use setup code — that works in every
  agent able to run shell commands. Chat-only agents (Claude Desktop,
  claude.ai, ChatGPT) get the MCP connector card instead. Pieces:
  `GET /llms.txt` (public, secret-free setup guide in documentation voice,
  generated from the admin-managed install prompt — the `/admin/prompts`
  override still applies); `POST /api/me/setup-code` (single-use, 15-minute
  code minted for the signed-in user through the existing CLI auth-code store
  and exchanged by the CLI via `POST /cli/auth/exchange`, so a long-lived
  token never appears in the chat); `agnes onboard --setup-code` /
  `agnes init --setup-code` (also `AGNES_SETUP_CODE`), where `agnes onboard`
  falls back to the browser pairing flow when no credential exists, continues
  on the stored sign-in when an already-used code is pasted again, and prints
  the exact `cd "<workspace>" && claude` handoff on success; and a "Try it
  out" panel with example prompts over the caller's own catalog. The old
  manual guide stays under a collapsed "Manual setup" disclosure.

### Changed
- **Root and post-login redirects are onboarding-aware.** A user who has
  not completed onboarding (`users.onboarded` false) now lands on `/home`
  (the install guide) from `/` and after Google, Microsoft, password and
  first-password-setup logins, instead of the configured home route
  (`/dashboard` → chat). Onboarded users keep landing exactly where
  `AGNES_HOME_ROUTE` / `instance.home_route` sends them today. One helper
  (`app.auth._common.resolve_post_login_redirect`) drives every entry
  point, so the six redirect sites cannot drift.
- **`agnes init` seeds a narrower permission allow-list into the workspace's
  `.claude/settings.json`**: `["Read", "Grep", "Glob", "Bash(agnes *)"]`
  instead of `["Read", "Bash", "Bash(agnes *)", "Grep", "Glob"]`. Every
  `agnes` command still runs without a prompt in any permission mode; other
  shell commands no longer bypass the person's own mode (the auto-mode
  classifier on Pro/Max/Team, a prompt in Manual). The seed was always
  project-scoped; only the bare `Bash` entry is gone. Existing workspaces are
  untouched (the seed is written only when the file is absent).
