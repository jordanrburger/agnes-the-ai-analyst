### Fixed

- A builder conversation now belongs to the draft it is building instead of to your chat history. Opening the agent builder on four drafts put four "Agent builder · Untitled" rows in the chat rail, and the only way back to one of those conversations was that row — reopening the draft itself started a fresh conversation beside it. Reopening a draft now continues where it stopped, and the rail lists conversations again.
- The conversation-corpus export and the chat-corpus facet extraction skip builder conversations. They run under the owner's own identity on purpose, so the existing system-identity exclusion never saw them, and configuring an agent was being extracted — and billed an LLM call — as a conversation about data.

### Internal

- `chat_sessions` gains `profile` and `profile_subject_id` (migration `0140`), the marker all of the above reads. Postgres-only under the A3 ratchet: on the frozen DuckDB app-state backend both read back as NULL and the behaviour is what it was — the rail lists builder conversations and reopening a draft opens a fresh one. `GET /api/chat/sessions` takes `profile` + `subject` to find one conversation (both halves or `400 invalid_query`); `list_sessions(include_profiled=True)` is for callers that enumerate sessions rather than show a history, such as cross-gateway ownership.
