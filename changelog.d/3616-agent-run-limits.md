### Added
- The per-person conversation limit is visible before it bites: `GET /api/me` carries `conversations: {running, limit}` and `agnes status` prints `Conversations: 2/5 running`. The agent API's `429 concurrency_cap` (`POST /api/v1/agents/{slug}/sessions`, `/responses`, `POST /api/v1/sessions/{id}/messages`) now carries `open`, `cap` and the `sessions` holding the slots like the web chat's did, and the CLI explains what frees a slot. A `RUN_ERROR` with code `rate_limited` carries `retry_after_seconds` on the agent session stream. The limits are documented for people and for scripts (#3616).

### Changed
- The `/admin/server-config` hint for `chat.concurrency_per_user` no longer says a slot frees when a conversation "goes idle"; a finished turn frees it.
