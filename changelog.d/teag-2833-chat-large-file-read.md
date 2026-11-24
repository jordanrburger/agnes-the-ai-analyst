### Fixed
- **A chat on the Claude Code engine no longer crashes when the agent reads a large file.**
  Reading a file such as a PDF of a rendered slide deck put a message over 1 MiB on the
  runner's link to Claude Code, which restarted the chat's sandbox and lost the answer the
  user was waiting for. The runner now accepts messages up to 64 MiB, enough for the largest
  file Claude Code itself will read (20 MB for a PDF). A chat whose sandbox was paused before
  the upgrade keeps its old runner until that runner is replaced. When a chat turn ends on an
  unhandled exception in the runner, the server log now says "runner reported an unhandled
  exception of type ..." with the exception class, or `other` for a class it does not know; no
  message text is logged. A runner that fails while starting up is not covered.
