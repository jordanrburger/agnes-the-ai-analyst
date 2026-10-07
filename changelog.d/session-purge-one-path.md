### Added
- **Session transcripts can now expire.** `retention.session_transcripts_days`
  (editable in `/admin/server-config`, default `0` = keep forever) makes the
  daily `retention-prune` sweep delete transcript files in the session store —
  uploaded Claude Code sessions and the exported copies of chat conversations —
  once their last activity is older than the window, together with the usage,
  review and analysis rows derived from each file. The chat conversation itself
  stays in its owner's history, and a chat past the window is no longer
  exported again; the transcript viewer answers `chat_transcript_expired` for
  it. See `docs/observability.md` → *What deleting a chat, purging an account
  and transcript retention remove*.

### Fixed
- **Permanently deleting a chat now removes its transcript.** The delete used
  to write a full copy of the conversation into the session store on its way
  out and leave it there, readable at `/admin/sessions`. The transcript, its
  sidecar, and the usage, review and analysis rows derived from the
  conversation are now deleted with it; token and cost totals stay, with the
  conversation and the people removed from them.
- **Purging an account (`DELETE /api/users/{id}?hard=true`) now removes the
  account's session store.** The uploaded Claude Code transcripts and exported
  chat transcripts under the account's directory used to survive the purge, as
  did the usage, analysis and agent-run rows carrying the account's id. They
  are now deleted; the spend ledgers keep their totals without the person. The
  audit record of both operations lists what was removed and names any store
  that could not be purged.
- The `activity` MCP tool description no longer says there is no admin viewer
  for chat transcripts; it names the one that exists (`/admin/sessions`, while
  `sessions.include_chat` is on).
