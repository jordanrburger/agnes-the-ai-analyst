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

- **`/home` notices when the install finishes.** While the guide is open the
  page polls `GET /api/me/onboarding-status` (new, a pure self-scoped read)
  every few seconds and, once `agnes onboard` has flipped the flag, switches
  to the installed view and opens the "Workspace installed … try:" panel on
  its own. A collapsed "Don't have an AI agent yet?" pre-step above the agent
  picker offers the Claude Code installer or a no-install route via the
  connector tiles.
- **Admins can preview the install prompt as `/llms.txt`.** `/admin/prompts`
  gains "Preview as /llms.txt" (`POST /api/admin/prompts/install/preview` with
  `"surface": "llms_txt"`), rendering the unsaved override exactly as an agent
  fetches it, plus writing guidance: documentation voice, the available
  variables, and that the override replaces the whole middle of the document.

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
- **One registry drives every tool list.** The tabs on `/how-it-works#connect`
  and `/mcp-connect` are rendered from the same `app/web/agent_registry.py` as
  the `/home` picker; per-tool connector steps live in `_connect/<agent id>.html`.
  Tab ids follow the registry — `claude-ai` and `vscode-copilot` replace
  `claude-web` and `vscode` — and `/how-it-works?tool=<id>` opens that tab.
- **One default workspace folder, `~/<workspace_dir>` (`~/Agnes`).** The legacy
  guide on `/home`, the CLI tutorial on `/how-it-works`, `/setup-advanced` and
  the CLI hints all said `~/Desktop/<workspace_dir>`; they now match the setup
  prompt. Guarded by `tests/test_workspace_folder_default.py`.
- **`agnes onboarded status`** reads `GET /api/me/onboarding-status` instead of
  scraping `/home`, and `agnes onboard` no longer prints the legacy
  "--token-file … does not exist … 'Get your token' step" note after a
  setup-code sign-in.
