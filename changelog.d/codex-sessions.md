### Added
- **`agnes push` uploads Codex sessions.** In a workspace set up for Codex it
  uploads the Codex sessions that ran in that workspace, next to Claude's;
  `--client` narrows it to one client and `--transcript` uploads a single
  file. The server reads a Codex session like a Claude transcript (messages,
  tool calls and token usage), so it appears in session search and analysis,
  and its token usage is recorded under its own `codex` surface.
  A Claude-only workspace uploads exactly what it did before.
- `agnes mark-private` works for Codex too: run by Codex inside a session it
  marks that session, and `--session <id>` marks any session from a terminal.
  A private Codex session is never uploaded.
