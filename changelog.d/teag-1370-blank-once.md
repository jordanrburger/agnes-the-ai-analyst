### Fixed
- **`agnes chat <slug> --once ""` no longer leaves an empty conversation behind.** A blank
  `--once` message is now refused with exit code 2 before the CLI opens a session, matching
  the server's own refusal of blank messages.
