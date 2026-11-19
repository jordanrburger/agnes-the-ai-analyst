### Fixed
- **`agnes auth login --password` now stores a stack-surface token, like the
  browser sign-in.** It used to mint a full-surface personal access token, so
  an admin who signed in with a password could read other people's private
  artifacts from the CLI, which the browser sign-in's token cannot. An admin
  who needs the full surface in a workspace still runs `agnes init --as-admin`
  or imports a full-surface token with `agnes auth import-token`. A token stored
  before this change stays full-surface until it expires; signing in again does
  not revoke it, so run `agnes auth logout` first or revoke it under **Personal
  access tokens** in [API & CLI](/settings/api).
