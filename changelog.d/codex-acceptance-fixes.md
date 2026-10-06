### Fixed

- `agnes status` now says `Signed in : no (run: agnes auth login)` when the server rejects the stored token, and `agnes status --json` carries `signed_in`. An unreachable server is not reported as signed out.
- `agnes update` keeps a backup (`AGENTS.md.bak.<timestamp>`) before it refreshes an Agnes-generated `AGENTS.md` in a Codex workspace, as it already does for `CLAUDE.md`, so a personal edit is no longer lost.
- Codex sessions upload from the workspace they ran in. The Codex SessionEnd hook now passes the session's folder to `agnes push` (new `--workspace` option), so sessions keep uploading from a first workspace after a second one is set up, and from a workspace that was moved.
