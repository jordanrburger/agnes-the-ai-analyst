### Added
- `agnes chat <slug> --jsonl`: a machine-readable, long-lived session mode for
  desktop and editor clients — JSON commands on stdin (`send`, `cancel`,
  `upload`, `history`, `delete`, `exit`), AG-UI events and `TURN_END`
  completion records on stdout, one per line. Fails closed
  (`session_uncertain`) when the server cannot confirm a run stopped. See
  `docs/cli-chat-jsonl.md`. Closes #1345.
- `agnes chat --session <id>`: resume an existing agent session (REPL or
  `--jsonl`); a resumed session is never deleted on exit.
- `agnes chat sessions [--limit N] [--json]`: list your conversations, the
  same rows as the web history rail.
- `agnes chat --session <id>` prints the last 20 persisted messages before the prompt, so a resumed conversation (even one continued on the web) opens with its context visible.

### Fixed
- `agnes chat --jsonl`: a signal sent the moment the client reads `HELLO` —
  the documented way to abort a slow startup — could race the signal-handler
  install and kill the process with the raw signal instead of emitting
  `CLI_EXIT`. Handlers are now armed before `HELLO` is written, so reading
  `HELLO` is proof they are in place.
