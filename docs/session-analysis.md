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

Off by default. Turn it on with `session_analysis.enabled: true` in
`instance.yaml` — see [Configuration](#configuration) below.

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
  (today `session_facets:v1`), not a bare `session_facets`. The version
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

| Key | Default | Bounds / notes |
|---|---|---|
| `enabled` | `false` | Any non-true-ish string (`"false"`, `"no"`, `"off"`, `"0"`, `""`) is treated as disabled, not truthy — an `${ENV_VAR}` substitution that resolves to one of those strings does not accidentally turn the feature on. |
| `model` | `""` (blank) | Blank means **the instance's own `ai.model`** — whatever the rest of Agnes uses, which may be a frontier model. It is not a cheap default. Because this feature makes one call per conversation, pinning a small structured-extraction model here is the cost control: measured locally, a small model costs roughly $0.0024/conversation. `/admin/session-analysis` shows the model actually resolved. |
| `corpora` | `[]` (both) | Subset of `["chat", "analyst"]`. An empty list, an absent key, or a list containing only unrecognized values all mean "run both corpora". An unrecognized entry inside an otherwise-valid list is silently dropped, not rejected. |
| `interval` | `1 hour` | How often each enabled corpus is swept, as a duration: `1 day`, `1 week`, `12h`, `90m`, `every 6 hours`, or a bare number meaning minutes. Clamped to `[5 minutes, 1 week]`. Wins over `interval_minutes` when both are set. A value this cannot read falls through to `interval_minutes` (and then to the default) with a logged warning rather than raising — same posture as every other knob here. `/admin/server-config` rejects an unreadable value at save time, which is the only moment a typo is visible to the operator who made it. |
| `interval_minutes` | `60` | The same cadence, in minutes — kept working for configs written before `interval` existed. Clamped to `[5, 10080]`. Prefer `interval`: it is the only spelling that can say `1 week`. |
| `max_conversations_per_run` | `500` | Clamped to `[1, 10000]`. Applies per scheduler tick, per corpus — it is the chat driver's page size, and the analyst driver's per-tick attempt cap. On the analyst side the platform-wide `SESSION_PROCESSOR_MAX_PER_RUN` env ceiling (default 50) still applies and the **tighter of the two wins**, so lowering this knob always bounds a run but raising it above the env ceiling does not. A non-numeric value falls back to the default rather than raising. |
| `max_concurrent` | `8` | Clamped to `[1, 32]`. In-flight LLM calls for the **chat** driver's per-tick page (extracted concurrently via a bounded thread pool). The analyst driver has no equivalent: the session-pipeline framework walks its sessions one at a time, and this knob does not change that. |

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
budget to the extractor as a per-call `timeout_s` (below a ~5s floor it does
not start the call at all), and the analyst driver passes a fixed 120s cap
per call. Either way, the provider client's own timeout cuts a call already
in flight at that deadline instead of running to the provider's worst case.
Running out of budget is not a failure on either side: the chat driver leaves
its watermark where it was and re-reads the same page next tick (the
conversations it already finished are cache hits); the analyst runner leaves
the unvisited sessions unmarked and picks them up next tick.

The chat driver resumes from a keyset watermark in `export_watermarks`
(`(last_message_at, id)` of the last row on the page, straight from
`iter_conversations`'s `keys` — never a record's own `conversation_end`) and
lags its upper bound by the shared `SETTLE_WINDOW`, so a conversation still
mid-turn at tick time is left for the next tick rather than extracted twice.

## Incremental caching

Facet extraction costs one LLM call per conversation, so both drivers cache
on the pair **(source, thread_id, conversation_end)** (plus `prompt_version`,
see below). `conversation_end`
plays double duty: it is a reporting field on the stored row, and it is the
cache key. A driver reads the current `(thread_id -> conversation_end)` map
for its corpus once per tick (`SessionFacetsPgRepository.get_cache_keys`,
one query rather than one existence check per candidate) and skips any
conversation whose live `conversation_end` still matches the stored one.
When a conversation gains a new turn, its `conversation_end` moves forward,
the cached row no longer matches, and it is re-extracted — a genuine
`INSERT ... ON CONFLICT (source, thread_id) DO UPDATE`, never an append, so a
re-extracted conversation has exactly one row in the aggregate, not two
generations of it double-counted.

Two things invalidate the whole cache, not just one conversation:

- **A processor `version` bump.** `FacetsProcessor.version` is read by the
  analyst-corpus session-pipeline framework; incrementing it reprocesses
  every session regardless of its cached `conversation_end`. The
  chat-corpus worker job has no processor `version`; its equivalent lever is
  the `PROMPT_VERSION` bump below.
- **A `PROMPT_VERSION` bump** (`src/session_analysis/record.py`). This
  constant is stored on every row (`prompt_version`) and read back on every
  tick: `already_extracted` (`record.py`) treats a stored row as current only
  when its `prompt_version` is at this generation or newer, and the chat
  driver's watermark is versioned (`session_facets:v{PROMPT_VERSION}`), so a
  bump re-walks and re-extracts the whole corpus automatically (see
  [Known limitations](#known-limitations)). Bump
  it **only** for a deliberate prompt change: every existing row becomes
  stale project-wide the moment you do, and reprocessing the backlog costs
  real LLM money.

## Reconciliation: how `task_succeeded` is decided

The LLM's own verdict is not the last word. Six ordered rules run in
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
   run's last turn under `user_id='external:<kind>'` — its pull request
   merged (`success`), closed unmerged or reverted (`failure`), reopened, or
   a `custom` outcome. That is fact about whether the work landed, so it
   outranks every signal read off the conversation itself, a recovered
   error included — but never a person's own thumb (Rule 1). Several
   outcomes on one conversation are a timeline, not a vote: the **latest**
   wins (merged, then reverted, is a failure; merged again after a reopen is
   a success). A failure is `behavioral` (the work was wrong, not the
   machinery), carrying the model's own `failure_type` when it gave one,
   else `quality_issue`. The analyst corpus has no agent runs and always
   contributes `None`.
3. **`recorded_error`** — the platform *recorded* an error for this run
   (`last_run_status == "error"` or a non-empty `error_types`, sourced from
   the `llm_calls` ledger — not inferred from the transcript's tone). A hard
   override: Agnes's error signal is a fact, not a heuristic guess.
4. **`abrupt_termination`** — the conversation ended on a tool result with
   no assistant reply after it. This fires for the analyst corpus, where a
   session can genuinely end mid-tool-call. It does not fire for the chat
   corpus — `role="tool"` never occurs there, because a tool result rides
   inside a user-role content block rather than its own role — so the
   equivalent "died mid-flight" case on chat is caught by Rule 3 instead
   (an incomplete streamed run surfaces as a recorded `error_types` entry;
   see `app/worker/kinds_session_facets.py::record_from_conversation`).
5. **`long_engaged`** — 15+ turns, the model's own confidence at least 0.5,
   sentiment not `"frustrated"`, and the model didn't explicitly say "no".
   People do not stay engaged for 15 turns in a conversation that is going
   nowhere, so a long, calm conversation reads as a success even when the
   model declines to commit to one.
6. **`llm_verdict`** — falls through to the model's own `task_succeeded`
   field. A **missing** verdict (the model omitted the field, or the
   response failed to parse) is treated as failure, never as success by
   default.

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
quotes), and the aggregate is served from the local `session_facets` table.
If sending transcripts to your LLM provider is not acceptable for a given
deployment, leave this feature off — there is no pseudonymized mode for it.

## Triggering a run manually

Beyond the scheduled rows above, a run can be started by hand — useful for a
backfill, after a deliberate prompt change, or immediately after enabling the
feature, when waiting out a cadence to find out whether it works is the wrong
first experience.

- **Both corpora, from the admin page or the API**:
  `POST /api/admin/session-analysis/run?corpus=both|chat|analyst` — what the
  "Run now" button on `/admin/session-analysis` calls. This is a dispatcher,
  not a third pipeline: it runs the analyst corpus through the same
  session-pipeline runner and enqueues the chat corpus as the same worker job
  as the two per-corpus routes below, taking the same per-processor lock and
  the same batch caps as the scheduled pass, so it cannot double-spend
  against a tick already in flight. It reports per corpus what it started and
  what it skipped (and why), rather than failing the whole call because one
  half was not applicable.
- **Analyst corpus**:
  `POST /api/admin/run-session-processor?processor=facets` — the same
  parametrized entry every session-pipeline processor uses. Returns `400`
  if the processor isn't registered (e.g. the feature is off, or no LLM
  extractor is configured) and `409` if it's already running.
- **Chat corpus**: enqueue the worker job directly —
  `POST /api/jobs` with `{"kind": "session-facets"}`. The handler no-ops
  cleanly (a `"skipped"` result, not an error) if the feature is off, the
  chat corpus is excluded from `corpora`, or the instance is DuckDB-backed.

Both routes require admin (`Depends(require_admin)`).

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

  Only the six verdict columns (and that stamp) are held back. A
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
- **The scheduler reads its config once, at start.** `build_jobs()` runs at
  scheduler startup, so turning `session_analysis` on (or adding a corpus to
  `corpora`) takes effect on the next scheduler restart — same as every other
  conditionally-registered row. Until it restarts, "Run now" (above) is the
  way to process a batch — it needs no restart, which is the point of it.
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
  conversation, all over again. That is the intended way to roll out a prompt
  change (and the only way to pick up accumulated feedback, see above), but
  bump it deliberately and with the corpus size in mind, not as a routine
  edit. Bump the processor's `version` alongside it so the analyst corpus's
  own framework-level state is invalidated too.
