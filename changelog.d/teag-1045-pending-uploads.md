### Fixed
- **`agnes status` and `agnes doctor` count only the sessions `agnes push` would upload.** They
  counted every transcript in the workspace's session folder, so the number never dropped after a
  push, and a warning built on it could not clear. The count now matches
  `agnes push --dry-run --json`'s `sessions_count`: it leaves out sessions already uploaded and
  unchanged, sessions with no conversation turn, private sessions and sessions the server refused
  for good, includes other clients' sessions (Codex) the same way push does, and is 0 while
  session content export is off. Both commands now show the skipped sessions by reason beside the
  count, and `--json` keeps `sessions_pending_upload` and adds `sessions_skipped`
  (`unchanged`, `empty`, `private`, `failed`).
