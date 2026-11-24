### Added
- **`agnes auth elevate` gives an admin their full admin access from the CLI for
  one hour.** The token `agnes auth login` stores reads like an analyst, so
  admin-only actions such as exporting someone else's artifact were refused with
  403 and the only fix was creating a token by hand in API & CLI. The command adds
  a short-lived full-access token (`--minutes`, 5 to 1440), the CLI uses it until
  it expires and then goes back to the normal sign-in; `--drop` ends it early and
  `agnes auth status` shows until when. The server checks admin membership and
  audits each elevation; a chat or agent sandbox and a Claude connector cannot
  elevate. The 403 messages now name the command. See
  [CLI and Claude Code](/documentation/cli-and-claude-code).
