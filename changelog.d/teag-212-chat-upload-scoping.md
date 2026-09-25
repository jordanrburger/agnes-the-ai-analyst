### Fixed
- **BREAKING**: a chat upload is no longer delivered into every one of your
  conversations. Previously every user had one shared uploads pool, and any
  file attached in one chat was pulled into the sandbox of every other
  chat — including one already running — auto-summarized and offered as a
  source there. A file now stays scoped to the conversation it was uploaded
  into; reuse it in another chat with the new "attach an existing upload"
  action (`POST /api/chat/uploads/{upload_id}/attach`, and the file picker in
  the upload dialogs). `GET /api/chat/uploads` lists your own uploads across
  every one of your chats as candidates for that action. Attaching a reused
  file too large for a live sandbox to take right now warns the same way an
  oversized fresh upload already does.

### Internal
- `POST /api/chat/uploads` now requires a `chat_id` field, recorded in a new
  Postgres-only `chat_uploads` table that scopes delivery; a one-time
  migration script (`scripts/backfill_chat_upload_visibility.py`)
  reconstructs visibility for uploads that predate this table from the
  attachment lines already retained in chat history.
- On the `chat.provider: docker` sandbox: a chat's session directory now
  bind-mounts a per-chat-filtered `uploads/` view (hard links, re-synced on
  spawn/resume/reconnect) instead of symlinking the whole shared uploads
  pool. A Docker chat sandbox container ALREADY RUNNING when this deploys
  keeps whatever mounts it started with — bind mounts are fixed at container
  create time — so it keeps the old, unfiltered view until it is next
  respawned (a reconnect, an idle-TTL recycle, or a manual restart);
  restarting existing chat sandbox containers after this deploy closes that
  gap immediately rather than waiting for it to happen on its own.
- The docker provider now always mounts a per-chat-filtered `uploads/`
  overlay, even when the session's own filtered directory was never
  prepared, instead of falling through to the whole, unfiltered workspace
  mount underneath it in that case.
