### Fixed
- **`agnes pull` outside a workspace now says so in plain words.** It prints
  `Error: not in an Agnes workspace. Run agnes init first, …` instead of
  `Error: partial_state (HTTP 0)`. `agnes global enable` without Claude Code
  on PATH likewise names the missing `claude` CLI, and CLI errors that did not
  come from the server no longer end in `(HTTP 0)`.
