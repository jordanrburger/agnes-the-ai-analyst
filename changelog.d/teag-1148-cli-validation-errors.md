### Fixed
- **The CLI prints a request the server refuses as invalid as one readable
  line per field** (for example `title: Title must be plain text (...)`)
  instead of the raw validation body. Covers `agnes chat topic new` and
  `agnes chat topic rename` with a blank or control-character title, and
  every other command that renders server errors through the shared CLI
  renderer. `--json` keeps the same `{"error", "message"}` shape.
