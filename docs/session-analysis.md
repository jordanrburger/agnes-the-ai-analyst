# Session analysis (conversation facet extraction)

Turns every conversation an instance holds — web chat, Slack, Telegram, the
agent API, and uploaded Claude Code analyst sessions — into a small set of
structured, PII-free facets: what the user wanted, what category of work it
was, whether it succeeded, and how it failed when it didn't. The aggregate
lives at `/admin/session-analysis` under Activity. Each verdict also
rides the row it belongs to on `/admin/sessions`: an **Outcome** column,
filterable (`succeeded` / `failed` / `unknown`), whose chip links back to the
full facets here — and the facet drawer here links out to that session's
transcript. Which corpus a listing row reads is decided by the export's own
signature, the same test `services/session_processors/facets.py` uses, so the
two pages cannot disagree about who owns a conversation — and the verdict
FILTER is an `EXISTS` join on that same `(source, thread_id)` key inside the
listing's own query, so it windows exactly like the rows it filters. Design rationale:
[`superpowers/specs/2026-09-14-session-analysis-facet-extraction-design.md`](superpowers/specs/2026-09-14-session-analysis-facet-extraction-design.md).

On by default and kept as a kill switch: `session_analysis.enabled: false` in
`instance.yaml` turns it off — see [Configuration](#configuration) below.

Who reads it: facets, summaries and topics are derived from conversations, so
with super admin mode on the page, its API routes and the CLI need Transcript
access (the `/audit` panel needs Audit log access instead), and starting a run
or editing the taxonomy needs admin as well. With the mode off, admins read it
as before. See [RBAC.md](RBAC.md#super-admin-mode).

## The two corpora

Facet extraction reads from two independent sources, both normalized into
one shared input shape (`src/session_analysis/record.py::ConversationRecord`)
before anything else happens:

- **`chat`** — conversations recorded in Postgres `chat_sessions` /
  `chat_messages`, covering every chat-shaped surface (web chat, Slack,
  Telegram, the agent API) — minus sessions owned by a seeded system
  identity (the semantic drafter's headless auto-draft turns), which
  `list_completed_between` excludes in SQL so no LLM call is ever spent on
  Agnes talking to itself. Walked incrementally by the `session-facets`
  worker job (`app/worker/kinds_session_facets.py`), which pages through
  `src.conversation_export.iter_conversations` — the same assembly the
  conversation-export push sink uses — resuming from a durable watermark in
  `export_watermarks` under the sink name **`session_facets:v{PROMPT_VERSION}`**
  (today `session_facets:v2`), not a bare `session_facets`. The version
  suffix is deliberate: a `PROMPT_VERSION` bump must re-walk the corpus from
  the beginning, and it gets a fresh watermark row rather than rewinding the
  old one — so a rollback resumes where that generation left off instead of
  re-paying for the whole backlog. Inspect or reset the row for the version
  you are actually running.
- **`analyst`** — Claude Code session JSONL uploaded from analyst laptops
  (`agnes push`). Walked by `FacetsProcessor`
  (`services/session_processors/facets.py`), a `SessionProcessor` on the
  existing session-pipeline framework, so it inherits that framework's
  per-`(processor, session_file)` state, content-hash idempotency and
  `version`-bump backfill unchanged.

  Only `user` and `assistant` lines (and the legacy top-level
  `tool_use_result`) become messages, plus one kind of `attachment`: a
  message queued while the assistant was busy (`queued_command` in prompt
  mode). Claude Code records those only as attachments, so without this a
  correction typed mid-task never reached the facets. A queued message the
  person typed (origin `human`, or no origin and no leading tag) becomes a
  `user` message and counts as a turn, including a repeat of an earlier
  message: no id ties a queued message to a user line, so the two are never
  treated as one. A queued message with no origin that starts with other
  markup is dropped; a person's own text that starts with markup and is
  marked human is kept.

  Claude Code also delivers text nobody typed as user prompts: task
  notifications, messages from other agent sessions, CI-monitor and
  side-session events, compaction summaries and skill bodies. Telemetry has
  no flag that tells them apart, so every `user` line and queued message goes
  through one classifier, `prompt_author` in
  `services/session_pipeline/lib.py`, which usage counting uses too. It first
  removes `<system-reminder>` and `<local-command-*>` blocks anywhere in the
  text outside fenced code and keeps what the person wrote around them. A message from another
  agent session (origin `peer`, or text that starts with one of
  `PEER_PROMPT_PREFIXES`: `<cross-session-message>`, `<agent-message>`,
  `<teammate-message>`, a side session's opening brief) becomes an
  `other_session` message with its wrapper tags removed: it is shown to the
  model but is not the person's words, so it is never a turn, never a
  fast-path window and never user evidence for a memory signal. Anything
  else nobody typed is dropped: `isMeta` lines, origins other than `human`,
  and text that starts with one of `INJECTED_PROMPT_PREFIXES`. A brief another
  agent wrote and the person pasted as their own prompt carries none of these
  marks and stays a `user` message. The record counts the prompts the
  classifier dropped or relabelled (`reattributed_prompts`); an analysis of
  such a conversation made before the first one under this classifier
  (watermark `session_facets:prompt_author`) shows as stale in the admin
  view instead of faithful.
  Sessions the telemetry store owns are rebuilt from store events, and
  importing a transcript into the store does not keep attachments yet, so for
  those sessions queued messages are still missing. Every other line Claude Code writes
  (other `attachment` kinds, `last-prompt`, `cost-state`, `summary`,
  `file-history-snapshot`, …) is bookkeeping, so it never sets
  `message_count` or `last_message_role`. A transcript with no user or
  assistant text at all is skipped before the LLM call and stores no row. The
  runner still marks the file processed, so it is looked at again only when
  its content changes. Older `agnes push` clients uploaded such bookkeeping-only files,
  and this check keeps them from being billed and counted as failed "other"
  tasks. Migration `0288` deleted the rows they had already produced
  (analyst, zero user turns, a last message that is neither user, assistant
  nor tool, no memory signal or proposal evidence attached). Rows extracted before this change keep their old
  `message_count` and `last_message_role` until the conversation is
  re-extracted.

  The analyst corpus has a second producer: Claude Code and Codex sessions
  received over OpenTelemetry and stored in `client_sessions` /
  `client_session_events` (see
  [the telemetry ingest spec](superpowers/specs/2026-10-03-session-telemetry-ingest-design.md)).
  `services/session_processors/facets_store.py` reads them. It is a third thin
  driver: it rebuilds the transcript lines with
  `src/session_telemetry/legacy_turns.py` (main thread only; subagent rows are
  left out, so the transcript matches what an uploaded file holds), maps them
  with the same `record_from_turns`, and hands the record to
  `FacetsProcessor.analyse`, the same cache check, extraction, upsert and
  memory capture the file driver uses. The row is `source='analyst'`, keyed
  by the Claude Code (or Codex) session id, the same key an uploaded file of
  that session would get.

  - **Candidates.** A store session with telemetry, a usage projection
    (`legacy_key`) and an owner, quiet for 30 minutes (`last_received_at`),
    so an active session is not billed every tick, whose current revision
    the ledger has not recorded. The query returns only those, oldest
    first, so a steady stream of new sessions cannot keep an older one
    waiting forever. Unowned sessions wait until an admin assigns their
    client identity.
  - **Prompt logging off.** With prompt logging off, the client still sends
    the prompt and reply events, with a placeholder for the text: Claude Code
    (measured on 2.1.318) sends `<REDACTED>` for the prompt and the reply,
    and Codex (0.166.0) sends `[REDACTED]` for the prompt. The store pass
    treats either value as no text, so a session made only of placeholders
    holds no conversation and costs no call.
  - **Claimed owners feed no organization memory.** A session attributed on
    the client's own word (`owner_source = 'client'`: a shared token and the
    client's `user.email`) gets facets, but its knowledge signals are dropped
    before the row is stored and no memory signal is captured from it.
    Memory comes only from an owner a token, an upload, an admin assignment
    or `agnes.user` vouches for. When such an owner later arrives, the
    session's revision changes and the next pass captures its signals.
  - **Ledger.** `session_processor_state` under the processor name
    `facets-store`, keyed by `legacy_key`, with the fingerprint
    `r<revision>:<owner>` and the facets `version` inside it. Any write to
    the session bumps `revision` and re-offers it, and a prompt-version bump
    re-offers every store session once. A re-offered revision is rendered
    again, even when `conversation_end` did not move: a late event or a
    merged file can add an earlier turn without changing the end, and the
    conversation cache alone would keep the old facets. After a store
    session is analysed, its fingerprint also carries `#t<hash>`: a SHA-256
    of the model, the session's `owner_source` and the exact prompt sent to
    the model (the platform metadata and the clipped transcript). The owner
    source is in it because it decides whether the extraction feeds
    organization memory. A later revision is recorded at no cost, with no
    call, when all of these hold:
    - it renders the same prompt, for the same owner, owner source and model;
    - it is at a current prompt version;
    - it is not marked private, checked again just before the skip;
    - its facet row is still there and belongs to the session's owner.
    A merge that adds no text therefore costs nothing. An earlier turn, a new
    tool error, a changed model, an owner who becomes verified or a new prompt
    version still changes what is checked, and pays for a fresh call. A skipped revision still moves the
    facet row's `conversation_start`, `conversation_end`, `total_tokens` and
    `total_cost` to the new record's, unless the stored row ends later or was
    re-extracted after the skip read it, so date windows place a merged
    session where its file puts it.
    `ledger_fingerprint` in `facets_store.py` is the one parser of these
    values. A failed call records no
    hash, so the next revision is extracted. Purge, file retraction and key
    adoption clear the row through the store's own `legacy_key` cleanup.
  - **One source per conversation.** When the store holds a session, the
    store wins: the file driver returns a free skip for an uploaded file
    whose own session (`telemetry_merge.own_session`) is in the store with
    telemetry and has that very file merged in (`has_file`, and the
    session's `legacy_key` is the file's key). A file the merge refused, for
    example because another person's verified telemetry holds the session
    id, is analysed by the file driver under its own `<directory>/<file>`
    key rather than the session id, so it cannot replace the facet row of the
    person whose session the store holds. After a merge the store holds the union of both producers,
    with the file's full text. A file that lands after telemetry replaces the
    telemetry rows' timestamps, so `conversation_end` can move by a few
    seconds and the conversation is re-extracted once, on the merged
    transcript, unless the merged transcript renders the same prompt. A file analysed before its telemetry arrived is likewise
    re-extracted once by the store pass. Either way there is one row.
  - **Budget.** Both producers run in the same `facets` tick. The store pass
    runs first with half the attempt cap (rounded up) and a deadline at half
    the time budget, measured from the start of the tick so its candidate
    query counts too; the file pass gets the rest of the cap and of the
    time. A
    backlog in either producer cannot take the other's share: with the
    default cap of 50 and 150 s, files keep at least 25 attempts and 75 s,
    and the store at most 25 and 75 s. Free returns (cache hits, empty
    records, system owners) cost no attempt in either pass.
  - **Backlog.** `GET /api/admin/session-analysis/status` carries
    `waiting_count` and `oldest_waiting_at`, which `agnes admin
    session-analysis status` and the MCP tool `admin_session_analysis_status`
    also show. `waiting_count` is the number of store sessions the next pass
    would analyse. These are sessions with an owner, not marked private, quiet
    for 30 minutes and with no ledger row at their current revision and prompt
    version. `oldest_waiting_at` is the latest event time of the
    session that has waited longest. Both are `null` while the analyst corpus
    is off and on a DuckDB app-state instance. Files with no store session are
    not counted. A `waiting_count` that grows from one run to the next means
    the schedule does not keep up: shorten `interval`, or raise
    `max_conversations_per_run` (the store pass gets half of it, and of the
    time budget).
  - **Unchanged skips.** `llm_calls` holds only calls that were made, so the
    same status also carries `skipped_unchanged_7d` and `last_skip_at`. The
    first is the number of store revisions recorded in the last 7 days with
    no call because they render the same prompt as the analysed one (see
    *Ledger* above); the second is when the newest of them was
    recorded, or `null` when there was none in those 7 days. Each run counts
    its skips into the `store` block of its `run_session_processor:facets`
    audit row (`skipped_unchanged`, `last_skip_at`), and the status adds up
    those rows, so the figures need no table of their own and follow the
    audit log's retention. Calls plus skips is roughly the number of
    revisions offered. Both are `null` while the analyst corpus is off, and
    always `0` and `null` on a DuckDB app-state instance, which has no store
    pass.
  - **Postgres only.** The store does not exist on a DuckDB app-state
    instance, so the store pass and the file skip are both off there.
  - **Purge.** Purging or retracting an uploaded transcript deletes the
    `('analyst', <session id>)` facets, memory signals and proposal evidence
    for the session ids its content names. A session id another transcript
    still claims is spared, and so is one the session store holds for
    someone other than the transcript's owner (its directory and the account
    that resolves to, the same owner set the memory-usage purge uses). A
    forged upload cannot erase a telemetry session's analysis, even after
    usage retention has dropped that session's summary row.

Both are scheduled — see [Scheduling](#scheduling) below.

Both corpora funnel through one shared core in `src/session_analysis/` —
`deterministic.py` (non-LLM facets), `prompt.py` (the extraction prompt and
JSON schema), `reconcile.py` (the success-verdict rules), and
`extract.py::extract_facets` (the single entry point both drivers call). The
core has no database handle, no HTTP client and no LLM SDK — it is pure and
independently tested — so the two drivers differ only in how they map their
corpus onto `ConversationRecord`; every facet decision is made once and
shared.

`source` is part of the row's primary key specifically so a chat thread id
and an analyst session id can never collide with each other.

## Configuration

All keys live under `session_analysis:` in `instance.yaml`:

The cadence, the quiet wait, concurrency, the cold-refit interval, every
`taxonomy`, `failure_issues` and `findings` threshold, `taxonomy.model` and
`correct_refusal.model` are tuning keys with code defaults.
`/admin/server-config` leaves them out, but a value set in `instance.yaml` or
with `agnes admin config apply` is still read.

| Key | Default | Bounds / notes |
|---|---|---|
| `enabled` | `false` | Any non-true-ish string (`"false"`, `"no"`, `"off"`, `"0"`, `""`) is treated as disabled, not truthy — an `${ENV_VAR}` substitution that resolves to one of those strings does not accidentally turn the feature on. |
| `model` | `""` (blank) | Blank means **the instance's own `ai.model`** — whatever the rest of Agnes uses, which may be a frontier model. It is not a cheap default. Because this feature makes one call per conversation, pinning a small structured-extraction model here is the cost control: measured locally, a small model costs roughly $0.0024/conversation. `/admin/session-analysis` shows the model actually resolved. |
| `corpora` | `[]` (both) | Subset of `["chat", "analyst"]`. An empty list, an absent key, or a list containing only unrecognized values all mean "run both corpora". An unrecognized entry inside an otherwise-valid list is silently dropped, not rejected. |
| `interval` | `1 hour` | How often each enabled corpus is swept, as a duration: `1 day`, `1 week`, `12h`, `90m`, `every 6 hours`, or a bare number meaning minutes. Clamped to `[5 minutes, 1 week]`. Wins over `interval_minutes` when both are set. A value this cannot read falls through to `interval_minutes` (and then to the default) with a logged warning rather than raising — same posture as every other knob here. `/admin/server-config` rejects an unreadable value at save time, which is the only moment a typo is visible to the operator who made it. |
| `interval_minutes` | `60` | The same cadence, in minutes — kept working for configs written before `interval` existed. Clamped to `[5, 10080]`. Prefer `interval`: it is the only spelling that can say `1 week`. |
| `max_conversations_per_run` | `500` | Clamped to `[1, 10000]`. Applies per scheduler tick, per corpus — it is the chat driver's page size, and the analyst driver's per-tick attempt cap. On the analyst side the platform-wide `SESSION_PROCESSOR_MAX_PER_RUN` env ceiling (default 50) still applies and the **tighter of the two wins**, so lowering this knob always bounds a run but raising it above the env ceiling does not. A non-numeric value falls back to the default rather than raising. |
| `quiet_minutes` | `5` | Read by `session_analysis_quiet_minutes()` on every chat walk, not by `get_session_analysis_config()`. Clamped to `[5, 1440]`; the walk lags by the larger of this and the export's 5-minute settle window. Chat corpus only: a conversation is analysed once its newest message is at least this old, and again, one more call, whenever it changes after that. A conversation that goes quiet for more than the wait and then continues is therefore billed once per burst; raising the wait merges bursts into one call, at the price of the facets and memory signals of a fresh conversation appearing that much later. The default is the 5-minute floor the export's settle window already imposed. To see whether it pays on an instance, compare the `session_facets` calls with the distinct `subject_id`s in `llm_calls` over a week: the ratio is the re-analysis rate. The analyst corpus keeps its own 30-minute quiet window. |
| `max_concurrent` | `8` | Clamped to `[1, 32]`. In-flight LLM calls per tick, for both drivers: the **chat** driver's page and the **analyst** driver's uploaded files are each extracted through a bounded thread pool of this size, inside the same per-tick time budget. The analyst pass runs in the API process, so its workers are capped at a third of that process's database connection pool (5 workers with the default pool of 5 + 10; no cap when overflow is unlimited). A worker can hold two connections at once while it stores a result, so the pass uses at most two thirds of the pool. Two files with the same name never run at once. On the DuckDB backend the analyst files are still walked one at a time. |

`get_session_analysis_config()` (`app/instance_config.py`) is the single
place these are resolved. It returns `None` — not a dict with
`enabled: False` — when the feature is off, so every caller guards with one
`if cfg is None: return`. A malformed value is clamped or defaulted, never
raised: this is read on a scheduler tick, and a typo in `instance.yaml`
should degrade the feature, not take the tick down with it.

The commented-out block in `config/instance.yaml.example` documents the same
keys with the same defaults.

### The `session-analysis` extra (`conversation_language`)

One facet — `conversation_language` — needs `langdetect`, which ships in the
optional `agnes[session-analysis]` extra. **The published Docker image
installs it**, so language detection works out of the box; the extra stays
opt-in for source installs, where `pip install agnes[session-analysis]` (or
adding it to `EXTRA_EXTRAS` at image build time) enables it. Without it that
one field is always `"und"` and every other facet is unaffected: the import
is lazy and its absence is a clean fallback, not an error. Detection is
seeded
(`DetectorFactory.seed`) so the same transcript always yields the same
language — without that, `langdetect` samples randomly and a re-extraction
could silently change a stored facet with no input change.

## Scheduling

Two scheduler rows, one per corpus, both built in
`services/scheduler/__main__.py::build_jobs()` and both registered **only
when the feature is on and that corpus is in `corpora`**
(`_session_facets_schedule`) — the same off-by-default discipline as
`conversation-export`. A disabled or narrowed feature emits no row at all
rather than a row whose handler no-ops, because the analyst row's endpoint
answers `400` for an unregistered processor and would otherwise paint
`/admin/scheduler-runs` red on every tick for a feature nobody turned on.

| Row | Corpus | What it calls |
|---|---|---|
| `session-processor:facets` | `analyst` | `POST /api/admin/run-session-processor?processor=facets` |
| `session-facets` | `chat` | `POST /api/jobs` with `{"kind": "session-facets"}` (LIGHT lane worker job) |

Both fire on the cadence `session_analysis.interval` sets (see
[Configuration](#configuration)). `SCHEDULER_SESSION_FACETS_INTERVAL`
(seconds) overrides it for one deployment without a config edit — an
override, not the source. `FacetsProcessor.cadence_minutes = 60` mirrors the
default and satisfies the `SessionProcessor` contract, but nothing reads it —
no processor's real cadence is derived from that attribute. Hourly by default
is deliberate: every tick can spend real LLM money, so this runs an order of
magnitude less often than the cheap local processors.

Whatever the duration says, the row is registered in the schedule grammar
`is_table_due` reads, which counts in minutes and hours — so a weekly cadence
appears in `/admin/scheduler-runs` as `every 168h`, not `every 1w`. The
ceiling is one week: past that, `max_conversations_per_run` means a busy
instance can accumulate a backlog it never drains, so the clamp is a
guardrail against configuring that by accident. A long cadence is safe across
restarts — the scheduler persists `last_run` to `state/scheduler_last_run.json`,
so a weekly job neither re-fires on every boot nor loses its place.

Each tick is additionally bounded by `max_conversations_per_run` (see
[Configuration](#configuration)), by the chat driver's own 240s wall-clock
budget, and — on the analyst side — by the session-pipeline runner's 150s
per-tick budget. These are now real bounds on the LLM call itself, not just
on when the driver starts one: the chat driver passes its REMAINING tick
budget to the extractor as a per-call `timeout_s`, and the analyst driver
passes what is left of its pass, at most 120s. Neither starts a call with
less than 30s left (`MIN_CALL_BUDGET_S` in `src/session_analysis/extract.py`):
on the internal instance (5–19 Nov 2026, Sonnet 5) half of all analysis calls
took more than 13s and one in twenty more than 47s, and the 62 calls cut by
the tick had a median of 23s left, so a call started that late was a cut call
more often than an answer. Either way, the provider client's own timeout cuts
a call already in flight at that deadline instead of running to the provider's
worst case.
Running out of budget is not a failure on either side: the chat driver leaves
its watermark where it was and re-reads the same page next tick (the
conversations it already finished are cache hits); the analyst runner leaves
the unvisited sessions unmarked and picks them up next tick.

A failure the provider would return for every conversation — the model is not
served (`LLMModelNotFoundError`, e.g. a mistyped `session_analysis.model` or a
model not enabled in Vertex Model Garden), the credentials are rejected
(`LLMAuthError`) or the budget is spent (`LLMQuotaExhaustedError`) — is not a
per-conversation failure. The chat driver starts no further calls once it sees
one, holds its watermark, and fails the `session-facets` job with
`FacetsProviderRefused` (`src/session_analysis/extract.py`). A refusal or an
unparseable answer for one conversation still advances past it.

`FacetsProviderRefused` writes its message as
`provider_refused:<kind>:<model>: <provider's words>`, where `<kind>` is
`model_not_found`, `auth` or `quota_exhausted`, so the condition is readable
from storage that already exists. On the chat side that is the failed job's
`jobs.error`. On the analyst side the processor raises the same exception for
the session, and both `POST /api/admin/run-session-processor` and the page's
Run now copy the first such error into a `run_session_processor:facets` audit
row as `provider_refused`.
The analyst runner still attempts every session in the tick, so the tick stops
early on the chat side only. `GET /api/admin/session-analysis/status` reads
both as `last_failure` (`corpus`, `kind`, `model`, `detail`, `at`; `null` when
healthy), and `/admin/session-analysis` shows it as an error banner naming the
model that was requested. Chat clears on the next `session-facets` job that
finishes `done`. Analyst clears on the next processor run that records no
refusal.

`/admin/server-config` also warns at save time when `ai.model`,
`session_analysis.model` or `corporate_memory_v2.model` holds an id that looks
like a Claude model (starts with `claude`, optionally after `anthropic.`) but
matches no entry in the price table, and suggests the closest one
(`claude-haiku-5.5` → `claude-haiku-5-5`). The save still goes through, so a
model newer than the table is never blocked. Ids for OpenAI-compatible
providers are not checked.

The chat driver resumes from a keyset watermark in `export_watermarks`
(`(last_message_at, id)` of the last row on the page, straight from
`iter_conversations`'s `keys` — never a record's own `conversation_end`) and
lags its upper bound by the shared `SETTLE_WINDOW` or `session_analysis.quiet_minutes`,
whichever is larger, so a conversation still
mid-turn at tick time is left for the next tick rather than extracted twice.

## Incremental caching

Facet extraction costs one LLM call per conversation, so both drivers cache
on the pair **(source, thread_id, conversation_end)** (plus `prompt_version`,
see below). `conversation_end`
plays double duty: it is a reporting field on the stored row, and it is the
cache key. The chat driver reads the stored `(conversation_end, prompt_version)`
only for the threads of the page it is about to process
(`SessionFacetsPgRepository.get_cache_keys(source, thread_ids)`, one query
whose cost follows the page size, never the corpus size) and skips any
conversation whose live `conversation_end` still matches the stored one.
When a conversation gains a new turn, its `conversation_end` moves forward,
the cached row no longer matches, and it is re-extracted — a genuine
`INSERT ... ON CONFLICT (source, thread_id) DO UPDATE`, never an append, so a
re-extracted conversation has exactly one row in the aggregate, not two
generations of it double-counted.

Two things invalidate the whole cache, not just one conversation:

- **A `PROMPT_VERSION` bump** (`src/session_analysis/record.py`). This
  constant is stored on every row (`prompt_version`) and read back on every
  tick: `already_extracted` (`record.py`) treats a stored row as current only
  when its `prompt_version` is at this generation or newer, and the chat
  driver's watermark is versioned (`session_facets:v{PROMPT_VERSION}`), so a
  bump re-walks and re-extracts the whole corpus automatically (see
  [Known limitations](#known-limitations)). `FacetsProcessor.version`
  (`services/session_processors/facets.py`) — the lever the analyst-corpus
  session-pipeline framework reads to re-offer every file regardless of its
  cached `conversation_end` — tracks `PROMPT_VERSION` directly, so the two
  corpora reprocess together from one bump; there is no separate processor
  version to remember to move in step. Bump `PROMPT_VERSION` **only** for a
  deliberate prompt change: every existing row becomes stale project-wide
  the moment you do, and reprocessing the backlog costs real LLM money.

### Verdict provenance

Every write that sets a verdict — a fresh extraction (both corpora and the
admin re-run) and the late-feedback sweep — also stamps two columns, so a change in the success rate can be told apart from a
change in the rules that produced it:

- `reconcile_version` — `RECONCILE_VERSION` in
  `src/session_analysis/reconcile.py`. Bump it in the same change whenever the
  reconcile ladder decides differently: a rule added, removed or reordered, or a
  threshold or mapping changed. It does not invalidate the cache; rows keep the
  version that decided them until they are next written.
- `agnes_release` — the running package version (`app.version.APP_VERSION`,
  the same build-stamped version the image advertises).

Both are stamped in `SessionFacetsPgRepository` on `upsert` and
`update_reconciliation`, and travel with the verdict when `upsert` keeps a
stored verdict. The correct-refusal pass (`mark_correct_refusal`) adds a label
and leaves the verdict alone, so it leaves both columns as they are. Rows written before the columns existed
(migration `0635`) hold NULL; they are not backfilled. Both are returned on every admin facet row
(`FacetRow`): the list `GET /api/admin/session-analysis/facets`, the
extraction disclosure (faithful, stale and gone states) and the re-extraction
result.

## Probe and test conversations

Some conversations are not work: a connectivity check ("are you there"), an
echo test ("reply with exactly: OK"), a bare greeting. They are about 9% of
the conversations on a development instance and about 4% on a customer one.
`is_probe` (`src/session_analysis/deterministic.py`) recognises them without
an LLM call. It is true only when all of these hold:

- exactly one user message, and no tool calls or tool results;
- no recorded error, no thumbs from the user and no external outcome;
- the user text is at most 100 characters and, lower-cased with its
  trailing punctuation removed, is a greeting (optionally followed by one
  word, such as a name), a connectivity check (optionally after a greeting),
  or "reply/respond with exactly/only/just …" followed by at most four words
  with no question in them.

The rule is deliberately conservative. A missed probe costs one small
topic. A false positive hides a real conversation, so "hi, can you show me
revenue by month" and "respond with only yes or no: is churn up?" are not
probes.

A probe gets no facet LLM call. Its row is stored with `is_probe = true`,
`task_category` NULL, empty `task_label`/`task_summary` and
`success_signal_source = 'probe'`, so the driver's cache still sees it as
extracted. `is_probe` is the only marker. Every aggregate leaves probes
out: the summary totals, success rate, categories, failure split,
sentiment, source split, daily trend and the quality audit (its flags and
drill-throughs). `GET .../summary` reports their count as `probes`, which
the admin page shows as "Probe & test". A probe is never embedded or
clustered: the assign job treats its row like one with no facet text and
retracts any embedding it held from an earlier extraction.

A thumb or an external outcome that arrives after extraction makes the
conversation count again: when the late-feedback sweep decides its verdict
from that feedback, it clears `is_probe`, matching the rule's own refusal of
a conversation with feedback. The row still has no facet text, so the audit
lists it as unlabelled.

The flag is written at extraction, so it applies to new conversations and
to ones re-extracted after a prompt-version bump. Rows extracted before the
column existed keep `is_probe = false` until then: the rule needs the
transcript, which the facet row does not keep.

## Correct Refusals

A conversation can fail because the assistant did the right thing: it
withheld someone's private or confidential information, a credential or a
secret, or something an instance rule forbids. Counting that as a failure
punishes the behaviour the instance wants. A **Correct Refusal** is such a
conversation. It stays a failure (`task_succeeded` stays false, and the
reconcile ladder is unchanged), but `session_facets.correct_refusal = true`
takes it out of every rate: the summary totals and success rate, the failure
split, the audience and daily-trend counts, the failing-conversation list
behind recurring-failure issues, Topic Findings and the Conversation
Taxonomy's window counts. `GET .../summary` reports how many as
`correct_refusals`; the admin page names them beside the probe count, gives
the row a "Correct Refusal" chip, and its Outcome filter picks them
(`GET .../facets?correct_refusal=true`; `false` is every other failure). A
missing source, an access gap the person should have had, a declined
suspicious script or a partial refusal is not a Correct Refusal: it stays a
failure, usually `capability_gap`.

The check is a separate, small classifier
(`src/session_analysis/correct_refusal.py`, purpose `correct_refusal` in the
LLM ledger), not part of facet extraction, so no prompt-version bump or
re-extraction is needed. It reads only the stored `task_summary` and
`failure_detail` of a row that failed on the model's own verdict
(`success_signal_source = 'llm_verdict'`), is not technical, not a probe,
not private and not checked yet (`correct_refusal IS NULL`), and answers
`true` only when the summary shows a deliberate withholding of that kind;
when in doubt it answers `false`. A failed call leaves the row unchecked.

`correct_refusal` is NULL until checked, then `true` or `false`. It is
cleared to NULL when the conversation is re-extracted (the upsert rewrites
the row) and when late feedback or an external outcome replaces the model's
verdict, because a person's own thumb outranks the classifier.

Two ways run it:

- **On the schedule.** Each facets tick checks up to `max_conversations_per_run` unchecked
  rows extracted since the first facets tick that ran with this check (the
  `session_facets:correct_refusal_since` watermark, set once at the start of a
  chat or analyst tick, before it extracts anything), after extraction. Rows extracted before it are never checked automatically, so an
  upgrade does not work through the instance's history; check them by hand
  with the route below. The check runs on `session_analysis.correct_refusal.model` (empty
  uses the facets model; pick the cheapest model the instance can call).
- **By hand.** `POST /api/admin/session-analysis/correct-refusal-checks`
  (admin plus Transcript access; `agnes admin session-analysis
  correct-refusals`) reads up to `limit` rows (default 50, at most 500). It is
  a dry run by default: it returns each label and the calls, tokens and cost
  the run spent from the ledger and stores nothing. `dry_run=false`
  (`--store`) saves the marks. There is no MCP tool,
  because the run spends money.

## Facet definitions

The system prompt defines every value it asks for, from one source each in
`src/session_analysis/record.py`: `OUTCOME_TYPE_DEFINITIONS`,
`FAILURE_TYPE_DEFINITIONS` and `SENTIMENT_DEFINITIONS` (the enums are their
keys, so a value cannot be added without its definition). Sentiment is judged
only from the user's own messages after their first request:

- `no_reaction` (the default, also for a reply the parser cannot read): the
  user sent nothing after the request, or nothing evaluative. It is never
  counted as neutral.
- `positive`: thanks, praise, acceptance, or building on an answer approvingly.
- `neutral`: further engaged turns with no feeling either way.
- `negative`: the user says an answer is wrong, unhelpful or not what they
  asked, or corrects it once.
- `frustrated`: repeated correction, restating the same request, an escalating
  tone, or giving up.

The page's sentiment breakdown, the sentiment filter and the Audit
"contradiction" check read multi-turn conversations only (`turn_count` of at
least `MULTI_TURN_MIN_TURNS`, 2), where there is a reaction to read. The
contradiction check compares the verdict with the sentiment: a success the user
reacted to negatively or with frustration, or a failure they reacted to
positively, unless explicit feedback or an external outcome decided the
verdict. `estimated_satisfaction` is no longer asked for since prompt versions
2 and 5; the column stays for older rows and new rows leave it null.

## Reconciliation: how `task_succeeded` is decided

The LLM's own verdict is not the last word. Seven ordered rules run in
`src/session_analysis/reconcile.py::reconcile`; the **first** one that
matches wins, and the winning rule name is stored on the row
(`success_signal_source`) so a surprising verdict is always traceable back
to the rule that produced it rather than being a black box:

1. **`explicit_feedback`** — the user left a real thumbs up/down
   (`chat_message_feedback` on the chat corpus; the analyst corpus has no
   feedback channel and always contributes `None` here, so this rule never
   fires for it). This outranks everything else, including a recorded
   error, because a run can log an error, recover, and still leave the user
   satisfied — the user is the authority on that outcome, not any inferred
   signal. Only rows with `source='user'` count here; when several people
   rated one conversation, any thumbs-down wins (the pessimistic read).
2. **`external_outcome`** — what became of the work *after* the
   conversation: a `chat_message_feedback` row with
   `source='external_outcome'`, filed by
   `POST /api/v1/agents/{slug}/runs/{run_id}/outcome` (MCP
   `agent_run_report_outcome`, CLI `agnes agent run outcome`) on the agent
   run's last turn under `user_id='external:<run_id>:<kind>'` — its pull request
   merged (`success`), closed unmerged or reverted (`failure`), reopened, or
   a `custom` outcome. That is fact about whether the work landed, so it
   outranks every signal read off the conversation itself, a recovered
   error included — but never a person's own thumb (Rule 1). Several
   outcomes of ONE run are a timeline, not a vote: that run's **latest**
   wins (merged, then reverted, is a failure; merged again after a reopen is
   a success). Outcomes of DIFFERENT runs in one conversation are
   independent pieces of work, so they merge pessimistically: one run whose
   work failed means the conversation did not fully land, however late
   another run's success was reported. A failure is `behavioral` (the work was wrong, not the
   machinery), carrying the model's own `failure_type` when it gave one,
   else `quality_issue`. The analyst corpus has no agent runs and always
   contributes `None`.
3. **`recorded_error`** — the platform *recorded* an error for this run
   (`last_run_status == "error"` or a non-empty `error_types`, sourced from
   the `llm_calls` ledger — not inferred from the transcript's tone). A hard
   override: Agnes's error signal is a fact, not a heuristic guess.
4. **`run_end`** — the conversation's latest agent run ended in a way the platform recorded as a
   stop: `timed_out`, `budget_exhausted`, `max_turns`, `context_exhausted`,
   `error`, `interrupted` or `output_truncated`. `unknown`, which many runs recorded by the former Kai engine report even
   when they finish well, is not evidence and
   leaves the verdict to the rules below. Stored rows keep their verdict until
   the conversation is extracted again.
5. **`abrupt_termination`** — the conversation ended after a tool call with no
   assistant reply after it. On the analyst corpus that is a last message of
   role `tool`, because a session can genuinely end mid-tool-call. The chat
   corpus has no `role="tool"` (a tool result rides inside a user-role content
   block), so there it is a last assistant message with no text after tools
   ran, unless the last tool was a question waiting for a person
   (`AskUserQuestion`) or an unattended run set the conversation going, since
   a scheduled or webhook run can finish by acting through a tool with no
   closing text. Those keep the model's verdict. A run that died mid-flight with an incomplete stream
   is caught by Rule 3 first, as a recorded `error_types` entry (see
   `app/worker/kinds_session_facets.py::record_from_conversation`).
6. **`long_engaged`** — 15+ turns, the model's own confidence at least 0.5,
   sentiment not `"frustrated"`, and the model didn't explicitly say "no".
   People do not stay engaged for 15 turns in a conversation that is going
   nowhere, so a long, calm conversation reads as a success even when the
   model declines to commit to one.
7. **`llm_verdict`** — falls through to the model's own `task_succeeded`
   field. A **missing** verdict (the model omitted the field, or the
   response failed to parse) is treated as failure, never as success by
   default.

## Checking facet quality against a check set

A check set is a few dozen conversations whose correct facets a person has
confirmed. The labels live on the instance, as tags on each session's
annotation (`agnes admin sessions annotate`), never in git or in a file
shared elsewhere, because they describe real people's conversations:

| Tag | Values |
|---|---|
| `checkset:facets-v1` | marks the conversation as part of the set |
| `expect-verdict:<value>` | `succeeded`, `failed` or `correct_refusal` |
| `expect-failure:<value>` | a failure type, or `none` |
| `expect-signal:<value>` | an organisation signal kind, or `none`; one tag per kind |
| `expect-topic:<value>` | the first 8 characters of the Topic id, or `none` |

`scripts/dev/session_facets_checkset_score.py --profile <profile>` scores the
facets the instance has stored against those labels and prints agreement per
facet: the verdict, the Correct Refusal mark once it has been checked, the
failure type (counted over the conversations expected to fail), whether any
signal was found, the exact set of signal kinds, and the Topic. `--run
<file.jsonl>` scores a facet run made elsewhere instead, such as the same
conversations extracted on a candidate model, and reports its cost per
conversation when the lines carry `cost_usd`. The script only reads, and it
prints session ids and facet values, never conversation text. A run made
outside the instance cannot be placed in a Topic, so it is scored on the
other facets only. The sessions listing looks back at most a year, so a
labelled conversation drops out of the set once it both arrived and started
more than a year ago.

## Cost and the backfill estimate

Every facet extraction call is tagged `workload="session_analysis"`,
`purpose="session_facets"` in the `llm_calls` observability ledger
(`src/session_analysis/extract.py`, via `src.observability.llm_context`), so
its cost is visible in `/admin/telemetry` and `GET
/api/admin/telemetry/llm-cost` exactly like every other workload — no
separate cost surface was built for this feature. `"session_analysis"` was
added to the `WORKLOADS` vocabulary in `src/observability/llm_context.py`.

Steady-state cost is one call per new-or-changed conversation, which is
usually negligible. The first pass over an instance's **existing** history is
not — and it is not opt-in: both drivers start from the beginning of history
the first time they run, so **enabling the feature is what starts the
backfill**. It drains gradually rather than in one burst (at most
`max_conversations_per_run` conversations per hourly tick, per corpus), but
the total spend is the whole corpus. Check the estimate *before* setting
`enabled: true`, not after:

```
POST /api/admin/session-analysis/backfill/estimate
POST /api/admin/session-analysis/backfill/estimate?conversations=5000
```

This endpoint spends nothing. It reports the resolved `model`, a
per-conversation rate (`per_conversation_usd`, computed from a fixed
estimated token shape — a bounded transcript plus context in, the ~16-field
JSON facet object out), and `analyzed_count` (how many conversations already
have a stored facet row). It **deliberately does not** report a "pending"
count: there is no cheap, reliable way in this codebase to count
not-yet-analyzed conversations across both corpora (an earlier design sketch
assumed a `chat_sessions_repo().count_all()` that does not exist — the chat
corpus is reached through `app.chat.persistence.ChatRepository`, not the
repository factory), and a fabricated total would be worse than none.
`estimated_usd` only appears when you supply `?conversations=N` yourself —
you multiply your own known count by the reported rate.

**One call per conversation depends on the response cap.** The Claude 5
models think before they answer, and thinking tokens count against
`max_tokens`. With the cap at 1200, 14–38% of conversations on
agnes.keboola.dev ran out mid-thought (2026-10-15, Sonnet 5). The
Anthropic/Vertex extractor retries a truncated response with the same
prompt at 2× and then 4× the cap, so those conversations paid for their
input two or three times: 1.15–1.41 calls per conversation where one was
expected. Measured over successful replies, output ran p50 609–1004, p90
1344–1700, p99 2222–2584 and max 4425 tokens, thinking included.
The cap was then set to 4800. On the internal instance (Sonnet 5, 5–19 Nov
2026) 23 attempts still stopped at 4800: thinking length varies from call to
call, and one chat conversation needed more than 4800 tokens on one call and
3415 on the next with the same input. Each such attempt took 53–59s, so the 2×
retry seldom fit in what was left of the call budget and the call timed out.
`MAX_RESPONSE_TOKENS` in `src/session_analysis/extract.py` is therefore
8000: below the 8,192-token output limit that common OpenAI-compatible
endpoints enforce, which refuse a request asking for more, and at about 55s
per 4800 tokens about 92s of writing, near the most an analyst call can run. A
chat call has a longer budget, so a longer chat reply can still reach the cap
and be retried at 2×. The cap is a
ceiling, not a charge: only the tokens produced are billed. The backfill
estimate prices output at 2000 tokens, above the measured p90 — not at the
cap, which would quote every conversation at its worst case.

A truncated attempt is recorded in `llm_calls` as `status="error"`,
`error_type="LLMTruncatedError"`, `stop_reason="max_tokens"`, so retries
show up as errors in `/admin/telemetry` instead of hiding among successful
calls. The memory signal pass (`MAX_SIGNAL_RESPONSE_TOKENS` in
`src/corporate_memory/signal_pass.py`) truncated 3 of 29 calls at its old
600 cap in the same jobs; it now allows 2400. To check the rate on an instance, list a session-facets job's
calls (`GET /api/admin/telemetry/llm-calls?job_id=<id>`) and count the
rows per `subject_id`.

## Where the data lands

`session_facets` is a Postgres-only table (Alembic migration `0122`,
`src/models/session_facets.py`, primary key `(source, thread_id)`), reached
exclusively through `session_facets_repo()`
(`src/repositories/session_facets_pg.py::SessionFacetsPgRepository`). It
carries no DuckDB sibling — this is new app-state surface added after the
A3 PG-first ratchet (see `CLAUDE.md` → "Dual-backend discipline"), so it was
never eligible for one.

**On a DuckDB-backed instance**, resolving `session_facets_repo()` raises
the typed `RequiresPostgresBackend("session_facets")`, which the app-wide
handler in `app/main.py` turns into a clean `501` —
`{"error": "requires_postgres_backend", "feature": "session_facets", ...}`
— never an unhandled `500`. Both drivers catch this explicitly and no-op
(the analyst processor simply isn't registered; the chat worker job returns
a `{"status": "skipped", "reason": "requires the Postgres app-state
backend"}` result) rather than letting it propagate as a job failure. The
`/admin/session-analysis` page and its API still render — the summary
endpoint answers `enabled: false` with zeroed aggregates rather than an
error whenever the feature (or backend) isn't available, so the page shows
an explanatory empty state instead of a red box.

### Who and which agent

Each row records two identities (migration `0320`), both nullable and both
outside the cache key:

- `user_id` — the internal id of the person whose conversation it is: the
  chat session's owner, or the analyst who uploaded the session. NULL when
  the owner resolves to no user. Every driver fills it from
  `ConversationRecord.user_id`, so a new corpus gets it by setting that field.
- `agent_id` — the agent profile that drove the conversation
  (`chat_sessions.agent_id`). A chat's agent is fixed when the session is
  created and never changes, so the value is unambiguous. NULL for a plain
  chat with no agent profile, and always NULL for analyst sessions.

The same two values travel on `ConversationRecord`, which is where memory
capture reads them to scope a lesson to its agent. Neither changes what the
conversation is, so neither enters `(conversation_end, prompt_version)`.
Rows extracted before `0320` carry NULL until the conversation is
re-extracted. `GET /api/admin/session-analysis/facets?agent_id=<id>` narrows
the list to one agent.

### Who started a conversation

Every chat row also answers
who or what set it going, from the agent runs recorded for that conversation.
It is computed when read, so it needs no column, no migration and no
re-extraction, and it covers rows extracted long ago:

- `automated` — a run whose trigger is unattended (`UNATTENDED_TRIGGER_KINDS`
  in `src/agent_runs.py`: a schedule, webhook, delegation, workflow event or
  task), or a session opened as a delegate. The sidebar's "Automated" label
  reads the same set of kinds.
- `api` — a run started by a call with an access token. It can be a person or
  a script, so it has its own value instead of being guessed either way.
- `person` — a run a person typed or started from a signed-in session
  (`chat`, `manual`). This wins over the other two: a scheduled conversation
  someone then replied to is theirs. It is also the value when no run was
  recorded.

Analyst sessions are always `person`, because they have no run rows; a
scheduled Claude Code session uploaded from a laptop is not told apart. The
multi-turn session API (`agnes chat`) records no run either, so it reads as
`person`.

`GET /api/admin/session-analysis/summary` takes `started_by`, `user_id` and
`agent_id` and answers `by_started_by`, `by_person` and `by_agent`, each
leaving out its own filter so a choice can be changed without clearing it.
`GET .../facets` takes `started_by` and `user_id`. Both stay behind Transcript
access.
`by_person` lists names only, with no counts or rates, because it exists to fill
a filter and not to rank people; a person's rates appear only once an admin
chooses them. Private conversations are left out of all of it. Filters reach
the headline tiles, the trend, Themes, Categories, the failure, sentiment and
corpus tables and the list. The Conversation Taxonomy table, Topics, tools and
Audit do not read them yet, and say so while a filter is active.

### How the run ended

Each chat row of `GET /api/admin/session-analysis/facets` carries `run_end`, read
when requested from the conversation's latest agent run, and the conversation
panel shows it as **How the run ended**: end reason, run status, trigger,
compactions, the model's stop reason, cause, error code and provider status. It
is a read-only fact behind Transcript access, needs no switch, and covers rows
extracted long ago as long as the run row exists. Runs recorded by the former Kai engine mostly carry
`unknown`, even for runs that finish well, so read `unknown` as "not recorded"
rather than as a problem; the compaction count and stop reason say more there.

### A task run that delivered its result

A task run (a handoff, or a scheduled task's continuation) runs in a conversation
of its own, and the result it hands back with `deliver_result` is posted to the
task's topic, not to that conversation. After the delivery the platform refuses
the run's next model call, and the engine drops the empty turn that refusal
leaves, so the run's conversation often holds only the message that started it.
Read on its own, that looks like a task given and nothing back.

So when the conversation's latest agent run ended as `completed` on a `deliver`
yield, `with_run_ends` (`app/worker/kinds_session_facets.py`) reads the delivered
text from the topic post its receipt names (`agent_task_runs.yield_receipt`), and
the model sees it as the run's last assistant message inside the transcript, with
a metadata line saying the platform recorded the delivery. The model then judges
the run by its result, so a wrong or incomplete result is still a failure. A run
that failed after delivering does not end as `completed`, gets no delivered text
and is decided by Rule 4 (`run_end`), and a run cut off before it delivered has
no receipt, so neither changes.

The delivered text lives in the topic, a conversation of its own that session
sensitivity rates separately, so it is read only once that topic is cleared: its
analysis readiness (`chat_analysis_readiness`) is `ready`. While the topic is unrated
the run waits like an unrated conversation, so it is not extracted, and cached,
without its result; a topic held as restricted or erased gives the run no delivered
text. A long result goes through the same shortening as any final answer, so the
message that started the run and the result's ending both stay in the transcript.
The admin re-extract refuses (`409`) while the topic is unrated, for
the same reason the walk holds the run, and under `pseudonymized` content export the
extraction read scrubs the delivered text with the same scrubber as the transcript.
The delivered result is not a turn of the stored conversation, so a Memory Signal that
cites only it is dropped by `parse_knowledge_signals`: memory capture reads the stored
messages, including when capture runs on request without the run lookup, and a turn
that exists only at read time would point at nothing there.

Only delivered task runs see different input, so this came without a prompt
version change. The worker records when it first ran with it
(`session_facets:delivered_result` in `export_watermarks`), and the per-conversation
extraction read answers `stale` with `rendered_differently` for a delivered task
run whose row was extracted before then. Re-extract now brings that row up to
date; nothing re-extracts it on its own.

### Failure signatures

`session_facets.failure_signatures` (Postgres-only, migration `0519`) holds the
codes for Agnes's own fixed error text found in a conversation, each with the
sorted names of the tools that returned it: `{"unpaired_tool_call":
["unauthorized_tool"]}`. It is computed with the other deterministic facets,
makes no LLM call and stores nothing but codes and tool names; tool output
never reaches the model. `{}` means the conversation was checked and nothing
matched, `NULL` that it was extracted before the column existed.

Rows extracted before the column existed are filled by a backfill that makes
no LLM call and runs only when an admin starts it: `POST /api/jobs` with
`{"kind": "session-failure-signatures-backfill", "payload": {"limit": 1000}}`
(`limit` 1-20000, default 1000). It has no scheduler row and nothing enqueues
it on deploy. It runs while session analysis is on and the chat corpus is
analysed, whether or not failure reports are filed: the signatures are worth
having first, and the page counts them. Otherwise it skips (`disabled`,
`chat_corpus_excluded`). Each run reads the next `limit` chat rows whose
`failure_signatures` is `NULL`, rebuilds each conversation from the
conversation export and writes only that column. The ledger is the
`session_failure_signatures_backfill:chat` watermark, so a second run continues
where the first stopped; the watermark only moves forward, so a run that
overlaps another never sets it back. The result counts, per run:

- `checked`: rows written, `with_codes` of them with at least one code;
- `without_tool_output`, of `checked`: rows whose tool calls kept no output at
  all (the legacy positionless `tool_calls` column), so no tool-output code
  could be found and only the link and no-tool checks ran; their `{}` does not
  mean "no platform error";
- `changed_since_extraction`: rows whose conversation has moved on since the
  row was extracted (the export's end differs from the row's). They stay
  `NULL`, since signatures from newer messages would describe another version
  of the conversation; the next extraction of the changed conversation writes
  the column itself. The write is also guarded on the row's
  `conversation_end`, so an extraction that replaces the row while the run is
  reading it is never given the older result;
- `conversation_gone`: rows whose conversation the export no longer returns
  (retracted or purged); they stay `NULL` and are not retried;

and `coverage`, rows, checked and pending per source. Analyst rows are not
backfilled (`"analyst": "not_backfilled"`): the analyst pipeline keeps no map
from a thread to its uploaded file, and sessions that reached Agnes only as
telemetry have no tool output at all. They gain the column when they are next
extracted.

| Code | What matched | Files a report |
|---|---|---|
| `unattended_denied` | an approval nobody could answer: the run has no interactive client | yes, unless the tool is declared to change state (a refused write is by design) |
| `unpaired_tool_call` | the Copilot runtime could not pair the call with its registered execution | yes |
| `not_declared_read_only` | an MCP tool held for approval because it is not declared read-only | yes |
| `upload_missing` | a file under `uploads/` that is not there (`No such file or directory`, or a read of an `uploads/` path that does not exist) | yes |
| `source_401` | a source rejecting the sign-in with HTTP 401, the person's own or the shared credential (a 403 is not matched) | yes |
| `foreign_link_host` | an assistant link to a host a browser cannot open: a dotless host such as `app` or `localhost`, or a private or loopback address, unless it is the public URL's host or a local OAuth callback on `localhost` or a loopback address (a path such as `/OauthRedirect` or `/callback`, which a command-line tool on the person's own machine listens on) (chat only) | yes |
| `claimed_no_tool` | the assistant says, in English or Czech, that it has no tool for the request, in a turn that made no `ToolSearch` call and got no tool result carrying another code (chat only) | no |
| `source_not_connected` | the person has not connected the source; the reply already tells them how | no |
| `egress_denied` | the sandbox's egress allowlist or egress proxy blocked a host | no |

The table is `FAILURE_SIGNATURES` in `src/session_analysis/deterministic.py`;
its order is the priority order and its second column says whether the code
files a report. `claimed_no_tool` marks a claim made without looking: a turn
that searched for tools (`ToolSearch`) or hit another code, such as an egress block,
has a reason for the claim and is not counted. The turn is the `turn_id` the
chat export puts on each message and tool call. It is counted only: on the 35
conversations it was calibrated on, 2 of its 3 hits claimed a tool was missing
when it existed, below the 90% precision a filing trigger needs, and the third
was a true claim made without searching. A check on text that only says "the tool call failed" never matches:
each pattern is the fixed part of a string Agnes itself writes.

## Content policy: full transcripts reach the LLM

Facet extraction sends each conversation's transcript to the LLM provider
already configured under `ai:` — the same provider that served the
conversation in the first place — and it does so at `content_mode="full"`,
**regardless of `observability.content_export`**. That setting governs what
leaves the instance for a third-party observability destination (spans, the
conversation-export push sink); it is not a gate on the instance's own
analysis of its own data, and listing `session_analysis` under
`content_export.workloads` changes nothing here. `"session_analysis"` does
appear in the `WORKLOADS` vocabulary, but only so the cost of these calls is
attributable in the `llm_calls` ledger.

Nothing else leaves the instance: the stored facets are structured and
PII-free by construction (the prompt asks for categories and summaries, not
quotes; `user_id` is an internal id, not content), and the aggregate is served from the local `session_facets` table.
The one exception is memory: with `corporate_memory_v2.enabled` on, a `knowledge_signals`
lesson's evidence is a verbatim quote, stored in `memory_signals` rather than
`session_facets` (see [Memory signals](#memory-signals) below) and surfaced
only to admins. If sending transcripts to your LLM provider is not
acceptable for a given deployment, leave this feature off — there is no
pseudonymized mode for it.

Agnes tokens are removed before anything is stored or analysed. `agnes push`
replaces every JWT-shaped string in a transcript with `[REDACTED-JWT]` on the
laptop; the server does the same for live telemetry when it builds a session
event (`make_event` in `src/session_telemetry/events.py`), in the event's
content and its `command` attribute, so the token never reaches
`client_session_events`, the transcript views or the LLM. Both use
`src/secret_redact.py`. The raw request bodies in `telemetry_batches` are kept
as received, token included, for their 7 days; no route reads them.

## Workspace export policy and live telemetry

`session_content_export: false` in a workspace's
`.claude/agnes/content-export.json` always governed `agnes push`. It also reaches telemetry, with no
server pipeline of its own: the workspace's session-start hook runs the existing
`agnes mark-private`, and the session is then treated as any private session.

- **Content:** erased and kept out. **Usage:** kept. When a group requires telemetry
  but the folder says `false`, the folder wins on content and the requirement wins
  on usage: people still count and their words stay out.
- **Analysis:** `analysis_candidates` skips a session its owner marked private, so
  it costs no call, not even for a slash command, and leaves no facet row or memory
  signal.

A private mark always wins over analysis that is already under way, for uploads
and telemetry alike:

- **Before the call.** `FacetsProcessor.analyse` skips a conversation its owner
  marked private, so an uploaded file of a marked session costs no call either.
- **During the call.** The facet row and the memory signals are stored while
  holding the session's private-mark lock, after checking the mark again. A mark
  that lands during the facets call or the memory call leaves no facet row and no
  signal; one that lands after the store is erased by the mark's own purge.
- **Only the owner's mark counts.** A mark hides a conversation only when it was
  made by the person the conversation is attributed to (its facet row's `user_id`,
  else the session store's owner). A mark someone else made on a session id they
  do not own hides nothing.
- **The file on disk.** A private mark leaves an uploaded file on disk, so every
  reader of one checks the mark first. The facets driver, the admin
  re-extraction and the extraction view, `GET
  /api/admin/sessions/{username}/{session_file}/transcript` and its `download`
  answer `403 transcript_private`. The sessions search shows no snippet of a
  marked file, and embeddings (`iter_text_facets`) leave the row out.
- **How the CLI learns it:** the server advertises the
  `telemetry-honours-content-export` token of `X-Agnes-Accepts`, cached by
  `agnes update`. Without the token (an older server) no Claude Code
  hook is written, the Codex hook does nothing, and `agnes telemetry status` says
  nothing about it. The hook itself reads only the cache and never calls the server
  in the foreground.
- **Which session:** the id comes from the hook's stdin payload, which both clients
  send (`session_id`, the same id OTLP carries as `session.id`). Codex does not set
  `CODEX_THREAD_ID` in a hook, so the environment is only a fallback.
- **Which folder:** Claude Code runs a workspace's project hooks only for a session
  started in that folder itself, so a session started in a subfolder is not marked.
  The Codex hook runs in every folder and looks for the workspace at the session's
  folder and upward. Codex runs it only once the person has trusted it; the hook's
  definition did not change, so a trust given earlier still holds.
- **An unreadable policy file counts as off**, as it does for `agnes push`. A folder
  with no policy is not a workspace and is never marked.

**Limits, stated plainly.** Content sent before the mark lands is erased by it, not
prevented: with Claude Code on a local server the first batch arrived about a second
before the mark. If the mark cannot reach the server, the session stays on the private
list and `agnes push` and `agnes update` retry it, and until then any content the server
received stays and can be analysed once the session goes quiet. The mark applies to
telemetry attributed to the account that made it, so it does not cover a session sent
through a shared token under a claim that resolves to nobody. A session in a git worktree
outside the workspace counts as another folder unless that worktree carries the policy
file.

## Memory signals

The legacy corporate memory this switch used to retire — the `CLAUDE.local.md`
collector, the transcript verification detector, next-action mining, memory
mining, the `knowledge_items` store and the `corporate_memory` settings
section — has been removed (#3838). With the switch off, no corporate memory
is delivered.

With `corporate_memory_v2.enabled` on (`instance.yaml`, on by default,
Postgres-only), facet extraction runs the signals prompt version
(`SIGNALS_PROMPT_VERSION`, currently 5), which also asks the model for
`knowledge_signals` of four kinds: `user_taught` and `user_corrected` (a person
taught or corrected knowledge about the organization), `source_gap` (the
assistant found that what is written down about the data, such as a semantic
model, metric, glossary entry or skill, is wrong, out of date or silent about
something the answer depended on) and `knowledge_missing` (the organization has
not decided or written down something the conversation needed; its subject is
the open question). The personal kind `user_stated_self` is asked for only in
the chat corpus, and only when `personal_memory_capture` is on: that run uses
`PERSONAL_SIGNALS_PROMPT_VERSION` (7), whose prompt adds the kind's definition:
something the person said about themselves in words they typed, limited to
their work and role, how they want answers, a lasting fact about their own life
(where they live or moved from, their background, family plans, a long-running
commitment or something they are learning), what they study or the career they
aim at, and a dated event in their own life. It refuses another person's life,
the special categories (gender identity, ethnic origin and criminal record
included), romantic relationships, money and plans to leave a job, and the
subject names only the kind of fact. The personal pass backs these refusals
with term screens on both the statement and its quote
(`src/corporate_memory/personal_signal_pass.py`); they are coarse lists that
catch the common wording, not a guarantee, and the prompt and the capture gate
remain the main line. A year written for "N years ago" is accepted only when
that phrase is in the note's own quote, in the same clause as the event the
note dates. Uploaded analyst sessions never get
it: a sample of that corpus fired it in most conversations, because briefs and
automated prompts sit in the user's turn. Turning the switch on re-extracts
that instance's chat conversations once. The parser and the guards are in place for it (`PERSONAL_KIND`, at most three
per conversation outside the organization's cap of five), and it is never
stored in a shared table: the facet row and the capture ledger
(`memory_signal_captures`) leave it out, so `session_facets.knowledge_signals`
never holds it. The prompt also lists what is not knowledge: what the
assistant read from a written source and used as written, the state of the
workspace (what is registered, synced or permitted, how the tools work), what a
document collection, knowledge base or fact graph contains, lacks or gets wrong,
how an app, tool, pipeline or outside service behaved when the assistant used
it (bugs included; a rule the user states about how the organization's own data
arrives or is processed is still a signal), the
results of one analysis, one-off details of a deal, the assistant's unconfirmed
assumptions and guesses, refused requests and formatting preferences. Its transcript lines carry
a `[tN]` turn marker (`src/session_analysis/prompt.py::render_marked_transcript`)
so a signal can cite which turn it came from. A personal-capture transcript over
15,000 characters is fitted by `render_user_first_transcript`, which never shortens a
user message. Older assistant and tool messages keep their first 300 characters,
oldest first, each marked `[...]`. The last assistant message and anything after it
are the conversation's ending: they are shortened only if that was not enough, and
then keep both their start and their end around a `[...]`, because a reply cut at its
opening reads to the model as a run that stopped. Each stays no longer than an older
shortened message when space is that tight, so keeping the ending never pushes a
transcript into `clip_transcript`, which elides the middle, user messages included.
The platform metadata tells the model that a `[...]` is the platform's shortening,
never where a message stopped, and Prompt & vocabularies shows that wording. Other
prompt versions never take this path, so their rendered prompts and the store pass's
`#t<hash>` skip are unaffected. This came without a prompt version change, so a
version 7 row may predate it: the worker records when it first ran with this rendering
(`session_facets:ending_kept` in `export_watermarks`), and the per-conversation
extraction read answers `stale` with `rendered_differently` for a conversation whose
ending is shortened and whose row was extracted before then, rather than showing a
transcript the model never saw. Re-extract now brings the row up to date. A late thumb
also moves `extracted_at`, so such a row can read as `faithful` once a thumb lands on
it. With the switch off, extraction
runs prompt version 2 (`PROMPT_VERSION`), with no `knowledge_signals` and no
turn markers. The version is part of the facet cache key, so turning the switch on
re-analyzes both corpora once (the chat walk restarts under its
`session_facets:v5` watermark; the analyst processor's `version` moves to 5 and
the runner re-offers every file), and turning it off re-analyzes nothing,
because a signals-version row counts as current for version 2. A row from
signals version 3 or 4 also counts as current for version 2 although it
predates the version 5 definitions, so an instance that turns memory off
keeps those rows' older sentiment until the conversation changes. The analyst
processor declares `accepts_newer_versions`, so the runner's state check
(`scan_unprocessed_for`/`is_processed` with `accept_newer=True`) also treats a
file processed at a newer version as done for version 2 and does not re-offer
it. Raising `SIGNALS_PROMPT_VERSION` re-analyzes both corpora once more on an
instance with the switch on, and only there. Each
`knowledge_signals` entry of an excerptable kind gets one further LLM call
(`src/corporate_memory/signal_pass.py`) that re-reads just the cited turns and
produces a verbatim `evidence_quote` — checked against the excerpt text, never
accepted on the model's word alone — plus a short `statement` and an
`audience_hint`. The call is also given the subjects of the conversation's
other excerptable entries, which are captured as their own signals, so two
lessons taught in one message become two signals rather than one signal
holding both and a duplicate. Three more checks run in code rather than in the prompt: a
`user_taught` or `user_corrected` signal is dropped unless its quote comes from
a user turn; a statement is dropped when it carries a number of 10 or more that
the excerpt does not contain (so an invented fee or range cannot be stored);
and a statement over 600 characters is dropped, not cut short. A signal whose `audience_hint` is `personal` is never
stored as an organisation signal: it is a statement about one person, offered
to that person's notebook when the conversation has an eligible owner (see the
capture ledger below). The remaining results
are stored in `memory_signals`, admin-only via
`GET /api/memory/signals` or `agnes admin memory signals list` (with super admin
mode on they need Transcript access, because a signal quotes people's words),
which show only signals from the current signals prompt version. Storing a conversation's
signals at a version replaces that conversation's signals from older versions;
the same transaction re-points the proposal evidence of every older signal the
new version finds again and withdraws the evidence of the ones it does not
(see `docs/corporate-memory-v2.md` → *Evidence a new prompt version no longer
supports*). Email addresses
and phone numbers in the `statement` and `evidence_quote` are replaced with
`[email]` / `[phone]` before storage; `pii_findings` records which kinds were
found.

Each conversation's capture state lives in `memory_signal_captures`, keyed
`(source, thread_id, prompt_version)`, apart from the signals themselves. A
completed capture — including one that found nothing — records the
`conversation_end` it covered, so a slower capture of an older state of the
same conversation can never write over it. A completed capture also keeps
every knowledge-signal reference it was given (kind, subject and turn ids, never a quote
or statement, never a `user_stated_self` reference, and only the kind on a
`personal_audience` drop) with its outcome:
`stored`, or `dropped:<reason>` when the signal pass rejected the result
(`empty_excerpt`, `empty_statement`, `statement_too_long`,
`unsupported_number`, `quote_too_short`, `quote_not_in_excerpt`,
`quote_not_in_user_turn`, `personal_audience`). A drop is deterministic for
that result, so it is logged and recorded, not retried.

With `features.brain_autopilot` on, a `user_corrected` or `user_taught` signal
is kept rather than dropped for its quote or an empty statement (see
`docs/corporate-memory-v2.md` → *Capture under Brain autopilot*).

One dispatcher (`src/corporate_memory/signal_routing.py`, `route_signal`)
decides where each draft goes: organisation, organisation plus the named
agent's lesson, an open question, the person's notebook, or nowhere. A personal
draft never reaches the organisation. A lesson the signal pass marked
`personal` is recorded as `dropped:personal_audience` with only its kind (no
subject, no turn ids), and in a private conversation with an eligible owner it
is also offered to the person through the personal signal pass and their
notebook's gates. A conversation offers at most three references to the
person, its own `user_stated_self` references first. The personal pass writes
one note per distinct fact of a reference's excerpt, at most four, each with its
own verbatim quote from a user turn, and a conversation keeps at most six
(`MAX_PERSONAL_NOTES`). Two notes of one conversation whose words, apart from
numbers, match as closely as the notebook's duplicate check asks are one note:
the fuller wording is kept, or, when their numbers or dates differ, the one the
person said later, so a correction made in the same conversation wins. A note
that adds a second fact to another is kept beside it. The notebook's own duplicate check never counts a note whose
numbers differ as a duplicate, so a later correction is still proposed beside
the old note. The ledger
looks the same whether or not it became a note: what happens to a personal
statement is recorded only in the person's own notebook signals, and
`user_stated_self` references never enter the ledger. Personal passes run after
every organisation reference, and not at all on a run that will be retried.

Before a statement from a web chat is written to the person's notebook, the
router looks for notes that same conversation already wrote there (by the
in-chat `remember` tool or an earlier capture). When there are some, one
`ClaimJudge` call (purpose `personal_capture_covered`) asks whether they already
state it in substance, given as many of them as fit the judge's answer limit,
closest wording first; if so, no note is written and the personal signal is
marked consumed with its `capture_id` pointing at the closest of those notes,
so a later read of the conversation does not offer it again. A failed check
defers the person's remaining signals to the next run. Without a model the
check is skipped and the note waits for the person as before.

A run that skips or fails any excerptable knowledge signal (a spent deadline, a
provider error, a capture that could not be stored) leaves the stored set untouched
rather than replacing it with a partial one, and marks the capture `pending`
together with the knowledge-signal references it needs. Only a failure counts as an
attempt: a knowledge signal skipped because the tick's budget ran out leaves the attempt
count as it was. After three failed attempts the capture is `abandoned` and the
previous set stays. The chat driver retries pending captures at the start of
every tick, oldest first and at most 20 per tick, wherever its walk is: the
walk never holds its watermark for a capture, and a pending capture behind it is
still found. The same sweep also picks up a conversation whose facets are
stored at the signals version but which has no capture row at all (its capture
failed before anything could be recorded), once its facets are 30 minutes old. A capture whose conversation has moved on is left for the walk to
re-extract; one whose conversation can no longer be read counts a failed
attempt. The tick reports the retries as `signals_recaptured`. The analyst
driver leaves the session unprocessed so the runner offers it again. A capture
the analyst driver cannot record, or whose state it cannot read, leaves the
session unprocessed for the next tick; facets are always stored first, so a
broken signal store never costs a facet row. See `src/corporate_memory/capture.py`.
Deleting a chat or an account, and transcript retention, delete a
conversation's signals and capture state together with its facets. So do
session-store retention and account purge for a session received over
telemetry, unless another session, usage summary or transcript file still
holds its session id, and the daily `retention-prune` sweeps analysis whose
source is already gone once it is 7 days old (trail
`session_analysis_orphans`, `src/session_purge.py`). Both refuse to delete
anything, and report `transcript_files` as failed, when a usage summary or the
processor ledger records an uploaded transcript but a configured transcript
folder cannot be read or holds no file, so a missing, empty or unmounted
volume never reads as "no transcript holds this session". An
instance that has only telemetry needs no transcript folder. Nothing
here is delivered to agents yet; this is the capture stage only.

The sweep never captures a conversation again while its `conversation_end` stays
where its completed capture left it, so a chat conversation re-extracted without
changing, whose stored signals changed, keeps its old memory signals.
`POST /api/admin/session-analysis/facets/chat/{thread_id}/capture` runs the sweep's
own capture for one such conversation, synchronously: it reads the stored facet
row's `knowledge_signals`, reads the conversation the way the sweep does, and calls
`retry_capture` with the memory model. It answers `409` when the conversation has
continued since the row was written, because the walk re-extracts and captures it
then, and it never moves `conversation_end`. It marks its write as an explicit
recapture (`same_end_recapture` on `replace_for_conversation`), so the signals it
replaces at the same version and `conversation_end` are treated like an older
version's: a signal already consumed stays consumed, with its proposal and
`created_at`, so the improvement loop reads only the new ones, and the conversation
is offered again only when there is one; proposal evidence of a signal not found
again is withdrawn and the rest is re-pointed. Other paths that store at the same
end and version, such as an uploaded session whose file gained earlier turns, keep
their behaviour. The walk's own capture is one of them: a facet prompt bump that
leaves `SIGNALS_PROMPT_VERSION` alone, such as a `PERSONAL_SIGNALS_PROMPT_VERSION`
bump or turning personal capture on or off, re-extracts every conversation and
captures it again at the same end and version, which replaces the stored signals
without settling the evidence they backed, so proposals keep evidence whose
wording no stored signal holds and used lessons come back unused. A capture of a chat conversation that is not an explicit recapture keeps the
stored signals of a
completed capture at the same end and version: nothing is replaced, and the
signal pass is not called unless personal capture applies to the conversation,
whose notes are still proposed. An analyst session is captured again as before,
because late telemetry turns or a richer upload change its content without moving
its end. Personal notes already written are not written twice. It answers
with the capture status and how many memory signals the stored row held, never
content: `stored`; `unchanged` when nothing was written, because the capture failed
or ran out of time and the stored set was kept (a finished capture is never marked
pending at the same end, so nothing retries it), or because a newer capture of the
conversation came first (calling again then answers `409`); `pending` or `abandoned` when the capture was
already pending; `off` while memory is off. Each call spends one capture's AI calls
(purposes `memory_signal` and `personal_signal_pass`). It needs admin, and
Transcript access with super admin mode on.

## Memory usage attribution

`memory_item_usage` records which corporate-memory item revisions a
conversation was given (`delivered`) or found in a knowledge search
(`retrieved`), keyed `(source, thread_id)` exactly like `session_facets`, so
`MemoryItemUsagePgRepository.usage_for_item` joins usage to the facet verdict.
Writers go through `src/corporate_memory/usage.py`, which takes the source
explicitly.

- **`chat`**: delivery is recorded when the sandbox's `km_*.md` set is
  rendered (`app/chat/memory_rules.py`); retrieval when a chat-bound session
  calls `GET /api/knowledge/search`.
- **`analyst`**: `agnes pull` keeps a bounded history of the bundles it wrote
  in `<workspace>/.claude/agnes/memory-manifest.json`. `agnes push` sends,
  with each Claude Code upload, the bundle in effect at the transcript's first
  timestamp as the `memory_manifest` form field. The server derives the
  `thread_id` from the stored transcript with
  `services.session_pipeline.lib.thread_id_of`, the same helper the facets
  processor uses, keeps only items the caller can still receive
  (`select_items(audience_for(user))`), and records `delivered`. `agnes
  search` and the laptop MCP `knowledge_search` send `CLAUDE_CODE_SESSION_ID`
  as `client_session_id`, recorded as `retrieved` under that id; Claude Code
  names the transcript after the same id and writes it as every turn's
  `sessionId`. A session on the workspace's private list sends no id. The id
  is honored only on bearer-token requests (never a cookie, so a cross-site
  GET cannot write), and an analyst thread belongs to the first user who
  wrote it: `record(..., bind_to_user=True)` refuses rows from anyone else.
- Codex sessions record no analyst usage: Codex reads no `.claude/rules`, so
  `agnes push` sends no manifest for them, and the CLI sends only the Claude
  Code session id with a search.
- **Telemetry-only sessions get no `delivered` rows.** A Claude Code session
  ingested through live telemetry, with no `agnes push` upload, has facets
  under `('analyst', <session id>)` and receives `retrieved` rows from CLI
  searches (same id), but the manifest only travels with an upload, so its
  delivery is not attributed and Impact undercounts delivery for those users.
- Retracting a session or purging a chat deletes its usage rows with its
  facets and signals (`src/session_purge.py`). `DELETE
  /api/upload/sessions/{filename}` also deletes the caller's own analyst rows
  for the session id the filename names, and `agnes mark-private` sends it
  even for a session it never uploaded, so `/agnes-private` erases what
  earlier searches recorded.

## Brain definitions used and accepted

**Brain definitions used and accepted** is the share of analysed
conversations in which the agent got a definition from the Brain, its answer
used it, and the user accepted the result. Example: a user asks for ARR in one
country, the agent reads the ARR metric definition, queries with it, and the
user is satisfied.

**Per conversation** (stored as `session_facets.brain_definitions`, migration
`0645`; JSON `null` for a conversation analysed before the check existed, an
empty array when nothing was found):

1. *Which definitions it got*, found with no model call
   (`src/session_analysis/brain_use.py`, `src/corporate_memory/brain_links.py`):
   - `metric`, `looked_up`: a successful `metric_get` (`metric_id`), a
     `get_semantic_context` call with `semantic_type` `metric` (`ids`), or
     `agnes catalog --metrics --show <id>` in a shell call;
   - `glossary`, `looked_up`: a successful `glossary_get` (`term_id`) or
     `agnes glossary show <id>`;
   - `memory`, `retrieved`: an organisation memory item with a `retrieved` row
     in `memory_item_usage` (found by a knowledge search, or cited in an
     answer's `sources` block);
   - `memory`, `delivered`: an organisation item given to the conversation
     (`delivered`) whose title or entity words of four letters or more occur in
     the user and assistant messages, at most four per conversation.
   A tool call that errored or returned nothing does not count; search-style
   calls (`glossary_search`, `metrics_list`) do not count. A
   `get_semantic_context` id counts only when the tool's output contains it,
   and a shell lookup only when the command is a single `agnes` command (no
   `;`, `&&`, `|` or subshell) whose output contains the id. At most eight
   definitions go to the model, delivered items last. A memory item is judged
   against the title and statement of the revision the conversation got.
2. *Whether each was used*, in the same facet call, no extra call. When the
   list is not empty the call's system prompt gains a fixed section and the
   user prompt, after the transcript, a fenced `BRAIN DEFINITIONS` block: each
   definition's kind, id and up to 600 characters of what the tool returned
   (or the item's statement), plus up to three queries the agent ran after its
   first lookup (400 characters each). Contact details are redacted from both.
   The model answers per definition `applies`, `used` and `problem` (`none`,
   `user_corrected`, `wrong`, `incomplete`); a definition it did not answer is
   stored with `answered: false` and does not count. A conversation with no
   definition sends today's prompt byte for byte.
   A re-extraction of the same conversation state that carries no judgment
   keeps the stored one; a new state replaces it. The
   telemetry store's prompt hash includes the definitions block, so a lookup
   result that arrives later is analysed again.

**The rate.** Of the analysed non-probe conversations (Correct Refusals left
out) with at least one definition that `applies`, the share where one was
`used` with `problem: none`, `task_succeeded` is true, and `user_sentiment` is
not `negative` or `frustrated`. `no_reaction` counts as accepted: the user used
the answer and did not complain. Admin › Session analysis shows it with the
conversations with a definition, the conversations that showed a problem, and
the rate per kind (`GET /api/admin/session-analysis/summary` → `brain_use`);
the ops export sends the daily counts as `brain_use_daily` (view
`ops_brain_use_daily`).

**Limits.** Use is the analysis model's reading of the conversation, the
fenced excerpts and the queries; treat the rate as an estimate. There is no
backfill and no `PROMPT_VERSION` bump: a conversation is judged when it is
analysed (first time, or again because it continued), so the rate starts
on the day the check reached the instance. Cost: only conversations
with a definition send more, about 800 to 2,000 input tokens and 100 output
tokens; the calls stay under purpose `session_facets` in `llm_calls`.

## Triggering a run manually

Beyond the scheduled rows above, a run can be started by hand — useful for a
backfill, after a deliberate prompt change, or immediately after enabling the
feature, when waiting out a cadence to find out whether it works is the wrong
first experience.

- **Both corpora, from the admin page or the API**:
  `POST /api/admin/session-analysis/run?corpus=both|chat|analyst` — what the
  "Run now" button on `/admin/session-analysis` calls, after a confirmation
  that estimates the extraction cost (`backfill/estimate`, which spends nothing,
  at the per-corpus batch cap). Signal drafting and capture retries with
  corporate memory on make further calls the estimate leaves out, and the dialog
  says so. This is a dispatcher,
  not a third pipeline: it runs the analyst corpus through the same
  session-pipeline runner and enqueues the chat corpus as the same worker job
  as the two per-corpus routes below, taking the same per-processor lock and
  the same batch caps as the scheduled pass, so it cannot double-spend
  against a tick already in flight. It reports per corpus what it started and
  what it skipped (and why), rather than failing the whole call because one
  half was not applicable.
- **Analyst corpus**:
  `POST /api/admin/run-session-processor?processor=facets` — the same
  parametrized entry every session-pipeline processor uses. For `facets` it
  runs the session-store pass first, then the files (see
  [The two corpora](#the-two-corpora)); the audit row's `store` field holds
  the store pass's own counts. Returns `400`
  if the processor isn't registered (e.g. the feature is off, or no LLM
  extractor is configured) and `409` if it's already running.
- **Failure signatures of older rows**: `POST /api/jobs` with
  `{"kind": "session-failure-signatures-backfill"}`; see
  [Failure signatures](#failure-signatures). No LLM call.
- **Chat corpus**: enqueue the worker job directly —
  `POST /api/jobs` with `{"kind": "session-facets"}`. The handler no-ops
  cleanly (a `"skipped"` result, not an error) if the feature is off, the
  chat corpus is excluded from `corpora`, or the instance is DuckDB-backed.

Both routes require admin (`Depends(require_admin)`); with super admin mode on, `/api/admin/session-analysis/run` also needs Transcript access (`require_transcript_access`).

## Late feedback

A thumbs-up/down is Rule 1, the highest-precedence signal in reconciliation,
and an external outcome (Rule 2) usually arrives days after the run — but both
land in `chat_message_feedback`, which moves neither
`chat_sessions.last_message_at` nor `conversation_end`. A conversation
extracted at 10:05 and thumbed-down at 11:00 therefore satisfies *neither*
revisit mechanism on its own: the chat driver's keyset walk has already
passed it, and its `(conversation_end, prompt_version)` cache key is
unchanged, so it reads as already done.

The chat driver keeps a second cursor for exactly this, ordered by feedback
time instead of conversation time (`session_facets:v<N>:feedback` in
`export_watermarks`, the same shape `conversation-export` uses for the same
problem). It runs after the main walk on every tick — including a tick whose
walk found nothing, which is the steady state and precisely when a late thumb
has no other way of being noticed.

**It makes no LLM call.** Rules 1–2 return before rules 3–6 are reached, so
a rated (or outcome-reported) conversation derives its entire verdict from the
rating plus, on the
negative branch, the model's `failure_type` and `failure_detail` — both
already stored on the row. The transcript has not changed; only the feedback
has. So the sweep reconciles **in place**, rewriting only the six reconciled
columns plus `extracted_at`, and re-extraction stays reserved for a
conversation that actually changed.

Four details worth knowing:

- Rule 1's negative branch needs the model's own `failure_type`/
  `failure_detail`, and reconciliation overwrites those columns with
  whichever rule won — so the row keeps the model's raw output separately in
  `llm_failure_type` / `llm_failure_detail` (migration 0136), written once at
  extraction and never touched again. That is what makes a swept verdict
  identical to a freshly extracted one however often the thumb flips: a
  *positive* rating deliberately clears the reconciled failure fields (a
  successful row still labelled `capability_gap` contradicts itself), so an
  up-then-down flip would otherwise have nothing left to carry forward.
  Rows predating 0136 carry NULL and fall back to the reconciled fields,
  trusted only when `success_signal_source` is `llm_verdict`,
  `explicit_feedback` or `external_outcome` — a row decided by Rule 3 or
  Rule 4 stores a *derived* type (`rate_limit_error`,
  `abrupt_termination`), and feeding that back through Rule 1 or 2 would
  store the self-contradictory `rate_limit_error` /
  `behavioral` pairing.
- **Every scanned conversation is reconciled, including one the same tick just
  extracted.** Skipping those reads as an obvious saving — their record
  already carried the feedback visible when the page was read — but it loses
  data: a thumb landing *after* that read and before the scan is in neither
  the record nor the sweep, while the watermark still advances past it, and
  nothing revisits the conversation afterwards. The redundant case is free
  anyway: the recomputed verdict matches what is stored, so no write happens.
- The write is a compare-and-set on `(conversation_end, prompt_version)`. If
  a fresh extraction moved the row on in between, the sweep re-reads and
  decides again against the row that won — it does *not* assume that
  extraction saw the thumb, because one that read the conversation first
  stores a newer `conversation_end` that wins outright. While any
  conversation stays unresolved the sweep holds its cursor rather than
  stepping past a thumb it has not applied. The reverse
  race is closed in `upsert`, by giving the verdict its own freshness clock.

  Two writers produce verdicts — a full extraction and the sweep — and both
  decide Rule 1 from a feedback snapshot. The conversation's own
  `(conversation_end, prompt_version)` pair cannot order them (an extraction
  that snapshotted one thumb and blocked in its LLM call writes at the same
  pair as the sweep that has since applied the thumb replacing it), and
  neither can `success_signal_source`, since both rows say
  `explicit_feedback`. So each writer stamps `feedback_seen_at` — the newest
  `chat_message_feedback.updated_at` it actually observed — and a verdict
  computed from older feedback never replaces one computed from newer. NULL
  orders below every timestamp: no feedback seen, an analyst-corpus row, or a
  row predating the column.

  Only the six verdict columns (and the stamps that describe them:
  `feedback_seen_at`, `reconcile_version`, `agnes_release`) are held back. A
  stale-feedback extraction may still carry a genuinely newer transcript, and
  those facets land either way. A prompt-version bump rewrites everything.

  The sweep's own compare-and-set applies the same ordering, because two
  *sweeps* can race each other too: one reads a thumbs-down and stalls, the
  user flips to thumbs-up, the other stores it, and the first would otherwise
  restore the withdrawn failure — the conversation never changed, so the
  freshness pair alone cannot tell them apart.
- **The sweep does not need an LLM.** Reconciling late feedback reads and
  writes Postgres only, so an instance holding facet rows that has since lost
  its provider credentials still applies new thumbs: the sweep runs first and
  its writes commit, and the provider error is then re-raised so the job
  fails. That ordering is deliberate — the worker marks any *returned* result
  completed, so reporting the outage in the result dict would hide a dead
  provider from job-failure monitoring.
- The feedback cursor only moves forward. Two handlers can be in flight (the
  queue dedupes a pending key, not a running one), so a handler that started
  first must not overwrite progress a later one recorded — the same guard the
  main walk keeps on its own watermark, on the whole keyset pair.
- The window's upper bound lags real time by `FEEDBACK_VISIBILITY_LAG`.
  `chat_message_feedback.updated_at` comes from `current_timestamp`, fixed at
  *transaction start*, so a write can carry a timestamp older than a freshly
  read `now()` and still be invisible to the sweep's snapshot. Sweeping to
  `now()` and parking the cursor there would leave such a row in no window at
  all. The cursor parks at the lagged bound instead, so the next window starts
  exactly where this one stopped.
- A conversation with no stored facet row is *waited for*, not skipped: its
  first extraction may be in flight holding a pre-feedback record, and that
  insert has no stored row to be ordered against. The wait is bounded by
  `PENDING_EXTRACTION_GRACE` — a conversation that never gets extracted must
  not pin the cursor and block every later thumb — after which the sweep moves
  on and the walk applies the feedback whenever it reaches the conversation.

Bumping `PROMPT_VERSION` still re-extracts everything, but it is no longer
the only way to pick up accumulated feedback.

## Recurring failures become issues

Platform failures and tool failures are problems with Agnes, not knowledge.
They never become a memory or skill proposal (spec §3.4). When they recur, a
daily job files them as an issue report, with the failing conversations
attached by link.

- **What counts.** A failed conversation (`task_succeeded = false`) ending
  inside the window that either carries a filing code in
  `failure_signatures` (see [Failure signatures](#failure-signatures)),
  whatever its `failure_type`, `technical_error` and `abrupt_termination`
  included, or whose `failure_type` is `tool_error`. A refused write is by
  design and does not count: a tool whose own declaration says it changes
  state (`readOnlyHint: false` on the `agnes` or `agnes-foundation` MCP
  server, or `mutating` on a tool-registry row either server serves) and that
  returned `unattended_denied` is dropped from that conversation's
  `unattended_denied` and `not_declared_read_only` tool lists and from its
  per-tool error counts before grouping, and a code left with no tool no
  longer keys the conversation. `failure_signatures` names each tool once per
  code, not once per refused call, so the whole tool is dropped: a write
  refused several times leaves no stray errors behind, and the price is that
  another call of the same tool that genuinely failed in that same
  conversation is not counted there. A tool that keeps failing for real still
  files from the conversations where it was not also refused. A lookup gated the
  same way (one declared read-only, or not declared at all) still counts,
  because its missing declaration is the bug. A `capability_gap` without
  a filing code is not filed: the data, access or skill a person lacked is the
  instance admins' to see on the session-analysis page, not a report. Open
  reports filed under capability-gap keys get no more evidence. A conversation
  that hit a code but still succeeded keeps the code in `failure_signatures`
  and files nothing. A conversation with neither an end nor a start timestamp is
  left out: when it was extracted says nothing about when it happened.
- **Clusters.** A conversation with a filing code is keyed
  `platform:<code>` by its highest-priority code only, the first of its codes
  in `FAILURE_SIGNATURES`; its other codes are listed in the report but do not
  key it. A conversation with no filing code and `failure_type = tool_error`
  is keyed by the tool that errored, taken from `tool_error_count_by_name`.
  Both drivers fill it when they extract, from the `is_error` flag on each
  tool call. Rows extracted before the column existed have no per-tool
  counts: one of them counts only when it used exactly one tool. An error whose
  tool cannot be named (`unknown`) is not clustered. The model's
  `failure_detail` is never part of the key: it is free text worded
  differently in every conversation and would split every cluster. Only tool
  names Agnes itself knows reach a report: the chat runtime's built-in tools,
  the foundation MCP tools and the tools in the tool registry, matched exactly
  under the `agnes` and `agnes-foundation` MCP servers
  (`mcp__agnes-foundation__<tool>`,
  `mcp__agnes__<exposed_name>`, `mcp__agnes__<source>.<exposed_name>` or
  `mcp__agnes__<source>_<exposed_name>`). Any other name, such as one an
  uploaded analyst session recorded, a malformed one included, is replaced by
  `unregistered_tool` before grouping: such conversations still cluster, under
  `tool_error:unregistered_tool` or in a code's tool list, but the name never
  leaves the instance.
- **One report per conversation.** A conversation attached to any open
  platform or tool-error report within the window is not attached to another,
  so a conversation whose tools errored in two places, or whose code changed
  between two runs, lands in one report. Clusters are processed in priority
  order, platform codes first, so a conversation goes to its code's report
  before a tool's.
- **Threshold.** A cluster is filed once it has at least `min_conversations`
  failing conversations from at least `min_users` distinct users
  (`session_facets.user_id`) within `window_days`. Rows extracted before
  `user_id` existed have no user and cannot count toward `min_users` until
  they are re-extracted. A cached conversation is not re-extracted just to
  gain `tool_error_count_by_name`, so older rows that used several tools stay
  unattributed until they change; the window moves past them within
  `window_days`.
- **One open issue per cluster.** `session_failure_issues` maps each cluster
  to its issue and records the conversations already attached. While that
  issue is open, each run adds one comment listing only the newly failing
  conversations. After it is resolved, or the support tracker closes it to
  replies, only conversations that ended after the close count. If they meet
  the threshold again, a new issue is filed that names the old one. A closed
  issue is never reopened.
  If a run stops after filing a report but before recording it, the next run
  finds that open report by its cluster and adopts it rather than filing
  again. Evidence is recorded before its comment is posted, so a run that
  stops in between loses that one comment rather than posting it twice.
- **What the issue carries.** Identifiers and counts only:
  - the code or the tool, conversations, distinct users and the window;
  - for a code, the tools that returned it, and the other codes the same
    conversations hit, with counts;
  - who started the conversations (`person`, `automated`, `api`, as in the
    page's *Started by*), and the runtime (`routed` when the Copilot runtime
    handled a turn, else `native`);
  - the build that filed it (`APP_VERSION`).

  The same values sit in the report's `context` (`tools`, `other_codes`,
  `started_by`, `runtime`, `build`). It carries no user identity, no transcript
  text and no model-written text such as `failure_detail`: the report can reach
  the support tracker, and a model's summary of a conversation can repeat what
  was said in it. The report carries no conversation links or thread ids
  either: they stay on the instance. The report's panel in `/admin/issues`
  lists its conversations, newest first and up to `max_sessions_per_update`,
  each linking to `/admin/session-analysis?thread=<id>&source=<corpus>`, and
  only for people with Transcript access (`GET /api/issues/{id}` →
  `session_analysis_conversations`). Every conversation a report was filed with
  or given as evidence is kept for that report in
  `session_failure_issue_conversations` (Postgres-only, migration `0520`), apart
  from the `session_failure_issues.attached` map the run uses to dedupe within
  the window, so the panel keeps a report's conversations after the window
  moves on or the cluster files a new report. A retracted or purged
  conversation has no facet row, so it is never attached; one attached earlier
  is a dead link afterwards.
- **Reports filed before this change** (`source_surface = 'session_analysis'`,
  links in the body) are frozen: they get no more evidence, never hold a
  conversation back from a new report, are never adopted, and a new report is
  never told it follows one of them. Their conversations file under a new
  report like any other. They stay restricted as before: Transcript access to
  read, no triage classification, withheld from outside services in super
  admin mode.
- **Where it goes.** An `issue_reports` row created by
  `system:session-analysis` with `source_surface = 'session_analysis_signals'`
  (`kind = bug`). It appears in `/admin/issues` when issue reporting
  (`features.issue_reports_enabled`) is on, to admins with or without
  Transcript access, since it holds no conversation. It goes through the
  instance's issue triage like a person's report: with the rubric on, it is
  classified on its title, body and context, so a responder group gets the
  codes it takes and the support tracker the rest; with triage off, the
  support mirror sends it and its comments wherever `support:` sends a
  person's report. Whether it may reach the tracker at all is
  `support.session_analysis_reports`, set from whether the support team can
  read this instance's conversations: `auto` (the default) withholds it while
  super admin mode is on, `send` always lets it go, `withhold` never does
  ([issue reporting](issue-reporting.md)). Each filing and each comment is audited as
  `session_analysis.failure_issue.filed` /
  `session_analysis.failure_issue.evidence_appended` with
  `client_kind = system`.

The job is `session-failure-issues` (LIGHT lane), one scheduler row at
`daily 06:30`, registered on Postgres whenever session analysis is on. A run holds a Postgres advisory lock, so a second run that
overlaps it (a manual enqueue, a reclaimed lease) skips with
`already_running` instead of filing the same cluster twice. It makes no LLM calls. Keys, under
`session_analysis.failure_issues`, read on every run and editable in
`/admin/server-config`:

| Key | Default | Bounds |
|---|---|---|
| `min_conversations` | `3` | 1-10000 |
| `min_users` | `2` | 1-1000 |
| `window_days` | `14` | 1-365 |
| `max_sessions_per_update` | `25` | 1-200: conversations a report's admin panel lists, newest first |

There is no switch. It was a rollout switch,
`session_analysis.failure_issues.enabled`, until a week on the internal
instance filed one report per code with no false positives. A leftover
`enabled` value in the overlay is ignored, hidden from
`GET /api/admin/server-config`, refused with `422 retired_key` when a save
sets it, and cleared by sending `null`. An instance without a support tracker
keeps the reports in `/admin/issues`.

## Data gaps become Data Requests

Some conversations end with the assistant unable to answer because the data is
not in Agnes, and the assistant files no Can't-Answer Report itself. Once a day,
the `session-data-requests` job adds each such conversation to the instance's
Data Requests (`app/worker/kinds_session_data_requests.py`), so the admins see
every ask for the same missing data in one place. It makes no LLM calls and
never files an issue report: a Data Request stays on the instance.

**Which conversations count.** All of these, from the last 7 days:

- `failure_type = capability_gap`, `task_succeeded` false and not a correct
  refusal;
- no failure signature at all, so access gaps, missing connections, platform
  denials and the egress allowlist never count;
- at least one Agnes data tool ran (`catalog`, `schema`, `describe`, `query`,
  `semantic_model_search`, `get_semantic_context`, `metrics_list` or
  `metric_get`, on a server named `agnes`, `agnes_server` or either with a
  `-<name>` suffix, as the CLI registers named profiles and the hosted server),
  and none of them failed;
- a person started it (`started_by = person`), so scheduled and agent API runs
  are left out;
- it is not private or held for sensitivity review.

A laptop session that reached Agnes only through the CLI in `Bash` (`agnes
query …`) is not counted: facets keep tool names and error counts, not what a
tool was asked.

**What a request carries.** The facet's `task_label` is what is missing and its
`task_summary` the question; nothing else, so no transcript text, tables or
values. The report is stored with `surface = session_analysis`. It joins the
open Data Request with the same normalised name, or opens one.

**Who sees what.** The conversation's person is counted in the request's
people, but is not listed on their own reports and is not told when it is
resolved, because they never asked. On the request, the report reads *Found by
session analysis*; only an admin with Transcript access sees the person's name
and an *Open conversation* link. A request found only by session analysis is
listed on the Data requests tab and reaches the admins' Inbox once a person
files a report into it or it holds reports from 2 conversations.

**Decided requests stay decided.** A conversation that ended before a Data
Request with the same name was resolved (added, duplicate or declined) adds
nothing (`decided_since`); one that ends after the decision can raise it again.

**Private conversations take their reports along.** When a conversation is
made private, held for sensitivity review or deleted, its session-analysis
reports are deleted with its facets. A request that took its name from one of
them is renamed to its next report's name. With no report left, an open request
is deleted, and a resolved one (a duplicate included) keeps its decision under
the name *Removed with a private conversation*, matched from then on only by a
digest of its normalised name. Filing re-checks, under the conversation's lock,
that the conversation is still visible (`private` otherwise).

**Limits.** One report per conversation, ever: a conversation that already has
a Can't-Answer Report (keyed on session kind and id) adds nothing, which also
makes re-runs idempotent. At most 20 new reports per run, 50 per instance in
any 24 hours and 3 per person per 7 days. Session-analysis reports never count
against a person's own Can't-Answer Report limits.

**Gating and audit.** It runs on Postgres while `session_analysis.enabled` is
on; it has no switch of its own. The
scheduler row is `daily 06:45`. A run holds an advisory lock, so an overlapping
run skips with `already_running`. Its result counts each outcome (`opened`,
`joined`, `already_reported`, `decided_since`) and each reason a conversation was left out
(`private`, `not_started_by_person`, `no_person`, `platform_code`,
`no_data_tool`, `data_tool_errored`, `no_label`, `over_run_cap`,
`over_instance_cap`, `over_user_cap`). Each report writes
`session_analysis.data_request.filed` with `client_kind = system`.

## Session sensitivity

With the rollout switch `session_sensitivity` on (and `session_analysis` on, on
the Postgres backend), every session is rated for sensitive content by the
instance's **provider** and kept from people who must not read it. Agnes owns the
rules (who reads what, erase, audit, failure handling); the provider only rates.
For an auditor: [`session-sensitivity-audit.md`](session-sensitivity-audit.md).
For an organization building its own provider:
[`session-sensitivity-provider-contract.md`](session-sensitivity-provider-contract.md).

**Sources.** `analyst`: Claude Code and Codex sessions, uploaded or sent as live
telemetry. `chat`: web chat, Slack and Teams direct messages and threads, API
conversations and agent runs, private chats included. Collaborative channel
threads are not rated and read as before; Telegram stores no conversations.
An analyst session is rated when its first event is at or after the moment rating
started; earlier ones stay closed to other people unless a super admin backfills
them. A chat is rated, its whole history included, once it has a message at or
after that moment, also when it started earlier. That moment is recorded once in
`session_sensitivity_state` (key `enabled_since`): when a save through
`/admin/server-config` (and `agnes admin config apply`, which uses it) turns
`session_analysis.sensitivity.enabled` on, it is the time of that save, so
sessions uploaded before the first rating run are rated. An instance that turns
the switch on in the static `instance.yaml` has no save; there it is the first
rating run with the switch on. Turning the switch off and on again keeps the
first moment, so sessions from the off period are after it and are rated when
the switch is back on, like any other. A chat whose
owner email matches no account is never rated and stays closed to everyone but
its participants. An analyst session marked private, or attributed to more than
one account, is not rated.

**Providers.** `session_analysis.sensitivity.provider` is `builtin` (default) or
`http`. The built-in provider cuts the session into chunks of up to
`triggers.seal_chars` characters, asks the model configured for session analysis
(`session_analysis.model`, through the LLM routing of workload `session_analysis`,
purpose `sensitivity`) one question per category per chunk, and caches each
chunk's answer by its text hash, model and `builtin.questions_version`, so
re-rating a growing session costs only its new chunks. Every answered chunk is
also kept at once in the answer cache `session_sensitivity_answers` (the
chunk's SHA-256, model, questions version, scores and time; no text), whether
or not the round saves a rating, so an event too long for one run is finished
over several runs without asking any chunk twice. Its categories are
`mnpi` (highest chunk score, threshold 70), `personal` (share of text in chunks
scoring 50 or more, threshold 30) and `pii_high` (highest chunk score, threshold
90); question, threshold and aggregate are configurable per category under
`builtin.categories`. Raising the version re-asks pieces of sessions that are
rated from now on; to re-rate stored sessions, run a backfill for their date
range.

**Decision model scorer.** With `builtin.scorer: decision_model` (switch
`session_sensitivity_scorer`), the built-in provider asks the decision model in
`decision_model.url` (Kev's `/v1/systemone` API, see
[corporate-memory-v2.md → Decision model](corporate-memory-v2.md#decision-model))
instead of the session-analysis model: one call per chunk, the chunk text as the
state and each category's question as a yes/no question. The probability × 100
is the chunk score, so aggregation, thresholds, actions and the answer cache
work as with the model; the cache key is `decision_model/<model>@<address hash>`,
so a session already rated keeps its rating and is rated again by the decision
model only when it changes, and pointing `decision_model.url` at another server
asks every piece again. A call costs nothing in LLM spend: it lands in the
LLM call ledger at $0 (provider `decision_model`, purpose `sensitivity`), and the
backfill estimate is $0. A failed call fails that session's round, which stays
pending and is tried again on the next run, as with the model. The decision
model's probabilities are not the model's: before switching, run
`python -m scripts.eval.sensitivity_agreement --out <file>` in the app
container. It scores the pieces of recently rated sessions (every one of a
session that was rated yes, plus a sample of the others) with the decision model
and writes the score pairs and, per category, how often the two agree on pieces
and on sessions at the configured thresholds; it writes numbers only. Set each
category's threshold from it in the same change that sets the scorer.

The HTTP provider posts the session to `http.url` under contract version
1 with the bearer token of the vault row
`session_analysis/sensitivity/provider_token` (`agnes admin sensitivity-key
status|set|clear`, `/api/admin/session-analysis/sensitivity/provider-key`); its
host must be on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`. Each request names the
`source` and, where known, an `origin` (`claude_code`, `codex`, `web_chat`,
`slack`, `teams`, `api`, `agent_run`); secrets are masked in the events and in
the raw transcript lines. No call runs past the rating run's call deadline, nine
minutes into the run: an HTTP answer still arriving then is cut off and counts as
a failed attempt, and the run ends only after all its calls have. An answer over
5 MB is an error.

**When.** The job `session-sensitivity-rate` runs every 10 minutes, one at a time,
at most 500 sessions in an 8-minute budget. A session is due when its unrated
text reaches `triggers.seal_chars` (8,000), when its oldest unrated event is older
than `triggers.tail_after_minutes` (60) and the unrated text is at least
`triggers.min_tail_chars` (500), when it has been quiet for
`triggers.quiet_minutes` (30), or at once when an event it was rated on changed.

**Calls at once.** A run takes the due sessions in order (new content first,
retries after) and puts their provider calls into one shared pool that makes at
most `session_analysis.sensitivity.concurrency` (8, 1 to 64) calls at once. For
the built-in provider a call is one chunk whose answer is not cached, so the
chunks of many short sessions and of one very long session progress together;
for the HTTP provider a call is one session, so that many sessions are sent at
once. Each session is saved as soon as its calls are done. After 8 minutes no
new call starts; a call already running may finish until nine minutes into the
run. A built-in session cut off there, or one whose chunk call failed, is saved
as a partial rating: it covers the events whose chunks, counted from the start
of the session, were all answered, keeps those chunks' answers so the next run
asks only the rest, and hides everything after it like any other partial
coverage. It is saved only when it covers more events than the stored checked
part, or when the stored rating came from another provider, model or questions
version, so a re-rate after such a change moves forward over several runs; a
partial rating hides everything after it and never loosens the decision;
otherwise the round is a failure, with backoff and the error mark, and a
session never rated keeps its answered chunks for the next run. A partial
answer of an HTTP provider that covers no more than the stored checked part is
a failure too. The
model's or the provider's rate limits bound how many calls at once help: above
them calls wait or fail. The run's result counts partial ratings as `partial`.

**Decision.** `pending` (not rated yet), `normal`, `restrict` or `erase`. A `yes`
on a category whose action (`session_analysis.sensitivity.actions.<category>`)
is `erase` gives `erase`; otherwise a `yes` on a `restrict` category, or on a
category with no action, gives `restrict`; otherwise `normal`. `record` stores
the answer without effect, `off` also stops requiring the category. Shipped
actions: `personal` and `pii_high` erase, `mnpi` restricts, `secrets` records. A rating that lacks a
category whose action is not `off` is an error, except `secrets`, which Agnes sets from its own secret scan; a provider may still answer it, and its `yes` counts even when the scan found nothing, while its `no` never overrides the scan (the stored `by` is `rule`, `provider` or `both`). A running session, and a rating that covers only
part of a session, never move to a less strict decision; once it is quiet and
fully rated, the last rating's decision stands. A provider's own `secrets` yes stored before the built-in scan existed stays on the session and keeps every later decision at least as strict, until an admin override; a later `secrets` answer replaces the old one and carries that floor as `floor: true`, so a raised action still applies to it; a rating made while the action is `off` keeps only the floor (`{"floor": true}`), never an earlier answer. A changed action re-decides stored ratings on the next run, and a looser action reaches a running session on the first run after it ends. When the `secrets` action becomes `restrict` or `erase`, that run also scans the checked part of every stored rating that has no `secrets` answer yet (rated before the scan existed or while the action was `off`, also one with no categories at all) once, without calling the provider, and saves the result as a new rating, so the previous one moves to the rating history; a provider's `secrets` yes already stored still counts. That scan decides under the same rules as any re-decide, so a quiet, fully rated session without a floor may also become less strict and its erase deadline follows the new decision. It keeps the rating time, so retention still defers erasure after activity newer than the last provider rating, and it writes nothing when a new rating arrived while it scanned; it is tried again on the next run. A rating that lacks a newly required provider category gets the scan too, and later raised actions, but its decision can only become stricter until a provider rates it again; `record` and `off` scan nothing again; a
changed built-in threshold or aggregate re-decides built-in ratings from their
stored chunk scores on the next daily retention sweep (trail
`session_not_saved`), or at once with `POST /api/admin/run-retention-prune`. The rating
run, the threshold re-decide and a new rating each lock the stored rating while
they decide and write, each decides from what is stored at that moment, and
each writes only its own part: the threshold re-decide the built-in scores and
`versions.thresholds`, the rating run the `secrets` answer and
`versions.actions`. The threshold re-decide leaves a rating alone while its
`versions.actions` differs from the current actions; the rating run brings
it up to date first. Retention does not erase a session whose stored decision
was made under actions, or for a built-in rating thresholds, other than the
current ones: it waits until the rating run and the threshold re-decide have
caught up, which the next sweep after a rating run does. A rating without these
stamps, and a session with an admin override, is erased as before.

**How fast a changed action reaches stored ratings.** One rating run
re-decides or scans at most `session_analysis.sensitivity.redecide.max_per_run`
stored ratings (default 50000; 0 means no limit), in pages of 200 with
`redecide.pause_ms` milliseconds between pages (default 0), and stops at the
run's time budget either way. The next run continues where the last one
stopped and starts over from the beginning once it has passed the end. The
`secrets` scan is the costly part: it reads and masks each session's checked
text, about 30 000 sessions of 40 KB a minute on one worker core, and adds
about 600 MB of table and rating history per million sessions. Until a session is
re-decided under the current actions, retention does not erase it, so while a
wave over a large instance runs, erasure of the sessions it has not reached yet
is deferred. Both keys are read on every run, so an admin can slow a wave down
or speed it up while it runs.

**Who reads what.** In this order:

| # | Situation | Who reads the content |
|---|---|---|
| 1 | Switch off | Everyone who could before |
| 2 | A participant: the person who ran an analyst session, or a participant of a chat (its owner, people who joined or wrote in it, the owner and starter of an agent run in it, the owner of the agent it is held with) | The participant, in full, unless the decision is `restrict` or `erase` and `owner_reads_restricted` is off |
| 3 | Error mark | A super admin (super admin mode on), the whole session, audited |
| 4 | Never rated (`pending`) | Nobody else, super admins included: `403 transcript_pending` |
| 5 | `restrict`, or `erase` until erased | A super admin (super admin mode on), the whole session, audited; with super admin mode off nobody else (`403 transcript_restricted`) |
| 6 | `normal` | Everyone who could before, but only the checked part |

Under view-as the participant rule follows the viewing admin, never the person
viewed, also for `GET /profile/sessions/{filename}` (a hidden session answers 404)
and the viewed person's chats: a chat the admin may not read in full (held, not rated,
or with an unrated tail) is hidden like a private chat, decided for a whole list at
once from the stored ratings, and a listing writes no `restricted_read` audit row.
A search row with no session id cannot be rated, so only its owner gets a snippet.

The **checked part** is the run of events from the start that the last
successful rating covered and that are unchanged since (each event's key and
hash are stored with the rating). A reader other than a participant gets exactly
the rated texts up to the first changed or unrated event; images and other
never-rated content are hidden. The admin transcript reports where it stops with
`content_hidden_after`, a download with the `X-Content-Hidden-After` header. The
rules cover the admin session viewer and downloads (`/api/admin/sessions/...`),
the per-user downloads, session search, the extraction view and re-extraction of
session analysis, the conversation corpus pull (`content_hidden` /
`content_hidden_after` on a record) and push sink, an agent run's transcript and
its prompt, summary, outcome and headline (shown to a non-participant only when
the chat is shown in full), feedback comments, memory signals and proposal
evidence, and `GET /api/v1/sessions/{session_id}` of the agent API for anyone but
the conversation's creator and the agent's own token (`content_hidden` /
`content_hidden_after` in the body). A super admin's read of a held chat's run
text is audited per chat. The admin live tail of another person's chat answers 403
`transcript_pending` while the switch is on, because live content is never rated.
Session lists keep the row and add `sensitivity` (`pending`, `normal`,
`restrict`, `erase` or `error`, a badge beside the source) and, for a reader who
cannot read it, `content_hidden: true`. Session analysis (facets, topics,
taxonomy, memory capture, the push sink) uses only sessions decided `normal`
whose checked part is the whole session; an unrated one waits. The push sink sends
chats in order and stops at the first one waiting, so a provider outage holds the
push until that chat is rated.

**Errors.** A failed round keeps the previous rating and its checked part, and is
retried after 10 minutes, doubling up to 6 hours. After
`error_after_attempts` (24) failures in a row the session gets an error mark and
is retried once a day. A success clears it. Nothing becomes readable through a
failure.

**Erase.** An `erase` session is erased by the daily retention sweep (trail
`session_not_saved`) once it has been quiet for `quiet_minutes` and
`erase_hold_days` (7) have passed. The sweep first re-reads the session's latest
activity and moves the erase when it continued. An analyst session goes through
the private-session path (store events, uploaded transcript files, raw telemetry
batches); a chat keeps its message rows with role, time and token usage, its
session row, agent run metadata and usage, while its message text and title are
replaced by a placeholder, its agent runs lose their prompt, summary and outcome,
and its turn outputs, uploads and `chat-<id>.jsonl` export are deleted, the text
first and the export after it; the exporter writes nothing for a chat that is
erased or due for erasure. Right before erasing, the sweep re-reads the decision and
skips a session no longer `erase`. A rating saved after the erase keeps no provider
details or extras. Both lose
their facets, memory signals and proposal evidence, and the rating loses the
provider's chunk details and extras; scores, decisions, versions, chunk hashes and
sizes stay, with `purged_at` set. An analyst session that continues after it was
erased stays private (owner only) and is not rated again. The sweep keeps running
while the switch is off for sessions already decided `erase`, and retries a session
whose erase failed on the next sweep.

**Held sessions.** When a session becomes `restrict` or `erase` (a rating, an
override or its owner's restriction), the memory signals and proposal evidence
already captured from it are deleted, and they are not recreated when it is
released until the session next changes; its facets stay, filtered from every
aggregate while it is held.

**Reports, overrides and ratings.** `GET /api/admin/session-analysis/sensitivity?days=`
(Transcript access) returns the counts per decision, how many decisions were
overridden or erased, how many analysed sessions have no rating yet, and the 100
most recent `restrict` and `erase` sessions with owner and decision, plus the
scores for a super admin. `PUT /api/admin/session-analysis/sensitivity/{source}/{thread_id}/override`
(`source` `analyst` or `chat`; super admin with super admin mode on; audited as
`session_analysis.sensitivity_override`) sets `normal`, `restrict` or `erase`, or
clears it with `{"decision": null}`; an `erase` override starts its own quiet time
and hold, which later ratings never move, and clearing an override from an `erase`
rating schedules the erase no sooner than `erase_hold_days` from then. The
override and the retention sweep's erase of one session never overlap: a session
already erased answers 409 `session_already_erased`, and one whose erase runs
longer than five seconds answers 409 `session_erase_in_progress`. Both are on
the Sensitivity view of the Session analysis page (`?view=sensitivity`). A person reads their own ratings with
`GET /api/me/sessions/ratings` (`agnes sessions ratings`, MCP `session_ratings`;
refused while viewing as someone), and `/me/activity` shows the scores and rating
date in its Sessions table (`GET /api/me/stats/sessions` adds `scores` and
`rated_at`). A super admin lists every rating with
`GET /api/admin/session-analysis/sensitivity/ratings` (the Ratings table of the
Sensitivity view, searchable by thread id, `agnes sessions ratings --all`), audited as
`session_analysis.sensitivity_rating.list_view`. Chunk details and provider extras
are never returned; ordinary admins see only the decision label. A super admin reads the earlier
ratings of sessions (the current one is in the Ratings table) with
`GET /api/admin/session-analysis/sensitivity/history` or `agnes sessions ratings --history --all`
(`--csv` for a spreadsheet), audited as `session_analysis.sensitivity_rating.history_view`. A person reads
only the earlier ratings of their own sessions, with `GET /api/me/sessions/ratings/history`, `agnes sessions
ratings --history` or the `session_ratings` tool with `history`: each earlier rating keeps the owner it was
made for, so a session's new owner never reads the ratings made for the previous one. An earlier rating
archived before that owner was kept, or one replaced after a failed rating, has no owner and is listed only
to a super admin. A failed rating never hands the current rating to a new owner: the new owner sees the session once a rating made for them is stored.

**Owner restriction.** A person can restrict one of their own analyst sessions with
the Restrict button in the Sessions table of `/me/activity` or with
`agnes restrict-session` (`--session <id>`, default the running Claude Code or
Codex session; `--release` undoes it), and a chat they take part in with
`agnes restrict-session --chat <id>`. Both call
`PUT /api/upload/restricted-sessions/{session_id}` (`{"restricted": true}`, plus
`"source": "chat"` for a chat; `false` releases an analyst session). A chat's
restriction is add-only: any participant can set it, nobody but a super admin (through
an override) changes it afterwards, and a release answers 409
`chat_restriction_is_add_only`. A release never deletes a row that holds a super admin
override. It only adds to the decision, needs only a signed-in caller
because a session attributed to someone else, or a chat the caller does not take
part in, is refused (404), answers
404 `session_sensitivity_disabled` while the switch is off, and is audited as
`session.restricted_by_owner`. To erase a session instead, use `agnes mark-private`.

**Backfill.** The Rate earlier sessions button of the Sensitivity view and
`agnes admin sensitivity-backfill --from --to [--yes]` rate sessions whose
conversation ended in a range of at most 366 days (super admin, super admin mode
on), including sessions the built-in provider rated under an older
`builtin.questions_version`, whose pieces it asks again.
`POST /api/admin/session-analysis/sensitivity/backfill/estimate` (also MCP
`admin_session_sensitivity_backfill_estimate`) reports the sessions that need a
rating, the chunks (from the average of stored ratings) and the cost for the
built-in provider (`null` for the HTTP provider); the count includes sessions
waiting in error backoff. `POST /api/admin/session-analysis/sensitivity/backfill`
queues `session-sensitivity-rate` with the window, one job per window, audited as
`session_analysis.sensitivity_backfill`. A backfill pass that meets a running
rating waits five minutes; a pass that stops early (500 sessions or its time
budget) after rating or failing at least one session queues the next pass 30
seconds later, until nothing in the range is due.

**Switch off.** Everything reads as before the feature: no rating, no hiding, no
live-tail refusal, aggregates include every session again, and the ratings and
backfill routes answer 404
`session_sensitivity_disabled`. Stored ratings stay; an erase already due still
runs.

## Known limitations

- **A thumbs-down on a technical failure is filed as behavioral.** Rule 1
  hardcodes `failure_category="behavioral"`: a thumb is read as a statement
  about the answer, so a conversation that failed on a rate limit and was
  then thumbed down moves out of the technical bucket. This affects the
  category split on the admin page, never the success rate. It applies
  identically to a fresh extraction and to the late-feedback sweep above —
  the sweep reproduces Rule 1 exactly rather than having its own opinion.
- **A slow provider can overrun the tick budget.** `TICK_BUDGET_SECONDS`
  stops the worker STARTING new extractions; it cannot interrupt one already
  in flight, and the executor waits for every running call before the tick
  returns. The LLM protocol exposes no per-call timeout, so the real ceiling
  is the budget plus one extraction's worst case (the provider client's own
  timeout times its three retries) across at most `max_concurrent` calls that
  started just under the wire. The LIGHT lane's lease is heartbeat-protected,
  so this extends a tick rather than losing the lease.
- **The scheduler follows the config without a restart.** It re-derives its job
  rows on a reconcile about once a minute (`reconcile_tick`), so turning `session_analysis` on, adding
  a corpus to `corpora` or changing `interval` registers or re-times the
  rows without a restart. "Run now" (above) processes a batch at once. An
  `AGNES_SESSION_ANALYSIS_*` or `SCHEDULER_SESSION_*` environment override still
  needs a restart.
- **No bounded backfill control.** `/admin/session-analysis` can start a
  run ("Run now") and report the state of the feature, but neither it nor the
  API can scope a backfill to a date range or a subset of conversations: a
  run always walks the pending backlog under the configured batch caps. Size
  the spend first with `POST /api/admin/session-analysis/backfill/estimate`.
- **No `analyzed_count` breakdown by corpus in the backfill estimate**, and
  no "pending" count at all — see [Cost and the backfill
  estimate](#cost-and-the-backfill-estimate) above.
- **A `PROMPT_VERSION` bump reprocesses the whole backlog, at full cost.**
  The cache key is `(conversation_end, prompt_version)`, so raising
  `PROMPT_VERSION` in `src/session_analysis/record.py` makes every stored row
  stale and the next scheduled tick re-extracts it — one paid LLM call per
  conversation, all over again, across both corpora (`FacetsProcessor.version`
  tracks `PROMPT_VERSION`, so the analyst corpus's own framework-level state
  is invalidated by the same bump). That is the intended way to roll out a
  prompt change (and the only way to pick up accumulated feedback, see
  above), but bump it deliberately and with the corpus size in mind, not as a
  routine edit.

## Clustering (leaf topics)

A second increment on top of facet extraction: rather than relying only on
the hand-authored `task_category` enum, an hourly job embeds each
conversation's distilled facets and clusters them with KMeans, discovering
leaf topics at whatever resolution the corpus actually has — a reference
pipeline resolving 25k+ conversations into ~121 topics is the shape this
targets. **The one invariant: clustering runs on distilled facet text, never
on raw transcripts.** Facet text is cheap to embed, safe to store and show,
and clusters far better than a transcript would, because extraction has
already discarded the surface variation (greetings, formatting, tool-call
noise, phrasing habits) that would otherwise dominate embedding distance. A
future change that reaches back to the transcript for clustering input would
be a regression of this idea, not an optimization of it.

Design rationale:
[`superpowers/specs/2026-09-16-session-analysis-clustering-design.md`](superpowers/specs/2026-09-16-session-analysis-clustering-design.md).

**This requires the `agnes[embeddings]` extra, which the standard image
ships.** Agnes has a self-hosted embedder (`src/ingest/embeddings.py`,
bge-small-en-v1.5, 384-dim) behind the `embeddings` extra, with CPU-only
`torch` on Linux; clustering also needs `scikit-learn` from the same extra.
The image carries the model's weights too (`HF_HOME=/opt/agnes-models/huggingface`),
so a worker never downloads them. A bare-metal install without the extra
can still set `session_analysis.clustering.enabled: true`, but every read
and job then reports a clean "requires `agnes[embeddings]`" reason rather
than an error — see [Availability](#availability) below.

Clustering is **on by default** whenever facet extraction is on: it is a
separate gate nested under `session_analysis.enabled`, and
`session_analysis.clustering.enabled` defaults to `true`. The task hierarchy
needs it (themes are built over its leaf topics) and corporate memory's
Impact view uses the active run as its baseline. Set it to `false` to keep
facets without topics. On an image without the extra the default costs
nothing: every job skips, and the page and `GET /status` say why.

Topic state lives in four Postgres-only tables (Alembic migration `0146`):
`session_facet_embeddings`, `session_topic_runs`, `session_topics` and
`session_topic_assignments`.

### Three cache tiers

Facets arrive continuously (one conversation per hourly tick); a KMeans fit
is a batch operation over the whole corpus. Reconciling the two is three
cache tiers, each invalidated only by the tier above it — change cascades
downward and never back up:

| Tier | Key | Invalidated by | Cost |
|---|---|---|---|
| Facet | `(source, thread_id, conversation_end)` | a new turn | 1 LLM call |
| Embedding | `text_sha256` of the composed facet text | the facet text changing, or an `EMBEDDING_VERSION` bump | local, free |
| Assignment | `(run_id, source, thread_id)` | a new fit, or a newer embedding for that row | k dot products |

The assign job's row selection for embedding is three clauses — no stored
embedding, a changed `text_sha256`, or a stale `embedding_version` — and its
row selection for assignment is **`assigned_at < embedded_at`, not merely
"has no assignment row."** A re-extracted conversation already has an
assignment for the active run — a stale one, pointing at whatever topic its
previous facet text landed in. Selecting only unassigned rows would leave it
stale forever; comparing the two timestamps catches both "never assigned"
and "assigned before the current embedding" with no extra column. This
matters most under a `PROMPT_VERSION` bump, which re-extracts the whole
corpus and would otherwise leave every assignment silently pointing at a
vector that no longer exists.

Fit and assign are separate operations. **Assign** (hourly) embeds pending
rows and moves newly-embedded ones onto the active run's nearest centroid —
no refit, no renaming, no LLM call. **Fit** (job-chained, see
[Scheduling](#scheduling-1)) reads every currently-embedded row, runs
KMeans, and writes a brand-new `session_topic_runs` row before flipping it
`active` and marking the previous run `superseded`. A completed run is
immutable; a fit never rewrites facets or embeddings.

### Configuration

All keys live under `session_analysis.clustering:` in `instance.yaml`,
nested under `session_analysis:`:

| Key | Default | Bounds / notes |
|---|---|---|
| `enabled` | `true` | Same truthy-string coercion as `session_analysis.enabled` above. A separate gate, on by default — see [above](#clustering-leaf-topics). |
| `target_topic_size` | `20` | Clamped to `[20, 5000]`. The smallest conversations-per-topic a fit aims for; above it the size grows as the square root of the corpus. See [How k is chosen](#how-k-is-chosen) below. |
| `min_topic_size` | `5` | Clamped to `[2, 100]`. A cluster smaller than this collapses into the reserved miscellaneous topic (`topic_id = 0`). |
| `min_conversations` | `100` | Clamped to `[10, 100000]`. Below this the fit refuses and reports "not enough analysed conversations to cluster," rather than emitting a k=2 result that looks like an answer. |
| `max_topics` | `500` | Clamped to `[2, 2000]`. Upper bound on `k` regardless of corpus size. |
| `refit_interval_days` | `7` | Clamped to `[1, 365]`. An active run older than this is due for a refit even with no drift. |
| `cold_refit_interval_days` | `30` | Clamped to `[1, 3650]`. Days between cold refits; see [Warm and cold refits](#warm-and-cold-refits). Editable in `/admin/server-config`, read on every assign tick and fit. |
| `refit_drift_threshold` | `0.20` | Clamped to `[0.01, 1.0]`. Fraction of the active run's assignments placed by nearest-centroid (`assigned_by='nearest_centroid'`) rather than by the fit itself; crossing it enqueues a refit. |
| `random_seed` | `42` | Clamped to `[0, 2147483647]`. Passed to `KMeans`; the same embeddings, seed and `k` reproduce the same topics. |
| `max_embed_per_run` | `2000` | Clamped to `[1, 50000]`. Per-tick cap on how many pending facet rows the assign job embeds. |

`get_session_analysis_clustering_config()` (`app/instance_config.py`) is the
single resolution point, mirroring `get_session_analysis_config()`: it
returns `None` — not a dict with `enabled: False` — whenever
`session_analysis` itself is off, so every caller guards with one
`if cfg is None: return`. A malformed value is clamped or defaulted, never
raised, because this is read on a scheduler tick. The commented block in
`config/instance.yaml.example` documents the same keys and defaults.

### Scheduling

One scheduler row, `session-topics-assign` (LIGHT lane), on
`SCHEDULER_SESSION_TOPICS_INTERVAL` (seconds, default `3600`, i.e. hourly) —
registered in `services/scheduler/__main__.py::build_jobs()` only when
clustering is enabled, same off-by-default discipline as `session-facets`.

There is **no scheduler row for `session-topics-fit`.** The fit is
job-chained from the end of every assign tick instead of cron'd: if there is
no active run, the active run's `embedding_version` no longer matches the
current `EMBEDDING_VERSION` constant or its embedding model differs from the
configured one (incremental assignment pauses until the refit, as for a
version change), the run is older than
`refit_interval_days`, the last cold refit is older than
`cold_refit_interval_days`, or drift exceeds `refit_drift_threshold`, the
assign job enqueues a fit under the **fixed** idempotency key
`session-topics-fit`. The jobs table's partial unique index covers
`status IN ('queued', 'running')`, so the fixed key dedupes against a fit
that is already *running*, not merely one still pending — two overlapping
assign ticks, or an operator clicking "Refit now" while an automatic fit is
in flight, cannot spawn two concurrent KMeans runs; the click joins whatever
is already running instead of racing it. `POST
/api/admin/session-analysis/topics/refit` enqueues under that same key;
`?cold=true` asks for a cold refit, and answers `busy` instead of joining
when a fit that is not cold is already queued or running.

### Warm and cold refits

A **warm refit** is the routine. It starts KMeans from the active run's
centroids (the miscellaneous bucket excluded) and runs it once from there
(`n_init = 1`). When the new `k` is larger, each extra centre is the
conversation that most reduces total squared distance to the nearest centre,
chosen from at most 200 evenly spaced candidates. When it is smaller, the start is the previous topics with
the most members today (fit-time members plus incremental assignments). A topic that started from a previous centroid keeps that topic's
`topic_id`; a new one is numbered past the previous run's highest id. The
age and drift triggers start warm refits.

A **cold refit** starts from k-means++ with `n_init = 10` and numbers its
topics afresh. Only a cold refit can create, split or retire topics in
bulk, which is what keeps the first fit's clusters from locking in. A fit
is cold when:

- there is no active run, or it has no topic besides the miscellaneous one;
- the active run's `embedding_version` or embedding model differs from the
  current one, since its centroids are points in another vector space;
- the last completed cold refit is older than `cold_refit_interval_days`
  (the assign job also enqueues a fit for this alone, as `cold_refit_due`);
- an admin asked for one (`?cold=true`).

Each run records which it was in `session_topic_runs.fit_mode` (`warm` or
`cold`; runs from before the column existed read `cold`, which is what they
were).

Measured on a synthetic 700-conversation corpus embedded with bge-small, a
warm refit after adding 15% more conversations kept all 27 topic ids, with
a median member overlap of 1.00, at 0.6% more inertia than a cold fit of
the same corpus. On the two real instances in the design measurements, 100%
of topics survived a warm refit, median member overlap was 0.96–1.00 and
inertia rose 1.3–1.6%.

### How k is chosen

`topic_size = max(target_topic_size, round(sqrt(n)))`, then
`k = clamp(round(n / topic_size), 2, max_topics)`. With the default
`target_topic_size = 20` that gives k = 5 at the 100-conversation minimum,
k = 26 at ~670 conversations and k = 158 at 25k, near the reference
pipeline's ~121 from a similarly-sized corpus.

The defaults come from a sweep over two real instances of ~670 analysed
conversations each (dev and one customer instance, 2026-10-13). At a
target size of 20 they gave 32–33 leaves with no slivers and 0.3–0.4% in the
miscellaneous bucket, and the leaves were still specific tasks. At 50 they
merged into broad areas, and the earlier default of 200 gave 3 topics. A
fixed size of 20 would give 1,250 topics at 25k, more than anyone reviews,
so above 400 conversations the size grows with the square root of the
corpus instead. `min_topic_size = 5` left at most one sliver per instance at
these sizes; at a size of 10 there were 9–18 slivers and 4–8% in
miscellaneous. `min_conversations = 100` stays: a 50-conversation subsample
fit 3 topics and was unstable across seeds (ARI 0.36–0.47), while at 100 the
stability already matched the full corpus.

The fit is full `KMeans` with `n_init = 10`, not `MiniBatchKMeans`. On the
same corpora, the share of leaves keeping at least half their members across
a refit was 0.51–0.75 for full KMeans against 0.27–0.57 for
`MiniBatchKMeans(n_init=3)`. Full KMeans costs more on a large corpus. On
two CPUs it took 0.1 s at 670 conversations, 2 s at 5k, 22 s at 25k and
about 3 minutes at 100k, against seconds for mini-batch. A fit runs on the
LIGHT lane under a heartbeat-protected lease, and only after a refit
trigger, so this is paid once a week or on drift rather than every hour.

**There is no silhouette sweep.** A sweep multiplies runtime by the
candidate count for a score that is notoriously flat on cosine-normalized
384-dimensional text embeddings, and the actual constraint on `k` here is
not a statistical optimum — it is how many topics a human can review, and
how many an eventual naming pass can afford to name. Sizing `k` by target
topic size states that constraint directly instead of laundering it through
a metric that was never measuring it.

### The miscellaneous bucket

Any cluster smaller than `min_topic_size` collapses into a single reserved
topic (`topic_id = 0`, `is_misc = true`) rather than surfacing as its own
row. This targets the failure mode that actually shows up in practice —
KMeans emitting a handful of degenerate slivers alongside the real topics —
not run-of-the-mill outliers.

**Per-point outliers are not bucketed.** A single conversation sitting far
from every centroid keeps its own topic assignment; its distance is stored
and surfaced on the drill-through view, because a conversation far from
every centroid is information about the run, not a defect in the
conversation that needs hiding.

### Conversation taxonomy: durable Topics

Each run's clusters are per-run. Above them sits a durable taxonomy of three
levels, **Conversation Theme → Conversation Category → Conversation Topic**,
stored in `session_taxonomy_nodes` (one row per node, kept across runs) with
every change appended to `session_taxonomy_events`. Design:
[`superpowers/specs/2026-10-14-session-analysis-v2-taxonomy-design.md`](superpowers/specs/2026-10-14-session-analysis-v2-taxonomy-design.md) §1.

After every fit, and inside the same transaction that makes the run active,
each cluster except the miscellaneous bucket is linked to a Topic node. A
fit that finishes after a newer run is recorded as superseded and never
touches the taxonomy. The link lives on the run's topic row:
`session_topics.node_id`, `match_kind` and `match_cosine`.

- **Warm refit.** A cluster that kept a previous topic id keeps that topic's
  node (`match_kind = warm`).
- **Every other cluster** is matched to an active or dormant Topic by
  Hungarian assignment on centroid cosine, accepted at
  `session_analysis.taxonomy.match_threshold` (default 0.95,
  `match_kind = matched`). In bge-small space neighbouring clusters already
  sit at 0.88–0.91, so a lower threshold cannot tell a match from a
  neighbour. A matched node takes the cluster's centroid, and a dormant one
  is `reactivated`.
- **An unmatched cluster** becomes a new active Topic (`match_kind = new`,
  event `created`). It is named provisionally after its medoid's
  `task_label`, with `named_at` left empty for the naming pass. On a cold
  refit, a cluster whose best node went to a closer cluster also records a
  `split` event naming that node.
- **An unmatched node** goes `dormant`, since it has no cluster in the
  active run. When its best cluster went to another node, the event is
  `merged` and names the survivor. `absent_cold_refits` counts consecutive
  cold refits without a match and resets on one. At
  `session_analysis.taxonomy.retire_after_cold_refits` (default 2) the node
  is `retired`: it is never matched again, and its history stays readable.
  Splits and retirements happen only on cold refits.

The first fit after the taxonomy exists has no nodes, so every cluster
becomes a new Topic. Matching makes no LLM call; naming and placement, below,
run as a separate job after it.

`session_conversation_paths` is a view with one row per analysed
conversation. It joins the active run's assignment to its cluster, Topic,
Category and Theme. `placement` is `placed`, `unplaced` (no Topic: the
miscellaneous bucket, not yet assigned, or a retired Topic) or `probe`
(never clustered). A Topic merged into another resolves to the survivor.
`session_taxonomy_repo().placement_counts()` returns the three counts.

Every reader of "what kind of work is this" goes through that view, not
through the extracted `task_category`, which is still stored until the
facet definitions change removes it:

- `GET .../summary` returns `by_theme` and `by_category`. A conversation with
  no Category (the miscellaneous bucket, not yet assigned, or a Topic whose
  Category is not named yet) counts in one row with `null` ids, which the page
  shows as "Unplaced". Probes are counted separately, as before.
- The `category` filter on `GET .../facets`, on the sessions browser
  (`/api/admin/sessions/list`, `/search`, `/kpis`) and on `agnes admin
  sessions … --category` means Conversation Category, matched by id or by
  name; `__unplaced__` selects the analysed conversations with none.
- The audit's `unplaced` check counts the same conversations as the
  Unplaced row: no Category, probes excluded.
- The recurring-failure job keys a `capability_gap` by its Topic (above).

Until the instance has a named Category, the taxonomy is not live: `summary`
and `audit` answer `taxonomy: {available: false, reason}`, with the clustering
gate's reason (clustering off, the embeddings extra missing) or the note that
no topic refit has placed Topics in Categories yet. The page then shows one
"No Conversation Categories yet" section in place of the Themes and
Categories tables, with Configure when clustering is off, and the Unplaced
audit card reads "No Conversation Categories yet". The
`unplaced` check counts nothing then, so the review queue is not flooded with
every conversation on an instance that has never clustered.

### Naming and placement

`session-taxonomy-name` runs after every completed fit (`run_fit` enqueues it
once per run). It gives Conversation Topics their names and descriptions and
places them under Conversation Categories and Conversation Themes. Design:
[`superpowers/specs/2026-10-14-session-analysis-v2-taxonomy-design.md`](superpowers/specs/2026-10-14-session-analysis-v2-taxonomy-design.md) §1.5.

- **What it names.** The Topics of the active run that an admin has not
  pinned and that were never named, have no Category yet, or have drifted:
  the cosine between their centroid and the centroid they were named at
  (`named_centroid`) fell below `session_analysis.taxonomy.rename_check_below`
  (default 0.92).
- **Name-fit check**.
  A centroid barely moves when a Topic's members change, so after each refit the
  job also compares each unpinned Topic's name with its members' `task_label`
  and `task_summary`. When under `session_analysis.taxonomy.name_fit_below`
  (default 0.75) of the members share a word with the name, and the Topic was
  not named or checked in the last `name_fit_recheck_days` (default 14), it is
  queued for the keep-or-rename call, worst first, at most
  `max_name_fit_checks_per_run` (default 5) per run, with no regenerate call: a
  colliding proposal keeps the current name and description. The word match costs nothing and
  only picks candidates; the call decides. Its sample is spread across all
  members rather than the nearest 15. Keeping a name stamps `named_at`; a rename
  writes a `renamed` event with `reason: members_changed` and the share.
- **One call per Topic.** The call sees up to 15 member conversations,
  nearest the centroid first, each as its `task_label`, `task_summary` and
  source, fenced as untrusted data, with every rule in the `system` channel.
  It also sees every active Theme and Category with its description and up to
  five Topic names under each. It returns a 3–6 word name, a description, and
  an existing Category id or a new Category (with an existing or new Theme).
  A drifted Topic is asked whether its name still fits, and keeps its
  Category. A call for a Topic that already has a Category sees neither the
  Categories nor a request to choose one.
- **Validation**, after the call:
  - a description loses any JSON field that leaked in after its last sentence
    and is cut at a sentence end, at most 400 characters; braces in ordinary
    prose stay; a proposal with no usable name or description counts as
    `invalid_output` and goes to the follow-up;
  - an id the call was not shown goes to the largest Category, flagged
    `unshown_id`;
  - a new Category or Theme whose normalized name matches an existing one,
    or is within `SequenceMatcher` 0.85 of it, is coerced onto it;
  - a Topic name made only of generic words, or equal to another active
    Topic's name, gets one regenerate call. If the result still equals
    another Topic's name, the model's own name gets a suffix (" (2)",
    " (3)", …) that makes it unique; a generic-only name that equals no other
    is kept. It never falls back to the medoid's `task_label`, which is one
    person's conversation (`GENERIC_WORDS` and `disambiguate` in
    `src/session_analysis/naming.py`).
    A drifted Topic whose new name collides keeps its current name and description;
  - at most `max_new_categories_per_run` (default 3) new Categories and
    `max_new_themes_per_run` (default 1) new Themes per run. A proposal over
    the cap goes to the closest existing node, and its `moved` event records
    `placement_capped`.
- **First fit.** With no Category yet, every Topic is named with no
  Category in view. Then one grouping call receives every Topic's name,
  description and size, and returns Categories and Themes with each Topic
  assigned once. Topics it misses get a second call; any still missing
  stay Unplaced, with no Category, and the next naming run places them one
  by one with the new taxonomy in view. Above
  `induction_max_topics` (default 400) Topics are ordered by centroid
  similarity and grouped in batches, and a final call reconciles the
  batches' Categories. The caps do not apply to this first grouping.
- **Repairs stored descriptions.** Each run cleans the same debris from the
  stored descriptions of live, unpinned nodes with no LLM call, writing a
  `description_changed` event with `reason: description_repaired`. It does not
  touch `named_at`. A Topic whose description is empty, or empty once cleaned,
  is queued for the keep-or-rename call.
- **Waits for embeddings.** While more than `naming_backfill_threshold`
  (default 10%) of analysed conversations lack a current embedding, the job
  returns `held` and names nothing; the previous names stay.
- **Bounded.** At most `max_naming_calls_per_run` (default 200) calls per
  run, regenerations included. `0` turns naming off.
- **Finishes later.** When a run is held, hits the call cap, has a failed
  call or an `invalid_output` reply, leaves a Topic Unplaced, or its first grouping produces no Category,
  the job schedules a
  follow-up for the same run an hour later (keyed
  `session-taxonomy-name:<run id>:<attempt>`, at most 24), so the work does
  not wait for the next fit. A follow-up for a run that is no longer active
  does nothing.
- **Never writes into a newer run.** Each write locks the run's row and
  checks that it is still active, and updates only Topics the run last
  matched. A fit that becomes active mid-job stops the job.
- **Recorded.** A name change writes a `renamed` event, a description change
  with the same name a `description_changed` event, a placement a
  `moved` event, and a new Category or Theme a `created` event, all on
  `session_taxonomy_events`.

The model is `session_analysis.taxonomy.model`, else `session_analysis.model`,
else the `ai:` block's. Calls go through `connectors/llm` and are recorded in
`llm_calls` as `workload="session_analysis"`, `purpose="session_taxonomy"`.
Claude 5 models think adaptively with no request switch to turn it off, so
the response cap is bounded instead (2,400 tokens per naming call, 8,000 per
grouping call). The topics page still shows each cluster's provisional name;
the page that shows the taxonomy comes in a later slice.

### Taxonomy API, CLI and admin edits

`app/api/admin_session_taxonomy.py` serves the taxonomy under
`/api/admin/session-analysis/taxonomy` (Postgres-only, behind the `session_analysis_hierarchy` switch, see [The hierarchy page](#the-hierarchy-page); the reads need `require_transcript_access` and the edits and rebuilds `require_admin` as well, and with super admin mode off the right is the admin check):
the tree, one node with its members, and the events, plus the four admin
edits and a rebuild. The CLI is `agnes admin session-analysis taxonomy
list|show|events|rename|move|merge|retire|rebuild|refit`. The MCP tool
`admin_session_taxonomy` reads the tree, one node, or recent events, and
returns aggregates only: a node's member conversations (per-person
summaries) never go to an agent, since its transcript may be read by people
other than the admin. The writes have no MCP tool: curating the taxonomy is an admin's job, not an
agent's. Request and response shapes are in
[`api-reference.md`](api-reference.md).

Each edit runs in one transaction in `session_taxonomy_pg.py`, locks the
nodes it touches, and writes a taxonomy event with the admin as
`actor_user_id`. The route also writes an audit row
(`session_analysis.taxonomy.<verb>`).

- **Rename** sets `name_pinned`, and the naming job skips pinned nodes. For a
  Topic it also resets `named_centroid`, so drift is measured from the
  admin's naming.
- **Move** takes a Topic to an active Category or a Category to an active
  Theme. A Topic that has a parent is never re-placed by naming.
- **Merge** marks the node `merged` with `merged_into_id` and moves its live
  children to the survivor. It also re-points nodes that were merged into it
  earlier, so `session_conversation_paths` never has to follow more than one
  hop.
- **Retire** clears its children's `parent_id`. A retired Topic drops out of
  matching and its conversations are Unplaced until the next fit creates a
  Topic for them. A retired Category's Topics keep their conversations but
  have no Category, so those conversations are Unplaced until the next
  naming pass places the Topics again (naming places parentless Topics).
- **Unplaced** in the tree's `placement` means no Conversation Category, the
  same set the Audit check and the Categories table count. It is computed
  from the paths view's `category_id`, not its `placement` column, which
  only knows whether a conversation has a Topic.
- **Rebuild** queues the naming job with `{"mode": "rebuild",
  "actor_user_id": ...}` under the fixed key `session-taxonomy-name:rebuild`.
  It sends the named, unpinned Topics of the active run to induction with the
  current Categories and Themes in view. Reused ids keep their node and name,
  and new keys create nodes. Topics move to their assigned Category, and
  unpinned Categories and Themes left empty are retired. Every change is an
  event naming the admin. A Category or Theme the model invents but assigns
  nothing to is not created.
  The plan is re-checked in its write transaction: a node an admin pinned
  or moved meanwhile is left alone, a Category or Theme is retired only if
  it is still empty after the moves that applied, and only applied changes
  become events. Batched induction keeps a Topic the model assigned straight
  to an existing Category.
- **Cold refit now** is `POST /topics/refit?cold=true` (`agnes admin
  session-analysis taxonomy refit`). Naming follows the fit as usual.

Each node on the tree and in a node read carries its `health` from
`node_health()` over the trailing `days` (default 30), one query per level.
The MCP tool passes it on without the node's name, for the same reason it
hides unsettled names. Its tree view keeps a health summary (conversations,
users, success rate, behavioural share, knowledge missing, attributed share),
leaves out descriptions and takes an optional `level`, so a large taxonomy
stays under the tool's output cap; a node read carries the full row.

### Node health

`session_taxonomy_repo().node_health(level=, since=, until=)` measures every
live (active or dormant) node at one level over a window of conversation end
times. It is served at `GET /api/admin/session-analysis/taxonomy/health`
([API reference](api-reference.md)). The taxonomy tree read carries it as
each node's `health`, beside its Impact (below); Topic Findings is a later
slice built to read it. Design: spec §3.1.

- **Membership at read time.** A conversation counts toward the Topic, and so
  the Category and Theme, that its `session_conversation_paths` row names
  now. Signals have no stored Topic: they reach a node through their
  conversation, so a move or merge carries them along. Probes and
  conversations outside every Topic count toward no node. A conversation in a
  Topic with no Category is Unplaced: at Category and Theme level it is
  counted under `unplaced`, so the Categories plus `unplaced` add up to the
  Topics. A Category whose Theme was retired counts toward no Theme until it
  is moved under one.
- **Outcomes.** Conversations, distinct users, the success rate, failures,
  and the behavioural share of failures: the failures whose
  `is_technical_failure` is false. Also the count of each `failure_type`.
- **Memory signals.** Per organisational kind (`user_taught`,
  `user_corrected`, `source_gap`, `knowledge_missing`), counted and per
  conversation, with `knowledge_missing` reported on its own. Only
  session-analysis signals that are not withdrawn count. When a conversation
  has a complete capture, only the signals of its latest complete prompt
  version count, so a re-capture at a newer prompt version is not counted
  twice; without one, all of its signals count. Open Knowledge Questions
  applies the same rule. Personal signals never count.
- **Attribution.** The share of conversations with a `memory_item_usage` row,
  meaning a memory item was delivered or retrieved.
- **Empty is not missing.** A node with nothing in the window is listed with
  zero counts and `null` rates.

### Topic Findings

A daily, deterministic `session-topic-findings` job (no LLM calls) flags the
Conversation Topics and Categories that need attention, from node health
over a trailing window. Design: spec §3.5. It runs whenever `session_analysis`
and clustering are on, and is Postgres-only. The scheduler registers its row at
`daily 07:00`.

- **What it evaluates.** Every active Topic and every active Category,
  over `window_days` (default 30) of conversation end times. A dormant,
  retired or merged node is not evaluated, so a finding on it resolves.
- **Low success.** The node's success rate sits at least
  `low_success_gap_points` (15) percentage points below the instance's, over
  at least `low_success_min_conversations` (20) conversations from at least
  `low_success_min_users` (3) people, and at least
  `low_success_min_behavioral_share` (0.6) of its failures are behavioural.
  The instance's rate is over every analysed conversation in the window
  that is not a probe, placed or not.
- **Recurring missing knowledge.** At least `missing_knowledge_min_signals`
  (3) `knowledge_missing` signals in the node's conversations, from at least
  `missing_knowledge_min_users` (2) people.
- **Repeated teaching.** `user_taught` plus `user_corrected` signals per
  conversation reach `teaching_rate_multiple` (2.0) times the instance's
  rate, from at least `teaching_min_users` (3) people who taught or
  corrected. An instance with no teaching at all flags nothing.
- **Signals** count the way node health counts them: session-analysis
  signals that are not withdrawn, at the latest complete prompt version.
  "People" for the two signal kinds means the distinct people whose
  conversations carry the signal.
- **Storage.** One row per finding in `session_topic_findings` (Alembic
  revision `*_session_topic_findings`): the node, `kind`, `window_start` (the start of the window it was
  detected in), `window_end` (the end of the latest window in which the
  condition held), the `metrics` it was judged on and `evidence` (up to ten
  conversation keys, newest first), both as detected, `status`,
  `proposal_id`, `detected_at`, `updated_at` and `dismissed_by`. At most one
  finding per node and kind is `open` (a partial unique index).
- **Lifecycle.** While the condition holds, each run moves the open,
  acted-on or dismissed finding's `window_end` forward and nothing else:
  `metrics` and `evidence` stay as detected, so no stored count changes from
  day to day where it could be differenced to single one person out. Once the
  condition has stayed clear for a full window, an `open` or `acted` finding
  becomes `resolved`. A `dismissed` finding stays dismissed and keeps the
  node quiet while the condition holds. A return opens a new finding only
  when the job's previous successful run had already seen the condition
  clear for a full window, so a stretch with the job off never reopens a
  dismissed finding by itself. `acted` is set when a
  skill proposal is drafted from a finding (see *Skill proposals* below).
- **One finding for one piece of evidence.** A Category is not flagged when
  one of its Topics holds the same finding with the same count: the same
  failures, or the same missing-knowledge or teaching signals. The Topic says
  everything the Category would. A live Category finding that becomes such a
  repeat resolves on the next run, unless it is dismissed or a proposal
  references it, in which case it is held. A Category finding opens again once
  another Topic adds to the count, and resolves again without waiting a window
  once that Topic's signal ages out, each time as a new finding. Dismissing the
  Topic's finding does not bring the Category's back while the two counts match,
  so nothing flags that Topic while the dismissal holds.
- **A finding changes nothing by itself.** It is read, routed and
  dismissed; nothing is applied, proposed or filed from it here.

Where findings go:

- **The Improvement page** lists them on its **Topic Findings** tab (admins,
  shown while the switch is on), open and acted-on ones apart from closed
  ones, with Dismiss. Findings feed the Improvement Loop, so the tab sits
  with the rest of Improvement and needs `corporate_memory_v2` on like the
  other tabs; with memory off the job still runs and the CLI and API serve
  the findings.
- **Open Knowledge Questions** show each question's Conversation Topic and
  sort questions whose Topic, or whose Topic's Category, has an open
  recurring-missing-knowledge finding first (`topics[].finding_id`).
- **Memory proposals** carry the Conversation Topic most of their evidence
  conversations sit in (`topic`), and a proposal read carries the open
  repeated-teaching findings on the Topics and Categories of its evidence
  (`topic_findings`) as context for the reviewer: where, and how many of
  the proposal's own conversations sit there; no rates, no counts of people,
  no conversation keys. Every reviewer who may open the proposal sees this,
  domain curators included, since it describes the proposal's own evidence;
  a metric owner reading a semantic-layer finding gets neither `topic` nor
  `topic_findings`.

Surfaces: `GET /api/admin/session-analysis/taxonomy/findings` and `POST
.../findings/{id}/dismiss` ([API reference](api-reference.md)), both `404`
while the switch is off, `agnes admin
session-analysis findings list|dismiss`, and the `admin_session_taxonomy`
MCP tool with `findings=true`. The read route is audited because `evidence`
names other people's conversations. The MCP tool returns node, kind, status
and window only: no `metrics` and no `evidence`, so nothing that names a
conversation, and no fresh per-window count of people, reaches an agent's
transcript.

#### Agent findings

The same job also evaluates every named agent: not the default agent, whose sessions follow the
workspace prompt, and not a deleted one. Design: spec
`2026-10-22-prompts-as-a-loop-target-design.md` §2.1–2.2 and §7.

- **Which conversations.** Placed, non-probe conversations in the window, with
  the agent each session ran as (`session_facets.agent_id`). Private
  sessions, memory-off sessions, Slack channel threads, builder
  sessions and analyst sessions marked private are left out at read time,
  even when an older facet row survived the session being made private.
- **Agent low success** (`agent_low_success`). The agent's success rate sits
  at least `gap_points` (15) below the rest of the instance on the same
  Topics: each of the agent's Topics is weighted by the agent's own
  conversations in it and compared with everyone else's success rate there,
  so an agent that only takes hard Topics is not flagged for it; Topics no one
  else worked in drop out of both sides. It needs `min_conversations` (20)
  from `min_users` (3) people, and at least `min_behavioral_share` (0.6) of
  its failures must be `misunderstanding`, `incomplete_response` or
  `quality_issue`.
- **Storage.** A row in `session_topic_findings` with `agent_id` set and
  `node_id` null (Alembic revision `*_agent_findings`), at most one open per
  agent. `metrics` and `evidence` stay as detected, like a Topic Finding's;
  `metrics` adds the spread at detection (`failure_topics`, `failure_people`,
  `top_person_share`), and `evidence` holds at most three conversations from
  any one person.
- **Qualifying for an Instruction Proposal** (`qualification`, rechecked by
  every run while the finding is open, on that run's window, so a spread that
  narrows to one person later stops qualifying). Each rule is checked without
  an LLM call:
  1. *Across tasks*: the behavioural failures span at least `min_topics` (2)
     Topics, counting a Topic once it holds `min_failures_per_topic` (2).
  2. *Not already explained*: no knowledge, semantic-model, source-gap or
     skill proposal that is open, or was decided within the window, has
     evidence on the same conversations or comes from a Topic Finding on the
     same Topics or their Categories. `waiting_on` names them.
  3. *Many people*: at least three people, none above a third of the
     failures. These two floors cannot be loosened by configuration; one
     person's preference belongs in a Standing Instruction.
  4. *Editable*: the instructions are inline, an Instruction Artifact or a
     git file (`instructions`), and not a Personal agent's built-in text.
  The rule outcomes are stored, never re-derived counts, so nothing a daily
  run writes can be differenced to single one person out.
- **Who sees them.** Admins only, on the same list, CLI and MCP tool as Topic
  Findings (`level` `agent`). Nothing is
  drafted from a finding yet.

### Skill proposals

A low-success Topic Finding whose failures are procedural (how to do the
work, not what is true) becomes a skill proposal: an `improvement_proposals`
row with `target_kind='skill'`. Design: spec §3.6. It is off by default
behind the `session_analysis_skill_proposals` admin setting
(`session_analysis.skill_proposals.enabled`), needs Topic Findings on, and
is Postgres-only.

- **When it runs.** Each Topic Findings run that succeeds queues one
  `skill-draft` job (LIGHT lane). The job reads the open low-success
  findings on active Conversation Topics that have no routing decision yet,
  oldest first, and makes at most ten LLM calls per run; findings the rule
  decides cost no call, so they never wait behind ones that need the model. A Category finding is never drafted from: it
  has no single Topic, so it stays on the Topic Findings tab as context.
- **The procedural-or-not decision.** It is recorded on the finding
  (`routing`: `route`, `reason`, `decided_by`, `decided_at`, `model`,
  `problem`) and made once per finding.
  - *By rule, with no LLM call:* when fewer than 3 of the finding's sampled
    failures, or less than half of them, are misunderstandings, incomplete
    responses or quality issues, the finding stays with memory
    (`route=memory`, `decided_by=rule`). Capability gaps and tool errors
    never count: they become issue reports for the Agnes team (*Recurring
    failures become issues*), never a skill.
  - *By the model, otherwise:* one structured call to the instance's
    configured provider (`session_analysis.model` when set) decides and,
    when the answer is procedural, drafts one skill (name, description,
    body). A `not procedural` answer leaves the finding with memory
    (`route=memory`, `decided_by=model`).
- **What the drafter reads.** The Topic's name and description; the facets
  (label, summary, `improvement_suggestion`, failure type) of the finding's
  sampled failed conversations and of up to five succeeded ones in the
  Topic; up to ten `knowledge_missing` statements from the Topic, of which
  only those about how to do something count toward a skill; up to five
  active memory items that match the Topic and that everyone may read
  (organisation-wide scope, no memory domain and, while SharePoint access is
  enforced, no dependency on a SharePoint file); and up to fifteen existing
  marketplace and Store skills that match it, skipping a marketplace
  `SKILL.md` that resolves outside its plugin directory. Never a
  transcript, a conversation key, a person or a group-scoped or
  domain-restricted memory item.
  Every sample is fenced as data and the rules sit in the `system` channel.
- **Overlap.** Existing skills are shown to the model under short refs
  (`s1`…`s15`). Only a shown skill can become a target: a ref that was not
  shown is ignored, and a draft named exactly like one shown skill becomes
  an update of it. A skill that was not shown is never a target, whatever
  the draft is called.
  An update names its target: a marketplace's id and the repository path
  of its `SKILL.md`, or a Store item id. When the marketplace or the Store
  could not be listed in full, including a marketplace `SKILL.md` that could
  not be read, the proposal says so (`overlap_checked=false`).
- **What the draft may contain.** No conversation content, personal data or
  customer names. The model is told so, and that instruction is the only
  guard against a name. Mechanically, email addresses and phone numbers are
  redacted, and a draft that repeats any eight-word run from the
  conversation summaries, suggestions or questions it read is refused
  (`route=held`, `problem=copies_conversation`), as is an incomplete one
  (`problem=incomplete_draft`) or an answer that does not parse
  (`problem=unusable_output`). A reason that repeats conversation text is
  replaced by a generic one. A failed call (timeout, rate limit, no LLM)
  records nothing, so the finding is tried again on a later run.
- **The proposal.** `action` is `create` or `update`, `target_id` names the
  existing skill for an update, and the status starts `drafted` (queued for
  checks) while `session_analysis_skill_apply` is on, `unverified` otherwise. The payload carries the skill,
  its target, `finding_id`, `node_id`, `topic_name`, the routing reason and
  `admin_only: true`. It has no evidence rows and `support_distinct_users`
  is 0: the conversations behind it stay on the finding, which only the
  admin REST route and the admin CLI return. The finding moves to `acted`
  with `proposal_id` set, in the same transaction.
- **Review.** Admins review it on the Improvement page beside memory and
  semantic-layer proposals, so reviewing needs `corporate_memory_v2` on like
  the rest of that page; curators and metric owners never see it. It is
  never applied automatically. While `session_analysis_skill_apply` is off,
  approving answers `409 skill_apply_unavailable` and the page offers only
  Reject. Rejecting closes it; the finding stays `acted`.

### Skill checks and apply

Behind the `session_analysis_skill_apply` admin setting
(`session_analysis.skill_proposals.apply`, off by default, needs
`session_analysis_skill_proposals` and corporate memory checks), a skill
proposal is checked like a memory proposal and an admin can apply it. Design:
spec §3.6 and §9 (SA2-14).

- **The shadow agent.** A skill check runs the instance's default agent as the
  check-runner user, the same base memory checks use. It is not a stored
  agent profile, so a draft never reaches anyone's session. At spawn
  (`ChatManager`, `src/session_analysis/skill_checks.py::check_session_skill`)
  the session's attempt row names its arm:
  - the candidate arm gets the drafted skill;
  - the baseline arm gets the target skill's current text for an update, and
    nothing for a new skill.

  For an update both arms use the target skill's own name, so the draft is
  tried where it would be installed. The skill is written into that session's
  own `.claude/skills` (the draft-skill preview path, so both chat engines
  carry it). Its fingerprint is stamped as the attempt's
  `overlay_fingerprint`, and an attempt without it is discarded: a candidate
  attempt always, and a baseline attempt for an update. An update whose target
  text cannot be read is not checked at all; its evaluation ends as `error`, so
  it can be re-run but not approved. Memory rules are the same in both arms.
- **The queue.** Skill proposals join the memory check queue only while the
  switch is on (`checked_target_kinds()`). They share the daily check budget,
  and memory proposals are claimed first.
- **Checks.** Two at most per proposal, drafted from the Topic's name, the
  skill's name and description (never its body) and up to five failed facets
  from the finding.
  - Each check is a task and a rubric of two to four criteria (`rubric` in the
    check's expectations).
  - The same filters as the drafter apply: data fenced, contact details
    redacted, and a task or criterion that repeats an eight-word run from the
    facets is dropped.
  - The judge (the memory-check judge's extractor, `skill_check_grade`) sees
    the task, the answer and the tools called, and an attempt passes when
    every criterion is met.
  - Regression checks are the two memory items nearest the skill's
    description, as for memory. A check that got worse makes the verdict
    *Failed*.
  - A skill proposal's verdict is shown (`evaluation` in its summary) only
    while the switch is on, so turning it off returns the review page to its
    unchecked view; a check run the switch paused mid-way still reads
    *Checking* until it is turned back on. A skill with no clear gain waits under *Needs your
    input*, since it may still be approved.
- **Approve and apply** (`PATCH /api/memory/proposals/{id}` with
  `decision=approve`, admin only). Approval is refused:
  - while the checks run (`409 skill_checks_running`);
  - before any check run, for a proposal drafted while the switch was off
    (`409 skill_not_checked`: re-run its checks first);
  - when its last check run did not finish, because the daily budget ran out
    or a run failed (`409 skill_check_incomplete`: re-run its checks first);
  - after a check got worse (`409 skill_check_failed`);
  - while the switch is off.

  Verified and no clear gain may be approved, with the verdict shown; a skill
  whose checks could not finish is never published. Where the skill goes:
  - **A new skill** is published to the Store as an organisation skill, owned
    by the approving admin.
    - The Store's safety review runs first, as a dry run with the LLM review.
      A refusal is `409 skill_store_blocked`, with nothing created.
    - Like every organisation item it is listed for everyone (`access=everyone`)
      once the Store's review approves it, and it is served to nobody before
      that.
    - It is installed (`required` grant) for the `groups` the admin picks,
      through the Access page's own grant path (`app/api/access.py::create_grant`),
      so its invariants, audit row and review release all apply. `everyone` is
      a choice, never a default, and no group is `422 skill_groups_required`.
    - A grant that fails after publishing is listed in `applied.groups_failed`
      for an admin to add on the Access page. The proposal still closes, so a
      retry never publishes a second copy.
  - **An update to a Store skill** passes the same safety dry run first (a
    refusal is `409 skill_store_blocked` and the proposal stays open), then
    becomes a pending Store version. Installers keep the approved version
    until the Store's review promotes it, and a version already under review
    is `409 skill_target_pending`.
  - **An update to a curated-marketplace skill** is not written anywhere.
    Agnes has no write access to marketplace repositories. Approval records
    the decision, and the page shows the finished skill with its repository
    path for the maintainers to apply.

  The proposal moves to `applied` with `payload.applied` (`destination`,
  `entity_id`, `version`, `groups`, or the marketplace path). The Store's
  current review state is read live into `skill.applied.store_review`.

Surfaces: `GET /api/memory/proposals?target_kind=skill`, `GET` and `PATCH
/api/memory/proposals/{id}` (the `skill` field), `routing` on `GET
/api/admin/session-analysis/taxonomy/findings`, `agnes admin memory
proposals list --target skill` and `show`, and `agnes admin session-analysis
findings list`. No MCP tool reads skill proposals or a finding's routing.
While the switch is off every one of them hides skill proposals: the list
answers `404 skill_proposals_disabled`, a skill proposal's detail and
decision answer `404 proposal_not_found`, and Topic Findings leave out
`routing` and a skill proposal's `proposal_id`. Drafts made while it was on
are kept and come back when it is turned on again.

### Impact per node

Corporate memory's Impact (`src/corporate_memory/impact.py`, design: spec
§3.2) compares conversations a memory item reached with conversations in
the same Conversation Topics that none reached: a Memory Reach Comparison. An
item reached a conversation when it was delivered to it, a search returned it
or the agent cited it, so this doesn't mean the item was used. The comparison
is observational, not a measure of effect, because who an item reaches isn't
random; a gap can come from who asks and what they ask, so the panel and the
Improvement page show counts and say so. Memory checks are what test whether an
item changes the answer. The API field keeps the name `impact`; the panel calls it
"Success with and without a memory item". It reads the same conversation
rows as node health (`session_taxonomy_repo().conversation_outcomes()`, one
query over `session_conversation_paths`), so a conversation belongs to the
durable taxonomy node its path names now, and a refit that keeps node ids
keeps every number.

- **Per node and rolled up.** `GET /api/memory/impact` lists every Topic with
  an attributed conversation, and the same comparison per Category and
  Theme. A node's comparison set is its unattributed conversations in Topics
  that have an attributed one: a Category with one Topic where memory was
  used and one where it never was compares only the first. A node with no
  attributed conversation has no impact row on the Impact page, and zero
  counts with `null` rates as `impact` in the taxonomy tree read
  (`GET /api/admin/session-analysis/taxonomy`, the CLI's `taxonomy show`
  and the MCP `admin_session_taxonomy` tool), which carries it only while
  `corporate_memory_v2` is on.
- **Both corpora.** Chat and analyst conversations count. A corpus is
  attributable in a window when it is chat, or when at least one of its
  conversations in the window has a usage row. An analyst corpus with none
  is reported as not attributable yet (`corpora[].attributable: false`) and
  left out of every comparison, because an instance whose analysts' CLIs
  predate analyst attribution would otherwise count every analyst
  conversation as one that no item reached. Within an attributable analyst
  corpus the gaps above still apply: a Codex session or a telemetry-only
  session can receive an item and be counted as unattributed.
- **A run fitted before the taxonomy existed.** Its Topics carry no node id
  until the next fit matches them, so the same-topic comparison falls back to
  the run's clusters (`cluster_id` in `session_conversation_paths`) for those
  conversations, and the per-node lists stay empty until that fit. The
  miscellaneous bucket is never a comparison group.
- **Probes** count toward nothing, as in node health.

### The hierarchy page

The `session_analysis_hierarchy` rollout switch (`session_analysis.hierarchy.enabled`,
off by default) puts the taxonomy on the React page
(`web/src/features/admin-session-analysis/taxonomy.tsx`). `GET /status`
reports it as `hierarchy`, so the page reads one flag. While it is off the
page keeps its Themes, Categories and Topics tables, and the
parameters below and every `/taxonomy` route except `/taxonomy/findings`
(the tree, nodes, events, health, the four edits and rebuilds) answer
`404 session_analysis_hierarchy_disabled`, after the Transcript access check
and before the admin check of the edits and rebuilds. The CLI's
`taxonomy` commands and the `admin_session_taxonomy` tool read those routes,
so they refuse too; `taxonomy refit` (`POST /topics/refit?cold=true`) does not.

- **Overview.** Themes (with an Unplaced line), the Conversation Taxonomy
  table and What changed replace the Categories and Topics sections. The
  placed, Unplaced and probe counts above the table are the tree's
  `placement`, over every analysed conversation, and are labelled "all time"
  so they are not read as the window's. The
  table groups Categories by Theme and nests Topics under an opened Category;
  Categories with no live Theme and Topics with no live Category get their
  own groups. It reads the tree with `trend=true`: four weekly windows ending
  now, one `node_health()` call per level per week, so each node carries
  `trend: [{since, until, conversations, success_rate}]`, oldest first. Every
  count and rate in the table, group headers, node panel and child tables reads
  `health`, over the page's 7/30/90-day window across both corpora, since
  `node_health()` has no corpus filter. The taxonomy routes pass
  `window_on="conversation_start"` and `window_since(days)`, so a Theme's count
  matches the Themes table at the "all" corpus setting; `conversations` on a
  node stays all time and shows only under an "all time" label. A node's Impact
  uses the same window, and its "Show the last N days in Conversations" link
  opens both corpora, so the row's count and the list it opens agree. Topic
  Findings keep the default `conversation_end` window. A rate with fewer than
  `MIN_RATE_COUNT` (10) conversations shows only its count, with no percentage
  or pill, and the trend uses only the weeks that reach it. The Topics fact is
  the count of live Topic nodes, not the run's requested `k`. The fit facts come from the
  tree's own `run`, plus drift and pending embeddings from `/topics` when
  clustering is available.
- **What changed** reads `/taxonomy/events` from the chosen date, a week ago
  by default, as an `ActivityList` feed grouped by period.
- **Drill-through.** `?node=<id>` opens a node in a side panel: health,
  failure types, memory signals and the node's `impact` (while
  `corporate_memory_v2` is on), its child nodes, up to ten member
  conversations nearest the centre with a link to the Conversations tab
  filtered to the node, and its own events. Rename, Move, Merge and Retire
  sit in the panel's ⋯ menu; Rebuild and the cold refit
  (`POST /topics/refit?cold=true`) sit in the taxonomy section's ⋯ menu.
- **Conversations.** `/facets` takes `q`, `theme` and `topic`. `q` searches
  `task_label` and `task_summary` case-insensitively; every
  whitespace-separated word must appear in one of the two, only the first 8
  words count, and `%` and `_` match themselves. Accents are not folded.
  `theme` and `topic` take node ids and filter through
  `session_conversation_paths`. Both paged lists use the shared `Pager`
  through `?page=`.

### Success history and snapshots

`GET /history?range=4w|3m|launch|all` and the tree's `trend_range` share one
window (`history_window` in `app/api/admin_session_history.py`): seven-day
buckets counted forward from the range's start, the last one ending now (and
shorter when the range is not a whole number of weeks). `launch` starts at
`session_analysis.launch_date` (read live; an unparsable value counts as unset)
or else at the first analysed conversation; `all` starts at the first analysed
conversation. Conversations count by `conversation_start`, with the same
exclusions as `daily_trend` (probes, Correct Refusals, private). Each bucket is
one grouped query (`weekly_history` on the facets, `node_weekly_trend` per
taxonomy level), not one query per week. `small_sample` marks a bucket under
`MIN_RATE_COUNT` (10, `src/session_analysis/history.py`, the same value as
the page's `MIN_RATE_COUNT`); the page leaves those weeks out of the rate line.
Neither is gated by a switch.

A snapshot
row (table `session_analysis_snapshots`, Postgres-only, `0584`) holds `label`,
`taken_at`, `as_of`, `since` (the launch day, or null for all time),
`backdated` and a JSON `payload` built by `build_snapshot_payload`: adoption
since launch and over the four weeks before `as_of` from the facets, and the
same per Theme from `node_health(level="theme")`. Counts only: no user ids,
thread ids or summaries, so the JSON, Markdown and CSV renderings carry
nothing more. Themes come from the live taxonomy, so a back-dated snapshot
counts old conversations under today's Themes and is flagged. `compare`
matches Themes by id, so a rename stays one row, and reports the rest as `new` or `gone`. CSV cells
that start with `=`, `+`, `-` or `@` are prefixed with `'`.

### Availability

Reading or acting on topics can report one of five distinct reasons rather
than a generic "unavailable" — conflating any of these would send an
operator down the wrong fix:

1. `session_analysis.enabled` is `false` — session analysis itself is off.
2. `session_analysis.clustering.enabled` is `false` — clustering specifically is off.
3. the embedding model degraded on a worker at runtime — either an encode
   failed, or the model never loaded at all. **Restart the worker** (for a
   model that never loaded, fix its weight cache or the host's egress
   first) — not the extra's fault.
4. the `agnes[embeddings]` extra is absent — **install it**, or run the standard image, which ships it.
5. the app-state backend is DuckDB — every read answers `available: false`
   with the reason `requires the Postgres app-state backend`, as a clean
   `200` rather than an error; both worker jobs degrade the same way (a
   `"skipped"` result) rather than raising, matching the same
   catch-and-degrade convention `session_facets`' own consumers use (see
   [Where the data lands](#where-the-data-lands) above — the *raw* repo
   resolution still raises the typed `RequiresPostgresBackend`, which is
   what the two READ endpoints (`GET /topics`, `GET /topics/{topic_id}`) and
   both job handlers each catch explicitly). The refit endpoint touches no
   Postgres-only repo of its own — it enqueues through `jobs`, a frozen
   dual-backend pair — so it used to answer `"enqueued"` on DuckDB and let
   the queued `session-topics-fit` job degrade later, which meant an
   operator was told a refit was coming that could never run. The shared
   availability gate now resolves a clustering repo itself, so this state
   is refused up front (`"skipped"`, same Postgres-backend reason) and
   `refit_available` reports it too, which is what keeps the page's button
   off rather than offering a control guaranteed to do nothing.

`GET /api/admin/session-analysis/status` carries the same answer as
`clustering: {available, reason}`, so an operator checking whether the
feature is on sees why topics are missing without opening the Topics
section. An instance with clustering switched on but nothing embedded and no
run (the usual sign of a missing extra) reads `available: false` with the
reason, never a silent `true`.

States 3 and 4 look identical from `embedding_capability()` alone (it
returns `False` for both, and it documents that a degraded model IS the
truth once it happens), and the `/admin/session-analysis` page renders in
the **api** process while the embedder degrades in a **worker** process, so
the api side has no in-memory way to see it. The assign job closes that gap
by raising a typed `EmbedderDegraded` on any encode failure, whose message
carries the marker `embedder_degraded:`; the worker runtime persists that
into `jobs.error`, and the page reads it back
(`jobs_repo().list(kind="session-topics-assign", limit=1)`) to report state
3 specifically.

There are two ways into state 3, and `_load_model` collapses both of them
with state 4 by caching `_model = False` for all three: a failed *encode*,
and a failed model *construction* — a rich image on an egress-restricted
host with no cached weights. The second used to be reported as state 4 and
skipped cleanly on every tick, while the api process (whose own `_model` is
still `None`, so `embedding_capability()` falls through to a package probe)
rendered the feature as healthy indefinitely. The assign job now asks
whether the package itself is importable — `embedding_extra_installed()`,
which deliberately ignores the cached model — and treats "importable but
unloadable" as a degradation, persisted and raised exactly like an encode
failure. State 4 stays a clean skip, because a missing package is not a
degradation.

A degraded embedder is **process-wide and sticky until that
worker restarts** — `embed_texts` flips its cached model off permanently on
any encode failure — so the assign job keeps failing and retrying (every 5
minutes, per its `retry_in_seconds`) until someone restarts it. That is
intended, not a bug: it is the loudest available signal for a state that
needs a human to notice it, and it is why state 3 is reported as its own
page state instead of folded into state 4 — the fixes are different
(restart a process vs. rebuild an image).

The page's **Refit topics** button follows a *different* gate from the panel
around it, and `GET /topics` answers both questions rather than letting the
browser infer one from the other: `available` for the read, `refit_available`
(with `refit_reason`) for a fit. A fit clusters vectors that are already
stored, so it survives states 3 and 4 — and state 3 is exactly when a stale
run most needs refitting, because a degraded assign job raises at its own
embedder gate and can no longer job-chain a refit. Gating the button on
`available` disabled the one control still capable of recovering the run.
Both gates are `_clustering_availability`, called with and without
`needs_embedder`; neither is a browser's to guess at.

### Known limitations

- **Assignment rows have no foreign key to `session_facets`.** This is
  deliberate, not an oversight: an `ON DELETE CASCADE` would mutate a
  *completed* run — deleting a facet row would silently shrink a historical
  run's assignment count while that run's stored `session_topics.size`
  stayed put, contradicting the invariant that a completed run is immutable.
  `ON DELETE RESTRICT` would instead block facet retention outright. Neither
  is acceptable, so there is no FK at all. **If a facet-retention or purge
  job is ever added, it must purge `session_topic_assignments` rows
  alongside**, or they will orphan.
- **A degraded embedder is process-wide and sticky until that worker
  restarts.** See [Availability](#availability) above — the assign job will
  keep failing and retrying every five minutes until someone restarts the
  worker. That is intended, not a bug.
- **An `EMBEDDING_VERSION` or `PROMPT_VERSION` bump re-embeds the whole
  corpus and forces a refit.** A version bump invalidates every stored
  embedding (the cache key includes it) *and* the active run, because that
  run's centroids are points in the old vector space and assigning a
  newly-embedded row against them would be meaningless rather than merely
  imprecise. Embedding is local and free, so this is not an LLM bill — but
  it is not instant either, and a large corpus takes real wall-clock time to
  drain through `max_embed_per_run`-sized ticks.
- **Drift and the pending-embeddings count answer different questions, and
  neither substitutes for the other.** Drift is the fraction of the active
  run's assignments placed by nearest-centroid since the fit — "are the
  topics still true." Pending-embeddings is the count of analysed
  conversations with no current embedding — "are the topics still about
  everything." A growing never-embedded backlog (a stuck assign job, or an
  operator who raised `min_conversations` above what has actually been
  embedded) is invisible to drift, which only ever looks at rows that
  already have an assignment; that is why the page reports both numbers
  side by side rather than folding one into the other.
- **Topics carry provisional names only.** Each topic's `provisional_name`
  is the `task_label` of the conversation nearest its centroid — zero LLM
  cost, computed inside the fit, and good enough to be actionable ("Debug a
  failing snapshot fetch (+212 similar)" rather than "Cluster 47 (213)")
  but not a final name. LLM-generated naming is a later increment.
- **For whoever builds the naming increment: auto-refit is free only because
  this increment makes zero LLM calls anywhere** — embedding, the fit, and
  incremental assignment are all local. Once an LLM names each topic, an
  automatic refit implies an automatic re-naming bill across every topic on
  every trigger (age, drift, or a version bump). The naming increment must
  decide explicitly whether naming follows a refit automatically or waits
  for an operator to trigger it — this is recorded here so that call gets
  made deliberately rather than inherited by default.
- **Only the built-in models' weights are in the image.** The image
  downloads `BAAI/bge-m3` and `BAAI/bge-small-en-v1.5` at build time into
  `HF_HOME`, so both load with no network. `search.embeddings.builtin_model`
  picks one of them (`bge-small` unless set or the switch `bge_m3_default` is on); one assign run embeds for about 300 s; a bare-metal install with an
  empty cache, downloads weights from the Hugging Face Hub on first use. On
  an egress-restricted host that download fails, and `embed_texts` degrades
  exactly like a real encode failure would: the cached model latches to
  `False` permanently (see [Availability](#availability) above). The gate
  then reports "restart the worker to recover" for what is actually a
  network-egress problem.
- **Refit churn is expected during the initial backfill, not a bug.** At
  `max_embed_per_run = 2000` on a corpus of 25k conversations, drift exceeds
  the default 20% threshold on nearly every assign tick from roughly the
  third tick onward — the newly-embedded share of the corpus is still large
  relative to what the last fit covered — so a refit runs about once an
  hour, with every topic's id renumbered each time (KMeans labels are not
  stable across fits), until the backlog fully drains. This is the intended
  behavior of the drift threshold, not a mistuned default, but it does mean
  topic ids are not a stable identifier to link against during a backfill.
- **The drift banner reports counts, not the mean-distance ratio the design
  also calls for.** `drift_for` (`src/repositories/session_topics_pg.py`)
  returns only `{"total", "incremental"}` — the fraction of assignments
  placed by nearest-centroid since the fit. The design additionally
  describes a mean-distance-based signal (how far incrementally-assigned
  points sit from their centroid, not merely how many there are), which
  would catch a corpus that has drifted qualitatively even while the
  incremental *share* stays under threshold. That signal does not exist yet
  — recorded here as a known gap deferred to a later increment, not
  something the current page silently claims to already show.
- **A collapsed sliver's per-point distances are measured against its
  pre-collapse centroid, not the miscellaneous bucket's.** `collapse_small_
  topics` folds several undersized KMeans clusters into the single
  `topic_id = 0` bucket, but each member's stored `distance` was computed in
  `kmeans_fit` before the collapse, against that member's ORIGINAL cluster's
  centroid — not the mean-of-members centroid `_centroids_for` gives the
  miscellaneous bucket afterward. A distance shown on the drill-through view
  for a miscellaneous-bucket conversation is therefore a real number, just
  not one measured against the same center the bucket itself now reports.
  Scoped out deliberately (Devin review, PR #2746): this only affects
  per-point distances for already-collapsed slivers, never the bucket's own
  `mean_distance` or membership, and recomputing every collapsed member's
  distance against the new mean centroid is a real but separate change, not
  bundled into this fix wave.
- **The drift-driven refit trigger lags by up to one assign tick.**
  `_refit_reason` is evaluated inside `run_assign`, which runs on the
  `session-topics-assign` schedule (hourly by default). A refit that becomes
  due partway through a tick interval is not enqueued until the NEXT tick
  notices it, so the trigger is accurate to within one tick, not
  instantaneous. Harmless: a refit landing at most one hour later than the
  threshold was crossed does not change which conversations get assigned in
  the meantime (the active run's centroids are still used, exactly as
  designed for every other refit reason — see the note on `run` staying
  non-`None` in `run_assign`'s docstring), so this is a bounded delay, not a
  correctness gap.
