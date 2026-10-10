# Session store consolidation — design

Status: proposed, later. Third of three specs; it depends on
[Session telemetry ingest](2026-10-03-session-telemetry-ingest-design.md),
which creates the store (`client_sessions`, `client_session_events`), its
writer, its reader and the mapping from a transcript file to rows. Nothing
here is needed for the ingest to ship.

## Problem

After the ingest ships, sessions live in two places. A session with telemetry
is in the Postgres store. Every other coding-agent session is still a JSONL
file under `${DATA_DIR}/user_sessions/`, parsed again by each reader, and a
chat conversation is copied into that directory so the file readers see it.

What that leaves wrong, checked on `main` at `994fb076d`:

- File content lives on one machine's disk. A second replica cannot read it.
- Chat content is stored twice (`chat_messages` and
  `user_sessions/<user id>/chat-<chat id>.jsonl`, kept current by four callers
  and a watermark file in `app/chat/session_export.py`).
- The owner of a file is worked out from a directory name by four read-side
  functions (`runner.resolve_user_identity`, `_username_from_user`,
  `_resolve_dir_candidates`, `session_upload_dirs`), and a fifth in the purge
  path (`_dir_names_owned_by`).
- A session's cost is priced per model call where `usage_turns` rows exist and
  on its primary model otherwise.

## Decisions

1. Chat stays in `chat_messages`. It is not copied into the store, and the file
   copy goes away.
2. Every uploaded file is written into the store, not only those of sessions
   that have telemetry.
3. Readers get sessions from one reader module and stop opening files.
4. The owner and an admin may read a session's text; the owner gets a route
   for it.

## Design

### Reader

One module answers for every kind of session:

| Call | Returns |
|---|---|
| `events(session)` | the typed rows in order |
| `messages(session)` | one entry per message with its parts (text, tool call with input and output), tokens on the assistant message |
| `legacy_turns(session)` | the transcript-line shape the processors and the viewer consume today |

Backends:

- **Coding-agent session, Postgres instance:** the store. `messages` is a SQL
  view over the rows (3 ms for a typical session, 68 ms for the largest
  measured).
- **Chat session, any instance:** `chat_messages`, converted in memory by the
  code that today writes the export file.
- **Coding-agent session, DuckDB app-state instance:** the file on disk, as
  today. The store is Postgres only and the DuckDB app-state backend is
  frozen, so those instances keep working as they do now.

`legacy_turns` exists so that `usage_lib`, the facets and verification
processors and the viewer's rendering do not have to be rewritten. Rewriting
them to read typed rows is possible later and is not part of this spec.

### Producers

- **Upload.** `POST /api/upload/sessions` saves the file as today; its
  background task writes the file into the store before the usage one-shot.
- **Files already on disk, and collector files.** A first step in the pipeline,
  with its own ledger entry, writes every file the store has not seen or that
  changed. Its first run is the backfill, capped per tick like any processor.

The owner is set when the file is written into the store: the authenticated
uploader, or for a collector file the account its directory name resolves to.
Readers use the column from then on.

### Consumers

- **Pipeline.** The runner lists store sessions whose `revision` differs from
  the ledger, plus recently active chat sessions, and gives each processor
  `legacy_turns`. When a file is first written into the store, each processor's
  existing ledger entry is carried over to the new fingerprint. Without that,
  every session would be processed again and the verification processor would
  pay for an LLM call per session.
- **Viewer.** Transcript, search and download come from the reader for every
  session, not only those without a file.
- **A user's own download** (`GET /profile/sessions/{filename}`) gets the same
  fallback as the admin download; otherwise it answers 404 once the raw copy is
  gone.
- **Pipeline health check** (`app/api/health.py::_check_session_pipeline`)
  moves from the newest file's modification time to the store's
  `last_received_at`; left on files it would report a stuck pipeline as healthy.
- **Chat export.** `app/chat/session_export.py` stops writing files; its sweep,
  watermark and on-demand freshness check are removed. `sessions.include_chat`
  keeps its meaning.
- **Owner read route.** `GET /api/me/sessions/{id}/messages`, with a CLI
  command and an MCP tool; the typed 501 on a DuckDB app-state instance.

### Cost

Every session in the store has one `usage` row per model call with its model,
so its cost is the sum of `src.llm_pricing.cost_usd` over those rows. The
primary-model basis remains only for old sessions whose content is gone.

### Raw files

The uploaded file becomes a raw copy. It is removed 30 days after its content
is in the store, or at the transcript retention window if that is shorter.
Thirty days is a constant, not a setting; it is there so a mapping fix can be
replayed over recent uploads.

## Risks

| Step | Risk | What holds it |
|---|---|---|
| 1 | The database grows by roughly the size of the transcript directory, and the backup with it (a dump was 36 % of the table) | backfill capped per tick; an instance whose backup window is already tight is sized first |
| 1 | A file whose directory resolves to a different account than the session's owner is refused, so the session is missing from the store | the shadow step counts refusals before any reader switches |
| 2 | The mapping drops something a processor uses, and usage, cost or analysis results shift | the equivalence test, then the shadow comparison on the instance's own sessions |
| 2 | The ledger carry-over is wrong and the verification processor runs again over every session | a test over a ledger with entries from the current release; the switch is refused when carry-over left sessions unmatched |
| 3 | Chat sessions vanish from the list, or their cost changes because cache tokens are now read | the key is the same computed string, so rows stay; the cost change is called out in the changelog |
| 4 | A raw file is deleted after 30 days and the rows turn out to be incomplete; image bytes and lines the mapping drops are gone for good | step 4 ships only after steps 1 to 3 have run on real instances |
| 4 | Something outside the application reads the directory | called out in the changelog as a breaking change for anything that reads `user_sessions/` directly |

## Testing

- **Equivalence.** For fixture transcripts (Claude Code, a Codex session file,
  a chat conversation), each processor's output over the file and over the
  store is identical.
- **Round trip.** Rows to `legacy_turns` and back through the mapping give the
  same rows.
- **Ledger carry-over.** No processor re-runs because the fingerprint format
  changed.
- **Raw files.** The 30-day rule and the retention window leave exactly the
  expected files.
- **DuckDB instance.** Upload, pipeline and viewer behave as before.

## Rollout

Each step is its own pull request and leaves the instance working.

1. Every upload and every file on disk is written into the store. Readers
   still use files. A shadow check logs any session where a processor's output
   differs between the two.
2. Processors, the viewer, the health check and the downloads read through the
   reader.
3. Chat is read from `chat_messages`; the export files and their machinery are
   removed.
4. Raw files follow the 30-day rule.
5. The owner read route, CLI command and MCP tool.

## Not in this spec

- Rewriting the processors to read typed rows; turning the `usage_*` tables
  into projections of the store.
- The second copy of a chat transcript the embedded engine keeps in its own
  database.
- Redacting secrets from content.

## Related work

Pull request #3273 rebuilds corporate memory on session analysis and removes
the verification processor. It edits `facets.py`, `record.py` and `extract.py`.
This spec changes only how lines reach those modules; whichever lands second
adapts the processor's call signature.
