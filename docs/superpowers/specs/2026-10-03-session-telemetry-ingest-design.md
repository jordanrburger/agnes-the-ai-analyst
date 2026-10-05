# Session telemetry ingest — design

Status: proposed. First of three specs:

1. **Session telemetry ingest** (this document): an OTLP endpoint that receives
   Claude Code and Codex sessions, stores their content, and shows them in the
   existing session overviews.
2. Client setup: `agnes telemetry enable` and the guide for managed machines.
3. [Session store consolidation](2026-10-03-session-store-consolidation-design.md):
   moving the older file-based readers onto the same store. Later, and not
   needed for this one.

An LLM proxy as a further producer is a later phase and has no spec yet.

## Problem

Agnes learns about a coding-agent session only when its transcript file is
uploaded: `agnes push` at session end, from a workspace that ran `agnes init`.
A machine without that setup sends nothing, a running session is invisible
until it ends, and the uploaded file leaves out every model call a subagent
made. On one heavy user's machine those calls are 60 % of all model calls and
about half of all tokens.

Claude Code and Codex can both export a session over OpenTelemetry while it
runs, including prompts, answers, tool calls and token counts, and both are
configured by environment variables or a settings file that an administrator
can distribute. Agnes needs an endpoint that receives this.

## Goals

- Receive sessions over OTLP from Claude Code and Codex, attribute each to an
  Agnes account, and keep the content.
- Show them in today's session overviews, with their source visible.
- Ship as an addition. A session that has no telemetry is processed exactly as
  it is today, by the same code, with the same numbers.

## Decisions

Made in the design discussion on 2026-10-02 and 2026-10-03.

1. The endpoint has no feature switch. It stores nothing until a token exists.
2. Both a personal token and a shared token are accepted. A session sent with a
   shared token carries a claimed identity and is marked as such.
3. Content is stored as one row per event in Postgres.
4. The endpoint runs inside the application process. Running it as its own
   container is possible later with the same code.
5. Telemetry sessions appear in the existing overviews, not in a separate one,
   and their source is shown and filterable.
6. Subagent model calls are counted and shown separately.
7. The owner and an admin may read a session's text.

## What the clients send

Measured with Claude Code 2.1.280 and Codex 0.160.

| | Claude Code | Codex |
|---|---|---|
| Prompt text | log `user_prompt` | log `codex.user_prompt` |
| Answer text | log `assistant_response` | log `codex.agent_response` (final answer, capped at 64 kB) |
| Model call with tokens | log `api_request` | log `codex.sse_event` of kind `response.completed` |
| Tool call and input | span `claude_code.tool`, log `tool_result` | log `codex.tool_result` |
| Tool output | span event `tool.output` | log `codex.tool_result` |
| Rejected tool call | span only (`blocked_on_user`, decision `reject`) | not measured |
| Subagent model calls | `api_request` with `query_source` `agent:…` | not measured |
| Session id | `session.id` | `conversation.id` |
| Identity | `user.id` (install id); e-mail and account id only with a claude.ai login | `user.email`, `user.account_id` |

Claude Code needs both logs and traces: a rejected tool call and every tool
output exist only in traces. The required client variables are listed in the
appendix; spec 2 writes them for the user.

Neither client keeps data through an outage. Claude Code retries a batch for
about 8 seconds and then drops it; Codex does not retry. Neither is slowed down
by a dead endpoint.

## Design

### Endpoint

`POST /api/otlp/v1/logs`, `/api/otlp/v1/traces` and `/api/otlp/v1/metrics`,
OTLP over HTTP with a protobuf body, gzip accepted. Metrics are answered `200`
and discarded. A batch whose `service.name` is neither client is answered
`200` and discarded.

The routes are mounted in the API role. They are synchronous: the response is
sent after the rows are committed.

### Tokens

Any valid personal access token or service-account token authenticates a
request. A new token scope, `telemetry`, is added for this purpose:

- it is accepted on these routes only; the resolver refuses it everywhere else,
  the same fail-closed pattern as the `data-app-*` scopes, with the admitted
  route set pinned by a test;
