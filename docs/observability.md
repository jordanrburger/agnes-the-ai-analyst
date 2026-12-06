# Observability — logs, cost, and metrics

## Audit & activity trails (retention status)

Agnes keeps eight distinct records of "who did what": `audit_log` (admin/API
actions), chat transcripts (`chat_messages` — flag-controlled, see below),
CLI session JSONLs (viewer: `/admin/sessions`), usage rollups
(`usage_events`, viewer: `/admin/telemetry`), `sync_history`, `llm_usage`
(per-call agent token accounting), agent-runtime forensics
(`agent_scope_snapshots`), and `llm_calls` (the LLM observability ledger —
one priced row per LLM call across every workload, see *LLM call ledger*
below).

Chat transcripts used to have no admin viewer at all (a deliberate privacy
decision). Since the audit-full-coverage plan's F4 bridge, a chat session is
materialized into the SAME jsonl shape and `SESSION_DATA_DIR` layout a
CLI/analyst session already uses (`app/chat/session_export.py`), on session
end (archive/idle-reaper kill — never a permanent delete) and via a bounded pipeline sweep for
still-active sessions — so it becomes visible at `/admin/sessions` and feeds
the usage rollups exactly like a CLI session. Controlled by
`sessions.include_chat` (`config/instance.yaml.example`, env override
`AGNES_SESSIONS_INCLUDE_CHAT`) — **on by default**; set it `false` to
restore the old no-materialized-copy behavior (`chat_messages` stays the
only copy, no admin transcript viewer).

One kind of chat session never enters that store, flag or no flag: a session
owned by a seeded system identity (`scheduler@`, `semantic-drafter@`,
`memory-curator@system.local` — `src.service_accounts.is_system_identity`).
The semantic-layer auto-draft sweep runs up to three headless
`semantic-model-builder` sessions as the semantic drafter every 55 minutes;
those are Agnes talking to itself, not an analyst's conversation, so they are
neither listed at `/admin/sessions` nor counted in its KPIs, users dropdown
or usage rollups.
The transcript route answers a typed `chat_transcript_system_identity` for
such a session instead of "not exported yet". The outcome of an auto-draft is
the `authoring_suggestions` row it filed, reviewable at its own surface
([`docs/semantic-layer.md`](semantic-layer.md) → *Auto-draft sweep*).

`/admin/activity` (`GET /api/admin/activity`, `agnes admin activity`, and the
`activity` MCP tool) is a **unified, read-side projection** over the first
four of those — `audit_log` + `sync_history` + `llm_usage` +
`agent_scope_snapshots` — UNION'd on read (no new table, no migration) into
one chronological timeline. Each row carries a `trail` field naming its
source table (`audit` | `sync` | `llm` | `agent_scope`) so an admin can still
narrow to one trail (`?trail=audit`); the projection reuses the SAME
filter/facet/cursor machinery `audit_log`-only queries always used
(`AUDIT_SOURCE_CASE_SQL`, `RESULT_CLASS_CASE_SQL`), implemented in lockstep
on both backends (`AuditRepository.query_unified` /
`AuditPgRepository.query_unified` in `src/repositories/audit.py` /
`audit_pg.py`). The page's KPI cards and facet dropdowns
(`GET /api/admin/observability/kpis` + `/facets`, backed by
`AuditRepository.kpis`/`facets`) read the SAME union and accept the SAME
`trail=` filter as the timeline — the cards, dropdowns and table can never
tell different stories for one filter state. **`chat_messages` is never
part of this union** — it is not one of the four SELECTs the projection
UNIONs, and that is unaffected by the F4 export above: an exported chat
transcript is browsable transcript-by-transcript at `/admin/sessions` (the
same surface CLI sessions use), never folded into this KPI/facet timeline.

An `agent_scope` row (`agent.spawn.scope`) is written when an agent session
starts, except for an owner's own session with a default agent whose four
modes are all `'all'`, which records nothing. It is a point-in-time record:
access is resolved again on every request. Its `effective_scope` holds the
agent's own declared scope (the four `*_mode` axes as `"all"` or the selected
ids) and `caller_user_id`, the person who started the session, which the
timeline shows as the row's `user_id`. When that person is not the agent's
owner, it also holds `caller_authority`: the ids, per resource type, that the
run could reach when it started — the agent's authority narrowed to the
caller's own, the same set the live request seams enforced at that moment. A permanent chat delete and an account purge remove the caller, as
the table below lists.

Retention, per trail:

