### Fixed
- **The CLI no longer sends one instance's saved sign-in to another instance.**
  Pointing the CLI at a different server than the one a token was issued
  for, through `AGNES_SERVER` or `agnes config set-server`, used to send the
  saved token to that server, and `agnes init --server-url` did the same
  with its saved-token fallback. The token now records its server in
  `token.json`. The CLI withholds it anywhere else, warns once, and uses
  `AGNES_TOKEN` if set; otherwise it acts signed out. A new sign-in moves
  the saved server along with the token. Setting `AGNES_SERVER` and
  `AGNES_TOKEN` together (headless / CI) is unchanged. To work with several
  instances, give each its own `AGNES_CONFIG_DIR`; see
  `docs/cli-multiple-instances.md`.