- it is the only scope that may be minted without an expiry.

A person mints one for themselves through the existing token routes. An admin
mints a shared one for a service account through the existing service-account
routes.

### Whose session it is

Resolved when a session is first seen, in this order:

| Order | Evidence | `owner_source` | Shown as |
|---|---|---|---|
| 1 | the token belongs to a person | `token` | verified |
| 2 | shared token, resource attribute `agnes.user` equals an account's e-mail | `management` | claimed |
| 3 | shared token, the client's own `user.email` equals an account's e-mail | `client` | claimed |
| 4 | an admin assigned this client identity to an account | `admin` | assigned |
| 5 | none | none | unassigned |

A claim is not proof: with the shared token and one environment variable, a
session was attributed to another account in a test. That is why it is shown.

Every identity a shared token presents is recorded once in `client_identities`
under its strongest identifier (account id, then e-mail, then install id). An
admin assigns an identity to an account; the assignment applies to that
identity's existing sessions and to every later one until it is removed.

A verified owner is never replaced. A claimed or assigned owner is replaced
when the same session later arrives with a person's token or as that person's
uploaded file.

### Tables

Postgres only, added by an Alembic revision, no DuckDB sibling.

`client_sessions`, one row per session:

| Column | Meaning |
|---|---|
| `id` | primary key, opaque |
| `client`, `client_session_id` | `claude_code` or `codex`, and the client's session id; unique together |
| `part` | first day of the month the session was first seen; never changes |
| `owner_user_id`, `owner_source`, `identity_id` | see above |
| `legacy_key` | the `<dir>/<file>.jsonl` string the usage tables are keyed by; unique; set once |
| `has_telemetry`, `has_file` | which producers have written |
| `first_event_at`, `last_event_at` | client clock |
| `first_received_at`, `last_received_at` | server clock |
| `revision`, `events` | bumped on every write that changed a row; row count |

`client_session_events`, partitioned by range on `part`:

| Column | Meaning |
|---|---|
| `part`, `session_id`, `event_key` | primary key; `part` copied from the session |
| `occurred_at`, `rank`, `seq` | reading order |
| `kind` | `prompt`, `response`, `thinking`, `tool_call`, `tool_result`, `usage`, `error`, `note` |
| `model`, four token counts | on `usage` rows |
| `agent` | subagent name on rows a subagent produced; null for the main thread |
| `tool_name`, `ref`, `is_error` | `ref` links a result to its call and an answer to its model call |
| `attrs` | small facts no column holds (command name, working directory) |
| `content` | the text |
| `source`, `received_at` | `telemetry` or `file`; server clock |

`client_identities`: `id`, `kind`, `value`, `user_id`, `assigned_by`,
`assigned_at`, first and last seen.

`telemetry_batches`: the raw request body, signal, token id and owner,
partitioned by day and dropped after 7 days. It exists so a mapping fix can be
replayed over recent data.

The event table is partitioned by the session's start month because the key
must be exact: Postgres refuses a unique key without the partition column, and
partitioning by arrival time stored a redelivered event twice. The writer
creates a month's partition when the first session starts in it. `content`
uses the server's default compression; lz4 is an operator setting, not a
requirement. The repo has no partitioned table yet, so the first task of the
plan proves this against the migration guards.

### Event keys

The key makes a second delivery a no-op, and lets the uploaded file of the
same session land on the same rows. For Claude Code, measured on sessions
captured both ways:

| Event | Key | In telemetry | In the transcript file |
|---|---|---|---|
| prompt | `p:<prompt id>` | `prompt.id` | `promptId` |
| answer | `m:<uuid>` | `message.uuid` | the line's `uuid` |
| model call | `u:<request id>` | `request_id` | `requestId` |
| tool call | `t:<tool use id>` | `tool_use_id` | the block's `id` |
| tool result | `r:<tool use id>` | `tool_use_id` | `tool_use_id` |

Through an LLM proxy the client has no request id on either path; the key is
then a hash of the model and the four token counts. This is the weakest key.

