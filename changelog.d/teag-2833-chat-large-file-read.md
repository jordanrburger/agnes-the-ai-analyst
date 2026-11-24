### Fixed
- **A chat no longer crashes when the agent reads a file over 1 MB.** Reading a large file,
  such as a PDF of a rendered slide deck, used to restart the chat's sandbox and lose the
  answer the user was waiting for. The chat runner now accepts messages from Claude Code up
  to 64 MiB, and the server log names the type of an exception that ends a runner.
