### Fixed
- **`agnes auth sharepoint-refresh --json` and `agnes auth refresh-groups --json`
  print a refusal as one `{error, message}` object with the server's sentence.**
  `sharepoint-refresh` used to nest the server's raw JSON inside its message, and
  `refresh-groups` wrote plain text to stderr, so scripts reading `--json` broke
  on a refusal.