For Codex only some identifiers match between telemetry and the session file
(answer and model-level tool call do, the prompt does not, the model call has
none but the same counts). So a Codex session file replaces that session's
telemetry rows instead of merging with them.

### Order

Rows are read by `(occurred_at, rank, seq, event_key)`. Claude Code starts
tools while the model is still streaming, so arrival time is not the order. A
model call is placed at its start (its end minus its duration), a tool call at
its start, and a tool result and an answer are moved to their call by `ref`
when they are written. A file gives exact order through line numbers.

### Writing a request

One transaction per request:

1. Store the raw body in `telemetry_batches`.
2. For each session in the batch: create the session row if missing, resolve
   its owner, lock the row.
3. Insert the events; an existing key is left alone, except that a `file` row
   replaces a `telemetry` row of the same key (the file has the full text).
4. If any row changed, bump `revision`.

The transaction sets `synchronous_commit = off`. On a disk that really flushes
on commit this was the difference between 288 and 2,780 requests per second;
the cost is that a database crash may lose the last fraction of a second of
acknowledged events, which the uploaded file later restores.

After commit the request enqueues the projection job for each changed session.

### One session, one row

A session must never be counted twice. Three cases:

1. **Telemetry only.** Projected from the store.
2. **Telemetry first, file later.** When the usage processor meets an uploaded
   file whose session the store already has, it writes the file into the store
   and does nothing else for that session. The file fills what an outage lost
   and replaces truncated text; telemetry keeps the subagent calls the file
   lacks.
3. **File first, telemetry later.** When the first batch arrives for a session
   that already has a summary row from a file, the store session adopts that
   row's key and the file is written into the store. From then on it is case 2.
   The file is on disk whenever its summary row exists, because retention
   removes both together. If it is missing anyway, the existing row is left
   alone, the session is projected under its own key, and the ingest status
   reports the pair.

A session with no telemetry never enters the store and is untouched.

### Projection into today's overviews

A worker job per session, queued with the session id as idempotency key so at
most one waits at a time, and delayed 30 seconds so an active session is
projected about twice a minute.

The job reads the session's rows, shapes them into the transcript-line form the
usage code already consumes, and runs the existing `iter_events`,
`compute_summary` and `iter_turn_usage` over them. It writes
`usage_session_summary`, `usage_turns` and `usage_events` under the session's
`legacy_key`. Nothing about how a summary is computed is reimplemented.

Measured on two real sessions (file read, a rejected and a successful command,
a skill, a subagent, a slash command): tokens, tool calls, tool errors, skills
and subagent dispatches come out identical to the same session's file. Two
fields differ and are documented as such: the count of user lines (the file
includes injected helper lines) and durations (by a few seconds).

Subagent model calls are included in the totals. Each `usage_turns` row a
subagent produced carries its name in a new Postgres-only column `agent`, so
every total can be split. A row's `turn_uuid` is the model call's event key.

### Source, client and identity in the overviews

Each row of the session list, and each CLI and MCP surface that serves it,
gains:

| Field | Values |
|---|---|
| `source` | `chat`, `upload`, `telemetry`, `telemetry+upload` |
| `client` | `claude_code`, `codex`, `chat` |
| `identity` | `verified`, `claimed`, `assigned`, `unassigned` |
| `subagent_tokens` | number, or absent where the source cannot know |

`usage_session_summary` gets a Postgres-only nullable column `origin`
(`telemetry`, `telemetry+upload`); a null keeps today's derivation of chat
versus upload. The list filter keeps `chat` and `cli` with their current
meaning (`cli` is everything that is not chat) and adds `upload` and
`telemetry`. The KPI figures can be split by source.

An upload-only Claude Code session is labelled as not including subagents, so
it is not compared with a telemetry session as if they measured the same thing.

The new terms go into `GLOSSARY.md` in the implementing change.

### Reading a session that has no file

The transcript route looks for the file as today and, when there is none,
finds the store session by its key and renders it through the same renderer.
Search covers store sessions with a SQL match on `content` for the same capped
candidate set. Download returns a JSONL rebuilt from the rows. An admin reading
a session writes the existing `session.transcript_view` audit entry. Owners
already see their sessions in their own list, which reads the usage tables.

