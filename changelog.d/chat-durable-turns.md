### Added
- **A chat answer lost to a restart now ends as interrupted instead of spinning or running hidden (new switch `chat_durable_turns`, off by default).** With it on, each web chat message is recorded with the server that runs it, so only one server runs a conversation at a time. An answer cut off by a deploy or a lost server keeps the part that was already written, the old sandbox is verified stopped before the conversation takes new input, and the question is never sent again by itself. While that finishes, clients get `503 chat_turn_quiescing` and the page retries for up to two minutes, saying "Finishing the interrupted answer…". `GET /api/chat/sessions/{chat_id}/status` gains `turn_ids` and a `turns` list so a page can see how a turn it showed ended. Postgres only; the instance keeps today's behaviour on DuckDB.

### Changed
- **With `chat_durable_turns` on, a deploy ends a running answer instead of pausing it.** The sandbox's process memory and any call in flight are lost, files already saved are kept, and nothing is replayed. Conversations with no unfinished answer are paused as before.

### Internal
- Migration `0244_chat_durable_turns` (Postgres only) adds `chat_owner` and `chat_turns`. The kai-agent provider declares `isolates_turns_on_new_handle`.
- Two settings for durable chat turns, `chat.durable_turn_lease_seconds` (default 120) and `chat.durable_turn_retention_days` (default 30), are editable in server config and read on every call. Finished turn records older than the retention are deleted by an hourly sweep.