| Trail | Config key | Default | Scheduler job |
|---|---|---|---|
| `audit_log` | `audit.retention_days` | 365 days | daily `audit-prune` |
| `chat_card_facts` | `audit.retention_days` | 365 days | daily `audit-prune` |
| `sync_history` | `retention.sync_history_days` | 0 = forever | daily `retention-prune` |
| `llm_usage` | `retention.llm_usage_days` | 0 = forever | daily `retention-prune` |
| `llm_calls` | `retention.llm_calls_days` | 0 = forever | daily `retention-prune` |
| `artifact_visits` (by `closed_at`, or `last_report_at` when stranded open) | `retention.artifact_visits_days` | 365 days | daily `retention-prune`, batched |
| `artifact_recent_opens` (by `last_opened_at`; each person's own shorter choice applies, and their list prunes on read) | `retention.artifact_recent_opens_days` | 90 days (1 to 3650, never forever) | daily `retention-prune`, batched |
| `agent_scope_snapshots` | `retention.agent_scope_snapshots_days` | 0 = forever | daily `retention-prune` |
| `usage_events` | `retention.usage_events_days` (or `USAGE_EVENTS_RETENTION_DAYS` env, which wins when set) | 0 = forever | own job, `POST /api/admin/telemetry/prune` (`agnes admin telemetry prune`); on the DuckDB app-state backend at most 50,000 rows per run |
| `chat_messages` | — | no policy | — (privacy decision, deliberately out of scope) |
| CLI session JSONLs | `retention.session_transcripts_days` | 0 = forever | daily `retention-prune` |
| Exported chat-session JSONLs (`sessions.include_chat`, default: on; viewer: `/admin/sessions`) | `retention.session_transcripts_days` | 0 = forever | daily `retention-prune` |
| `client_sessions`, `client_session_events` and `client_session_projections` (sessions received over OTLP or uploaded into the session store, and the incremental projection's checkpoint, deleted with its session) | `retention.session_transcripts_days`, measured from a session's `last_received_at` | 0 = forever | daily `retention-prune`; an expired session and its events are deleted row by row in any month, the current one included; a month that ended before the window and holds no session any more is dropped as a whole partition |
| `telemetry_batches` (raw OTLP request bodies) | — | 7 days, fixed | daily `retention-prune` drops whole day partitions older than the window |
| `otlp_inbox` (OTLP request bodies stored by the store-first receiver; a row is removed when the worker has processed it) | — | failed rows 7 days from receipt, fixed; pending rows are never expired | daily `retention-prune` deletes failed rows older than the window |
| Content of an analyst session or chat whose sensitivity decision is `erase` (analyst: messages, tool results and raw telemetry batches through the private-session path; chat: message text and parts, title, agent run prompt, summary and outcome, turn outputs, uploads and export; both: facets, memory signals, proposal evidence and the provider's chunk details and extras) | `session_analysis.sensitivity.erase_hold_days` | 7 days after the session ended (quiet for `triggers.quiet_minutes`); a session that continued is moved to its new end; an `erase` override starts its own period; with `session_sensitivity` off the sweep runs only while an erase is still waiting | daily `retention-prune` (trail `session_not_saved`), in pages of 200 until every due session was tried; a session that cannot be erased now is retried next sweep. The `session_classification` row stays with its scores, decision, versions and chunk hashes, `purged_at` set; usage metadata and a chat's message rows (role, time, token usage) stay |
| `session_facets`, `memory_signals`, `memory_signal_captures` and `improvement_proposal_evidence` with `source='analyst'` whose source is gone (no session-store session, no usage summary and no transcript file holds the session id) | — | 7 days after the analysis was written, fixed, on every instance | daily `retention-prune` (trail `session_analysis_orphans`) deletes them, up to 10,000 sessions a run; it catches analysis left behind before account purge and session-store retention deleted it themselves. When a usage summary or the processor ledger records an uploaded transcript but `<DATA_DIR>/user_sessions` (or a set `SESSION_DATA_DIR`) cannot be read, or holds no transcript file, it deletes nothing and reports `failed: ["transcript_files"]`, and so does the account-purge and retention step that deletes a removed session's analysis; an instance that has only telemetry needs no folder |

`sync_state` (current per-table sync status) and the live `agents` table are
never touched by any prune above — only the trail tables themselves
(`sync_history`, `agent_scope_snapshots`) age out. Every non-`audit_log`
window defaults to `0` = keep forever, so a freshly-installed instance prunes
nothing until an admin opts in. See `src/audit_retention.py` for the
dispatcher and `config/instance.yaml.example` for the full `retention:`
block.

### What deleting a chat, purging an account and transcript retention remove

One rule decides every row below: a derived record follows its source, what
was said and who said it are deleted, and what it cost is kept without the
person or the conversation. All three paths run the same code
(`src/session_purge.py`), so they cannot drift apart on what "deleted" means.

| Record | Permanent chat delete (`DELETE /api/chat/sessions/{id}/permanent`) | Account purge (`DELETE /api/users/{id}?hard=true`) | Transcript retention (`retention.session_transcripts_days`) |
|---|---|---|---|
| `chat_sessions`, `chat_messages`, participants, `chat_message_feedback` | deleted | deleted | kept (the conversation stays in its owner's history) |
| Exported chat transcript `chat-<id>.jsonl` and its `.watermark` | deleted | deleted | deleted once the last activity is older than the window |
| Uploaded Claude Code transcripts | — | the account's whole directory deleted | deleted once older than the window |
| `usage_events`, `usage_session_summary`, `session_processor_state`, `session_annotations`, `session_facets` with `source='analyst'` (and their embeddings and topic assignments) | deleted for that transcript | deleted | deleted with the file |
| `usage_turns` written live by the chat, `session_facets` with `source='chat'` | deleted | deleted | kept (their source is `chat_messages`, which stays) |
| `agent_runs` | prompt, summary, outcome and error text blanked; the run, its status, timing and cost stay | runs the account owned are deleted, including ones other people triggered on its agents; runs it triggered on someone else's agent are blanked | kept |
| `llm_usage` | session and people removed; tokens and `agent_id` stay, so an agent's monthly budget does not change | the same, by account | own window, `retention.llm_usage_days` |
| `llm_calls` | session, turn and person removed; the priced row stays | the same, by account | own window, `retention.llm_calls_days` |
| `agent_scope_snapshots` | the person who started the session (`caller_user_id`) and what their session could reach (`caller_authority`) removed; the agent's own scope stays | the same for the account's conversations, and the account removed from every other snapshot that names it | own window, `retention.agent_scope_snapshots_days` |
| `agent_run_shadows` (a shadow run's answer, its reviews and the judge's reasons) | deleted | deleted with the account's conversations | kept (their source is `chat_messages`, which stays) |
| `client_sessions`, `client_session_events`, `telemetry_batches`, `otlp_inbox`, `client_identities`, `private_client_sessions` | — | sessions the account owns deleted; its private-session marks deleted; raw batches sent with the account's own token deleted, and so are its batches still waiting in the inbox, while batches sent with a shared token age out within 7 days; a client identity carrying the account's e-mail deleted, any other identity assigned to it released | deleted once the last receipt is older than the window (raw batches: after 7 days) |
| `session_facets` with `source='analyst'`, `memory_signals`, capture state, `improvement_proposal_evidence` and session-analysis `cant_answer_reports` of a session-store session | — | deleted with each session the account owns, unless another session, usage summary or transcript file still holds the session id | deleted with the session, with the same exception |

A permanent delete does not write a fresh transcript on its way out: the
session teardown skips the export it performs for an archive or an idle
session, and an export already in flight removes what it wrote once it sees
the conversation is gone. Each store is purged independently; one that fails
is named in the `failed` list of the audit record (`chat.session.delete`,
`user.hard_delete_chat_data`) and does not stop the others.

An account's legacy collector directory (named after the email's local part)
is purged only when no account resolves to that name. Otherwise it is listed
under `skipped_shared_dirs` and no file in it is deleted; usage rows that
carry the purged account's id are still removed.

A session's analysis row (`session_facets`, `source='analyst'`) is keyed by
the session id written inside the transcript, so it is deleted only when no
other transcript recorded in the store carries the same id — a resumed
session split over two files keeps its analysis until the last file goes, and
a transcript that names somebody else's session id cannot remove theirs.
Deleting a chat never selects an analysis row by what its transcript says
inside: that path purges by the chat's own id.

The retention sweep removes a transcript only after the rows derived from it
are gone. When a store fails, the files of that batch stay for the next run
and the sweep result carries the store's name under `failed`.

A transcript's age is its last activity: the file's modification time, and
for an exported chat the last-message time recorded beside it when that is
older — an old conversation exported yesterday is as old as its last message.
The recorded time counts only while the sidecar's digest matches the
transcript, so an export interrupted between the two writes ages by its file.
With a retention window set, a chat whose last message is older than the
window is no longer exported, so a removed copy does not come back; the
transcript viewer answers `chat_transcript_expired` for it. A transcript the
server removed is not uploaded again by `agnes push`, which skips files it
already sent at the same size, and the legacy session collector does not copy
a source file that is already past the window. Not covered by any of the three paths:
`user_artifacts/`, an uploaded `CLAUDE.local.md`, and corporate-memory items
already extracted from a session.

### Self-service usage data — the `agnes-usage` package

Those trails are also queryable as ordinary tables, so a user can analyze
their own usage with `agnes query` instead of an admin page:

| Table | Source | Row scope |
|---|---|---|
| `agnes_sessions` | `usage_session_summary` | own rows (non-admin) / all (admin) |
| `agnes_sessions_everyone` | `usage_session_summary` (fixed column list) | only with `usage_visible_to_everyone` on: every session except other people's private ones, for every signed-in person including admins |
| `agnes_telemetry` | `usage_events` | own rows (non-admin) / all (admin) |
| `agnes_telemetry_everyone` | `usage_events` (fixed column list) | only with `usage_visible_to_everyone` on: every event except those of other people's private sessions, for every signed-in person including admins |
| `agnes_audit` | `audit_log` | own rows / all for a holder of the audit log right on a full-surface credential (the admin role while super admin mode is off), except another person's personal-capture rows |
| `agnes_turns` | `usage_turns` | own rows (non-admin) / all (admin) |
| `agnes_llm_calls` | `llm_calls` | own rows (non-admin) / all (admin), except another person's personal-memory calls |
| `agnes_extraction_runs` | `extraction_runs` | **admin-only** — zero rows for any non-admin |
| `agnes_facts_ingest_runs` | `facts_ingest_runs` | **admin-only** — zero rows for any non-admin |

`agnes_turns` (token usage per assistant turn, including prompt-cache reads
and writes, across Claude Code and every chat surface), `agnes_llm_calls`
(one row per LLM call across every workload — chat, agent API, builders,
extraction, corporate memory and the rest — priced at write time, see *LLM
call ledger* below), `agnes_extraction_runs` (one row per built-in
extraction/crawl run) and `agnes_facts_ingest_runs` (one row per
fact-graph ingest batch) exist **only on Postgres-backed instances** — their
source tables have no DuckDB counterpart. On a DuckDB-backed instance none of
the four ids is registered at all: they never appear in `agnes catalog`, and
a `SELECT` against any of them says the table is unavailable here rather
than pointing at a package grant that could not surface it.

**A turn is one assistant API message, not one transcript line.** Claude Code
writes a single assistant message as several JSONL lines — one per content
block (thinking, text, each tool call) — and every one of those lines repeats
the same `message.id` and the same `message.usage`. The usage processor counts
that usage once per `message.id` (falling back to the line's own `uuid` when a
line carries no id), through one helper
(`services/session_processors/usage_lib.py::iter_message_usage`) that the
session summary, the `usage_turns` rows and the transcript viewer's header all
read, so the three cannot disagree. The summary's `assistant_messages` and
`primary_model` follow the same rule: a message split over three lines is one
assistant message, and the primary model is the one that wrote the most
messages, not the most lines. The row's `turn_uuid` is the `uuid` of the
message's **first** line: a transcript is append-only, so that line is already
there when a session is uploaded mid-message and the key
`(session_file, turn_uuid)` does not move when the rest of the message arrives.
`parent_uuid` and `occurred_at` come from the same line. (A message whose first
line carries no `uuid` is keyed by its first line that has one.) Each time a
session is processed, the turn rows an **earlier processor version** wrote for
it on the `claude_code` surface, and that the current version no longer yields,
are deleted in the same transaction that inserts the new ones. Rows written by
the current version are never deleted: two passes over one session can overlap
(the upload's one-shot and the scheduled sweep), and a pass that read an older
copy of the file must not remove what a newer pass just recorded. Chat-surface
rows (written live, under a different key) are never touched. Processor versions
before 12 counted every line; their rows and summaries are corrected as the
version bump reprocesses each session, without an operator step. Rows whose
session file is no longer on disk are not reprocessed and keep their old
values.

**Turns per day.** `usage_turn_days` holds one row per `(session_file,
user_id, UTC day, model)` with the session's turn count, how many of those turns
carry a timestamp, and the four token sums. Every write to `usage_turns`
recomputes the rows of the session files it touched, in the same transaction
and under a per-file advisory lock: the five `UsageTurnsPgRepository` writers,
and the client-session prune, owner purge, file retract and key adoption that
delete projected rows. The Activity center's strip, daily chart and
leaderboard read their turn days from it, and so do the Tokens view, every
cost figure (`app/services/usage_stats.py`) and the tokens and cost on the
Adoption dashboard: one read, `activity_token_groups`, returns a row per
`(user, session, day, model)`. A session whose turns account for its summary
contributes a row per day and model it has turns on; any other session (turns
not recorded yet, partly recorded, a turn key two people share, and every
session on DuckDB) contributes its whole summary on its start day at its
`primary_model`, when it started in the period. Cost is priced per row and
summed. Each row also keeps apart the tokens of the calls that crossed their
model's long-prompt tier: `usage_turns.long_prompt` marks such a call when it
is written (one `usage_turns` row is one call for a Claude Code session; a chat
turn or a Codex turn can be several calls and is never marked), so the tier
lands on those calls only and the rest of the row prices at the
normal rate (see *Pricing invariant*). A row on the summary basis prices at the
normal rate. Each row also counts the prompts its turns answer:
`usage_turns.prompts` is the number of typed prompts (the rule of the
summary's `user_messages`) since the session's previous turn, set when an
uploaded transcript or a telemetry projection writes the turn, so a prompt
counts on the day of the turn that answers it, seconds later in practice. A
prompt no turn has answered yet (the last one of a session, or one interrupted
before any reply) is not counted until a turn answers it; a live projection
carries it across its checkpoint. Chat turns and turns written before
`0428_usage_turn_prompts` carry no count (`NULL`), a rollup row with such a
turn has a `NULL` count, and a session with one counts its summary's
`user_messages` on its start day when it started in the period, as before.
The Activity strip, its daily chart and the leaderboard, and the Adoption
KPIs, user table, drill-down and both 30-day trends take prompts from this
read, and both trends take tokens from it; sessions without a `user_id` keep
their start-day prompts and tokens there. The `/home` status frame takes its
sessions, prompts and tokens from it too, counting on the first day of its
rolling window only the turns from the window's start. Sessions and hours on
Adoption and the digest still count by session start. `USAGE_PROCESSOR_VERSION` 16
re-reads every uploaded session once after the upgrade and fills the counts
in; a telemetry session gets them on its next projection, or every one at once
with `python scripts/backfill_usage_turn_days.py --reproject-telemetry`, which
re-projects them in the background below every live job on the worker's light
lane (the script's docstring has its progress, stop and timing).
A session file that has turns but
no rollup rows is read from `usage_turns` directly, with the same result, so
the numbers never depend on how far the rollup has been filled. Migrations
`0393_usage_turn_days`, `0409_usage_turn_days_model` and
`0418_usage_turn_days_long_prompt` fill it during the
upgrade when `usage_turns` has at most 5,000,000 rows; above that it logs a warning, and
`python scripts/backfill_usage_turn_days.py` fills it in batches (idempotent,
safe to re-run while sessions are processed). A turn without a model is
rolled up with an empty `model`, so a NULL `model` only comes from a writer
older than `0409` (a worker still on the previous release during the
upgrade); every rollup write also recomputes up to 100 such files, found
through the partial index `ix_usage_turn_days_unmodelled`, so they get their
models back without the backfill. The leaderboard's per-person
rows are cached per period in the coordination store (shared by every app
process when `coordination.backend` is `redis`, per process otherwise) and kept
for 26 hours. A view of rows older than 10 minutes, or computed for an earlier
window (the day changed), returns them and starts one background refresh,
guarded by a coordination lease; only a view with nothing cached for that
period computes the rows in the request. The activity read runs with
`jit = off` for its transaction: its plan cost is far above `jit_above_cost`,
and compiling the plan added about a third to the read's time.

**A message copied into a second session file is counted in one of them.**
Forking a Claude Code session (`--fork-session`, or the desktop app's fork)
starts the new transcript with a copy of the earlier history. The copied
lines keep their `uuid`, `parentUuid`, `timestamp`, `message.id`, `requestId`
and `usage`; only `sessionId` is rewritten, and nothing in either file says
which one is the original. The API was called once for those messages, so
they were billed once. On Postgres the usage processor therefore records
each message under one session file per user: a turn whose `turn_uuid`
another session file of the same user already holds in `usage_turns` is left
out of this file's turn rows and subtracted from its summary's four token
counters. The result:

- A forked session reports the tokens of the calls it made itself. Those
  already include the history, re-read from the prompt cache on each call.
- A fork that was never continued has all four counters at zero. The
  transcript header shows 0 for it. The sessions browser cannot tell that
  zero from a file whose usage was never summed, so it shows a dash and
  counts the session as unmeasured in `session_coverage`.
- A user's sessions add up to what the API billed, in every aggregate and in
  an analyst's own `SUM` over `agnes_sessions` or `agnes_turns`, and a
  session's turn rows still sum to its summary.
- The session file recorded first keeps the message. In the normal flow that
  is the original, uploaded when it ended, before the fork existed. When both
  files arrive unprocessed, whichever is processed first keeps it. After
  that, reprocessing either file in any order keeps the split, so a figure
  already shown does not move.
- Where two files both already hold a turn (rows written before processor
  version 13), the file whose `session_file` sorts first in byte order keeps
  it, and the other drops it when the version bump reprocesses it. This is
  the one case in which a row the current version wrote can be deleted: a row
  for a turn recorded under another session file is removed whatever version
  wrote it.
- The check and the write run in one transaction under a per-user advisory
  lock, so two uploads processed at the same moment cannot both record a
  message.
- The transcript viewer's header and its per-turn costs leave out the same
  turns, so they agree with the session's summary.

What this does not cover:

- A plain `--resume` appends to the same file (measured on Claude Code
  2.1.280) and was never double-counted.
- The summary's other columns (`assistant_messages`, `started_at`,
  `active_seconds`, the tool counts) and the `usage_events` rows still
  describe the whole file, copied history included.
- The frozen DuckDB app-state backend has no `usage_turns` to consult, so
  there both files keep counting the copied history.
- A session whose file is no longer on disk is not reprocessed. If it holds a
  duplicate written before version 13 and sorts after the other holder, both
  rows stay.

The `agnes_sessions`, `agnes_telemetry`, `agnes_audit`, `agnes_turns` and
`agnes_llm_calls` tables are filtered to the caller's own rows (a full-surface
admin sees everyone; a `surface='stack'` admin credential sees its own rows).
With the `usage_visible_to_everyone` switch on (`features.usage_visible_to_everyone`,
off by default), two further tables list everyone's usage to every signed-in
person on any credential surface, admins included. `agnes_sessions_everyone`
reads `usage_session_summary` through a fixed column list (who, where, when,
activity counters, main model, tokens, Claude account; no session file, upload
time or processor columns). `agnes_telemetry_everyone` reads `usage_events` the same way (who,
when, session, event type, tool, skill, sub-agent, command, error flag, source,
reference, model; no working directory, friction tags, session file or
processor columns). Rows of another person's sessions marked private
(`private_client_sessions`, set by `/agnes-private` and `agnes mark-private`)
are filtered out in the Postgres read, matched on `session_id` or the session
file's name, and the `row_scope` note says so; the caller's own private
sessions stay. `agnes_sessions` and `agnes_telemetry` keep their own-rows
meaning whatever the switch says, so a query, artifact or dashboard written
against them never starts counting other people. With the switch off the
tables are left out of the catalog and of the package's table list, and a
query on them answers 403. `agnes_turns`, `agnes_llm_calls`, `agnes_audit`,
the issue tables, the two run tables and another person's personal-memory LLM
calls are not covered, because they carry suggestion text, per-turn timing and
per-call costs; chat-agent and channel principals, service accounts and
system identities keep their usual scope (principals get 403 on the tables).
Whoever should see usage data still needs the `agnes-usage` grant, which a
table joins on the first boot that registers it, so for "everyone sees
everyone's usage" grant the package to Everyone as well. A query over either
table copies the visible rows its `WHERE` keeps through a time range, an
`=`/`IN` on a text column, an `IS NOT NULL` on a text, time or boolean column
or a true/false test of a boolean column, up to the 1,000,000-row materialisation cap;
`usage_events` is large, so a query over `agnes_telemetry_everyone` needs a
range on `occurred_at`. `agnes_extraction_runs` and `agnes_facts_ingest_runs` are
**admin/operator data, not per-user data**: a crawl run belongs to a
data-source connection and an ingest batch belongs to a set of collections —
neither belongs to a person, so there is no "own rows" for a non-admin to
see. Granting the package still decides whether the TABLE is visible
(`agnes catalog` lists it, a query gets past the 403), but every non-admin
caller's query against either one succeeds with zero rows, never someone
else's data and never a wider grant than the four own-rows tables get. This
is what makes the real LLM spend ledger (`agnes_extraction_runs.usage`,
`agnes_facts_ingest_runs.llm_usage`) safely queryable at all: an admin can
ask `agnes query "SELECT json_extract(llm_usage, '$.input_tokens') FROM
agnes_facts_ingest_runs"` instead of trusting one dashboard's arithmetic,
without opening that ledger to every grantee of the package.

They are server-side only — `agnes pull` never downloads them — and they are
**members of a seeded data package with the slug `agnes-usage`**, so who may
query usage data at all is an admin decision like any other table grant.
Grant the package to a group (`/admin/access`, or `agnes admin grant create
<group> data_package <pkg-id>`) and its members can read the five own-rows
tables, still filtered to their own rows; without the grant every table in
the package is absent from `agnes catalog` and a `SELECT` against any of them
returns 403 naming the package. Admins on a full-surface credential (a
browser session, a regular PAT, `agnes init --as-admin`) are unaffected
(god-mode) and keep the unscoped view on all seven tables; an admin on a
narrowed `surface='stack'` credential (the default `agnes init` PAT, the
web-chat sandbox, an MCP connector) needs the grant and is filtered exactly
like a non-admin grantee. Agents also keep access
without the grant — their authority is already owner grants ∩ scope. Full
model: [`RBAC.md`](RBAC.md#internal-usage-tables-the-agnes-usage-package).

**Operator step after upgrading** to the release that introduced this
(previously every authenticated user had implicit access): grant
`agnes-usage` to the groups that should keep it — granting it to `Everyone`
restores the previous behaviour exactly, since the per-row filter was and
remains what separates one user's rows from another's.

## Chat cost — measured, not modelled

```bash
agnes admin telemetry chat-cost                      # last 7 days
agnes admin telemetry chat-cost --window 30d --json
agnes admin telemetry chat-cost --user someone@example.com
```

Mirrors `GET /api/admin/telemetry/chat-cost` (admin-only). One row per
`(session, model)` with uncached input, output, cache reads and cache writes
reported **separately**, priced by `src/llm_pricing.py` at the rates of the
model actually used for the recorded calls. Automatically routed turns
use the actual per-call ledger and prices, including utility calls in the
same session and turn. Their combined usage is never repriced at the
configured or last model. A complete turn using several models is marked
`mixed`; incomplete routed accounting is marked `routed`. The `models`
field lists observed models, not planned ones.

For routed costs, `cost_complete` and `cost_accounting` distinguish recorded,
partial and unavailable accounting. A partial numeric `cost_usd` is the
observed subtotal; `null` means no priced subtotal is available. The
`priced_as` field is also nullable. Missing audit expectations, call rows
or prices cannot become a zero-cost or single-model fallback. The ledger
is buffered, so a read immediately after completion may still be partial.
Known native or broker token usage is retained as a floor when ledger
coverage is incomplete; that floor is not assigned an invented price.
Exports and the user and admin CLI preserve these distinctions.

Each automatic or fixed-policy physical attempt has a durable model-call
intent linked to its distinct call ID before dispatch, alongside the
`copilot.model_selected` audit event. Audit retention preserves legacy intents
before deleting events. Intents live with their conversation, independently of
audit retention; deleting the conversation deletes its intents. Completeness
includes intents for turns that produced no assistant message. The intent keeps
the call, conversation and turn identifiers, policy source and creation time.
The accompanying selection audit names the tier, reason, actual model and
effort. Neither record contains prompts, answers, tool arguments or private
reasoning. The ledger supplies the actual observed cost and latency. SDK-internal network
retries may be aggregated into one recorded call rather than recorded separately.
Per-attempt latency excludes earlier attempts and retry backoff; turn
wall time remains a separate measurement.

After a routed response, `copilot.model_response` records bounded metadata
under that same physical call ID: the provider message ID, observed response
model, tool-use IDs, and SHA-256 digests and Unicode character counts for
public text blocks. It never hashes thinking blocks or stores arguments,
prompts or response text. This metadata stays in the instance audit log and
is not added to content exports or telemetry. Tool-use IDs can join a saved
business step to its actual provider call; a public-text digest can identify
a visible conclusion without retaining another copy of it.

`response_complete`, `provenance_complete`, `response_truncated` and
`metadata_truncated` qualify that evidence. Missing, malformed, ambiguous or
cut captures leave the attribution unproved. The post-response audit is
best-effort because the response may already have been forwarded; its
failure neither changes metering nor undoes work. The selection intent
before paid dispatch remains fail-closed.

Combined foreground and background budget checks use the greater of recorded
spend plus this replica's buffered usage and the shared counter. This is a
best-effort limit, not a distributed spending reservation. After a shared-counter
reset, another replica's unflushed usage is temporarily missing. Normal flushing
reduces that gap; database or counter failures can prolong it. Missing usage is
never represented as confirmed zero spend.

**Pricing invariant.** `src/llm_pricing.py` is the only place token counts
become USD. A model resolves by exact id, then by longest known prefix; a
model outside the Claude table that the bundled `genai-prices` snapshot knows
prices at that snapshot's rates in the records the in-process LLM runtime
writes (a Gemini or OpenAI model it runs, priced once at write time); any other unknown model prices at `DEFAULT_PRICE`, the
most expensive general-purpose tier, so a guess errs toward stopping sooner. Both budget surfaces (the
agent `token_budget_monthly` and the chat quota/daily cap) share one
definition of a chargeable token, stated by `budget_tokens()`: input + output +
cache writes, with cache reads excluded. The ledger row is priced with the same
table when it is written (`src/observability/llm_record.py`).

**Long-prompt tiers apply per call.** A model with a long-prompt tier (today
`claude-haiku-5-5`: above 100,000 prompt tokens, cache reads and writes
included, every token of that call costs 5x) is priced that way only for the
single call that crossed it. `call_cost_usd` prices one call and picks the tier
from that call's prompt; `aggregate_cost_usd` prices a sum of calls at the
normal rate, except the part its caller names as tokens of calls that crossed
(`long_prompt_*_tokens`). Where per-call usage exists it is priced per call: the
`llm_calls` ledger, a Claude Code transcript's turn costs, and the Activity,
Tokens and Adoption costs read from `usage_turn_days` (see *Turns per day*).
A legacy figure with no per-call data behind it (a non-routed chat or Codex
turn, which is one or more calls; a session summary; legacy per-session rows
in this readout) prices at the
normal tier, so a single call above the threshold inside it is underpriced.

**Self-service, for the caller's own conversation.** A user who wants to
gauge whether their own ongoing/long-term use is worth its cost is not an
admin, so this readout does not answer that on its own —
`GET /api/chat/sessions/{chat_id}/cost` (`agnes chat cost <chat_id>`) does,
narrowed by the SAME builder (`src/chat_cost.py::build_payload`, never a
second, independently-computed cost figure) to one conversation the caller
owns (404 for anyone else's, matching the sibling pin/rename/archive
routes). Defaults to the whole conversation's lifetime (`--window all`)
rather than this route's 7-day default, since "what has this cost so far"
is the question it exists to answer; accepts the same `1d`/`7d`/`30d`/`all`
vocabulary to narrow a long-running conversation to its recent activity.
Same Postgres-only constraint as above.

Why it is split that way: prompt caching is the largest single lever on the
cost of a long agent session. A cached read costs ~0.1x the input rate and a
cache write ~1.25x, so a workload built around one large stable prefix and
many short turns — which is what every agent surface here is — is cheap in
reality and looks expensive in any cost model that charges those re-reads at
the full input rate. That error is roughly 10x on the dominant term, which is
more than enough to reverse a conclusion. Read the numbers instead:
`cached_input_share` says how much of everything the model read came from
cache.

Two honesty markers, both load-bearing:

- **`cache_accounting`** per row is `recorded`, `partial`, or `unavailable`.
  Rows written before the prompt-cache columns existed carry no figures at
  all; their cached tokens are *unknown*, not zero, and their `cost_usd` is
  a floor. A cache-blind zero read as a measurement is exactly the mistake
  this endpoint exists to prevent.
- **`priced_as`** per row states the four rates used, so any figure here can
  be re-derived rather than taken on trust. A streamed completion cut before
  the provider's closing usage frame (a stopped turn, status `incomplete`, or
  a stream the upstream ended with an error) prices the recorded
  `completion_chars` at one token per four characters and says so with
  `output_tokens_estimated: true`. A call that wrote part of its cache with the
  1-hour TTL (the workflow designer's chat, `CLAUDE_CODE_PROMPT_CACHE_TTL=1h`)
  prices those tokens at 2x input instead of 1.25x and records how many in
  `cache_write_1h_tokens`; the token columns stay the four kinds, and the chat's
  daily spend counter adds the same difference. `completion_chars` is the size of the
  serialized completion, so the estimate runs slightly high, most on a very
  short answer. A provider-reported count that is higher wins and carries no
  such flag.

The same rows carry the session's **measured LLM latency**: `llm_calls`,
`llm_duration_ms` and `llm_ttfb_ms` are the number of completions the
session's turns made, their summed wall time (request start → last upstream
byte) and their summed time-to-first-byte, exactly as the secret broker
measured each completion on its way through, summed per turn by
`app/chat/turn_usage.py`; `avg_completion_ms` /
`avg_ttfb_ms` are derived per row and for the window. `timing_accounting`
is the honesty marker for them — a message written before the timing columns
existed (migration `0115_*`), or by a turn whose completions never transited
the broker, has no figures, and that is *unknown*, not *instant*. The CLI
table shows the per-session average as `llm/call`.

The prompt-cache and completion-timing columns are Postgres-only
(`migrations/versions/0092_*` and `0115_*`, A3 freeze), so on the frozen
DuckDB app-state backend this route answers a typed
`501 requires_postgres_backend` rather than serving zeros.

Note the separate surface: the daily spend cap
(`chat.daily_anthropic_spend_usd`) keeps the day's spend as a dollar counter.
Each completed turn adds its price at the turn's own model and all four token
kinds, from the same table at the rates the `llm_calls` ledger uses (a
complete routed turn adds the ledger's own `cost_usd`; the agent tool runtime
prices each call, long-prompt tier included). The amount is also stored on the
assistant message (`chat_messages.spend_usd`, Postgres-only, migration
`0619`), so after a restart the counter re-seeds to exactly what it held; a
message without the column (written before the migration, or on the frozen
DuckDB backend, which has no cache columns) is priced from its tokens at its
model. A turn with no recorded model is priced at the most expensive
general-purpose tier. It is a soft guardrail, not a billing ledger; this endpoint is
the ledger.

This endpoint stays the per-session chat view. For the cross-workload one —
chat AND every server-side generation, priced the same way — see `llm-cost`
in *LLM call ledger* below.

### The sessions browser's own cost column

`/admin/sessions` (`agnes admin sessions list` / `kpis`) shows **Tokens** and
**Cost** per session and a **Cost** KPI for the filtered window. Same price
table, different source: these are priced from `usage_session_summary`'s four
token counters — what the UsageProcessor summed out of the session **JSONL**
— whereas `chat-cost` above reads `chat_messages`, what the broker recorded
live. For an exported chat conversation both describe the same turns, so
treat a gap between them as a gap in one of the two *recordings*, not as two
prices for one thing; `chat-cost`'s `cache_accounting` marker is usually
what explains it.

On Postgres, a session whose recorded turns reconcile with its summary —
the `usage_turns` rows for it sum to exactly the summary's four counters —
is priced per `(session, model)` pair from those turns. Every other session,
and every session on the frozen DuckDB app-state backend (which has no
`usage_turns`), is priced on its own `primary_model`. The window's cost is
the sum of those per-model groups (`sessions_priced_token_groups`), and each
trend bucket is priced from the same groups, so the trend still sums to the
headline — never the window's pooled tokens charged at one rate, which would
misprice any window that mixes models. A session whose counters are all absent shows a dash, not
`$0.00`: the processor may simply not have summed that file yet, and that is
not a measurement of zero spend.

Honesty markers, all load-bearing, mirroring `chat-cost`'s. The first two
are about the same field, `cost_basis`, from different angles: what a
session's rate card IS, and which one was available.

- **What `primary_model` means.** It is the fallback, used only for a
  session with no reconciling `usage_turns` split: on DuckDB, before the
  turns were recorded, or when they do not add up. A summary row pools the
  whole transcript's tokens into four counters and keeps one model — the
  one that wrote the most assistant messages — so such a session, if it
  switched models mid-run, is charged entirely at that model's rates: exact
  for a single-model session, an approximation for a mixed one, and the
  summary alone carries nothing that would distinguish them. A split that
  does not add up to the summary is ignored rather than trusted. A chat
  session's live turns (keyed `chat-<id>.jsonl`) are matched to its export
  by basename, and only when exactly one summary row has that basename;
  two exports of the same chat both fall back, on every page and in every
  window.
- **`session_coverage`** is `complete`, `partial` or `none`, with
  `measured_sessions` / `unmeasured_sessions` beside it. `none` withholds
  `cost_usd_total` entirely (a window of freshly uploaded, not-yet-summed
  sessions is unknown spend, not zero); `partial` marks the total as a
  floor, which the page renders as "at least $X" and the CLI as "≥ $X". It
  is named for what it counts: every session was measured, never that each
  one's four counters are complete — that is the next marker's question.
- **`cost_basis`** says which rate card produced the figure. On a ROW it is
  `per_model` when the session was priced from its reconciled turns,
  `primary_model` when it was priced at its primary model and the price
  table recognized that model, and `default_rate` when any model it was
  charged at is missing or unrecognized — such a model is charged at
  `DEFAULT_PRICE`, which is a spend-CAP guardrail (guess in the direction
  that stops sooner), not a measured rate. A `per_model` row also carries
  **`cost_models`**, one entry per model with its own `priced_as`, tokens and
  cost. On the KPI it summarises the window: `per_model` only when every
  measured session was priced from its turns, `primary_model` when at least
  one was not, and `mixed` when some of the window priced at the fallback and
  some did not. **`per_model_sessions`** counts the sessions priced from their
  turns (always 0 on DuckDB). Rows also carry **`priced_as`**, the
  price-table key(s) the figure came from, `null` exactly when a fallback
  rate was used; the KPI carries **`default_priced_sessions`**, counted over
  measured sessions only, which sizes the `mixed` case. The page marks
  such a row `~$0.42` and the CLI prefixes it the same way, so a guardrail
  guess is never read as spend.
- **`cache_accounting`** is `unknown`, and it is why every figure here is a
  floor. `usage_session_summary`'s counters are `NOT NULL DEFAULT 0`, and
  the processor writes 0 for a transcript with no `cache_*` keys — any
  session older than prompt caching, and any chat exported from the DuckDB
  app-state backend, which has no cache columns to export. The export
  deliberately omits those keys rather than zeroing them so "unknown" stays
  distinct from "measured zero"; this table collapses the two, and no
  threshold on the read side would recover it. `chat-cost` above is the
  surface that answers cache accounting per turn, for chat sessions.

The same response carries the window's **shape**, not only its totals:
`trend` (one point per bucket — hourly up to two days, daily up to four
months, weekly beyond — each priced per model exactly like the total, so the
series sums to the headline), `duration_seconds` (p50/p95 of active time,
`None` rather than `0` on an empty window) and `failing_tools` (which tools
failed, scoped by `session_file` to the sessions the listing is showing, so
the panel and the table describe the same population — counted from
`usage_events`, which retention prunes on its own schedule, so a window
reaching past that horizon ranks only the events still stored while the
sessions themselves stay in the listing). They ride on the KPI
response rather than separate endpoints: the page draws them in one render,
and a second round trip is a second chance for the halves to disagree about
the window.

Cost is **derived per response, not stored**, so a correction to the price
table reprices history on the next render with no backfill. The consequence
is that it cannot be sorted on — sorting runs in SQL, and putting the price
table there would be a second definition of what a token costs. Sort by
`total_tokens` instead; within one model the two orders are the same.

### Finding a session by what it was about

`GET /api/admin/sessions/search?q=…` (`agnes admin sessions search <term>`,
and the page's own search box) answers the question the filters cannot: not
*who ran it* or *how it went*, but *what it was about*. It matches three
things, cheapest first — the session id and filename, the analysis
pipeline's own `task_label`/`task_summary` (already stored, PII-free), and
then the transcript itself. Every row reports which of the three it matched
and the line it matched on, because a hit in a filename and a hit in what
someone actually asked are not the same evidence.

The transcripts are read **on demand and never indexed**. An index would
copy conversation text into app-state — a privacy decision this feature
should not make on its own — and would be a second copy to keep current;
nothing is read unless somebody searches, and only within the filters
already on screen. Reads are admin-gated, contained to the session root and
audited as `admin.sessions_search`, kept distinct from `admin.sessions_browse`
precisely because this one returns snippets of conversation text.

The read budget is finite (a file count, a byte budget and a deadline; see
`src/session_search.py`), so the answer carries what it did **not** read:

| field | meaning |
|---|---|
| `candidates` | sessions the filters selected |
| `considered` | sessions this request looked at (the candidate cap) |
| `scanned` | transcripts actually read |
| `unsearched` | candidates whose text was never examined |
| `unreadable` | transcripts that would not open |
| `complete` | true only when nothing was left unsearched or unread |
| `stopped` | every cap that bit, as a list: `candidate_cap`, `file_cap`, `byte_cap`, `deadline` (empty when none did) |

`complete` is the load-bearing one. A bounded search that printed only its
hits would make "97 of 100 sessions were never opened" look exactly like
"not there", and an unreadable file look like a file with no match — so an
unreadable transcript alone is enough to make the answer incomplete, even
when no cap was hit. The KPI tiles beside the results deliberately keep
describing the whole window: their counters are SQL aggregates that cannot
see inside a transcript, and narrowing them by a text match would put two
different populations on one screen.

### What a human decided about a session

Counters say what a session did; `session_facets` says what a model
concluded about it. `session_annotations` (Postgres-only, migration `0138`)
is the only place a PERSON's reading lands: tags, a note, a review state and
a plain good/bad `rating`, one row per session, each write stamped with who
and when and audited as `admin.session_annotated`. `PUT
/api/admin/sessions/{username}/{session_file}/annotation` (`agnes admin
sessions annotate`, and the Review cell on the page) writes only the fields
it is given — `null` clears one, absent leaves it alone — so rating a
session cannot drop somebody else's tags.

Tags are canonicalized before they are bounded — trimmed, whitespace
collapsed, lowercased, then capped at 40 characters — and the `tag` **filter**
on `/list`, `/search` and `/kpis` applies the identical rule to what the
caller sends, through the same helper. Bounding the raw query string instead
would make a stored 40-character tag unfilterable the moment somebody pasted
it with a space around it: the read refusing what the write accepted. A tag
that normalizes to nothing, or that overruns the cap once normalized,
answers `422` rather than an empty list that looks like an answer.

Two reviewers at once: the write is partial, so editing *different* fields
never collides. For the same field, a caller that read the row first may
assert which version it edited — `expected_updated_at`, or `expect_absent`
when there was no annotation yet — and a write onto a newer one answers
`409 annotation_changed` with the stored values. `DELETE` takes the same
assertion as a query parameter. **Sending the field is the assertion** —
for either of them. An unparseable version (including `""` and `null`), or
an `expect_absent` that is not a JSON boolean, is a malformed assertion and
answers `422` rather than quietly becoming "no assertion", which would turn
a client that serialized it wrong into an unconditional overwrite reported
as success. Sending `expect_absent` *and* a version is refused for
the same reason: they claim different things, and honouring one discards the
other. Both conditions ride INSIDE the statement
(a predicated `UPDATE`/`DELETE`, or `INSERT … ON CONFLICT DO NOTHING`):
checking the version with a read and then writing would leave a window in
which two callers both see the same version, both decide they are safe,
and the second overwrites the first. On a conflict the editor rebases rather
than retrying blind: the other reviewer's values fill the fields this one
did not touch, this one's edits stay where they were made, and the retry
sends only those — so saving again lands on top of their work instead of
reverting it. Asserting nothing keeps last-write-wins, the right default
for a one-shot CLI write.

`rating` is deliberately not called a verdict. A session already has one,
from the facet pipeline, and "the model said it succeeded, the reviewer said
it was bad" is a finding worth being able to state rather than a
contradiction to paper over.

**The review queue** (`?review=needs_review`) is not just a stored flag. It
holds a session when either the extraction flagged the conversation — low
confidence, self-contradiction, no category, no label, the same four checks
`/admin/session-analysis` audits — or a human asked for a look; what takes
it out is a human saying `reviewed`. The flag predicate is COMPILED from its
single definition in `src/repositories/session_facets_pg.py`
(`any_flag_sql()`), never restated in the listing's SQL, so the queue and the
audit page cannot disagree about which conversations are flagged. The
companion states are `reviewed` and `unreviewed`, and `unreviewed` means
nobody has said either way — a session somebody tagged without reviewing is
still unreviewed.

### Saved views

A named filter set on `/admin/sessions`, per user:
`GET/POST /api/admin/sessions/views` and `DELETE /api/admin/sessions/views/{view_id}`.
A view stores every filter the page can apply — window, anchor, user, model,
surface, outcome, review state, tag, rating, errors-only, search term, sort —
and nothing else. The page offset is deliberately excluded: a view that opens
on page 3 of a list nobody has seen page 1 of is a bug report waiting to
happen. Capped at 100 per user, and saving a name that already exists
replaces that view (two identical names in a dropdown are worse than an
overwrite; a replacement is exempt from the cap, or a user at the limit could
no longer edit what they have).

**Applying a view lands on exactly what was saved.** A key the view does not
carry goes back to its default, never to whatever the operator had open — so
a view holding only `outcome` applies the default window, anchor and sort,
and shows the same rows to everybody.

The picker only claims a view while the filters still are that view: editing
any filter by hand, sorting, or resetting drops it back to `None`.

A view stores only values the page could apply: the search term is held to
the same length `/search` accepts, the sort to a column the listing can
actually sort by, and the window to the range `/list` takes. Storing
something outside those would save cleanly and fail on apply. Where a saved
value is legal but outside a control's own option list — a custom window, or
a user with no sessions in the window — the control gains that option rather
than quietly reading "Any" next to filtered rows.

Postgres-only (`session_saved_views`, migration `0144`, A3 ratchet); a
DuckDB-backed instance answers the typed `501` and the page hides the
control, the same way it hides the annotation filters.

The audit page's own saved views (`/api/admin/observability/views`,
`user_observability_views`) are a separate, older store and are untouched.
Sharing that one looked cheaper — until you notice it has a single
`UNIQUE (user_id, name)` namespace, so encoding the page in the stored name
makes an audit view somebody had already called `sessions:Failed` and a
sessions view called `Failed` the same row, and the second save replaces the
first. No escaping fixes that after the fact, because the ambiguity is in
rows that already exist. A scope is a column, and a column there would need
a `src/db.py` ladder step the A3 ratchet forbids — so saved views for this
page are a new table, which is what the ratchet asks for anyway.

## LLM call ledger — every call, priced once

`llm_calls` (Postgres-only, migration `0117_llm_observability`, A3 ratchet —
see *Dual-backend discipline* in `CLAUDE.md`) is the single place "an LLM
call happened" is recorded. The chat broker writes one row per forwarded
completion, and `trace_generation` (`src/observability/llm_tracing.py`)
writes one per server-side generation — the same call sites the OTel spans
above come from, wrapped at every one of: the four builder endpoints
(`entity_builder`, `mcp_builder`, `package_builder`,
`semantic_model_builder`), document fact extraction (including one row per
document result fetched back from a batch job), OCR, vision captioning, the
NER anonymizer, auto-title, chat readiness probes, corporate memory,
knowledge digests, table autodoc, ontology, the memory-curator profile,
session verification and the store guardrails — not only the two
`connectors/llm/` providers the older `llm_usage` ledger saw.

Each row carries the call's **context**
(`src/observability/llm_context.py`) — `workload` (the coarse kind of work:
`chat`, `agent_api`, `builder`, `extraction`, `corporate_memory`,
`knowledge`, `semantic_layer`, `anonymization`, `ocr`, `vision`,
`auto_title`, `readiness`, `store_guardrails`, `verification`, `admin_ask`,
`session_analysis`, `artifacts`, `wallet`, `personal_agent`, `chat_channels`, `agent_review`,
`issue_triage`, `home`, `voice_summary`, `voice_call`, `brain_score`; the vocabulary is `WORKLOADS` in that file),
`purpose` (a finer call-site label, e.g. `entity_builder_turn`,
`facts_extraction`, `digest`), `session_id`/`turn_id` for a chat call,
`user_id`/`agent_id` for identity, `job_id` when the call ran inside a
worker job, and `subject_id` — what the call is *about* (an entity id for a
builder, a document id for extraction, a session id for auto-title) — plus
the four token kinds, `cost_usd`, and `priced_as`: the rates the row was priced at
(`src/llm_pricing.py`), stored beside the figure so any row can be
re-derived rather than taken on trust. An unknown model prices at the same
`DEFAULT_PRICE` every other surface uses, and `priced_as` says so
(`price_key: default`). With the `llm_model_routing` switch on, an admin can
give such a model its own price in `ai.prices`; a row priced from it says
`price_key: admin:<model id>` (see [Admin-set prices](llm-routing.md#admin-set-prices)).
A call a model route sent to its cascade or to a fallback model carries
`route_hop` (`cascade` or `fallback`, null otherwise; span attribute
`agnes.route_hop`). A fallback is its own row beside the call that failed,
which keeps its `status` and `error_type` (see [Fallback](llm-routing.md#fallback)).

Brain Score runs write the `brain_score` workload with four purposes:
`derive_checks` (reading an expected answer when a question is saved),
`answer` (the model turns of a scored chat as the persona),
`answer_judge` (grading an answer against its expected answer) and
`diagnosis` (why a miss happened). A run's calls carry its `job_id`, so
`agnes admin telemetry llm-calls --job-id <id>` shows what one run cost; the
run's own cost figure sums the same rows.

### Reading it

```bash
agnes admin telemetry llm-cost                          # last 7 days, by workload
agnes admin telemetry llm-cost --by model --window 30d --json
agnes admin telemetry llm-calls --turn-id <turn-id>      # every call one turn made
agnes admin telemetry feedback --verdict down            # the thumbs-down queue
```

- `GET /api/admin/telemetry/llm-cost?window=1d|7d|30d|all&by=workload|agent|user|model|purpose`
  (`agnes admin telemetry llm-cost`) — grouped totals: calls, the four token
  kinds, `cost_usd`, `cached_input_share`, and `priced_models` (which
  model(s) the group's rows were actually priced at, so a figure is never
  taken on trust). `calls` counts only the calls that completed;
  `failed_calls` counts the ones that errored, `incomplete_calls` the ones
  that were interrupted before finishing, and `error_types` lists the distinct
  error types the group's failures carried. Tokens and `cost_usd` cover every
  call, completed or not, and `totals` carries the same `failed_calls` and
  `incomplete_calls`. A group whose calls all failed therefore shows
  `calls: 0` with its failures beside it, instead of passing for a free
  success.
- `GET /api/admin/telemetry/llm-calls?session_id=|turn_id=|job_id=|user_id=&limit=&before=&before_id=`
  (`agnes admin telemetry llm-calls`) — the detail rows for one turn, session,
  job or user, newest first, cursor by `created_at`. At least one of the
  four ids is required — this is a drill-down into one unit of work, never
  an unbounded dump of every call the instance ever made.
- `GET /api/admin/telemetry/feedback?window=&verdict=up|down` (`agnes admin
  telemetry feedback`) — the chat-turn thumbs queue, see *Feedback* below.
- `GET /api/admin/telemetry/shadow-runs?window=1d|7d|30d|all` (`agnes admin
  telemetry shadow-runs`) — how shadow runs on other models compared with
  the real agent runs, per setup and run length; see
  [Run review and shadow runs](agents.md#run-review-and-shadow-runs).
- `GET /api/admin/telemetry/llm-routes` and `.../llm-routes/preview`
  (`agnes admin telemetry llm-routes`, `llm-route-preview`) — which model each
  workload and purpose routes to, and an estimate of what one would cost on
  another model from its recorded token mix; see
  [Cost preview](llm-routing.md#cost-preview).
- `POST /api/admin/telemetry/route-compare` and `.../route-compare/{job_id}`
  (`agnes admin telemetry route-compare`) — replays a purpose's stored answers
  on another model and reports agreement and cost; its calls are in the ledger
  as purpose `shadow_compare`, see
  [Comparing before routing](llm-routing.md#comparing-before-routing).
- `/admin/telemetry` has an "LLM cost" section reading `llm-cost` by
  workload with a window selector, and the `agnes_llm_calls` table in the
  `agnes-usage` data package (own rows for a non-admin grantee, everything
  for an admin) reads the same ledger as an ordinary `agnes query` table.

**Personal-memory calls.** The calls made for a person's own memory — the
personal signal pass, the check a captured note passes before it is saved, and
the check that the conversation's own notes do not already say it
(`PERSONAL_PURPOSES` in `src/observability/llm_context.py`) — are recorded
with an opaque `personal:<random>` `subject_id` and no `session_id` or
`turn_id`, so neither the ledger row nor its span names the conversation.
Their rows are listed only to the person they belong to: `llm-calls` leaves
out another person's personal-memory calls, and so does `agnes_llm_calls` for
an admin, so an admin summing that table gets less than `llm-cost`. The
aggregates still count every call: `llm-cost` per user, per workload, per model
and in total is exact, and `by=purpose` (with the memory pipeline view) shows
the three purposes as one `personal_memory` group, so it gives cost and volume
but not how far a statement got. Migration `0371_llm_calls_personal_opaque`
applies the same to ledger rows recorded before; spans an OTLP collector has
already received are out of its reach.

**Personal-capture audit rows.** The audit actions that record what went into a
person's own memory (`OWNER_ONLY_ACTIONS` in `src/audit_events.py`:
`memory.personal_capture` and `standing_instruction.capture`) are listed only to
that person. `agnes_audit`, the Activity timeline with its facets and KPI cards
and the per-person activity page leave out another person's rows; the "active
users today" pulse and the usage summary's slow-actions list, whose rolling count
would otherwise show when one happened, do not count them. An admin viewing as
the person does not see them either. The rows carry the note id and its status,
never the signal, the turns or the conversation, and on Postgres migration
`0439_audit_capture_opaque` removes those ids from rows written before (DuckDB
app-state is frozen and keeps them). A call to a tool in `OWNER_ONLY_TOOLS`
(`remember_standing_instruction`) writes no `mcp.tool_call` or `chat.tool_call`
row naming the tool: the capture route's own owner-only row is its audit.

**Standing-instruction capture calls.** The model call that reads a person's
message for a standing instruction (`OWNER_ONLY_PURPOSES` in
`src/observability/llm_context.py`: `standing_instruction_capture`) keeps its
`session_id` and `turn_id`, so a session's total, the broker's run budgets,
workflow step figures and check runners count it exactly. Its row is listed
only to the person and to a holder of the transcript right for a conversation
they may read (one no knowledge repository was opened in; while super-admin
mode is off every admin holds that right): `llm-calls` and `agnes_llm_calls`
leave it out for anyone else, and for an admin viewing as the person. The
`ops_*` recent-call and recent-error views leave it out. Every aggregate
that splits by purpose (`llm-cost by=purpose`, the LLM routes page, the route
cost preview and the `ops_llm_daily` view) counts it under chat's ordinary
`completion` label, and the cost preview refuses to price it on its own, so a
rolling window shows chat spend moving, not an instruction being captured; the
totals are unchanged. The latest-chat-turn model on the server overview and a
turn's failure in product events leave the call out. The tool call that
triggers it (any tool in `OWNER_ONLY_TOOLS`) is not recorded as a usage event:
no `usage_events` row, and the session summary's tool counts and the daily tool
rollups leave it out, so every count still matches the rows it summarizes. The
person and transcript-right holders still see the call in the conversation.

All three read routes are admin-gated and resolve the ledger repository as a
FastAPI dependency, so a DuckDB-backed instance answers the typed `501
requires_postgres_backend` before any query parameter is even validated.

### One turn id, three tables

`chat_messages.turn_id`, `usage_turns.turn_uuid` and `llm_calls.turn_id`
carry the SAME id — the one ChatManager mints per delivered user message
(see *OpenTelemetry export* → *What is exported* below) — so the transcript,
the per-turn token table and the call ledger always agree on what one turn
was.

### Feedback

`POST /api/chat/sessions/{chat_id}/feedback` (`{turn_id, verdict: "up"|
"down", comment?, reasons?}`, where `reasons` is at most four of
`wrong_number`, `wrong_data`, `misread_question`, `hard_to_read` and only with
`down`, stored in `chat_message_feedback.reasons`, gated like the session's other routes — owner or a live
participant — and only for a turn the session's own messages carry, so a
caller cannot key feedback on another session's turn) writes one
`chat_message_feedback` row per `(turn_id,
user_id)` — a second submit updates it rather than piling up a second
opinion. Audited as `chat.feedback` (session, turn, verdict, reasons — never
the comment). The web chat renders thumbs on every completed assistant bubble
(the frame carries `turn_id`) and, on thumbs-down, a "What was wrong?" card
with the reasons;
read the queue with `agnes admin telemetry feedback` (never prints the comment
text in its table — use `--json` for that). The queue also lists external
outcomes reported for agent runs (`POST /api/v1/agents/{slug}/runs/{run_id}/outcome`),
labelled by `source='external_outcome'` and `user_id='external:<run_id>:<kind>'`.

### Suggested actions

Two server events on `usage_events` (`source='server'`): `chat.next_action.accept`
when a reader sends a suggestion chip (props: `session_id`, `turn_id`, `text`,
`source` model|memory, `item_id`, `edited`, `surface`) and
`chat.next_action.offer` when the chat serves a follow-up from corporate
memory (props: `session_id`, `turn_id`, `text`, `source: memory`, `item_id`).
The reader's own words are never recorded — only whether the chip text was
edited before sending. Read them with `GET /api/admin/telemetry/next-actions`
(`agnes admin telemetry next-actions`). Both are Postgres-only (the signal
keys on `turn_id`) and pruned by `retention.usage_events_days` like every
usage event.

### Editor assistant provenance

Each turn of the artifact editor's assistant writes `llm_calls` rows with
`workload=artifacts`, `purpose=editor_assistant_turn`, the person as `user_id`,
the working copy id as `subject_id` and the reservation id
(`artifact_editor_assist_spend.attempt_id`) as `turn_id`. One row is written per
provider attempt, so a retried call has several rows. The assistant settles a
turn at the sum of those rows only when every row recorded usage; otherwise the
turn stays charged at its reserved amount. See `docs/artifacts.md` → *Editor
assistant*.

### Extraction provenance

"Why did extraction pull the wrong facts" is answered by the `llm_calls`
rows with `workload=extraction`, `purpose=facts_extraction|facts_retry|
facts_batch`, `subject_id` (the document's own `corpus_files.id`) and
`job_id` — the worker job id `app/worker/runtime.py` binds onto the
context for the whole job, the same id `jobs.id` and `extraction_runs.
job_id` carry. Join on `extraction_runs`, not `facts_ingest_runs` — the
latter has no `job_id` column at all (`facts_ingest_runs` is keyed on the
ingest run's own id, a different unit of work than the worker job that
drove it). One `llm_calls` row per document call, so a wrong fact traces
back to the exact call, its model, its cost and, under policy, its prompt.

### Memory provenance

`agent_memories` gains `source_turn_id`/`source_message_id` (Postgres-only;
the DuckDB sibling accepts and drops them, the same pattern the
`chat_messages` cache-token columns already established) — `remember` fills
them from the live turn record at write time, so "why did this memory get
written" traces back to the exact turn and message that caused it.

The turn record `chat:turn:{session_id}` is never deleted at turn end, only
re-published with `ended_at` set, so it always answers with the session's
LAST turn — open or closed, however old. A write that happens outside any
live turn (an owner note through the API, a curator job) must not borrow
that last turn's identity just because one is still there to read:
`remember` stamps provenance only from a record that is BOTH still open
(`ended_at is None`) AND not newer than the write itself (the same
`started_at` freshness rule the broker applies to a late completion — see
*What is exported* below). A closed turn, a turn that started after the
write began, or a legacy record published before `ended_at` existed (no
such key at all, read as "unknown", never as "open") all get no provenance
rather than a wrong one.

### DuckDB-backed instances

`llm_calls` and `chat_message_feedback` are Postgres-only by construction
(A3 ratchet): on the frozen DuckDB app-state backend the three read routes
above and the feedback endpoint answer a typed `501
requires_postgres_backend`, spans are unaffected, and the ledger WRITES from
the broker and `trace_generation` are silent no-ops rather than a crash — a
measurement must never cost the call it observes.

### Retention

`retention.llm_calls_days` (default `0` = forever), pruned by the same
daily `retention-prune` job as the other trails above.

Routed dispatch intents follow the lifetime of their conversation, independently
of audit and physical-call retention. Deleting the conversation cascades to its
intents; pruning physical call records leaves their intents available to identify
incomplete accounting. Exports preserve known transcript usage and mark missing
cost evidence as partial or unavailable instead of replacing it with zero.

### Vertex billing labels

The ledger prices calls from token counts; Google's own bill is the other half.
Every Claude call an instance
sends to Vertex AI carries the `X-Vertex-AI-Labels` header (base64 of a JSON
object, the only form Vertex accepts for Anthropic models on `rawPredict` and
`streamRawPredict`; a `labels` field in the body is rejected), and every
Gemini generation call through `genai.Client(vertexai=True)` carries the same labels in
the request body, resolved per request inside the call's workload context. Vertex copies them into the `labels` column of the Cloud
Billing export, so one Vertex project shared by several instances can still be
split per instance:

| Label | Value |
|---|---|
| `agnes_instance` | `ai.vertex.request_labels.agnes_instance` when set (set to an empty value it removes the label), else a valid `instance.slug`, else `product_events.instance_slug`, else the host of `server.public_url` (`get_public_url()`) unless it is a loopback host; left out when none of them gives a name |
| `agnes_workload` | the call's workload (`chat`, `extraction`, `ocr`, ...): from the chat broker the workload of the completion it forwards, else `chat`; from every other caller the workload of the bound `LlmCallContext`, left out when none is bound |
| `agnes_hostname` | the host of `server.public_url` unless it is a loopback host; left out otherwise |
| `gcp_project_id` | the project id from the GCE metadata server (`project/project-id`); left out off Google Cloud |
| `gcp_project_number` | the numeric project id from the GCE metadata server (`project/numeric-project-id`); left out off Google Cloud |
| anything in `ai.vertex.request_labels` | the static value set there; `agnes_workload`, `agnes_hostname`, `gcp_project_id` and `gcp_project_number` cannot be set there |

**Every call to Vertex AI has a workload from the vocabulary.** The label's value is the call's
workload: the chat broker passes the workload of the completion it forwards (`chat` when it has no
context of its own), and every other caller, server-side Claude clients and Gemini through the
Vertex SDK, takes it from the bound `LlmCallContext`. A call made with neither goes out without
`agnes_workload`, and nobody can say which part of the application its spend paid for. The name is one from `WORKLOADS` in
`src/observability/llm_context.py`; a new kind of work adds its name there and to the list under
*LLM call ledger* in the same change. One path carries no labels at all yet: completions the broker
sends to Vertex over the OpenAI-compatible wire (`app/api/broker_openai.py`).

The five labels above the last row come first and are never cut by the
32-label limit; the static labels fill what is left, in key order. The
metadata server is asked once per process, in the background at startup when
`ai.provider` or `chat.llm.provider` is `vertex` or on the first labelled call otherwise, with a one-second
timeout and no proxy. An answer without the `Metadata-Flavor: Google` header,
longer than 256 bytes, or not shaped like a project id or a project number is
treated as no answer. The result is kept for the life of the process,
including "no metadata server": an on-prem or local instance sends no `gcp_*`
labels and logs no warning about it, and every other label is unchanged. Calls
made before that first answer arrives carry no `gcp_*` labels.

`src/llm_vertex_labels.py` builds the labels and holds every key and value to
Vertex's rules (lowercase ASCII letters, digits, `_` and `-`, at most 63
characters, a key starting with a letter, at most 32 labels): a character
outside them becomes `-` (`_` in a key), and a label left with no valid key or
value is dropped, because Vertex answers an invalid header with a 400 that
would fail the call. Labels are sent on every instance and no setting turns
them off; a `features.vertex_request_labels` value left over from the release
that gated them is ignored. Building the labels never fails a call and never waits for the network:
it reads only configuration (as every call does) and the cached metadata
answer, and an error there is logged and the call goes out without labels. The map is read on every call, so changing a value in Instance settings or through the
server-config API (the writable overlay) needs no restart; an edit to the
static `instance.yaml` base takes effect on the next reload or restart. The broker drops a header of
that name sent by a sandbox, so a label always
comes from the instance.

Before several instances share one Vertex project, give each an explicit
`instance.slug` (or `ai.vertex.request_labels.agnes_instance`):
the host fallback is sanitised, so two hosts that differ only in `.` versus
`-` would share one label.

The same labels also go out as one
`x-goog-agent-platform-observability-label-<key>: <value>` header each, on
the same Claude calls (broker and server-side clients), under the same
sanitising. Billing labels never reach the inference request
metadata log and observability headers never reach billing; with that log
turned on for the Vertex project (`inferenceEventLoggingConfig`), each
Claude request's token usage appears per `agnes_instance` and
`agnes_workload` in Cloud Logging (`aiplatform.googleapis.com/inference_request`,
under `jsonPayload.httpHeaders`) within about a minute, a near-real-time
cross-check of the billing export, which lags up to a day. The log keeps at
most 32 headers per request in alphabetical order, which these few labels do
not approach. The broker drops any inbound header with that prefix too.

Google allows each label key at most 1,000 distinct values over the billing
account's lifetime, which is why no label carries a user, session, agent or
turn id; those stay in `llm_calls`. Provisioned Throughput and batch
predictions ignore labels.

Calls that stay unlabelled: Gemini token counting (`count_tokens`, which
Google does not bill and whose config pydantic-ai builds without labels), the
OpenAI-compatible Vertex endpoint
(`.../endpoints/openapi`, used for non-Claude chat models on a named Vertex
provider through `app/api/broker_openai.py`), for which Google documents no
label support, and anything not on Vertex. The labels travel with the
Vertex client: where the operator's `ANTHROPIC_VERTEX_BASE_URL` environment
variable points a server-side Claude client at another endpoint (a private
Vertex endpoint or a proxy in front of Vertex; a multi-region `eu` or `us`
client pins Google's endpoint and ignores it, except the clients built by
`src/llm_client_select.py` and the chat readiness probe, which leave the
endpoint to the SDK), that endpoint receives the label headers along with the
request. The Gemini client follows the Google SDK's `GOOGLE_VERTEX_BASE_URL`
in the same way: an endpoint named there receives the labels in the request
body. A redirect from such an endpoint to another host carries the Claude
label headers there.

`tests/test_llm_vertex_labels.py` is a tripwire for ordinary new call sites: it
fails when a file outside the shared factory (`connectors/llm/vertex_provider.py`)
and the Gemini runtime (`connectors/llm/runtime.py`) constructs
`AnthropicVertex(` / `AsyncAnthropicVertex(` or a `google.genai` `Client`
(`genai.Client(`, `genai.client.Client(`, a direct `Client` import), passes
`vertexai=True` or `enterprise=True`, or holds a Vertex API URL. A new Claude client is built with
`create_vertex_client` or `create_async_vertex_client`, whose HTTP client sets
the label headers on every request. Aliases and other indirection are left to review.

## Browser activity

The browser reports what people do in the web app to the instance, and nothing leaves the instance. `app/web/static/js/client_diag.js` is loaded on every page and posts batches to `POST /api/telemetry/web-events` (at most 50 events per call, flushed every 15 seconds and when the page is hidden). Clicks and form submits share a budget of 120 per rolling minute, pageviews and timings one of 30; what is over the budget is dropped and the page keeps running, so a tab open for hours keeps reporting. Errors never count against the budget: each distinct one is sent once, at most 20 per page load. Each signed-in session or credential may send 30 calls a minute (the limit is per credential, not per IP, so people behind one proxy do not share it, and one account with several sessions has one bucket per session). Every event has its own random `id`, kept across retries, and the server stores an event with a given `id` once, so a batch resent after a dropped connection is not counted twice (an event without an `id`, from a page loaded before this existed, is accepted and stored as it is). On a `429` the page keeps the batch and retries after the `Retry-After` delay (30 seconds, doubling up to 5 minutes). On a network error or a server error it retries the same way; after three consecutive failures it drops each failed batch but keeps running, with the delay capped at 5 minutes, so a restart of a couple of minutes does not silence a tab. On `401`/`403` it stops for the page, and on any other `4xx` it drops only that batch and carries on:

- `pageview` when a page loads and whenever the path changes (a query string alone does not count);
- `action`: `click` on buttons, tabs, menu items and links, `rage_click` for three or more clicks on one element within a second, and `submit` for a form, each named by its test id, name, id or link path, and otherwise by the kind of element;
- `error`: a script error, a rejected promise or a failed request, each distinct one once per page and at most 20 per page load. A failed request's detail is stored as the method and the routed path (`GET /api/catalog/profile/:id`), without origin, query string or the id, so one endpoint groups as one error;
- `timing`: `page_load` once per hard load and `page_time`, the time the tab was visible on the previous path (time in the background does not count).

Each event carries a random id for the browser tab (`visit`, kept in the tab's session storage), the path without query string or fragment, and a few small fields (`name`, `detail`, `status`, `duration_ms`).

**What is stored.** When the app-state backend is Postgres and the `web_journey_metrics` switch (Instance settings, on by default) is on, every event is stored in the table `web_events` with the id of the signed-in user, so an admin can follow one person's visit. Retention is shared with the journey timings: `retention.web_journeys_days`, default 90 days. On a DuckDB instance, or with the switch off, nothing is stored and the endpoint answers `X-Agnes-Web-Events: errors-only` so the page stops sending the rest.

**What goes to the log.** Every `error` event, whatever the switch, becomes one `event: client_error` record (level `WARNING` for script errors, rejections and failed requests with a `5xx` or no answer, `INFO` for a failed request with a `4xx`) with `client_error_kind` (`error`, `rejection`, `fetch`), `client_error_message`, `client_error_status` and `client_error_path` (the page's route, not its raw path), and no user or visit id. Find them in Cloud Logging with `jsonPayload.event="client_error"`, or in Datadog on `@event:client_error`.

**How an admin reads it.** `GET /api/admin/telemetry/web-events?window=1d|7d|30d&user=<email or id>&limit=20` returns the busiest pages, where visits ended, errors, actions (rage clicks first), page load p50/p95 and, with `user`, that person's timeline, newest first. The CLI is `agnes admin telemetry web-events [--window] [--user] [--limit] [--json]`. Each read is audited as `usage.web_events`. Postgres only (typed `501` otherwise).

**What is not recorded.** Session replay, anything typed into a field, the text on a page, query strings and fragments. A click never records a label or a visible text, because a label can be a chat title. One visit is one browser tab, so moving between pages with a full reload stays one visit. A request the page cancelled itself is not an error. Deleting an account erases its browser events. An element inside `[data-no-track]`, the "Report a problem" dialog, a text area or an editable field is skipped.

## Web journey metrics — client-measured, no content, no user id

Phase 1 of #2951: the browser measures four web-chat journeys and posts
timings; the server stores them (Postgres-only, A3 ratchet) and an admin
reads aggregated p50/p75/p95 next to the other telemetry endpoints above.

The four journeys: `chat_load` (page load to interactive), `chat_new` (New
chat click to ready), `chat_open` (opening a past session to ready) and
`chat_first_token` (send to first streamed token). Each sample carries
`duration_ms`, `long_tasks` (count of >50ms tasks observed in the window),
`long_task_ms` (their summed duration) and `layout_shift` (summed
layout-shift value of entries without recent input) — a timing and a label,
nothing else. No message content, no user id, no session id.

`POST /api/telemetry/web-journeys` accepts 1-20 samples per call, same auth
as the chat API (a restricted/agent principal is refused), rate limited
30/minute per signed-in user, `extra="forbid"` so an unknown key is a `422` rather than a
silently-accepted smuggling channel. It returns `204` and stores nothing
when `features.web_journey_metrics` is off, and a typed `501
requires_postgres_backend` on the frozen DuckDB app-state backend — resolved
as a dependency, before the body is even validated, same pattern as the
next-actions/LLM-ledger routes above.

The `/chat` page stamps `data-web-journey-metrics="1"` on `<body>` only when
BOTH the switch is on AND the app-state backend is Postgres; the JS sends
nothing otherwise, so a DuckDB-backed instance never fires a request that
could only 501.

`GET /api/admin/telemetry/web-journeys?window=1d|7d|30d` (default `7d`)
reads the aggregate: `{window, journeys: [{journey, n, p50_ms, p75_ms,
p95_ms, long_tasks_mean, long_task_ms_p95, layout_shift_p75}], notes}`. A
journey with fewer than 5 samples in the window is still listed (its `n`)
but its percentiles come back `null` rather than being computed on a
handful of points, called out in `notes`. Admin-only, Postgres-backed only
(typed `501` otherwise), mirrored by `agnes admin telemetry web-journeys`.

### Retention

`retention.web_journeys_days` (default **90** — unlike the opt-in-only
knobs elsewhere in this document, these rows carry no content and no user
id, so a bounded default window is the safer default without needing an
admin to opt in first), pruned by the same daily `retention-prune` job as
the other trails above.

## Knowledge packaging — worker job, single-run, checkpointed

```bash
agnes admin knowledge packaging run                # enqueue a pass
agnes admin knowledge packaging status              # last run, running?, next due
agnes admin knowledge packaging status --json
```

Per-collection `knowledge.duckdb` artifacts (K3, #798) are rebuilt by the
`knowledge-packaging` worker job kind (LIGHT lane,
`app/worker/kinds.py::_run_knowledge_packaging`), not inline inside an HTTP
request. TCRD-296 synthesis C.15: it used to run synchronously behind
`POST /api/admin/run-knowledge-packaging`, bounded only by the scheduler's
own client timeout — a pass slower than that timeout let the next scheduler
tick fire a second, overlapping call, and two overlapping in-process runs
raced hard enough to OOM the app.

**Single-run.** The scheduler's tick (`SCHEDULER_KNOWLEDGE_PACKAGING_INTERVAL`,
default 15 min) still calls `POST /api/admin/run-knowledge-packaging`, but the
endpoint is now a thin, idempotency-keyed enqueue: a second tick while one run
is still `queued`/`running` gets back the SAME job id as a `409` (expected
under a fast cadence, not an error to page on) instead of starting a redundant
run. Belt-and-braces on top of that dedupe, the job handler also takes a
non-blocking Postgres advisory lock (`src.db_pg.knowledge_packaging_lease`,
no-op on the frozen DuckDB app-state backend, which is single-process by
construction) before running — a stray manual `POST /api/jobs` enqueue with a
different idempotency key skips cleanly instead of racing the in-flight run.

**Bounded and resumable.** One run is capped at a 20-minute wall-clock budget
(`_DEFAULT_KNOWLEDGE_PACKAGING_TIMEOUT_S`, a plain constant — the incident was
an *unbounded* run, not a mistuned number). `run_packaging_pass` checkpoints
`state.json` after every collection it finishes, so hitting the deadline
mid-sweep loses progress on at most the ONE collection in flight; the result
carries `interrupted_reason: "timeout"` and the next scheduled run picks up
where it left off (an already-recorded, unchanged fingerprint is a skip, not a
rebuild). Reads are bounded too: `build_artifact`/`corpus_fingerprint` page
through a corpus's chunks (`CorpusChunksRepository.list_for_corpus_batch`,
keyset-paginated by id) rather than materializing the whole corpus's rows —
including every 384-dim embedding — in one call.

**Role-split instances.** `POST /api/admin/run-knowledge-packaging` only
enqueues, so it answers the same on every process: an `api` replica that serves
the scheduler's call enqueues the job and a `worker` replica claims it, like the
other enqueue-only admin runs. A job nobody claims stays `queued`. Once a job of
a built-in row's kind has been due for more than an hour without a worker
claiming it, Built-in jobs (Admin › Service workflows, `agnes admin jobs
scheduled`, `GET /api/admin/scheduler/jobs`) shows that row's last result as
failed, "due since … and no worker has picked it up", instead of the last
finished run. The time is when the job became due: when it was queued, or for a
retry, when its backoff ended.

`GET /api/admin/knowledge-packaging/status` (`agnes admin knowledge packaging
status`) reports the last run's outcome — including
`built`/`skipped`/`pruned`/`errors`/`interrupted_reason`/`duration_s`/
`collections_total`/`collections_processed` — whether one is running right
now, and a best-effort `next_due` estimate read from the scheduler's own
durable last-run marker.

## Audit log volume — how much does audit logging cost you

The audit-coverage work (wave 1 + wave 2 of the audit-full-coverage plan)
moved `audit_log` from "whatever handlers happened to write" to "every
mutating route writes its declared action, and every sensitive read does
too" — a route with no explicit `log_safe()` call gets a row from
`AuditFallbackMiddleware` instead of writing nothing. That is a real
increase in write volume on a busy instance, so two things exist to make it
measurable and controllable rather than assumed:

- **`scripts/audit_volume_estimate.py`** — reads the last N days of
  `audit_log` (default 7) and reports rows/day overall, the top actions by
  volume, a projection of row count (and an approximate size, from sampled
  row byte sizes) at the configured `audit.retention_days`, and flags any
  single action responsible for more than 25% of rows. Run it against any
  instance's own `DATA_DIR` (or `DATABASE_URL` for a Postgres-backed one):

  ```bash
  DATA_DIR=/path/to/data .venv/bin/python -m scripts.audit_volume_estimate
  DATA_DIR=/path/to/data .venv/bin/python -m scripts.audit_volume_estimate --days 30 --limit 10 --json
  ```

- **`audit.sampling`** (`config/instance.yaml.example`) + `src/audit_helpers
  .should_sample(action)` — an opt-in, per-action sampling ratio. **Not wired
  yet:** the helper is implemented and unit-tested, but no audit write calls
  it, so configuring `audit.sampling` changes nothing today. Nothing is
  sampled by default; an operator who sees one action dominating the report
  above can configure e.g. `audit.sampling: {chat.tool_call: 0.1}` to keep 1
  in 10 rows for that action only. Sampling is **deterministic** (a
  per-action call counter, not `random`) so "1 in 10" is exactly true even
  on a low-traffic instance, and a security-relevant action (auth,
  RBAC/grant changes, secret rotation, admin configuration) must never be
  listed there — see the caveat next to the worked example in
  `config/instance.yaml.example`.

**Measured example.** The numbers below are a real run of
`scripts.audit_volume_estimate`, not an estimate written by hand — but the
source is a **local, synthetic seed**, not production traffic. Instance
shape: a fresh local DuckDB `system.duckdb`, seeded with a 14-day, ~150
rows/day mix modeling a small (~10-person) analyst team already covered by
wave 1's declared-action middleware — chat/MCP tool calls weighted
heaviest, catalog/query reads next, scheduler ticks and admin mutations
rarest (`retention_days` left at the default 365):

```
Audit volume report — backend=duckdb window=7d since=2026-08-22T20:34:08Z
  events_total=1054  rows_per_day=150.6
  retention_days=365  projected_rows_at_retention=54969
  projected size at retention: 17.0 MB (avg 323.4 bytes/row, sampled)
  ! dominant action: chat.tool_call = 27.9% of rows (>25%)

  action                                        count      pct
  chat.tool_call                                  294    27.9%
  mcp.tool_call                                   189    17.9%
  chat.question_answer                            147    14.0%
  query.local                                     112    10.6%
  catalog.list                                     77     7.3%
  activity.read                                    63     6.0%
  catalog.sample                                   42     4.0%
  catalog.schema                                   35     3.3%
  login_success                                    28     2.7%
  data.download                                    21     2.0%
  (10 more, each < 1%)
```

At this rate a year of retention projects to ~55k rows / ~17 MB — trivial
for either backend. What actually drives the total is chat/MCP tool-call
volume, not the wave-1/2 declared-action or read-ratchet middleware itself:
those add at most one row per otherwise-unaudited request, and most
instances' request volume is dominated by chat/agent tool calls that were
already audited before this work. A real production instance's actual
numbers will differ with its real traffic mix — run the script against your
own `DATA_DIR` rather than relying on the figures above; they exist to show
the methodology and a plausible order of magnitude, not to stand in for a
measurement of your instance.

Agnes writes one JSON object per log line and nothing else. There is no
telemetry sink to configure, no key to set, and no data leaving the host on
Agnes's account: whatever already collects the container's stdout — a
platform log service, a sidecar collector, `docker logs` — is the whole
pipeline.

## Structured logs

In production (`DEBUG` unset) every process installs a JSON formatter
(`app/logging_config.py`). One record per line:

| field | what it carries |
|---|---|
| `severity` | `DEBUG` / `INFO` / `WARNING` / `ERROR` / `CRITICAL` |
| `message` | the formatted log message |
| `time` | UTC ISO-8601 |
| `logger` | the module's logger name |
| `service` | `app`, `scheduler`, … — which process wrote it |
| `env` | `AGNES_DEPLOYMENT_ENV`, else `RELEASE_CHANNEL`, else `unknown` |
| `replica` | `hostname:pid`, for correlating across replicas |
| `request_id` | present when the line was written inside a request |
| `exc` | the formatted traceback, when the record carries one |

The names are the ones a collector looks for when deciding whether a line is
a structured entry or just text. Under this project's older `lvl`/`msg`/`ts`
every line arrived at its collector's default severity with the payload as
one opaque string — filterable by substring only, which is the same as
having no levels at all.

Anything a caller passes as `extra={...}` is promoted to a real field
alongside these, so numbers stay filterable instead of being formatted into
the message. Core fields win a name collision: an `extra` cannot relabel its
own line's `severity` or `service`.

In development (`DEBUG=1`) the same records render through `rich` with
colour and tracebacks instead.

### What is emitted, and from where

- **Unhandled exceptions** — the FastAPI 500 handler logs the exception with
  the request's method, path and `request_id`. Rebuild failures
  (`src/orchestrator.py`) and HTTP-job failures (`services/scheduler/`) log
  as `event: component_error` with the component named.
- **LLM calls** — every Anthropic / OpenAI-compat generation emits one
  `event: llm_generation` record (`src/observability/llm_tracing.py`) with
  `provider`, `model`, `latency_ms`, `input_tokens`, `output_tokens`,
  `prompt_chars`, `completion_chars` and `is_error`. Prompts and completions
  are **never** recorded — in this product they routinely carry customer
  data, and a log pipeline is the wrong place to hold it. Their sizes are,
  because a size is the part that explains a cost or a latency. For per-turn
  cost as a measurement rather than a sample, use *Chat cost* above.
- **Chat start failures** — when a chat cannot be made live (spawning,
  resuming, replacing or taking over its sandbox fails, or starting it for a
  waiting message runs past that message's start deadline), `app.chat.manager` logs one ERROR record with `event:
  chat_start_failed`, `chat_id`, `error_type` (for example
  `SandboxCapacityError` or `TimeoutError`) and `cause_type`, whichever
  surface asked: the web chat, a channel, an agent job. One record per failed
  attempt: a waiting message whose start keeps failing is retried and writes
  a record each time. Refusals that belong to one user or one conversation
  are not logged this way: the per-user concurrency cap, a missing session, a
  conversation the runtime refuses to run (changed plugins, awaiting import,
  a managed agent outside its workflow step, a revoked workflow step claim,
  an invalid action binding), a shutdown in progress, a refused companion.
  Speculative pre-warming is covered only for native runtimes and not when
  it runs out of its own time limit, and a storage error while verifying a
  conversation's plugin snapshot surfaces as a changed-plugins refusal, so it
  is not counted either. A waiting message that is already past its start
  deadline when the dispatcher first reaches it (a dispatcher backlog) is
  settled without a record. When a running conversation's runner is
  replaced (after a crash, a profile or collaboration change), a failed spawn
  is recorded, but a failure while installing the new runner or handing it
  its credentials is not. Alert on a count of these records over a short window to learn
  that users cannot start chats.

For Copilot web and API conversations, a fresh sandbox startup that takes at
least one second emits a `chat_timing_v1` record with `kind: cold_attach`,
the surface, and elapsed times from startup. The interval from
`workspace_lock_wait` to `workspace_lock_acquired` is time waiting for the
user's workspace lock. From lock acquisition to `workspace_worker_begin`
is dispatch and executor wait. Each Marketplace export records resolution
of the permitted plugin set and its contents' fingerprint, collection of
plugin files, and writing the packaged files. The ordered points show
whether this work took place in the personal workspace or in the session.
The record has no plugin names, file contents or chat text.

### Splitting traffic by environment

Set `AGNES_DEPLOYMENT_ENV` per deployment (`production`, `staging`, a
developer's name) and filter on `env`. It falls back to `RELEASE_CHANNEL`
and finally to the literal `unknown` — never absent, so `env != "production"`
keeps matching a deployment that forgot to label itself. The same variable
is what the host-side operator scripts (`agnes-watchdog.sh`,
`agnes-db-backup.sh`) read to tag their alerts.

### Shipping the logs somewhere

Nothing in Agnes decides this — it writes to stdout and stops. On the
GCE-hosted deployments the Terraform module wires it up, to one of two
destinations (a VM has exactly one, because Docker allows one log driver per
container): Google Cloud Logging, see [`gcp-logging.md`](gcp-logging.md), or
Datadog, see [`datadog-logging.md`](datadog-logging.md).

### Verifying the wiring

With `DEBUG=1`, `GET /api/debug/throw?kind=ValueError&msg=hello` raises after
authentication resolves, so you can confirm a real unhandled exception
reaches your collector with the request context attached. It returns 404
whenever `DEBUG` is unset.


## Prometheus `/metrics`

Every role process (api/gateway/worker; `all` in a single-process deployment)
exposes its own `GET /metrics` (`app/observability/metrics.py`) in the
standard Prometheus text exposition format. **Unauthenticated, internal-scrape-only** —
the same posture as `/healthz`/`/readyz` (see `app/api/health_probes.py`):
no auth dependency, deliberately outside `/api/*`. **Operators must not
expose this endpoint publicly** — put it behind the same
TLS-terminating-reverse-proxy / firewall boundary that keeps `/healthz` and
`/readyz` internal, and scrape it from inside that boundary only.

Every series carries `role` (the process's active `AGNES_ROLE`, or `all`)
and `replica` (`hostname:pid`) labels so a scrape can attribute a sample to
the process that emitted it. Whether it is then correct to `sum()` a metric
across replicas or take its `max()` depends on whether the underlying value
is genuinely per-replica state or a global value every replica happens to
sample identically — see the table below.

### Key series

| Series | Kind | Labels (beyond `role`/`replica`) | Scope | Correct cross-replica aggregation |
|---|---|---|---|---|
| `agnes_http_requests_total` | Counter | `method`, `path_template`, `status` | Per-replica | `sum() by (...)` — additive. Only its 5xx series are shipped to Datadog, as `agnes.http.requests.count`, without `replica`. |
| `agnes_http_request_duration_seconds` | Histogram | `method`, `path_template` | Per-replica | `sum() by (...)` (rate/histogram_quantile as usual) — additive. Shipped to Datadog as `agnes.http.request.duration.sum` and `.count`, without buckets. |
| `agnes_jobs_queued` | Gauge | `kind` | **Global.** Sampled at scrape time from the shared job queue — every replica reports the same value each scrape. | `max() by (kind)` — `sum()` N-counts the true depth by however many replicas were scraped. |
| `agnes_jobs_queued_capped` | Gauge | — | **Global.** 1 if the last scrape hit the bounded-scan cap (see the metric's own help text), else 0. | `max() by (...)` — same reasoning as above. |
| `agnes_jobs_oldest_queued_age_seconds` | Gauge | `kind` | **Global.** `now - min(created_at)` by kind, sampled at scrape time from the SAME bounded scan `agnes_jobs_queued` uses (no second DB hit) — every replica reports the same value each scrape. When `agnes_jobs_queued_capped=1`, the scan (ordered `created_at DESC`) may have scanned the true oldest row(s) out of its window, so this value can UNDERSTATE the real oldest-queued age — uncapped, it's exact. Absent for a kind with no queued jobs (same as `agnes_jobs_queued`). | `max() by (kind)` — same reasoning as `agnes_jobs_queued`; never `sum()`, which is meaningless for an age value and N-counts the same reading by however many replicas were scraped. |
| `agnes_jobs_running` | Gauge | `kind`, `lane` | **Per-replica.** In-process count of that replica's own currently-executing jobs. | `sum() by (kind)` — genuinely additive across the fleet. |
| `agnes_job_duration_seconds` | Histogram | `kind`, `outcome` | Per-replica | `sum() by (...)` — additive. Explicit buckets from 1s to 4h — Agnes jobs range from sub-second housekeeping to multi-hour BigQuery materializations, so the `prometheus_client` default buckets (top bucket ~10s) would collapse almost everything into `+Inf`. |
| `agnes_job_queue_wait_seconds` | Histogram | `lane`, `kind` | Per-replica; `role` only, no `replica` label. | `sum() by (...)` — additive. Seconds from when a job was due (the later of `run_after` and `created_at`) to its claim, observed at every claim off the queue, including a claim after a deferral or a failure retry (each re-queue sets a new `run_after`, so the wait counts from it, not from the job's first `started_at`). A crash-recovery reclaim of an expired lease is not observed. Buckets 0.5 s to 1 h. The one series that shows a lane falling behind after the fact. |
| `agnes_job_claims_total` | Counter | `kind` | Per-replica | `sum() by (kind)` — additive. |
| `agnes_job_failures_total` | Counter | `kind`, `reason` | Per-replica | `sum() by (kind)` — additive. |
| `agnes_worker_lane_active` | Gauge | `lane` | **Per-replica.** In-process count of busy concurrency slots in a lane. | `sum() by (lane)` — genuinely additive across the fleet. |
| `agnes_coordination_up` | Gauge | — | **Per-replica.** 1 if that replica's `coordination().ping()` succeeded at scrape time, else 0. | Don't sum — a fleet-wide health view wants `min()` (any replica down flags the fleet) or per-`replica` alerting, not a total. |
| `agnes_coordination_backend_info` | Info | `backend` (`memory`\|`redis`) | Per-replica (identical across a healthy fleet) | Informational only — join against other series by label, don't aggregate. |
| `agnes_readiness` | Gauge | — | **Per-replica.** Same value that replica's own `/readyz` reports. | `min()` for fleet-wide readiness (any not-ready replica should surface), or alert per-`replica`. |
| `agnes_sharepoint_content_stale_seconds` | Gauge | `connection_id` only, no `role`/`replica`; bounded to the 20 connections with the highest value, the rest as `other` carrying their maximum, so a stuck connection always keeps its own label (same bound on every `agnes_sharepoint_*` series) | **Global.** Sampled at scrape time from `sp_drives` (`_SharePointSyncCollector` in `app/observability/metrics.py`): seconds since the least recently synced managed drive of the connection committed a content round (`content_synced_at`; a drive with no round yet is left out and counted by `agnes_sharepoint_content_unsynced`). Present only while `sharepoint.enabled` is on and the read model is `document`. The 5-minute `sp-freshness-dispatch` polls every managed drive, so a healthy drive stays under about 10 minutes even when nothing changes; hours mean the content delta is not finishing. Shipped to Datadog as `agnes.sharepoint.content_stale_seconds`. | `max() by (connection_id)` |
| `agnes_sharepoint_content_unsynced` | Gauge | `connection_id` only | **Global.** 1 when a content-managed drive of the connection has not committed its first content round yet, else 0. Normal for minutes after a drive becomes managed; held for hours, the first round is stuck (a drive that is blocked from the start has no `content_synced_at` to age). Shipped as `agnes.sharepoint.content_unsynced`. | `max() by (connection_id)` |
| `agnes_sharepoint_acl_stale_seconds` | Gauge | `connection_id` only | **Global.** Same, for the permission stream (`acl_read_at`, else `delta_synced_at`, which only a successful walk or a permission round moves): how long revoked access may not be applied. Present while `sharepoint.enabled` is on. Shipped as `agnes.sharepoint.acl_stale_seconds`. | `max() by (connection_id)` |
| `agnes_sharepoint_crawl_stalled` | Gauge | `connection_id` only | **Global.** 1 when a running crawl of the connection, or one of its shards, is `stalled` by the same rule the admin UI uses (no checkpoint for `extraction.stall_after_s`, default 900 s), else 0. Absent while no crawl runs. A crawl that keeps its job lease but makes no progress shows here, because only progress writes `checkpoint_at`. Shipped as `agnes.sharepoint.crawl_stalled`. | `max() by (connection_id)` |
| `agnes_metrics_collector_errors_total` | Counter | `collector` | Per-replica | `sum() by (collector)` — additive; nonzero means a scrape-time collector (`jobs_queued`, `coordination`, `coordination_backend`, `readiness`, `sharepoint_sync`, `workflow_runs`) swallowed an exception instead of reporting — investigate, don't ignore. |
| `agnes_chat_first_token_seconds` | Histogram | `engine` (`runner`), `surface` (`web`, `slack_dm`, `slack_thread`, `teams_dm`, `api`, else `other`), `turn` (`first`\|`subsequent`) | Per-replica, observed by the process that owns the chat session. Carries `role` but no `replica` label, like the other histograms, to keep the series count bounded. | `sum() by (...)` — additive. Seconds from the turn being opened (`ChatManager._open_turn`) to the first `token` frame of the answer, once per turn, measured at the frame's arrival from the engine, before it is broadcast. `turn="first"` is the first turn opened on a live session (the sandbox is already spawned by then, so its creation is not included); a turn queued behind another starts its clock when it starts executing, not when it was sent. Buckets 0.5 s to 120 s, 1–5 s apart up to 30 s. Every turn that produces a token also logs its value once, at that token, rounded to the millisecond, as a JSON line with `event: chat_turn_start_latency` carrying `first_token_seconds`, `model_start_seconds` (null when no thinking frame is emitted), `engine`, `surface`, `turn`, `session_id` and `turn_id`. |
| `agnes_chat_model_start_seconds` | Histogram | same as above | Per-replica; `role` only, no `replica` label. | `sum() by (...)` — additive. Seconds from the turn being opened to the arrival of the first `activity` frame of kind `thinking`, once per turn. The docker runner emits no activity frames, so the series is normally absent; the gap between this and `agnes_chat_first_token_seconds` is the model's own time to first token. |
| `agnes_artifact_preview_queue_depth` | Gauge | `status` (`queued`, `running`) | **Global.** Artifact preview queue rows, sampled at scrape time. | `max() by (status)`; never `sum()`. |
| `agnes_artifact_preview_oldest_queued_age_seconds` | Gauge | — | **Global.** Age of the oldest queued preview row, 0 when none waits; keeps rising while the preview service makes no progress. | `max()`. |
| `agnes_artifact_preview_render_seconds` | Histogram | `outcome` | Per-replica | `sum() by (...)` — additive. |
| `agnes_artifact_preview_outcomes_total` | Counter | `reason` (`new_version`, `backfill`), `outcome` | Per-replica | `sum() by (...)` — additive. |
| `agnes_artifact_preview_recycles_total` | Counter | `reason` | Per-replica | `sum() by (...)` — additive. |
| `agnes_artifact_searches_total` | Counter | `mode` (`semantic`, `degraded`), `partial` (`true`, `false`) | Per-replica | `sum() by (...)` — additive. Artifact searches ranked by relevance; the share of `degraded` is the first abort figure of a `better_search` rollout. Shipped to Datadog as `agnes.artifact.searches.count`. |
| `agnes_artifact_live_phase_seconds` | Histogram | `phase` (`version`, `audience`, `hold`, `manifest`, `manifest_cache_hit`, `manifest_cache_miss`, `manifest_cache_wait`, `manifest_validate`, `manifest_validate_failed`, `viewer_cache`, `entitlement`, `fetch_gate`, `approvals`, `refresh_state`, `frame`; per-reader refresh runs: `refresh_admit`, `refresh_deps`, `refresh_handler_wait`, `refresh_handler`, `refresh_thread_start`, `refresh_setup`, `refresh_lease_wait`, `refresh_prepare`, `refresh_queue_wait`, `refresh_slot_wait`, `refresh_ready`, `refresh_entry_prepare`, `refresh_query`, `refresh_entry_finish`, `refresh_publish`, `refresh_pg_wait`, `refresh_certified`, `refresh_certified_join`, `refresh_fetches`, `refresh_commit`, `refresh_keep`, `refresh_finish`, `refresh_total`) | Per-replica | `sum() by (phase)` — additive for the live-data-state steps only. Time each step of answering an artifact's live-data state took, recorded only when the step ran; `manifest` covers `viewer_cache`, `entitlement` and `fetch_gate`, and the steps inside `manifest` also run for the artifact data routes. With `artifact_live_direct` on, `manifest_validate` is one observation per validation of an artifact version's query set, failed ones included, `manifest_validate_failed` one per validation that raised, `manifest_cache_hit` one per answer from the kept copy, `manifest_cache_miss` one per answer that was not (it covers `manifest_validate` and `manifest_cache_wait`), and `manifest_cache_wait` one per caller that waited for another request's validation; these overlap the steps they run inside and are not additive. What runs before `version` (the read-access check, the rate limit and building the live-data service) is not timed as a step: it is the rest of the route's `agnes_http_request_duration_seconds`. The `refresh_*` labels get one observation per per-reader refresh run when it ends: `refresh_admit` is `refresh_deps` + `refresh_handler_wait` + `refresh_handler`, the per-query labels (`refresh_queue_wait` through `refresh_pg_wait`) observe the run's sum over its queries, which run in parallel and overlap, and `refresh_pg_wait` overlaps every other phase, so the `refresh_*` labels do not add up to `refresh_total`. The per-run record is the `artifact.data.viewer_refresh_timed` audit row ([artifacts](artifacts.md)). Shipped to Datadog as `agnes.artifact.live_phase_seconds.sum` and `.count`, without buckets. |
| `agnes_artifact_viewer_ledger_accesses_total` | Counter | `consumer` (`reader_snapshot`, `refresh_viewer`, `agent_access`, `agent_unsupported`, `home_pins`, `monitoring`, `prepared_numbers`, `numbers_page`, `chat_grounding`, `render_trace`, `action_inputs`, `certified_input`, `unattributed`), `op` (`read`, `write`) | Per-replica | `sum() by (consumer)` — one count per attempt to read or write a per-reader live-data cache key (`artdata:`, `artvr-ledger:`, `artvr-r:`, `artcert:`, `artfetch:`), misses and failures included; a delete counts as a write. The consumer is the one the live-data service was built for (the reader host maps its data, refresh, numbers and prepared-numbers routes; a number trace and the filtered-run lookup behind it count under the feature that asked, `chat_grounding` or `render_trace`), or `certified_input` inside the certified-input cache. A direct open through the compute core reads and writes none, and neither does an agent read of a report that computes on read (`artifact_live_direct`); an agent read of a per-reader report the core cannot compute yet (MCP tool fetches, passthrough BigQuery under certified inputs) keeps the kept-result path and counts under `agent_unsupported`, so the counts per consumer are the burn-down of the per-reader result cache; `unattributed` stays at zero unless a new caller builds the service without naming its consumer. Shipped to Datadog as `agnes.artifact.viewer_ledger_accesses.count`. |
| `agnes_search_model_calls_total` | Counter | `endpoint` (`embeddings`, `reranker`), `result` (`ok`, `error`, `timeout`, `paused`) | Per-replica | `sum() by (...)` — additive. Search-time calls to the embedding and re-ranking models, Collections retrieval through the same endpoint included (not indexing, not the admin check); a call cut short by the search deadline counts as `timeout`, an answer the checks reject as `error`; `paused` is a search that skipped the model because it is paused after repeated failures. Shipped as `agnes.search.model_calls.count`. |
| `agnes_workflow_runs_open` | Gauge | `state` (`queued`, `running`, `waiting_for_approval`, `blocked`, `outcome_unknown`) | **Global.** Live root workflow runs that have not ended, sampled at scrape time from `workflow_runs` (`_WorkflowRunsCollector`). Shipped as `agnes.workflow.runs_open`. | `max() by (state)`; alert on `blocked` or `outcome_unknown` staying above zero. |
| `agnes_workflow_runs_oldest_open_age_seconds` | Gauge | `state` | **Global.** Age of the oldest open live run in each state, 0 when none: from its creation, and for `blocked` from when it became blocked (`blocked_since`). A blocked run fails after `workflows.blocked_run_max_minutes`, so `blocked` stays under that limit plus about 15 minutes; a run waiting for a person may age for days. Shipped as `agnes.workflow.runs_oldest_open_age_seconds`. | `max() by (state)` |
| `agnes_workflow_outcomes_unknown` | Gauge | none | **Global.** Writes of live runs whose outcome is unknown and waits for a person to settle it (`workflow_invocations.state = 'outcome_unknown'`). Shipped as `agnes.workflow.outcomes_unknown`. | `max()` |
| `agnes_workflow_sweep_duration_seconds` | Gauge | `role`, `replica` | Per-replica, set by the process that ran the last `workflow-sweep` job. The sweep runs every minute; a value near 60 means it no longer keeps up. Shipped as `agnes.workflow.sweep_duration_seconds`. | `max()` |
| `agnes_workflow_tick_duration_seconds` | Histogram | `result` (`done`, `waiting`, `abandoned`, `error`), `role` | Per-replica. One `workflow-run` job: one tick of a run. `abandoned` is a tick whose worker lost its lease; `error` one that raised. Shipped as `.sum` and `.count` (no buckets). | `sum(rate(..._sum)) / sum(rate(..._count))` for the mean tick |
| `agnes_workflow_schedule_slots_skipped_total` | Counter | `reason` (`paused`, `inactive`, `open_run`, `other`), `role` | Per-replica | `sum() by (reason)` — additive. Scheduled workflow slots the sweep did not start, each slot once; `open_run` means the previous run was still open, so a rising count is a workflow whose runs outlast their schedule. The activation keeps the latest one (`skipped_slot_at`, `skipped_slot_reason`, `skipped_slots`). Shipped as `agnes.workflow.schedule_slots_skipped.count`. |

Request-id → job log correlation (not a Prometheus series, but part of the
same observability wave): `app/job_correlation.py` stamps the originating
HTTP request's `request_id` onto a job payload at enqueue time
(`POST /api/jobs`, the sync-trigger endpoint, and the Jira webhook's
incremental-transform follow-up) and re-binds it into
`app.logging_config.request_id_var` for the duration of the worker's
handler invocation — every JSON log line emitted while that job runs
carries the `request_id` of the request that enqueued it, so a support
ticket's request id greps straight through to the async job that serviced
it, not just the synchronous response.

### Scrape config

The `mtier` Compose profile (`docker-compose.mtier.yml`) ships a
`prometheus` service (`deploy/prometheus/prometheus.yml`, 15s scrape
interval) that polls all four role containers by Compose DNS name
(`api1`/`api2`/`gateway`/`worker:8000/metrics`) plus a `cadvisor` service
(`gcr.io/cadvisor/cadvisor`, container-level cpu/mem/network metrics,
`cadvisor:8080`) — see [`DEPLOYMENT.md`](DEPLOYMENT.md) → *Multi-process* →
*Metrics (Prometheus)* for how to bring it up and the macOS Docker Desktop
caveat on cAdvisor's fidelity. A production deployment that doesn't use
this profile should scrape the same `/metrics` path on whatever ports each
role's `/healthz`/`/readyz` already answer on, at a similar interval.

Wherever a Datadog Agent with Docker Autodiscovery runs on the host (the
`customer-instance` Terraform module's `enable_datadog` installs one), it
scrapes the `app` container's `/metrics` itself. The check is defined by the
`com.datadoghq.ad.checks` label on the `app` service in `docker-compose.yml`,
so it ships with the image and changes with every auto-upgrade, with no
Terraform change or VM recreate; without an agent the label is inert. The
agent reaches the container over the compose `default` network
(`%%host_agnes_default%%`, i.e. a compose project named `agnes`, as on every
module VM under `/opt/agnes`), so no host port is needed behind Caddy. It keeps
these series, in two check instances in the label:

- the chat start-latency histograms, as `agnes.chat.first_token_seconds` and
  `agnes.chat.model_start_seconds` distributions plus their `.sum` and `.count`:
  `sum / count` is the exact mean, while percentiles are only as accurate as
  the bucket a value falls in, because the agent places each bucket's samples
  at about the bucket's lower bound;
- the SharePoint sync gauges `agnes.sharepoint.content_stale_seconds`,
  `agnes.sharepoint.content_unsynced`, `agnes.sharepoint.acl_stale_seconds` and `agnes.sharepoint.crawl_stalled`,
  tagged `connection_id`, in the same check instance as the chat histograms:
  a few series per SharePoint connection, at most 21 per gauge (the 20 highest
  values and `other`), none on an instance without one;
- the HTTP request series, as `agnes.http.request.duration.sum` and
  `agnes.http.request.duration.count` (tags `method`, `path_template`,
  `process_role`) and `agnes.http.requests.count` (the same plus `status`, 5xx
  only: `exclude_metrics_by_labels` in the label drops every status not
  starting with 5, so a count by route comes from `.duration.count`).
  `path_template` is the matched route template, so a dashboard reads latency
  and errors per endpoint. A page's first document load is labelled with the
  page's route from `web/pages/` (`/admin/users`, `/catalog/{table_id}`) even
  when the shell catch-all serves it; only a path no page matches stays
  `/{full_path:path}`. Navigation inside the web app makes no document load,
  so it shows up as the `/api/...` templates of the calls each page makes. The recorded duration is the time until the
  response headers are sent (the middleware stops the clock when the route
  returns), so a streamed body is not included; `sum / count` is the exact mean
  of that, including requests longer than the histogram's largest bucket
  (10 s). The buckets are not
  shipped: as a distribution they would cost five custom metrics per
  route-and-method combination and could not place anything above 10 s, while
  `.sum` and `.count` cost two. A busy instance has about 200 route-and-method
  combinations, so about 400 custom metrics plus the few 5xx series. No
  percentiles or maximum per endpoint. The `replica` label is dropped; every
  module VM runs one app process.

The `extraction-worker` service, when its profile is on, carries a label of its
own for the series that show the extraction lane: `agnes.jobs.running` (tags
`kind`, `lane`), `agnes.job.duration_seconds.sum` and `.count` (`kind`,
`outcome`), `agnes.job.queue_wait_seconds.sum` and `.count` (`lane`, `kind`)
and `agnes.job.failures.count` (`kind`, `reason`), all with `process_role`
`worker` and without `replica`. They show occupancy and completions, not
progress: a long healthy crawl and a stalled one look alike until one ends, and
with several extraction slots other jobs of the same kind keep the counts
moving. Telling a stalled job apart needs a scrape-time progress age, as
*Publishing a new metric* below describes.

The Prometheus `role` label is renamed to `process_role` so it does not collide
with the module's `role` (prod/dev) host tag. Every other series stays local.
Percentiles of the chat distributions are queryable only once they are
enabled on the metric in Datadog, which neither is. Per-turn values (to the millisecond, for
every turn that produced a token) come from the `chat_turn_start_latency` log
line above, which reaches Datadog with the container logs. See
[`DEPLOYMENT.md`](DEPLOYMENT.md) → *Host monitoring with Datadog*.

### Publishing a new metric

A series reaches a dashboard in three steps, each owned by a different place:
the process exposes it (this repository), the agent on the VM scrapes it (the
`com.datadoghq.ad.checks` label, also this repository), and a dashboard or
monitor reads it (the operator's own Datadog Terraform, never this repository).

**1. Expose it from the container.**

- Prometheus text exposition over HTTP, pulled by a scraper. No push: the
  agent runs with `use_dogstatsd: false`, and the app makes no Datadog API
  call and uses no pushgateway. The format is the contract; which scraper reads
  it (the Datadog agent on the module's VMs, Prometheus or an OpenTelemetry
  collector on-prem) is the operator's choice, which keeps on-prem parity.
- In a process that runs `app.main` (`app`, `extraction-worker`, any role):
  define the series in `app/observability/metrics.py` on that module's own
  `REGISTRY`, never on `prometheus_client`'s global default, and record it
  through a `record_*` function next to the existing ones so callers never
  import `prometheus_client`. It is then served at `/metrics` on port 8000
  with no further wiring. Add its row to *Key series* above in the same PR.
- A value that is a state of the database rather than an event of one process
  (a queue depth, the age of the oldest stuck item, the time since a sync last
  made progress) is a collector read at scrape time, like
  `_QueuedJobsCollector`: one bounded query, catches its own exceptions, bumps
  `agnes_metrics_collector_errors_total` and never raises. Every replica then
  reports the same value, so a dashboard takes `max`, never `sum`. This is the
  shape for "something stopped progressing" alerts: an event counter only
  says what happened, while a scrape-time age keeps rising while nothing does.
- A container that does not run `app.main` serves its own `/metrics` on a
  port reachable only inside the compose network. Never publish the port on
  the host and never route it through Caddy: `/metrics` is unauthenticated.
- Names are `agnes_<area>_<what>_<unit>` in base units (seconds, bytes), and
  counters end in `_total`.
- Labels take bounded sets only: never a user, email, session id, table id,
  URL or free text, and a value that comes from data goes through a bounding
  helper like `_bounded_kind`. In Datadog every distinct label combination is
  a separate, billed custom metric.

**2. Let the agent scrape it.**

The agent finds the check through Docker Autodiscovery in the
`com.datadoghq.ad.checks` label of the compose service in
`docker-compose.yml`. The label ships with the image, so a new series reaches
an instance with the release that carries it: no Terraform change and no VM
replacement.

- Add the series to the `metrics` allowlist of a check instance in the label,
  mapping the Prometheus name to the Datadog name without the `agnes.`
  namespace, for example
  `{"agnes_jobs_oldest_queued_age_seconds":"jobs.oldest_queued_age_seconds"}`.
  A counter's key drops the `_total` suffix (`{"agnes_job_failures":"job.failures"}`
  for `agnes_job_failures_total`); with the suffix the counter is not selected.
  Never a regex or `.*`: whatever is not on a list stays local, which is what
  bounds the custom-metric count. Use a new check instance only when the
  series needs different options than the existing ones.
- A counter arrives as `<name>.count`, a gauge under its own name. A
  histogram ships `.sum` and `.count` only (`"collect_histogram_buckets":
  false`) unless percentiles are needed and the label set is small, in which
  case `"histogram_buckets_as_distributions": true` as the chat start
  latency does. Drop labels the dashboard does not need with `exclude_labels`,
  and unwanted label values with `exclude_metrics_by_labels`.
- Every check instance keeps `"rename_labels":{"role":"process_role"}`, so the
  Prometheus `role` does not collide with the module's `role` host tag, and
  `"exclude_labels":["replica"]`.
- Every long-running service that serves `/metrics` carries its own label,
  with `"openmetrics_endpoint":"http://%%host_agnes_default%%:<port>/metrics"`:
  `%%host_agnes_default%%` resolves to each container's own address on the
  compose network `agnes_default` (the compose project is `agnes` on every
  module VM), so a scaled service is scraped once per container.
  `tests/test_datadog_log_collection.py` requires such a label, with an
  allowlist, on every service in `docker-compose.yml` that runs `app.main`.
- The label is JSON inside a YAML string. Check it with `docker compose config`
  and a `json.loads` of the value before pushing: an unparseable label drops
  the whole check, and the series already on the dashboards stop with it.
- On a VM, `sudo datadog-agent configcheck` shows the resolved check and
  `sudo datadog-agent status` its samples per instance under `openmetrics`;
  `curl -s localhost:8000/metrics` inside the container shows what is exposed.

The agent's own configuration (`infra/modules/customer-instance/files/datadog/`
and the module's `conf.d` list) changes only for what a label cannot do: a
host-level check, a check whose configuration carries a secret, or a container
matched by `container_exclude_metrics` (the oneshot migration and extract
containers, which live too briefly to scrape; report their outcome from a
long-running process instead). Turning on an agent subsystem that
`datadog.yaml.tpl` keeps off (DogStatsD, APM, remote configuration) needs
explicit approval first, because the agent is root-equivalent on the VM. A
module change reaches an instance only when it adopts the module version and
its VM is replaced (rule 14 in `CLAUDE.md`).

A deployment without Datadog scrapes the same endpoints and the label is
inert. The module's OpenTelemetry Collector (`otel_collector_enabled`,
[`otel-collector.md`](otel-collector.md)) is the second scraper today and works
the other way round: a static `prometheus/app` scrape of `127.0.0.1:8000` that
keeps every family except `*_created`. A new series on `app` therefore reaches
it with no change, and its cost is the backend's to bound; a series on any
other service does not, because only `app` publishes a host port, so that
service needs a scrape target in
`infra/modules/customer-instance/files/otel-collector/config.yaml.tpl`, which
reaches an instance like any module change. Whatever scraper comes next, the
Prometheus side stays as it is and only the discovery is added.

**3. Put it on a dashboard.** Dashboards and monitors live in each operator's
Datadog Terraform; for Keboola's instances see
[`docs/ecosystem-map.md`](ecosystem-map.md). A widget scopes on the tags the
module puts on the VM and narrows with `compose_service` and `process_role`.
A series that no dashboard or monitor reads is cost without use: ship it
together with the widget or monitor that needs it.

## API worker load

With the `worker_load_metrics` switch on (off by default,
[`feature-flags.md`](feature-flags.md)), every server process measures what its
own work costs and writes it to Postgres once every 10 seconds, the same way the
OTLP receiver keeps its outcome ledger: counters in memory, one upsert per open
minute, 7 days kept. Off, nothing new is measured: a request pays one flag
check in each of the two middlewares; each process still rereads the switch,
writes minutes it collected before the switch went off, and prunes hourly. Each process rereads the
switch every 10 seconds, so a change needs no restart; the write runs beside that
check, so a slow database never delays turning the measuring off. Pruning runs
hourly in every process whether the switch is on or off, so rows from an earlier
incident still go after 7 days. Postgres only.

Read it with `GET /api/admin/telemetry/worker-load` (`agnes admin telemetry
worker-load`, MCP `admin_telemetry_worker_load`), which sums a period, or from
the two tables for per-minute detail. `replica` is `host:pid:start`, one value
per process lifetime, as in `otlp_outcome_minutes`, so the two join on
`minute` and `replica`.

`worker_route_minutes`, one row per minute, process, method and route template
(never the raw path; an unmatched request is `__unmatched__`, an unusual method
`OTHER`; once a process holds 4,000 distinct minute and route cells that it has
not written yet, for example while the database is unreachable, further routes
are counted under `OTHER __overflow__` so no request is lost from the totals):

| Column | Meaning |
|---|---|
| `requests` | requests that ended in this minute |
| `wall_ms_sum`, `wall_ms_max` | time from the first middleware to the end of the response |
| `loop_cpu_ms_sum` | CPU the event-loop thread spent in the route's own task |
| `thread_cpu_ms_sum` | CPU worker threads spent on work this request handed them |
| `cpu_ms_max` | the most CPU (loop plus threads) one request used |

`worker_load_minutes`, one row per minute and process:

| Column | Meaning |
|---|---|
| `lag_samples`, `lag_ms_sum`, `lag_ms_max` | event-loop lag: how late a 250 ms timer fired, four samples a second; the mean is `lag_ms_sum / lag_samples` |
| `process_cpu_ms` | CPU of the whole process, every thread, from the operating system |
| `loop_thread_cpu_ms` | CPU of the event-loop thread alone |
| `background_thread_cpu_ms` | CPU of threads working for no request: jobs, background loops, work that outlived its request |
| `pool_acquires` | connections taken from the app-state pool |
| `pool_waits` | attempts, successful or timed out, that waited 1 ms or longer |
| `pool_wait_ms_sum`, `pool_wait_ms_max` | time from asking to holding a connection over every attempt, short ones included; it includes opening a new connection when the pool grows, and a wait that began before the switch was turned on counts only from then |
| `pool_timeouts` | acquisitions that gave up |
| `pool_in_use_max`, `pool_capacity` | most connections checked out at once, against pool size plus overflow (`-1` when the overflow is unlimited, `0` when the minute has no acquisition or timeout) |

### What CPU per route means

A worker runs many requests on one event-loop thread, so a clock read at the
start and the end of a request would count everyone else's work too. Two
things are measured instead, both with the CPU clock of the running thread
(`time.thread_time`), which does not advance while the thread waits for the
interpreter lock, a database or a socket:

- `loop_cpu_ms_sum`: the route's own task, innermost in the middleware stack,
  is timed step by step: every stretch between two points where it yields to
  the event loop. It covers routing, the dependencies, the handler and
  serialising and writing the response.
- `thread_cpu_ms_sum`: work a request hands to a thread through
  `asyncio.to_thread` or the threadpool that runs synchronous handlers and
  dependencies is timed inside that thread, whichever task of the request
  handed it over.

Both are measurements of every request, not samples. What they leave out is
measured too, per process and minute:
`process_cpu_ms - sum(loop_cpu_ms_sum + thread_cpu_ms_sum) - background_thread_cpu_ms`,
returned as `unattributed_cpu_ms`. It holds:

- the middleware around the route and the HTTP server itself (reading
  sockets, parsing, timers), which cost about the same for every route;
  `loop_thread_cpu_ms` minus the loop CPU of the routes shows how much of the
  event-loop thread that is;
- tasks a handler starts itself (`asyncio.gather`, a background task) and the
  server's own background loops on the event loop;
- event-loop CPU of a response body that the framework sends from a task of
  its own: a `StreamingResponse` or server-sent events under the ASGI 2.3
  spec the server speaks today, and the disconnect-aware file download. Work
  such a body hands to a thread is still charged to the request; a plain
  `FileResponse` body is sent from the route's task and is included;
- native threads a library starts on its own (a DuckDB query runs mostly
  there), so a query route's CPU is understated by that amount;
- threads started any other way (`loop.run_in_executor` directly, a library's
  own pool), and garbage collection, which is charged to whichever step
  triggered it.

A request is booked in the minute it ends, so a long request's CPU can land in
a later minute than the process CPU it belongs to; compare over several
minutes. A request that is still running when the switch changes stops being
timed and is not booked at all, so no CPU from a switched-off interval is
counted. Writes and prunes run with a 5-second bound on each SQL statement and on the
wait for one of the connections kept for work off the event loop; the pool's
own queue behind it waits up to `pool_timeout` (30 seconds by default), and
opening a new connection is bounded only by the driver's own timeouts. One
write runs at a time per process. A WebSocket is not measured; a streamed response counts until its
last byte.

## OpenTelemetry export — opt-in, one span per LLM completion

Agnes can ship traces to any OTLP/HTTP collector. It is off until an admin
names the collector, and both halves live in the instance:

- **Endpoint:** `observability.otlp.endpoint` in `instance.yaml`, editable in
  `/admin/server-config` → *Trace export (OTLP)*. The collector's base URL
  (`https://<collector>/<base-path>`); `/v1/traces` is appended. It must be
  https, with no credentials, query or fragment in the URL, and it is reached
  only through the SSRF-safe client (`src/net/ssrf_safe_client.py`): public
  addresses only, the connection pinned to the address it validated, no
  redirects — the vault headers are sent there, and an admin chooses it. A
  deployment can pin it with
  `AGNES_CONFIG_ENDPOINT_LOCKS=observability.otlp.endpoint=<url>` (the
  `customer-instance` module's `config_endpoint_locks`), like the other
  endpoints a server-held credential is sent to; the pinned value is what
  every process reads, and the field is read-only in `/admin/server-config`.
- **A collector on a private network** (in the VPC, a sidecar) needs that
  pin: the operator, not an admin, then chose where the headers go. A pinned
  endpoint may resolve to an RFC 1918 or IPv6 unique-local address
  (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`), and may be
  plain `http` — then to such an address only, never to a public one.
  Loopback, link-local (the cloud metadata address), multicast, reserved,
  the AWS instance-service range `fd00:ec2::/32` (its IPv6 metadata address
  among them) and IPv4-mapped forms of them stay refused, and the connection
  is still pinned to the validated address with no redirects. An https collector with a
  certificate from a private CA is not supported: the client verifies
  against the image's system CA bundle.
- **Headers:** the vault row `otlp/headers` (`k1=v1,k2=v2`, values
  percent-encoded, e.g. `Authorization=Bearer%20<token>`), set with
  the *Trace export* card in `/admin/server-config`, `agnes admin telemetry
  otlp-headers set` (hidden prompt, or one line on stdin) or
  `PUT /api/admin/observability/otlp-headers`. Write-only: nothing
  returns it. Without a row the export is sent without headers; a row that
  cannot be read or is not a valid header set pauses the export with a one-time warning rather than sending it without the
  credential.

```yaml
observability:
  otlp:
    endpoint: https://<collector>/<base-path>
```

**Checking it from the admin UI.** The same card has **Send test**
(`agnes admin telemetry otlp-test`, `POST /api/admin/observability/otlp-test`):
one synthetic span named `agnes.otlp.connection_test` (attribute
`agnes.test=true`, so a collector-side query can drop it) sent once, without
retries, to the endpoint above with the vault headers, through the same
egress guard and encoding as the exporter. The answer is the collector's
status, an egress-guard reason or an exception class, never an exception
message, which could quote a header value. Nothing is sent while the
endpoint is unset or the headers row cannot be read. The test is
limited to 20 an hour per client address. The card also shows the export
posture (`agnes admin telemetry otlp-status`,
`GET /api/admin/observability/otlp-status`): whether a collector is
configured, its host, whether the endpoint is refused, whether the headers are
set and readable, and the effective content-export policy below. The policy
is shown, never edited there: consent to export content is recorded in
`instance.yaml` only, and the recorded basis text is never returned, only
whether one exists.

Prompt/completion TEXT export is a separate decision — see *Content policy*
below. It is governed by `observability.content_export` in `instance.yaml`,
never by an environment variable; the old `AGNES_OTEL_CAPTURE_CONTENT`
switch is no longer read.

**Workflow spans.** With the `agent_workflows` switch on, the same export
carries two more span names, both created when the work reaches a terminal
state and backdated to the database times (`started_at` to `finished_at`;
a run that never started, such as one cancelled while queued, is a
zero-length span at its finish time):

- `workflow.run` for a run in `succeeded`, `failed`, `rejected` or
  `cancelled`; `workflow.step` for a step that finished (a step closed by a
  cancel included).
- Attributes, a strict allowlist: `agnes.kind`, `agnes.workflow.artifact_id`,
  `.version`, `.run_id`, `.root_run_id`, `.parent_run_id`, `.depth`,
  `.trigger_kind`, `.mode`, `.state`, `.duration_ms` (`.parent_run_id` and
  `.depth` are structural ids, never content), and for a step also
  `.step_path` and `.attempts`. Never a goal, label, error, output,
  destination, approval reason, name or email. The status is ERROR for
  `failed` and `rejected`, with no description.
- `duration_ms` is elapsed wall time, so a wait for an approval or a person
  counts. A nested workflow's run is its own span; `.parent_run_id` and
  `.root_run_id` join them. A step that only holds other steps (`do`,
  `fork`, `switch`, a nested workflow) records no start of its own, so its
  span is zero-length at its finish; the steps inside it carry the timing.
- A step that ran an agent carries a link (not a parent) to the agent
  session's first model-call span, read from `llm_calls`, not to the turn
  span (the turn's ids are not stored); without a recorded span there is no
  link.
- Spans are emitted after the state change has committed and are best
  effort: an exporter or collector failure is logged and swallowed and never
  fails or retries the run, and nothing is emitted while the
  `agent_workflows` switch is off (a cancellation finalised then exports
  nothing). A crash between the commit and the emit loses
  that span; nothing replays it. Nothing is read or emitted while no
  collector is configured.

**A change needs no restart.** Every process that carries the OpenTelemetry
SDK (the app, the scheduler, a collector — they share one logging entrypoint)
installs a tracer provider at start, whether or not a collector is
configured. A sampler checks the endpoint per span and drops the span while
there is none, so an instance that exports nothing pays for a non-recording
span only. The exporter resolves the endpoint and the headers per batch and
rebuilds its OTLP client when either changed, so setting, repointing or
clearing the endpoint and rotating the headers all take effect within one
batch (a few seconds) in every process. The log line
`otel: OTLP trace export sends to <host>` marks each new target; a
collector that refuses the batches shows up as the SDK's own
`Failed to export span batch` warnings.

**The instance is the only source.** The standard
`OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` and
`OTEL_EXPORTER_OTLP_HEADERS` variables are not read: an endpoint that is
unset, refused or unreadable means trace export is off, whatever the
environment holds. A deployment that still sets them can drop them; set the
endpoint and the headers as above instead. The `customer-instance` Terraform
module no longer writes them, and it writes `AGNES_DEPLOYMENT_ENV` for every
VM (the VM's name unless `deployment_env` says otherwise). The collector is
sent uncompressed protobuf with a 10-second export timeout, verified against
the system CA bundle, and a transient failure (a transport error, 408, 429
or 5xx) is retried with exponential backoff within that timeout, as the SDK
does.

### What is exported

- **One span per LLM completion that transits the chat broker**
  (`app/api/broker.py`) — every chat surface and every engine, because all of
  a session's LLM traffic goes through that one route. Named `chat <model>`,
  kind `CLIENT`, with the duration of the upstream call.
- **One span per server-side generation** wrapped in `trace_generation`
  (`src/observability/llm_tracing.py`) — every call site in *LLM call
  ledger* above (builders, extraction, OCR, vision, anonymization,
  auto-title, readiness, corporate memory, digests, autodoc, ontology,
  verification, store guardrails) — the same tracer, the same table.
- **One `agnes.chat.turn` span per delivered user message** (kind
  `INTERNAL`, opened by ChatManager) — `agnes.session_id`, `agnes.turn_id`,
  `agnes.user_id`, `agnes.agent_id`, `agnes.surface`, `agnes.workload`
  (`chat` or `agent_api`) — no message text. Closed with `agnes.tool_calls`
  and the turn's drained token totals and `agnes.cost_usd`. One
  `agnes.chat.tool <tool>` child span per tool call under it (`agnes.tool`,
  `agnes.args_hash` — the same digest the `chat.tool_call` audit row
  carries, `agnes.is_error`), ended by the matching `tool_result` — never
  the arguments or the result.
- **Completion spans open as children of the turn.** The broker reads
  `chat:turn:{session_id}` — a coordination record with a 24 h TTL that is
  never deleted at turn end, only re-published (with `ended_at` set) when
  the turn closes and overwritten outright by the next turn — and opens its
  completion span as a child of the stored context, even when the turn and
  the completion run in different replicas (the collector stitches the two
  on `trace_id`). A record whose own `started_at` is AFTER this completion
  began is refused rather than attributed — another message can start
  turn N+1 before turn N's completion returns, and the session's last turn
  is not necessarily the turn that made this call. With the coordination
  backend unavailable, or with no usable record, the completion span is a
  root span instead, `turn_id` is null on it, and everything else records
  as usual — degrade, never fail.
- **One `agnes.chat.feedback` span per thumbs submission**, carrying one
  event `agnes.feedback` (`agnes.verdict`, `agnes.has_comment`), parented
  under the turn's own span context when it is still the turn the feedback
  is about.
- **One `agnes.brain.step <step>` span per Brain loop decision** (kind
  `INTERNAL`, `src/observability/brain_step.py`): `fast_path`, `analyse`,
  `capture`, `propose`, `judge`, `store` and `page_placement`. It carries
  `agnes.brain.decision` (the step's outcome, such as `held` or `stored`),
  `agnes.brain.reason`, `agnes.brain.subject_ids` (the conversation,
  proposal and item ids, at most 50), the step's counts as `agnes.brain.<name>`,
  and `agnes.test_run_id` when a Brain Score run is bound. The model calls the
  step makes open as its children. Labels and ids only, never text; a span
  that cannot be opened or described never fails the step.

| attribute | on | carries |
|---|---|---|
| `gen_ai.system`, `gen_ai.request.model`, `gen_ai.response.model` | both | provider (`anthropic`, `gcp.vertex_ai`) and models |
| `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` | both | uncached input and output |
| `gen_ai.usage.cache_read_input_tokens`, `gen_ai.usage.cache_creation_input_tokens` | both | prompt-cache reads and writes, **separately** — folding them into `input_tokens` undercounts an agentic run by orders of magnitude (see *Chat cost*); generation spans carry these now too, not only the broker's |
| `gen_ai.response.finish_reasons` | broker | the stop reason |
| `agnes.session_id`, `agnes.user_id`, `agnes.agent_id`, `agnes.ticket_scope` | broker | which session, who ran it, under which agent; `llm` is the embedded turn engine, `main` the native sandbox |
| `agnes.workload`, `agnes.purpose` | both | the call's context (`src/observability/llm_context.py`) — coarse kind of work and a finer call-site label, so a builder turn, a corporate-memory extraction and an auto-title stop looking identical |
| `agnes.turn_id`, `agnes.job_id`, `agnes.subject_id` | both | the chat turn, the worker job, and what the call is *about*, when the context carries them |
| `agnes.upstream`, `agnes.stream`, `http.response.status_code`, `error.type` | broker | where the call went and how it ended |
| `agnes.response_bytes`, `agnes.stream_complete` | broker | how much of the response came back, and for a stream whether the model reached its stop reason — a client that walks away mid-turn leaves a span with no answer and no final usage, and this is what tells it apart from a lost export |
| `agnes.response_truncated` | broker | the usage was recovered from the stream's head/tail edges because the full mirror overflowed — tokens, cost and stop reason are still exact; only the content SUMMARY (never exported unless the policy allows it) was cut |
| `agnes.prompt_chars`, `agnes.completion_chars` | both | sizes of the exchange, never text |
| `agnes.cost_usd` | both | the price `src/llm_pricing.py` computed for the call, at the same rates the matching `llm_calls` row was priced at — a collector never has to re-implement the price table |
| `agnes.kind` | both | `completion` (the broker), `generation` (a server-side call), `turn`, `tool`, `feedback`, or `brain_step` |
| `agnes.tool_calls` | turn | how many tool calls the turn made, set when the turn span closes |

**Identity minimisation.** `agnes.user_email` is not exported on any span —
only `agnes.user_id` rides the span, which has a stable join value
off-instance the email never had. Fetching the email used to be the only
reason the broker read the session row for the native sandbox's `main`
scope on the span path, and it no longer does. A collector-side query that
already references the attribute is unaffected: a missing-key read comes
back `NULL` rather than an error, so the column simply empties.

The resource on every span is `service.name=agnes`, `service.version`,
`deployment.environment` and `service.instance.id` (`hostname:pid`) —
`deployment.environment` is the same `AGNES_DEPLOYMENT_ENV` /
`RELEASE_CHANNEL` label the logs carry, so one instance is one value in
both signals. `OTEL_SERVICE_NAME` and `OTEL_RESOURCE_ATTRIBUTES` override
any of them.

### Content policy — placement and consent

Prompt and completion TEXT leaves the instance only under a policy somebody
recorded — the same reasoning the logs follow (never carry it), extended
with WHO agreed and WHERE it goes. Three placement tiers, named in the
policy and in this doc:

- **T0, on-instance.** `chat_messages`, session JSONL, `llm_calls`. Always,
  under the customer's own contract.
- **T1, operator-controlled collector.** An OTLP endpoint the instance's own
  owner runs.
- **T2, third-party collector.** An endpoint someone else runs (the vendor,
  a SaaS). The code cannot verify which tier an endpoint actually is — the
  policy record makes the operator say it.

`config/instance.yaml`:

```yaml
observability:
  content_export:
    mode: off            # off | pseudonymized | full
    placement: operator  # operator | third_party
    basis: ""            # free text: contract clause, DPA reference, "internal dev instance"
    approved_by: ""      # a person, never blank unless off
    approved_at: ""      # ISO date — required; an undated approval is `off`
    workloads: []        # allowlist; empty = every workload once mode != off
```

Rules, enforced in `src/observability/otel.py` and
`src/observability/content_policy.py`:

- **A mode without a basis is `off`.** `capture_content_enabled()` returns true only when `mode != off` AND
  `basis`, `approved_by`, `placement` are ALL non-empty; an unfinished
  record is logged at WARNING at startup ("content export requested
  without a recorded basis; exporting sizes only") and treated as `off`.
- **`AGNES_OTEL_CAPTURE_CONTENT` is not read.** It used to be the whole
  switch; a deployment that relied on it must add the policy record above
  to export content.
- **The effective policy is logged once at startup** (mode, placement,
  approved_by, workloads) and written to the audit log as
  `observability.content_export` (a system action, content-free — the
  basis TEXT stays in the config file, only `basis_recorded: true/false`
  enters `params`), so the decision is in the trail rather than in
  somebody's memory.
- **`pseudonymized` runs every exported text through the instance
  anonymizer** (`src.anonymization.anonymize_markdown`, this instance's own
  pseudonym key and `rules_from_config()`) before it is exported — stable
  `EMAIL_<hmac>`/`PERSON_<hmac>`… tokens, so a collector can still tell two
  mentions apart without ever holding the value. `full` exports as today,
  unchanged. A pseudonymisation that cannot run (a missing key, an
  anonymizer failure) withholds the text — `export_text` fails **closed**,
  never falls back to the raw exchange.

Text rides two span **events** — never span attributes — in the
OpenTelemetry GenAI message shape (`[{role, parts}]` as JSON):

| event | attribute | carries |
|---|---|---|
| `gen_ai.content.prompt` | `gen_ai.prompt` | system prompt and conversation, tool calls and tool results included, binary blocks reduced to their type |
| `gen_ai.content.completion` | `gen_ai.completion` | the answer, re-assembled from the stream |

Events rather than attributes on purpose: a collector stores a span's
attributes as one JSON object with keys in alphabetical order, and an
agent turn's prompt runs to hundreds of KiB, so anything sorting after
`gen_ai.input…` — the answer, the usage — fell past every preview or size
cap downstream. With the text on events the attribute object stays small
and parseable however long the conversation is, and each side of the
exchange is its own record the collector can map, cap or drop
independently (in a Data-Streams style sink that means mapping the
`events` field to a column). Each event's text is capped
(`MAX_CONTENT_CHARS`, 256 KiB) and a cut is flagged on the span as
`agnes.content_truncated`; the sizes (`agnes.prompt_chars` /
`agnes.completion_chars`) are on the span whether capture is on or not.

**Content classes differ by workload**, and `workloads` (empty by default,
meaning every workload once `mode` is not `off`) lets the policy say so: an
operator can open `builder`/`corporate_memory` content for quality work
while keeping `chat` at `off`, because the two carry very different
content:

| workload | the prompt is | the completion is |
|---|---|---|
| `chat` / `agent_api` | the customer's conversation and data | the customer's conversation |
| `extraction` (facts, OCR, vision, NER) | the customer's document | a derived artifact (facts, proposals) |
| `builder` | an admin-authored draft plus candidate ids | a config patch |
| `corporate_memory` / `knowledge` / `semantic_layer` | employee notes, catalog text | derived notes |

Every content producer passes its own workload to the gate
(`capture_content_enabled(workload=...)` in `src/observability/otel.py`,
which reads `content_export_mode(workload=...)` in
`src/observability/content_policy.py`): a completion span's is the chat
turn's (or `agent_api` for an agent-bound call), a generation span's is the
ambient `llm_context`'s. A workload name the vocabulary does not know is dropped
from the allowlist and warned about at startup rather than kept, so a typo
cannot silently expand "only these workloads" into "everything". The
other direction is closed too: a `workloads` value that names nothing valid
(a typo-only list, a mapping) disables content export with a warning instead
of widening it, and a bare string (`workloads: chat`) is read as a one-entry
list.

## Conversation corpus export — for evaluation, under the content policy

Telemetry (above) is one span/row per LLM call, content capped, for "what did
this cost and where does it burn". The corpus export is a different product:
one COMPLETE record per chat session, every surface (web, Slack, Telegram,
agent API), built on-instance from what the instance already keeps
(`chat_sessions`, `chat_messages`, `llm_calls`, `chat_message_feedback`,
`agent_memories`) — for "why are the answers bad, at scale". A session owned
by a seeded system identity (the semantic drafter's headless auto-draft turns)
is not part of the corpus: `list_completed_between` leaves it out in the query
itself, so neither this export nor the chat-corpus facet extraction that pages
through the same assembly ever sees Agnes talking to itself. The push sink's
late-feedback sweep (`session_ids_updated_between`) carries the same predicate,
and `records_for_session_ids` refuses such a session on its own, so feedback
filed against one cannot re-introduce it.

### Shape

One record per session:

| field | source |
|---|---|
| `thread_id` | `chat_sessions.id` |
| `source` | literal `agnes` |
| `surface`, `agent_id`, `user_id` | the session — **never the email** |
| `deployment_environment` | the instance label the logs and spans carry |
| `conversation_start`, `conversation_end`, `duration_seconds` | first and last message timestamps |
| `turn_count`, `message_count`, `tool_call_count`, `tool_calls_sequence` | derived from messages and parts |
| `llm_run_count` | the session's completed (`ok`) `llm_calls` rows; failed and interrupted calls are not counted |
| `primary_model`, `provider` | taken from the session's completed calls, and null when every call failed |
| `total_prompt_tokens`, `total_completion_tokens`, `llm_cache_read_tokens`, `llm_cache_creation_tokens`, `total_cost` | summed over every `llm_calls` row of the session, failed and interrupted ones included; fallback to `chat_messages` token columns when no `llm_calls` row exists |
| `cost_status` | `ledger` (complete recorded accounting), `transcript` (legacy message-token pricing), `partial` (only a recorded subtotal is known), or `unavailable` (no priced subtotal is available). For incomplete routed accounting, `total_cost` is nullable and never becomes an assumed zero. Known token counts remain available. |
| `messages_json` | `[{role, content, turn_id, created_at, parts, by_other_person}]` — complete, tool_use and tool_result blocks included, in order. `by_other_person` is true when someone other than the session's owner wrote the message; it carries no email |
| `tool_calls_json` | `[{turn_id, tool_name, input, output, is_error, started_at}]` |
| `first_user_message`, `last_message_role`, `final_assistant_message_complete` | derived |
| `last_run_status`, `has_error`, `error_types` | the session's `llm_calls` statuses and error frames, plus the transcript's own last word (`interrupted` when the turn was lost, `cancelled` when a person stopped it — the second is not an error) — a call is `ok`, `error` (the upstream refused or was unreachable, or a streamed answer carried an in-band `event: error` frame, in which case `error_type` is the provider's own error type such as `overloaded_error`, `unknown` when it was not a short `[a-z_]` token, never the provider's message) or `incomplete` (a stream that returned HTTP 200 but never reached its stop reason, i.e. a half-delivered answer, whose `error_type` says who ended it: `stream_client_disconnect` when the client went away first, `stream_upstream_ended` when the upstream closed without finishing, `stream_incomplete` when that could not be told). Each cut stream also logs one content-free `broker: streamed completion cut` warning with the provider, model, bytes forwarded, that classification and the provider's error type, and `has_error` counts everything that is not `ok` |
| `feedback_json` | `[{turn_id, user_id, verdict, comment, reasons, created_at, updated_at, source}]` — `reasons` is the "What was wrong?" card's ticked reasons (empty when none); `source` is `user` (a person's thumb) or `external_outcome` (an agent run's reported outcome, `user_id="external:<run_id>:<kind>"`) |
| `memory_writes_json` | `[{memory_id, turn_id, status, content_length}]` — the memory's own content is never included, only its length |
| `content_mode` | `full` or `pseudonymized` — what this record's text went through |
| `exported_at` | |

### Under the content policy

Both the field table's content-bearing fields and the export as a whole are
gated by the same `observability.content_export` policy the OTel export
above obeys (mode/placement/basis/approved_by/workloads — see *Content
policy — placement and consent* above). A pull refuses
`403 content_export_disabled` — with a `reason` of `mode_off`, `no_basis`
or `workload_excluded` — when the policy is off, has no recorded basis, or
its `workloads` allowlist excludes `chat`. Under `mode: pseudonymized`,
`messages_json`, `tool_calls_json` and
`first_user_message` go through the same instance anonymizer the OTel path
uses, once at export time (never per span, unlike the telemetry above);
under `full` they export verbatim. `content_mode` on every record says
which happened, so a downstream consumer never has to guess. No new
retention: the export reads what `chat_messages` already keeps.

### Pulling it

By default the pull's upper bound lags by the same five-minute settle
window the push sink uses, so a turn still being written is left for a later
call; an explicit `until` is honoured exactly as given.

`GET /api/admin/conversations/corpus?since=&until=&surface=&agent_id=&format=jsonl|json&limit=&cursor=`
— admin-only, Postgres-only (a DuckDB-backed instance answers a typed
`501`), newline-delimited JSON by default, `limit` at most 500, a keyset
cursor on `(last_message_at, id)` returned as both the `X-Next-Cursor`
header and `next_cursor` in the JSON body (`format=json`). `since` is
required — a bare call is a `400 since_required`, not an unbounded scan of
every conversation the instance has ever held.

```bash
curl -s -H "Authorization: Bearer $PAT" \
  "$SERVER/api/admin/conversations/corpus?since=2026-01-01&limit=200" \
  | tee conversations.jsonl
```

`agnes admin conversations export --since 2026-01-01 --out conversations.jsonl`
mirrors it from the terminal, following the cursor across pages until
exhausted (`--json` writes one array instead). A data platform pulls this
with a generic HTTP extractor and a personal access token — the format is
deliberately transport-neutral, no vendor-specific client required.

Every pull writes one `conversations.export` audit row (`since`, `until`,
`surface`, `agent_id`, `count`, `content_mode`, `placement`, `delivery:
"pull"` — never the exported content itself).

### Pushing it

Set `observability.conversation_export.{endpoint, headers_secret_env,
interval_minutes, surfaces}` in `instance.yaml` to turn on a scheduled push.
A `conversation-export` worker job (LIGHT lane, one at a time — an
idempotency key plus a Postgres advisory lease acquired only once the config
and content-export-policy gates below pass, so an unconfigured or
policy-off instance never opens a database connection for it) reads a
Postgres-persisted watermark (`export_watermarks`, Postgres-only — a
`(last_message_at, id)` keyset position, not a bare timestamp, so the
trailing conversation of a run is never re-sent on the next tick, keyed by
a hash of `endpoint` + `surfaces` rather than one fixed row — repointing
`endpoint` or widening/narrowing `surfaces` therefore re-delivers the
whole corpus under the new configuration from a fresh cursor, so the
destination collector must upsert by `thread_id`), walks every
conversation completed since it, and POSTs newline-delimited JSON
batches (at most 200 records or 8 MiB per request — a single conversation
whose own line already exceeds 8 MiB is still offered to the destination,
since the export is "complete, never truncated" and there is nothing
smaller to send; if the destination refuses it the run steps over that one
record rather than stopping, counting it as `oversized_skipped` in the
audit row and naming it in the log, so one outsized transcript cannot block
every conversation behind it, and the pull endpoint — which has no batch
cap — still serves it whole) to `endpoint`, with the auth headers parsed
`OTEL_EXPORTER_OTLP_HEADERS`-style from the environment variable named by
`headers_secret_env` — the header value itself never sits in
`instance.yaml`. Because that request carries a secret and customer
conversations, `endpoint` is held to a narrow shape — an `https://` URL to
a named host (plain `http://` only to the loopback host, for a local relay)
with no credentials in it — and, when `AGNES_REMOTE_ATTACH_HOST_ALLOWLIST`
is set, its host must be on that list, the same egress control the
credentialed remote `ATTACH` uses; anything else leaves the sink off with a
warning rather than posting anywhere. `surfaces` narrows the underlying query itself, not just
what gets POSTed, so an excluded surface is never fetched at all. A
conversation is exported once its last message is at least 5 minutes old;
a thread that continues later is re-exported with the fuller transcript,
so the destination upserts by `thread_id`. Delivery is retried three
times (four attempts total, exponential backoff: 1s, 2s, 4s) on a 5xx or a
connection error; a 4xx (including 429) is never retried within a run and
leaves the watermark exactly where the last successful batch left it, to
be retried on the next tick rather than skipped or resent from scratch.
`interval_minutes` (default 60) sets the scheduler cadence; with `endpoint`
unset the scheduler has no such row at all. The same content-export policy
gates it: when the policy is `off`, has no recorded basis, or excludes the
`chat` workload, the job sends nothing and leaves the watermark alone
(warned once per process, not once per tick). Audited as
`conversations.export` with `delivery: "push"`, `count`, `refreshed` and
`endpoint_host` — never headers, never content. A run that fails
unexpectedly mid-walk is caught, logged, and audited with
`result: "failed"` and the exception's class name (never its message) —
the job itself never raises. On a DuckDB-backed instance the job is a
clean no-op.

The main watermark only ever advances past a `chat_sessions` row once, so a
thumbs-up/down (or a comment edit) filed on a turn AFTER its conversation
was already delivered would otherwise sit in `chat_message_feedback`
forever with nothing that ever revisits it — the delivered record's
`feedback_json` would stay empty for good. After the main walk, the same
run additionally sweeps for the session ids whose feedback changed since
the last sweep — narrowed by the same `surfaces` allowlist as the main walk,
pushed into the sweep's own query (a join against `chat_sessions`) rather
than filtered on the ids afterwards, so an excluded surface's feedback
neither ships nor consumes a slot in the capped page ahead of an included
surface's update — and re-delivers just those records through the identical
builder/batching/retry path (`refreshed` in the audit row, separate from
`count`) — the destination already upserts by `thread_id`, so a
re-delivered record simply replaces the stale one. This aux sweep tracks
its own, coarser watermark (same `export_watermarks` table, one row per
delivery configuration, suffixed `:feedback`) as a `(timestamp, session_id)`
keyset position exactly like the main watermark, and is capped at 500
session ids per run: when a page comes back full the watermark advances
only to the last id it actually scanned, so the NEXT run resumes the same
burst instead of jumping ahead and dropping everything past the cap; a page
that comes back short (the window is exhausted) advances all the way to the
run's own upper bound. A session the main walk already delivered in the
same run is never swept twice — its feedback at query time already rode
along in that record. Memory-status changes (`agent_memories`) are NOT
covered by this sweep: that table has no single "last changed" timestamp
column to sweep on, only separate `created_at`/`activated_at`/`archived_at`
markers for each lifecycle step.

## Operating numbers — the `ops_*` views

An instance computes a set of `ops_*` views of operating numbers about how it
runs, so whoever operates the host can see whether it is healthy without an
admin account and without reading its conversations, files or documents. The
only reader is the ops export below, which reads them server-side with the
application's own database rights; they are not registered tables, so
`/api/query`, `agnes query` and data packages do not reach them. Their column
lists are in the Alembic revisions under `migrations/versions/`.

| Family | Views (each prefixed `ops_`) | What they hold |
|---|---|---|
| Daily totals | `llm_daily`, `llm_user_daily`, `sessions_daily`, `actions_daily`, `active_users_daily`, `mcp_errors_daily`, `extraction_runs_daily`, `issues_daily`, `turn_outcomes_daily` | one row per UTC day (last 90 days) and a few labelled dimensions: LLM calls, the four token kinds (input, output, cache read, cache write), USD cost with its estimated cache share, provider, batch-priced calls and latency percentiles; session, tool and MCP counts; audited-action counts with distinct people; extraction and issue counts; `turn_outcomes_daily` counts chat turns per day by how they ended, with the turns that had a failed call and their cost, so totals do not depend on the window of `turn_outcomes_recent` |
| People | `users_summary` | one row: counts of people (human accounts: active, admins, new, pulled recently) and one total of all accounts |
| Recent lists | `llm_errors_recent`, `llm_error_links_recent`, `llm_calls_recent`, `cap_refusals_recent`, `turn_outcomes_recent`, `audit_errors_recent`, `sessions_recent` | the most recent calls, failures, chat turns and sessions, one row each, with opaque trace, span, turn, session, correlation and job ids; `llm_error_links_recent` joins a failed call to its turn and counts the calls of the same purpose around it, `turn_outcomes_recent` gives each turn's outcome, total call cost, model (`mixed` when its calls asked for more than one) and the four token counts (private conversations left out); no account, prompt or response |
| Analysed conversations | `facets_daily`, `facets_by_category`, `facets_by_failure_type`, `facets_by_sentiment`, `facets_by_source`, `brain_use_daily` | counts of conversations session analysis has analysed over the last 30 days, by task category, failure type, sentiment and source; `brain_use_daily` counts, per day, source and kind (`metric`, `glossary`, `memory`, `all`), the conversations judged for Brain use, those with an applying Brain definition, those whose answer used one and those that count toward **Brain definitions used and accepted** ([`session-analysis.md`](session-analysis.md#brain-definitions-used-and-accepted)); no conversation text, definition id or person |
| Company memory | `signal_counts`, `signals_recent`, `proposals_recent`, `memory_items_recent`, `memory_checks_active`, `memory_jobs_daily`, `memory_checks_daily`, `memory_signals_daily`, `memory_judgement_daily`, `memory_proposals_daily`, `memory_captures_daily`, `memory_capture_status_daily`, `memory_delivered_daily`, `memory_health` | the memory loop's counts, statuses and health, for organisation-wide memory only, with the sample size and cost of each proposal's latest check and, per day, how many check evaluations ended with both arms at 0 %; a person's own memory and agent notebooks are excluded, and no note text is carried |

Every table except `llm_user_daily`, the `account_id` column of `llm_calls_recent` and `cap_refusals_recent` is an aggregate or a list with no account id, e-mail address, path
or IP and no column holding a prompt, message, title, body or query text, and
none is scoped to a person. That is not the same as unlinkable. The opaque ids in the recent lists can be matched
against logs the operator holds, small cells are real (on an instance with one
active person, a day's totals are that person's numbers), and every text column
passes a label filter that accepts any short identifier-like text and turns
anything else into `other`, with some labels (tool, origin, model) reported by
clients, so a label is not guaranteed free of names. Calls made for a person's
own memory fold into one `personal_memory` purpose or are left out of the
lists; "people" are accounts of kind human, so service accounts are not counted
as people.

How this differs from the other ways numbers leave the instance:

| | Direction | What it carries | Default |
|---|---|---|---|
| Product events (`product_events`) | pushed by the worker to a receiver an admin enters | one metadata line per action; the person is a hashed id and an e-mail domain, or absent with `include_person: false` | off |
| OTLP traces | pushed to a collector the operator sets | one span per LLM completion; text only under the content policy above | off |
| Conversation corpus export | pulled by an admin, or pushed by the worker to an endpoint set in `instance.yaml` | conversation content, under the content policy above | the push is off; the pull is admin-only |
| Ops export (`ops_export`) | **pushed** once a day by the worker to a Keboola Storage bucket | operating numbers, plus version and health; every row tagged with the instance's name | off; an explicit off or a cleared token is never overwritten |

## Ops export

The `ops_export` switch (off by default) makes the worker push the operating
numbers of the views above. Once a day (`ops_export.interval_hours`,
checked by an hourly `ops-export` job that the scheduler registers while the instance is provisioned, by the operator's provisioning call or `agnes admin ops-export setup`; with an interval of a whole number of days a run is due at a fixed slot between 00:10 and 01:10 UTC, the minute chosen per instance name, so it starts by about 02:10 UTC with the previous UTC day closed, and any other interval is counted from the last attempt; a daily table's window reaches back to the UTC date of its last success, so a run less than a day after the previous one still re-sends that day) it reads the `ops_*` views with the
application's own database rights, takes each destination table's columns and
primary key from the Storage API, and for every table sends one gzipped CSV of
all its columns through the Storage import service: the daily tables are deleted
for this instance's recent days and re-sent, so a status that moved leaves no
stale row, and the snapshot and list tables are upserted (the `_active` list is replaced like a daily table). Each table has its own
watermark, so one failing table neither stops the others nor widens their
windows. Settings (`ops_export.endpoint`, `bucket`, `instance_slug`, `project_id`,
`interval_hours`, `window_days`, `include_recent`) are read on every run and the
token is the vault row `ops_export/token`. A token starting with `kbc_pat_` (a Keboola personal access token) is sent as `Authorization: Bearer <token>` with `X-KBC-ProjectId: <ops_export.project_id>` to both Storage hosts, so `project_id` is then required (`422 project_id_required` on provisioning and on `PUT .../token`; the run refuses with `reason=project_id_required`); any other token is sent as `X-StorageApi-Token`. Two tables are computed by the application rather than read from a view: `memory_impact` (one row a day: the 30-day success rate of conversations that were delivered a memory item against the comparison group, with its `basis`, plus the proposal counts) and `memory_impact_nodes` (the same counts per topic, category and theme, by opaque node id and never by name). `graph_size` is one snapshot row a day: the node, edge and claim totals and the number of documents with claims, summed over the collections from the maintained graph statistics, and `graph_enabled`, which is false when the graph is off (the counts are then zero); it carries no type names. `graph_reads_daily` is one row per day and `graph.search` action: the calls, the calls that returned no result, the median and 95th percentile of the result count, and the number of distinct people as a count, read from the audit rows that carry a `result_count` (written since 2026-11-02); it carries no query text, filter or id. `fast_path_daily` is one row per UTC day, corpus (`chat` or `analyst`) and detected language of the Brain fast path (`brain_fast_path`): messages scored and flagged, conversations scored and flagged, conversations where session analysis found a correction or a taught fact and how many of them the fast path flagged (`caught`), early analyses and how many found one, the model cost of those analyses in micro-dollars (`cost_micro_usd`) and the median seconds from the score to the early analysis; counts only, no text, thread or person. `search_index` is one snapshot row a day: whether the `vector` extension is installed (`pgvector_installed`), the Postgres major version, the embedding model name and dimension the document index uses, an estimate of the document chunks and of how many of them carry an embedding (the total from the table statistics and the share from a page sample of about 50,000 rows, so the share can be a few points off), and the percentage of artifact search sections that carry an embedding; it carries no text, id or person. A `basis` of `all_conversations` means no topic run was active and the comparison is not matched by topic. `llm_routes` is computed from the model-routing settings and the last 30 days of the `llm_calls` ledger and written as a snapshot on every run: one row per tier (`route_kind` `tier`, the tier name in `workload`, the `model` it resolves to) and one row per workload and purpose (`route_kind` `route`, with the `model` it routes to, its `cascade_model`, the `source` that chose it, and its `format_failures` and `escalations`); the table is sent only while `llm_model_routing` is on, and each run upserts one snapshot per UTC day (`as_of` is part of the key): a repeated run overwrites matching keys, and a route that disappeared stays in that day's stored rows; rows of earlier days are not removed. A row shows the routing when it was captured, not why past calls in `llm_daily` went to their model. A route appears only for a workload and purpose seen in those 30 days or configured explicitly. Turning the switch off stops new snapshots and keeps the old ones, and a missing snapshot can also mean a missing destination table or a failed export, so read `export_status` before concluding anything from its absence. `instance_chat` is computed from the chat settings and written as a snapshot on every run, one row: the chat engine (`harness`), the chat `provider` (`invalid` when it is not a registered provider; `harness` and `llm_provider` likewise outside their supported values), the `llm_provider` the engine's model calls go to, the `daily_spend_cap_usd` per person, `rate_messages_per_hour`, and whether the Copilot engine is on (`copilot_enabled`); the configured values, read from the instance settings on every run, so a setting changed since the gateway last started can show here before it applies; settings only, no key, account or text. `instance_switches` is written as a snapshot on every run, one row per registered switch (`app/switches.py`): its name, its `value` and its `default_value` as text (`true`/`false` for an on/off switch, the option or number otherwise; the resolved value is sent, so a malformed setting the resolver replaces with its default shows as that default, and a resolved select value outside the switch's registered options, which only a switch whose resolver skips the option check can produce, is sent as `invalid`, never as the configured text), and the `source` of the value: `overlay` (set in the admin settings), `yaml` (set in the static `instance.yaml`), `env` (an environment variable), `preset` (implied by another setting: the experience preset, or for an unset `home_dashboard` the look; the row carries the admin page's value, which is `true` only when the look is `on`, while under `preview` a person who opts into the new look can still get Home) or `default`. The capture compares the overlay file's inode, modification time and size before and after reading; when they differ (a save replaces the file) it tries again, three attempts in all, and a file created and removed again within one capture is not detected; when all three race, the table reads `failed` for that run, the other tables still upload, and the run counts as a failed run for the backoff and the pause after five failed runs. The value is the configuration as the exporting worker resolves it at capture time, the same way the admin feature-flags page resolves it; a switch that applies on restart can show its new value before the running process uses it, and an environment variable set only on another process is not seen. Each run upserts by `instance`, `as_of` and `switch_name`, so after a same-day upgrade a switch that left the registry keeps its earlier row for that day: read the rows with the newest `captured_at` per instance and day, the latest successful capture, and check `export_status` for a failed `instance_switches` run after the upgrade before treating it as the current registry. Switch values only, no other setting, key or text. `agnes_event` is the product-events outbox: while the ops export is on, `ops_export.include_product_events` is on (the default; an explicit off keeps them out), the `product_events` switch is on and `product_events.endpoint` is empty, each run claims up to 2000 unsent events at a time (at most 100 batches per run), uploads them incrementally with the primary key `instance` + `event_id`, and marks them sent only after the import succeeded, so a failed run leaves them for the next one and a replay is deduplicated by the key. Every event column of the product-events wire format is a column of the table (`attrs` as JSON text, an unknown `ok` as an empty cell); `include_person` nulls `person_id`, `email_domain`, the `object_id` of `user.*` events and `attrs.driven_by`. When a receiver endpoint is set the HTTP flush delivers instead and the table is not exported. A destination table that does not exist, or lacks an event column, leaves the events queued and reads `missing` or `failed` in `export_status`. The product-events status reports `stalled: ops_export_not_delivering` when the oldest queued event is more than two export intervals old and the table has not succeeded since, and `endpoint_not_configured` when the ops export is not provisioned or the opt-in is off. `llm_user_daily` is one row per UTC day, account, workload and model (the last 90 days) with the calls, the four token counts and the cost of the human account (`users.kind = 'human'`) that made them; calls with no person and calls of service accounts are left out. `llm_calls_recent` carries the same `account_id` (empty for those calls). `cap_refusals_recent` is the newest 2,000 refusals by the per-person daily spend cap (`chat_cap_refusals`, written by `enforce_sender_limits` for a human sender: time, `account_id`, the cap in USD, the amount spent that day, the surface and the chat engine); it is pruned with the `llm_calls` window and a purged account's rows are deleted. The account id is the instance's internal user id and never an e-mail address. Two more are computed from the audit log: `change_events_daily` (per UTC day, change kind and actor class: how many significant changes were made and by how many different people) and `change_events_recent` (the newest 500 such events, one row each, with a proposal id for a memory decision so it joins `proposals_recent`). The change kinds are configuration, agent, prompt, documents, data sources, semantic and memory review; the actor class is `own` (the person's e-mail domain is one of the instance's allowed domains), `outside` (any other domain), `service` (an automated or system identity, or an event with no actor), `unknown` (the person's account no longer exists) or `human_unclassified` (no allowed domain is configured); `distinct_actors` counts people only. Only counts, class names and the proposal id leave the instance: no e-mail address, user id, resource name, setting or prompt text. The last table of each run is `export_status`: one row per exported table with its `status` (`ok`, `failed` or `missing`), the `rows` it sent in its last run and its `last_success_at`, so a table with no rows in the window reads as `ok` with 0 rows and is told apart from one that failed. Status: `agnes admin ops-export
status`. It needs the Postgres app-state backend.

Every event is one JSON log line with a stable `message`, `logger=src.ops_export`
and low-cardinality fields: `ops_export_push_ok`, `ops_export_push_failed`
(`table`, `http_status`, `error_class`, `reason`, `tables_failed`, `paused`),
`ops_export_table_failed`, `ops_export_table_missing`, `ops_export_tick` (every
hourly check of a provisioned instance, with its `state`), `ops_export_disabled`
(the instance opted out: switch off or token cleared), `ops_export_skipped`,
`ops_export_overdue` (enabled, with a token, last success older than the interval
plus two hours), `ops_export_paused` and `ops_export_resumed`. Lines carry the
class and status of a failure, never a response body, a row or the token. A
failed run backs off 1, 2, 4, 8 then 12 hours; after five failed runs in a row it
is marked paused and keeps probing every 12 hours.

### Reading error rates from the events table

One definition, so every report of `agnes_event` reads the same:

| Rate | Rows | Counts as an error | Left out |
|---|---|---|---|
| Agent run failure rate | `event = 'agent.run_ended'`, `status` in the `attrs` JSON | `status = 'failed'` | `needs_attention` and `cancelled` are reported as their own outcomes |
| Tool call error rate, people | `event = 'tool.called'`, `actor_kind = 'person'`, with a known `ok` | `ok = false` | rows with an empty `ok`; calls by `actor_kind = 'system'` (service accounts) or `'agent'` are reported as their own rates |

`ok` is false for `failed`, `needs_attention` and `cancelled` runs alike, so a rate
from `ok` alone overstates failures. `needs_attention` does not mean the run failed:
it produced an answer, and an unattended tool approval was automatically denied
(`app/agnes_features/pages/technical.md`, *When an unattended run needs a person*). The
fix for a denied tool call is the agent owner's tool pre-approvals, not a retry; a plan
approval is never auto-approved, so a run that would otherwise succeed and asks for
one ends `needs_attention` whatever the pre-approvals say, while a run that already
failed stays `failed`.

A table that was filled by an earlier hand-made load as well as by the event
backfill can hold the same action twice under different event ids. A people metric
(active people, retention) is unaffected, because it counts distinct `person_id`.
For a count of actions, drop the row with the earlier `captured_at` when two rows of
one `instance` share `person_id`, `occurred_at` and `event`; two genuinely
simultaneous actions by one person can still collapse into one, which is rare at
millisecond resolution.

## No telemetry vendor

Agnes sends nothing to a third-party analytics or error-tracking service, and
has no key for one. The OTLP export above goes only where the operator
points it, with the operator's credential, and is off until they do. The ops
export above is the separate, opt-in push of operating numbers to a Storage
bucket. An
optional integration with a hosted product-analytics vendor existed until
0.96 and was removed (see `CHANGELOG.md`): it was off on every deployment,
it never saw the failures that mattered — a handled error is not a 500, so
it was never captured — and it asked operators to ship prompts and session
replays off-host to get numbers the log pipeline already carries. What it
did well, LLM call metadata and an environment label, is above, in logs
and, opt-in, in traces.
