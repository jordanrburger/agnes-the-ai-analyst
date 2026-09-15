### Added
- **`agnes chat sessions` manages conversations from the terminal.** `agnes
  chat sessions` lists your conversations (pinned first, then by last
  message), with `--archived`/`--all` filters and `--limit`/`--cursor`
  paging; `pin`/`unpin`/`rename`/`archive`/`unarchive`/`delete
  [--permanent]` act on one, `files [download]` reaches the Files drawer,
  and `agnes chat transcript <id>` prints the whole thread in the web's
  Copy transcript markdown layout. `GET /api/chat/sessions` rows now also
  carry `agent_label` next to `agent_id`.

### Changed
- `GET /api/chat/sessions` and `GET /api/chat/sessions/{id}/messages` accept
  optional paging (`limit`/`cursor`, plus `archived`/`all` on the sessions
  route) and return `{"sessions"|"messages": [...], "next_cursor": ...}`
  when any of those is passed — the historical bare-array response is
  unchanged for every existing caller that passes none of them.
