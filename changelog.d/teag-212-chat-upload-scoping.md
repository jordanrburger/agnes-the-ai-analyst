### Fixed
- **BREAKING**: a chat upload is no longer delivered into every one of your
  conversations. Previously every user had one shared uploads pool, and any
  file attached in one chat was pulled into the sandbox of every other
  chat — including one already running — auto-summarized and offered as a
  source there. A file now stays scoped to the conversation it was uploaded
  into; reuse it in another chat with the new "attach an existing upload"
  action (`POST /api/chat/uploads/{upload_id}/attach`, and the file picker in
  the upload dialogs). `GET /api/chat/uploads` lists your own uploads across
  every one of your chats as candidates for that action.

### Internal
- `POST /api/chat/uploads` now requires a `chat_id` field, recorded in a new
  Postgres-only `chat_uploads` table that scopes delivery; a one-time
  migration script (`scripts/backfill_chat_upload_visibility.py`)
  reconstructs visibility for uploads that predate this table from the
  attachment lines already retained in chat history.
