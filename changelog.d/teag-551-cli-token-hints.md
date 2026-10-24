### Fixed
- **CLI hints no longer tell you to put a token on the command line.** With no
  stored token, `agnes pull`, `agnes push` and `agnes refresh-marketplace` now
  point to `agnes auth import-token`, which asks for the token without echoing
  it. `agnes status`, the no-server hints and the workspace guide point to
  `agnes init --token-file <path>`. The `agnes auth import-token` help no longer
  shows `--token "$AGNES_PAT"` as an example. A token passed on the command line
  ends up in shell history and in the process list.