### Admin operations

| Operation | REST | CLI | MCP |
|---|---|---|---|
| Ingest status: last received, volumes, failures, unassigned count | `GET /api/admin/telemetry/ingest` | `agnes admin telemetry ingest-status` | `admin_telemetry_ingest_status` |
| List client identities | `GET /api/admin/telemetry/identities` | `agnes admin telemetry identities` | `admin_telemetry_identities` |
| Assign an identity to an account | `PUT /api/admin/telemetry/identities/{id}` | `agnes admin telemetry assign` | `admin_telemetry_identity_assign` |
| Remove an assignment | `DELETE /api/admin/telemetry/identities/{id}` | `agnes admin telemetry unassign` | `admin_telemetry_identity_unassign` |

Minting a token stays on the existing token routes and is not exposed over
MCP. The assignment routes are audited; the ingest routes declare an exempt
posture.

### Retention and deletion

`src/session_purge.py` stays the one deletion path and gains the store:

- account purge removes the account's store sessions, their events and raw
  batches;
- `retention.session_transcripts_days` applies to store sessions by last
  activity: an expired session and its events are deleted by row in any
  month, the current one included, and a month that ended before the window
  and holds no session any more is dropped as a whole partition.

### Limits and failures

- Body at most 8 MB after decompression, enforced while reading.
- At most 8 requests are processed at once per process. A request waits up to
  5 seconds for a slot and its body is read only once it has one, which kept
  memory at 221 MB instead of 843 MB when 100 bodies of 4 MB arrived together.
  After 5 seconds it gets `503` with `Retry-After`.
- `401` without a valid token, `413` too large, `415` not protobuf, `400`
  undecodable, `503` when busy or the database is unavailable. A malformed body
  is never a `500`.
- One process handled about 1,000 requests per second; an active session sends
  about one request every 5 seconds.

### DuckDB app-state instances

The store is Postgres only. On an instance still on the DuckDB app-state
backend the routes answer the typed `501`, and nothing else changes.

## What changes in existing code

Everything else is new modules. Five existing places are touched, each by an
added branch:

1. The token resolver and mint path: the `telemetry` scope.
2. The usage processor: a file whose session the store has is handed to the
   store.
3. The session list and KPIs: the `origin` column, two filter values, four
   fields.
4. The transcript, search and download routes: the fallback to the store.
5. The purge path: the store.

## Risks

| Risk | What holds it |
|---|---|
| A session counted twice | the three merge cases above, each with a test; a guard query in the ingest status that reports any client session id with two summary rows |
| Numbers jump for accounts that turn telemetry on | expected: subagent calls become visible; the source and the subagent share are shown, and the changelog says so |
| The migration fails on an instance | no lz4 requirement; partitioning proved against the guards first |
| Ingest load slows the application | the slot limit; measured 20 % of one core at 200 requests per second, far above expected traffic |
| A burst of large bodies | read-after-admission bounds memory; a stall seen with 300 bodies of 4 MB on a macOS loopback is re-measured on Linux before release |
| An application restart loses telemetry | accepted for this version; the uploaded file restores it; a separate container is the later fix |
| A shared token is used to impersonate | shown as claimed; a verified source replaces it |
| The database grows | 7-day raw batches, the existing retention setting, month partitions |
| History copied into a forked session is counted in both sessions when one of them has telemetry | known gap: the existing rule recognises copies by line ids that telemetry does not carry; copies were 0.08 % of tokens within one workspace; reported in the ingest status, fixed with the consolidation |

## Testing

- **Equivalence.** The two measured sessions become fixtures: summary from
  telemetry equals summary from the file on tokens, tool calls, errors, skills
  and subagent dispatches.
- **Idempotency.** Every captured request twice, in reverse order, and from
  eight connections at once gives the same rows.
- **Merge.** Each of the three cases ends with one summary row and the union
  of both sources.
- **Ownership.** Every row of the ownership table, replacement of a claim by a
  verified source, refusal of a second verified owner.
