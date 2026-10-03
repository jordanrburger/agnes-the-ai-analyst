# Client session store — design

Status: proposed. First of three specs:

1. **Client session store** (this document): where session content lives and
   how everything reads it.
2. OTLP ingest: an endpoint that receives telemetry from Claude Code and Codex
   and writes into this store.
3. Client setup: `agnes telemetry enable` and the guide for managed machines.

An LLM proxy as a third producer is a later phase and has no spec yet.

## Problem

Agnes keeps the content of coding-agent sessions (Claude Code, Codex) as JSONL
files under `${DATA_DIR}/user_sessions/`. Every reader parses those files
again, chat conversations are copied into the same directory so the file
readers can see them, and the files sit on one machine's disk.

Telemetry cannot be added to that design. A session arrives over OTLP in small
batches every few seconds, and appending to one stored object per session was
measured: rewriting a 21 MB session on every batch took 272 ms median, 4.3 s
worst case, and wrote 20.9 GB of write-ahead log. The content needs a store
that takes small appends cheaply, recognises a redelivered event, and can be
read by every existing consumer without each one learning a new format.

## What exists today

Checked on `main` at `994fb076d`.

| Thing | Where | Notes |
|---|---|---|
| Uploaded transcript | `${DATA_DIR}/user_sessions/<user id>/<file>.jsonl`, written by `POST /api/upload/sessions` | Claude Code files and Codex session files; a Codex file is converted to the Claude Code line shape on read (`services/session_pipeline/codex_rollout.py`) |
| Collector transcript | same root, directory named after the OS user | owner found by matching the directory name to an e-mail local part |
| Chat transcript | `chat_messages`, plus a copy at `user_sessions/<user id>/chat-<chat id>.jsonl` (`app/chat/session_export.py`) | the copy exists only so the file readers see chat; kept current by four callers and a watermark file |
| Processors | `services/session_pipeline/runner.py` scans the directories, hashes each file, and hands parsed lines to `usage`, `facets`, `verification` | ledger `session_processor_state` keyed by `(processor, session_file)` with the file hash |
| Derived rows | `usage_session_summary`, `usage_turns`, `usage_events`, `session_facets`, `session_annotations` | keyed by `session_file` (`<dir>/<file>.jsonl`), by the client's session id, or by `(source, thread_id)` |
| Viewer | `app/api/admin_sessions.py`: list from `usage_session_summary`, transcript, search and download from the file | admin only |
| Deletion | `src/session_purge.py`, one path for chat delete, account purge and `retention.session_transcripts_days` | merged 2026-10-02 |

Two defects from the earlier inventory are already fixed on `main`: a message's
tokens are counted once (not once per transcript line), and a message copied
into a forked session file is counted once per user.

What is still wrong:

- Content lives on a local disk. A second replica cannot read it.
- Chat content is stored twice.
- The owner of a session is worked out from a directory name by four read-side
  functions (`runner.resolve_user_identity`, `_username_from_user`,
  `_resolve_dir_candidates`, `session_upload_dirs`), and a fifth in the purge
  path (`_dir_names_owned_by`).
- One session is known by several keys, and nothing records that they are the
  same session.
- A session's cost is priced per model call where `usage_turns` rows exist and
  on its primary model otherwise.

## Decisions

Agreed in the design discussion, each backed by a measurement in the appendix.

1. **One row per event, in Postgres.** A prompt, an answer, a tool call, a tool
   result and a model call are each one row, final when written. Nothing is
   assembled later.
2. **Chat stays in `chat_messages`.** It is not copied into this store, and the
   file copy goes away.
3. **An uploaded file and telemetry write the same rows.** The key of an event
   is an identifier the client itself issued, so both paths meet on the same
   row and an uploaded file fills whatever telemetry lost.
4. **The owner and an admin may read a session's text.** An admin reading
   someone else's session is recorded in the audit log.
5. **The table is partitioned by the month a session started.** Retention
   drops a month.
6. **Tool outputs are not stored by content hash.** Duplicates are 4.5 % of
   tool-output bytes.
7. **The message shape (one message with parts, as KAI stores it) is produced
   when reading**, not stored.

## Design

### Tables

Postgres only, added by an Alembic revision. Neither table has a DuckDB
sibling.

`client_sessions`, one row per session of an external client:

