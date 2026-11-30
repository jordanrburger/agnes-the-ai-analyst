### Fixed
- **A revoked or expired token gets the same answer from every CLI command.** `agnes notifications`
  (every subcommand), `agnes catalog`, `agnes auth token create` and the other commands that printed the
  server's raw reason (`Failed: Token revoked`) now print the same message as `agnes whoami`, such as
  `Your token was revoked. Run: agnes auth login`, exit 1, and with `--json` print
  `{"error": "credential_expired", "message": ...}`. `agnes catalog` used to exit 5 with no JSON in this case.
