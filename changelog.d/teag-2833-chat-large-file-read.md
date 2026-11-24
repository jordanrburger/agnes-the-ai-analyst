### Fixed
- **A chat no longer crashes when the agent reads a file over 1 MB.** Reading a large file,
  such as a PDF of a rendered slide deck, used to restart the chat's sandbox and lose the
  answer the user was waiting for. The chat runner now accepts messages from Claude Code up
  to 64 MiB. When a chat turn ends on an unhandled exception in the runner, the server log
  now says "runner reported an unhandled exception of type ..." with the exception class, or
  `other` for a class it does not know; no message text is logged. A runner that fails while
  starting up is not covered.