| Column | Meaning |
|---|---|
| `id` | primary key, opaque |
| `client`, `client_session_id` | `claude_code` or `codex`, and the id the client gave the session; unique together |
| `part` | first day of the month the session was first seen; never changes |
| `owner_user_id`, `owner_source` | the account the session belongs to, and how that was established (`upload`, `collector`; spec 2 adds the telemetry sources) |
| `legacy_key` | the `<dir>/<file>.jsonl` string the older tables use; unique; set once |
| `first_event_at`, `last_event_at` | by the client's clock |
| `first_received_at`, `last_received_at` | by the server's clock |
| `revision` | increases on every write that changed a row |
| `events` | number of event rows |

Token totals are deliberately not on this row. `usage_session_summary` already
holds them, and a second total would be a second answer to the same question.

`client_session_events`, partitioned by range on `part`:

| Column | Meaning |
|---|---|
| `part`, `session_id`, `event_key` | primary key; `part` is copied from the session row |
| `occurred_at`, `rank`, `seq` | reading order (see *Order*) |
| `kind` | `prompt`, `response`, `thinking`, `tool_call`, `tool_result`, `usage`, `skill`, `error`, `note` |
| `model`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens` | set on `usage` rows |
| `tool_name`, `ref`, `is_error` | tool name; the id that links a result to its call and an answer to its model call |
| `attrs` | small structured facts a reader needs and no column holds (working directory, sub-agent type, command name) |
| `content` | the text, lz4-compressed |
| `source` | `file` or `telemetry` |
| `received_at` | server clock |

One index on `(session_id, occurred_at, rank, seq)`.

The partition key has to be something fixed for the whole session. Postgres
refuses a unique key that leaves out the partition column, and partitioning by
arrival time was measured to store a redelivered event twice. Copying the
session's `part` into every event keeps the key exact and cost nothing
measurable.

The writer creates a month's partition the first time a session starts in it,
under an advisory lock. There is no default partition. The repo has no
partitioned table and no lz4 column yet, so the first task of the plan is to
confirm both against the migration guards and the Postgres 16 images in use.

### Event keys

The key is what makes a second delivery a no-op and what lets two producers
meet. For Claude Code, measured on a real session captured both ways:

| Event | Key | In the transcript file | In telemetry |
|---|---|---|---|
| prompt, answer, thinking | `m:<uuid>` | the line's `uuid` | `message.uuid` |
| tool call | `t:<tool use id>` | the `tool_use` block's `id` | `tool_use_id` |
| tool result | `r:<tool use id>` | `tool_use_id` | `tool_use_id` |
| model call | `u:<request id>` | `requestId` | `request_id` |

When a session runs through an LLM proxy the client has no request id on
either path. The key is then `u:h:` plus a hash of the model and the four token
counts. This is the weakest key in the table: two calls in one session with
identical counts would collapse into one.

A Codex session file is first converted to the Claude Code line shape by the
existing converter, so it uses the same mapper. Which Codex identifiers match
between file and telemetry is spec 2's subject.

### Order

A file gives exact order: `occurred_at` is the line's timestamp and `seq` is
the line number. Telemetry does not, because Claude Code starts tools while the
model is still streaming; spec 2 defines how it sets `occurred_at` and `rank`
so that a tool result follows its call and an answer follows its model call.
The reader always sorts by `(occurred_at, rank, seq, event_key)`.

### Writer

One entry point, `append(session, events, source)`, one transaction:

1. Create the session row if missing and lock it.
2. Refuse the write if the session belongs to a different account than the
   caller writes for. A session with no owner yet takes the caller as owner.
3. Insert the events; an existing key is left alone. The one exception: a
   `file` row replaces a `telemetry` row with the same key, because the file
   carries the full text and telemetry truncates.
4. If any row was inserted or replaced, bump `revision` and the timestamps.

A whole file is one transaction, so a reader never sees half of it.

### Reader

One module answers for every kind of session. Callers no longer open files.

| Call | Returns |
|---|---|
| `events(session)` | the typed rows in order |
| `messages(session)` | one entry per message with its parts (text, tool call with its input and output, state), tokens on the assistant message |
| `legacy_turns(session)` | the Claude Code line shape the processors and the viewer consume today |

Backends, chosen by the kind of session and the instance:

- **Client session, Postgres instance:** the tables above. `messages` is a SQL
  view over the rows.
- **Chat session, any instance:** `chat_messages`, converted in memory by the
  code that today writes the export file.
- **Client session, DuckDB app-state instance:** the file on disk, as today.
  The store is Postgres only and the DuckDB app-state backend is frozen, so
  those instances keep working exactly as they do now and gain nothing.

`legacy_turns` exists so that `usage_lib`, the facets and verification
processors and the viewer's rendering (several thousand lines together) do not
have to be rewritten for this change. Rewriting them to read typed rows is possible
later and is not part of this spec.

### Producers

- **Upload.** `POST /api/upload/sessions` saves the file as it does today.
  Its background task then maps the file into the store before it runs the
  usage one-shot.
- **Files already on disk, and collector files.** A new first step in the
  pipeline, with its own ledger entry, maps every file the store has not seen
  or that changed. The first run is the backfill; it is capped per tick like
  every other processor.
- **Chat.** No producer; the reader reads `chat_messages`.

The owner is set here and nowhere else: the authenticated uploader for an
upload, and for a collector file the account its directory name resolves to,
resolved once when the file is mapped.

### Consumers

- **Pipeline.** On a Postgres instance the runner lists store sessions whose
  `revision` differs from the ledger, plus recently active chat sessions, and
  gives each processor `legacy_turns`. When a file is first mapped, each
  processor's existing ledger entry is carried over to the new fingerprint.
  Without that every session would be processed again, and the verification
  processor would pay for an LLM call per session.
- **Viewer.** The list is unchanged (it reads `usage_session_summary`). The
  transcript comes from the reader. Search looks through `content` in SQL for
  the same capped set of candidate sessions it reads files for today. Download serves the original file while it is still on
  disk and a JSONL rebuilt from the rows afterwards.
- **A user's own sessions** (`GET /api/me/stats/sessions`) list from the store
  by owner instead of scanning the user's directory.
- **A user's own download** (`GET /profile/sessions/{filename}` in
  `app/web/router.py`) serves the file from the user's directory. It gets the
  same fallback as the admin download, otherwise it answers 404 once the raw
  copy is gone.
- **Pipeline health check** (`app/api/health.py::_check_session_pipeline`)
  compares the newest transcript file's modification time with the last
  processor run. It moves to the store's `last_received_at`; left on files it
  would stop seeing chat and telemetry sessions and report a stuck pipeline as
  healthy.
- **Chat export.** `app/chat/session_export.py` stops writing files; its sweep,
  watermark and on-demand freshness check are removed. `sessions.include_chat`
  keeps its meaning.

### One row that knows every key

Older tables keep their keys; none is rewritten. The session row carries all of
them: `id` for new code, `client_session_id` (the `session_id` in the usage
tables and the `thread_id` in `session_facets`), and `legacy_key` (the
`session_file` in the usage tables, the ledger and the annotations). Routes
accept `id` and keep accepting the old `<user>/<file>` pair.

A chat session has no row here. Its key stays the chat id, and its legacy key
is the same computed string as today, so its derived rows stay valid.

### Cost

Every session in the store has one `usage` row per model call with its model,
so its cost is the sum of `src.llm_pricing.cost_usd` over those rows. The
primary-model basis remains only for old sessions whose content is gone.

### Reading rights

- The owner reads their own sessions; an admin reads all. A session without an
  owner is visible to admins only.
- New for owners: `GET /api/me/sessions/{id}/messages`, with a CLI command and
  an MCP tool. Admins get the same shape under the admin routes. On a DuckDB
  app-state instance the new route answers the typed 501.
- An admin reading a session they do not own writes the existing
  `session.transcript_view` audit entry.

### Retention and deletion

- `retention.session_transcripts_days` keeps its meaning (by last activity,
  `0` keeps everything). A month's partition is dropped when every session in
  it has expired. A month held back by a few long-running sessions has its
  expired sessions deleted by row once it is 31 days past the retention window.
- `src/session_purge.py` stays the one deletion path and gains the store: chat
  delete is unchanged, account purge and retention also remove the session rows
  and their events.
- The uploaded file becomes a raw copy. It is removed 30 days after its content
  is in the store, or at the transcript retention window if that is shorter.
  Thirty days is a constant, not a setting. It is there so a mapper fix can be
  replayed over recent uploads.

### Errors

- A file that cannot be parsed is left on disk, logged, and retried on the next
  tick like any failed processor run. The session's existing rows are
  untouched.
- A write refused for a foreign owner is logged with both account ids and
  counted; the file stays on disk.
- If the store is unreachable the upload still succeeds, since the file is
  saved first.

## Risks

What can break, by rollout step, and what holds it.

| Step | Risk | What holds it |
|---|---|---|
| 1 | The migration fails on a Postgres without lz4 or trips a migration guard on the partitioned table, and an instance cannot start after upgrade | first task of the plan proves both on the images in use; the migration falls back to the default compression |
| 2 | The database grows by roughly the size of the transcript directory, and the backup with it (a dump was 36 % of the table) | backfill is capped per tick; an instance whose backup window is already tight is sized before it is switched on |
| 2 | A file whose directory resolves to a different account than the session's owner is refused, so the session is missing from the store | the shadow step counts refusals before any reader switches |
| 3 | The mapper drops something a processor uses, and usage, cost or analysis results shift | the equivalence test, then the shadow comparison on the instance's own sessions |
| 3 | The ledger carry-over is wrong and the verification processor runs again over every session, paying for LLM calls and writing duplicate candidates | a test over a ledger with entries from the current release; the switch is refused when carry-over left sessions unmatched |
| 4 | Chat sessions vanish from the session list, or their cost changes, because the list was fed by the export file | the legacy key is the same computed string, so rows stay; a cost that changes because cache tokens are now read is called out in the changelog |
| 5 | A raw file is deleted after 30 days and the rows turn out to be incomplete; image bytes and lines the mapper drops are gone for good | step 5 ships only after steps 2 to 4 have run on real instances; the rule is the last thing to turn on |
| 5 | Something outside the application reads the directory (an operator's script, a backup job) | called out in the changelog as a breaking change for anything that reads `user_sessions/` directly |

Steps 1 and 2 change no reader. A DuckDB app-state instance is not touched by
any step except 4.

## Testing

- **Equivalence.** For a fixture set of real-shaped transcripts (Claude Code,
  a Codex session file, a chat conversation), each processor's output over the
  file and over the store is identical. This is the test that defines what the
  mapper must keep.
- **Idempotency.** The same file twice leaves `revision` unchanged. Events
  appended in reverse order and from eight connections at once give the same
  rows.
- **Round trip.** Rows to `legacy_turns` and back through the mapper give the
  same rows.
- **Source precedence.** A telemetry row is replaced by a file row with the
  same key and not the other way round.
- **Ownership.** A second account cannot write into or read a session; an
  ownerless session takes its first writer.
- **Retention and purge.** Partition drop, the straggler rule, account purge
  and the 30-day raw rule each leave exactly the expected rows and files.
- **DuckDB instance.** Upload, pipeline and viewer behave as before.

## Rollout

Each step is its own pull request and leaves the instance working.

1. Tables, writer, mapper, reader. Nothing uses them yet.
2. The pipeline's mapping step and the upload hook. Both stores are filled;
   every reader still uses files. A shadow check logs any session where a
   processor's output differs between the two.
3. Processors and the viewer read through the reader.
4. Chat is read from `chat_messages`; the export files and their machinery are
   removed.
5. Purge and retention cover the store; raw files follow the 30-day rule.
6. The owner-facing read route, CLI command and MCP tool.

## Not in this spec

- OTLP ingest, the identity mapping for shared tokens, raw telemetry batches
  (spec 2).
- Client configuration (spec 3).
- Redacting secrets from content. Content is stored as received, which is what
  happens to uploaded transcripts today. It needs its own decision: what to
  detect, and what a false positive does to a transcript.
- Rewriting the processors to read typed rows; turning the `usage_*` tables
  into projections of the store.
- The second copy of a chat transcript the embedded engine keeps in its own
  database.

## Related work

Pull request #3273 rebuilds corporate memory on session analysis and removes
the verification processor. It edits `facets.py`, `record.py` and `extract.py`.
This spec changes only how lines reach those modules, so the two should not
collide beyond the processor's call signature; whichever lands second adapts.

## Appendix: measurements

Postgres 16, real transcripts and real captured telemetry, 2026-10-02 and
2026-10-03.

| Question | Result |
|---|---|
| One stored object per session, rewritten on each batch | 21 MB session: 272 ms median, 4.3 s max, 20.9 GB of log |
| One row per event, append | 0.5 ms median per batch on one connection |
| Reading one session as messages through the view | 3 ms typical, 68 ms for the largest (13,923 rows) |
| Statistics over 1.18 M rows | 71 to 95 ms from the rows; 2.2 s through the message view |
| Dropping a month | 57 ms, space freed at once; deleting the same rows 22 s, 520 MB of log, space not returned |
| Partition by arrival time | a redelivered event is stored twice |
| Partition by session start month | no measurable cost |
| Duplicate tool outputs | 4.5 % of tool-output bytes, 0.6 % of all content |
| Same session as file and as telemetry | message, model-call and tool-call identifiers are equal |
| Model-call identifiers through an LLM proxy | absent on both client paths |
| Backup | 1.63 GB table gives a 0.59 GB dump in 31 s; restore 29 s |
| Volume | 0.9 GB of transcript files per 30 days for one very heavy user |