- **Scope.** A `telemetry` token is refused on every route outside the pinned
  set; a token without expiry cannot be minted with any other scope.
- **Limits.** `413`, `415`, `400`, `503`, and memory under a burst on Linux.
- **Purge and retention.** Account purge, partition drop and the straggler
  rule leave exactly the expected rows.
- **DuckDB instance.** The routes answer the typed `501`.
- **Live.** Real Claude Code and Codex sessions against a development
  instance before the change is called done.

## Rollout

Three pull requests, each leaving the instance working.

1. Tables, writer, both mappers, reader. Nothing uses them.
2. The routes, the `telemetry` scope, ownership, the identity operations,
   purge and retention. Sessions are stored and visible only in the ingest
   status.
3. The projection, the merge with uploaded files, the source fields in the
   overviews, the viewer fallback, the user documentation page and the
   glossary terms. Sessions appear in the overviews.

## Not in this spec

- `agnes telemetry enable` and the managed-machine guide (spec 2).
- Session analysis (facets) for telemetry sessions. It can use the same
  transcript-line shape and is the next step after this.
- Moving file-only sessions and chat onto the store (spec 3).
- An LLM proxy as a producer. Measured for later: client and proxy report the
  same calls with the same cost and share no call id, only the session id.
- Redacting secrets from content. Content is stored as received, as uploaded
  transcripts are today.
- Running the routes in their own container.

## Appendix: client variables

Claude Code: `CLAUDE_CODE_ENABLE_TELEMETRY=1`,
`CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1`, `OTEL_LOGS_EXPORTER=otlp`,
`OTEL_TRACES_EXPORTER=otlp`, `OTEL_METRICS_EXPORTER=none`,
`OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf`,
`OTEL_EXPORTER_OTLP_ENDPOINT=https://<your-host>/api/otlp`,
`OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer <token>`,
`OTEL_LOG_USER_PROMPTS=1`, `OTEL_LOG_ASSISTANT_RESPONSES=1`,
`OTEL_LOG_TOOL_DETAILS=1`, `OTEL_LOG_TOOL_CONTENT=1`, and for a shared token
`OTEL_RESOURCE_ATTRIBUTES=agnes.user=<e-mail>`.

Codex, in `config.toml`: `otel.exporter` set to `otlp-http` with endpoint
`https://<your-host>/api/otlp/v1/logs`, protocol `binary` and the same
header; `otel.log_user_prompt = true`; `otel.log_agent_responses = true`. The
trace exporter stays off: it produced 1,390 spans for a trivial session.

## Appendix: measurements

Postgres 16, real transcripts, real captured telemetry, real clients,
2026-10-02 and 2026-10-03.

| Question | Result |
|---|---|
| One stored object per session, rewritten on each batch | 21 MB session: 272 ms median, 4.3 s max, 20.9 GB of log |
| One row per event, append | 0.5 ms median per batch |
| Full handler per request | 1.2 to 1.4 ms of process time, 0.33 ms of database time |
| One process, fast load generator | about 1,080 requests per second |
| Steady 200 requests per second | median 3 ms, 99th percentile 22 ms, 20 % of one core |
| 1,000 new connections at once | no failures, longest 1.4 s |
| A 44 MB body | refused in 95 ms |
| Commit that really flushes, 4 processes | 288 requests per second; 2,780 with `synchronous_commit` off |
| Raw body kept in the same transaction | no measurable cost |
| Partition by arrival time | a redelivered event is stored twice |
| Dropping a month | 57 ms; deleting the same rows 22 s and 520 MB of log |
| Duplicate tool outputs | 4.5 % of tool-output bytes |
| Outage, Claude Code | 6 s: nothing lost; 25 s: 42 of 74 events lost |
| Outage, Codex | 25 s: 23 of 34 events lost, no retry |
| Client wall time with a dead endpoint | unchanged |
| Tokens from telemetry against the file | equal for the main thread |
| Subagent share on one heavy user's machine | 60 % of model calls, 50 % of tokens, 15 % of output tokens |
| Shared token with a claimed e-mail | attributed to the claimed account |
