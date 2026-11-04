### Fixed
- `agnes admin remove-user` accepts an email as well as a user id.
- `agnes artifact space curate` reports an unreadable or non-JSON `--file` instead of an internal CLI error.
- `agnes auth token create` after sign-out tells you to sign in again instead of printing the raw server error.
- `agnes auth import-token --server` no longer leaves a half-written profile behind when the token is refused.
- `agnes artifact` commands print the "no artifact you can read" hint only when the artifact itself is missing, not for a missing version.
- `agnes stack collections list` says no collections are shared with you instead of claiming none exist.
- `agnes store edit-md` prints the held-for-review note whenever the edit is in automated review.
