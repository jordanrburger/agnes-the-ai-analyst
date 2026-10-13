### Added
- **One bad ticket no longer blocks every ticket synced with it.** The
  support-tracker receiver (`POST /api/support/changes`) takes an opt-in
  envelope flag, `"per_change_results": true`: the valid changes in the batch
  are applied as before and each invalid one is skipped and listed in
  `rejected_changes` with its position, issue id and key, an error code
  (`comment_body_too_long`, `id_too_long`, `name_too_long`,
  `too_many_attachments`, `invalid_status`, `invalid_timestamp`, ...) and a
  message. A sender that does not set the flag gets exactly the previous
  behaviour, a `400` for the whole batch, so the receiver and the sender can
  be upgraded in either order. See `docs/api-reference.md` under
  `/api/support/changes`.
