### Fixed
- **`agnes auth login --password` now stores a stack-surface token, like the
  browser sign-in.** It used to mint a full-surface personal access token, so
  an admin who signed in with a password could read other people's private
  artifacts from the CLI, which the browser sign-in's token cannot. An admin
  who needs the full surface in a workspace still runs `agnes init --as-admin`
  or imports a full-surface token with `agnes auth import-token`. Tokens stored
  before this change keep their surface until they expire or you sign in again.
