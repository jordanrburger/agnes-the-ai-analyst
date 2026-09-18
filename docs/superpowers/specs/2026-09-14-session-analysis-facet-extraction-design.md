# Session Analysis — Facet Extraction (increment 1)

**Status:** design approved, not yet implemented
**Date:** 2026-09-14

## Problem

Agnes accumulates conversations across two corpora and can say almost nothing
about what is in them. `/admin/sessions` lists analyst sessions one row at a
time; `/admin/telemetry` prices the LLM calls. Neither answers the question an
operator actually has: **what are people using this instance for, and where
does it fail them?**

Today the only way to get that answer is to ship the corpus somewhere else.
`observability.conversation_export` exists precisely for this — a worker job
POSTs newline-delimited conversation records to an external endpoint, with the
stated purpose "why are the answers bad, at scale". The analysis then happens
off-instance, in a system the operator has to build and run separately.

This design closes that loop: the same analysis, on-instance, governed by the
same RBAC and content policy as everything else, with no requirement to export
conversation content anywhere.

## Prior art

The approach is Anthropic's **Clio** pattern: rather than clustering raw
transcripts, distill each conversation to a small set of structured, PII-free
*facets*, then cluster the facets. Facets are cheap to store, safe to show, and
cluster far better than raw text because they have already discarded the
surface variation that dominates transcript embeddings.

The full pattern is six stages:

1. **Facet extraction** — per conversation, LLM → structured facets
2. **Embeddings & clustering** — embed facets, KMeans into leaf topics
3. **Cluster summaries** — LLM names each leaf topic
4. **Hierarchy & projection** — roll leaves into categories/themes, 2D layout
5. **QA & deduplication** — LLM cleans generated names
6. **Flatten** — one wide row per conversation with its topic path

**This document specifies stage 1 only.** Stages 2–6 are sketched in
"Later increments" below and get their own specs. Stage 1 is the thinnest
slice that is independently useful — it answers the category/success/failure
question without any clustering — and it de-risks the rest, because facet
quality on Agnes traces is the assumption every later stage rests on.

## What already exists

Three pieces of Agnes do most of stage 1's structural work already. The design
leans on all three rather than reimplementing them.

| Need | Existing |
|---|---|
| One complete record per conversation | `src/conversation_export.py::build_conversation_record` — 34 fields including identity, timings, turn/message/tool counts, tokens, cost, `messages_json`, `tool_calls_json`, `last_message_role`, `final_assistant_message_complete`, `last_run_status`, `has_error`, `error_types` |
| Incremental per-session processing | `services/session_pipeline/` — per-`(processor, session_file)` state, content-hash idempotency, `version`-bump backfill, scheduler cadence, admin run endpoint. `services/session_processors/verification.py` is an existing LLM-driven processor to model on |
| Provider-agnostic structured LLM calls | `connectors/llm` — `StructuredExtractor.extract_json(prompt, max_tokens, json_schema, schema_name, system)` with typed retryable errors |

## Corpora

Both are in scope, unified under a `source` discriminator:

- **`chat`** — `chat_sessions` / `chat_messages` in Postgres: web chat, Slack,
  Telegram, the agent API. `conversation_export.iter_conversations` already
  assembles these into the required shape.
- **`analyst`** — Claude Code session JSONL under `/data/user_sessions/`,
  uploaded by `agnes push`. `session_pipeline.lib.parse_jsonl` parses them and
  `session_processors/usage_lib.compute_summary` already derives counts,
  tokens, models, tool calls and tool errors.

A single `source` column keeps them queryable together while preserving the
ability to segment, and leaves room for a third corpus later without a schema
change.

## Architecture

The extractor is a **pure function** over a `ConversationRecord`. Two thin
drivers feed it, because the two corpora have genuinely different retrieval
mechanics — one is a directory of files, the other a Postgres keyset walk.

```
src/session_analysis/          pure: no DB, no HTTP, no LLM client
├── record.py                  ConversationRecord — the input contract
├── deterministic.py           non-LLM facets: language, tool stats,
│                              contains_code, conversation flow, abandonment
├── prompt.py                  facet prompt + JSON Schema for extract_json()
├── reconcile.py               deterministic overrides on the LLM verdict
└── extract.py                 extract_facets(record, extractor) -> Facets

drivers:
├── services/session_processors/facets.py
│      analyst JSONL. A SessionProcessor on the EXISTING session_pipeline
│      runner, inheriting its state table, content-hash idempotency and
│      version-bump backfill unchanged.
└── app/worker/kinds_session_facets.py
       chat sessions. A worker job walking conversation_export
       .iter_conversations by keyset, with its own watermark.
```

**Why two drivers.** `SessionProcessor.process_session` is file-path-shaped
and its state table is keyed `(processor_name, session_file)`. That is exactly
the incremental cache stage 1 needs, already built and tested, so the analyst
side should ride it. Chat sessions are not files; generalizing the contract to
cover both would refactor two working processors for no functional gain. The
shared pure core is what keeps the two drivers honest — both call the same
`extract_facets`, and every behavioral test targets the core, not the drivers.

## Storage

Postgres-only, per the A3 PG-first ratchet:

- `src/repositories/session_facets_pg.py`, registered in `_REGISTRY` with the
  PG backend only. No DuckDB sibling.
- Alembic revision `0122` (head at time of writing: `0121_agent_runs`). No
  `src/db.py` `_vN_to_v(N+1)` step.
- SQLAlchemy model in `src/db_pg.py`, as always.
- On a DuckDB app-state instance, resolving the repo raises
  `RequiresPostgresBackend`, which `app/main.py` translates to a typed `501`.
  The routes go in the parity sweep's `_PG_ONLY_ROUTE_EXEMPTIONS` with
  `assert_pg_only_exemptions_fail_clean` proving the typed error rather than a
  raw 500.

Table `session_facets`, primary key `(source, thread_id)`.

**Cache key: `(source, thread_id, conversation_end)`.** Skip when
`conversation_end` is unchanged, reprocess when it moved, process when new.
This is what makes daily reruns cheap, and it is the contract the later
embedding stage will key its own cache from.

## Facets

Roughly 30 columns. Grouped:

**Identity & provenance** — `source`, `thread_id`, `conversation_end`,
`extracted_at`, `model`, `prompt_version`.

**Deterministic (no LLM)** — `conversation_language`, `contains_code`,
`tools_used`, `tool_count_by_name`, `tool_error_count`, `last_message_role`,
`assistant_responded_after_last_tool`, `final_assistant_message_complete`,
`is_very_short_conversation`, `is_very_long_conversation`,
`abandonment_risk_score`.

**LLM-extracted** — `task_summary`, `task_label`, `task_category`,
`outcome_type`, `task_succeeded`, `failure_type`, `failure_detail`,
`improvement_suggestion`, `conversation_completed`, `user_acknowledgment`,
`follow_up_question`, `task_completed`, `estimated_satisfaction`,
`user_sentiment`, `task_success_confidence`, `explicit_feedback`.

**Reconciled** — `failure_category` (technical | behavioral),
`is_technical_failure`, `success_signal_source` (which rule decided).

`task_category` enum, domained to Agnes rather than inherited:
`data-analysis`, `sql-authoring`, `pipeline-ops`, `semantic-modeling`,
`agent-config`, `platform-admin`, `docs-qa`, `troubleshooting`, `other`.

`outcome_type`: `query-result`, `code-snippet`, `explanation`,
`configuration`, `plan-outline`, `error-resolution`, `data-app`, `other`.

### Success reconciliation

The LLM returns a verdict; deterministic rules override it. Order matters —
first match wins, and the winning rule is recorded in
`success_signal_source` so a surprising verdict is always traceable.

1. **Explicit user feedback** (`chat_message_feedback`) — a thumb is ground
   truth and outranks every inference.
2. **Recorded error status** — `last_run_status == 'error'` or a terminal
   entry in `error_types` → technical failure.
3. **Abrupt termination** — `last_message_role == 'tool'` with no assistant
   message after it → technical failure.
4. **Long, non-frustrated conversation** — high turn count with confidence
   above threshold and non-negative sentiment → success.
5. **LLM verdict** — otherwise.

Two deliberate departures from the source pattern:

**The error-signal trust gate is inverted.** The original distrusts its own
error flags — they came from a text heuristic that false-flagged the majority
of the time, so for those rows the LLM verdict wins. Agnes's `has_error`,
`last_run_status` and `error_types` come from the `llm_calls` ledger: recorded
status, not inferred. The porting guidance is explicit that a real status
signal should be trusted, so rule 2 is a hard override here rather than a
suppressed one.

**Explicit feedback is a signal the source pattern does not have.** Agnes
stores `chat_message_feedback`. Where the original must infer satisfaction
from tone, Agnes can read it. That is why rule 1 sits above everything else,
and it is the one place this port should be better than its model rather than
merely equivalent.

## Gating, cost, observability

Config block `session_analysis` in `instance.yaml`, **default off**, shaped
like the `observability.conversation_export` block above it:

```yaml
# session_analysis:          # off unless `enabled: true`
#   enabled: false
#   model: ""                # blank = the instance's own ai.model (NOT a cheap
#                            # default — pinning a small model is the cost control);
#                            # overridable per instance
#   corpora: []              # empty = both; else subset of [chat, analyst]
#   max_conversations_per_run: 500
#   max_concurrent: 8
```

**Model.** Default to a cheap structured-extraction–class model rather than
the instance's general chat model. Facet extraction is a bounded
JSON-shaped task, and the known quality problems in the source pattern are in
*cluster naming* (stages 3–5), not extraction. `session_analysis.model`
overrides. This matters because it is roughly a 10x cost difference on the
first pass.

**Cost accounting is free.** Every call goes through the broker and lands in
the Postgres `llm_calls` ledger with `purpose='session_facets'`, priced at
write time by `src/llm_pricing.py`. It therefore appears in
`GET /api/admin/telemetry/llm-cost` grouped by workload and model with no
additional work. The feature's cost is measured, not estimated.

**Backfill: what was designed, and what shipped.** This section originally
specified that the scheduler process forward only, with history backfilled by
an admin action that reports a count and an estimate and runs on confirmation.
**That is not what shipped, and this paragraph is the authority, so it is
corrected here rather than left to contradict the code.**

What shipped: enabling the feature registers two scheduler rows, and those
walk the corpus from the beginning. Turning `session_analysis.enabled` on IS
what starts the backfill — there is no separate confirmation gate. The reason
is that the estimate could not be delivered as designed: computing "how many
conversations are pending" needs a chat-session count that no repository
exposes, and adding that plumbing for a number the design itself calls
approximate was not worth it.

`POST /api/admin/session-analysis/backfill/estimate` therefore survives as a
**pre-flight budgeting tool, not a gate**: it reports the per-conversation
cost, the model, how many conversations are already analysed, and — only when
the caller supplies a `conversations=N` parameter — what N would cost. An
operator sizes the spend with it *before* flipping the switch.

The cost control that actually holds is the combination of default-off,
`max_conversations_per_run` per tick, and a pinnable cheap `model`. Steady-
state incremental cost is negligible; a first pass over a large corpus is not,
so the feature stays off until someone deliberately turns it on.

`version` on the processor invalidates the cache on a deliberate prompt
change; it is not bumped casually, since a bump reprocesses the whole backlog.

## API and admin page

Two endpoints, both `Depends(require_admin)`, both with an audit posture
declared in `src/audit_posture.py`:

- `GET /api/admin/session-analysis/summary` — aggregates for the page
- `GET /api/admin/session-analysis/facets` — filterable rows, for drill-through

Plus the backfill action (estimate + confirm) as a POST.

Page at `/admin/session-analysis`, reached from a new row in the **Activity**
section of `app/web/admin_nav.py` — required, not optional, because
`tests/test_web_admin_nav.py` asserts every `require_admin`-gated,
template-rendering GET is reachable from the nav.

Follows the page-shell contract: `{% extends "base_admin_page.html" %}`,
`ds.*` macros (auto-imported), `--ds-*` tokens only, page CSS in
`{% block head_extra %}`. Guarded by `tests/test_design_system_contract.py`.

Content, aggregate-first:

- task-category mix, and how it moves over time
- success rate over time, segmented by `source`
- failure-type breakdown, split technical vs. behavioral
- sentiment and satisfaction distribution
- worst-performing categories, each row drilling through to example
  conversations ordered by `task_success_confidence`

The page is a thin renderer over the two endpoints, matching how
`admin_sessions.html` already works.

## Testing

TDD. The pure core is the bulk of the behavior and tests with no database, no
LLM and no app — fixtures are `ConversationRecord` literals, which is the
reason for making it pure in the first place.

- `deterministic.py` — table-driven over crafted records
- `reconcile.py` — one test per rule, plus precedence tests proving order
- `prompt.py` — schema validity; prompt renders with adversarial content
  (untrusted transcript text must not escape the system-prompt boundary —
  pass trust-boundary rules via `extract_json`'s `system` parameter)
- drivers — fake extractor; assert the cache key skips and reprocesses
  correctly
- repo — PG contract test
- API — `shared_app` fixture, never `create_app()`
- guards — nav reachability, design-system contract, parity sweep exemption
  failing clean

## Security

Transcript content is untrusted input. Per
`.claude/skills/agnes-conventions/references/security.md`: extraction rules go
in the `system` channel, never interpolated beside the transcript; the
transcript is truncated to a bounded prefix; nothing extracted is rendered to
HTML without escaping; no facet value is ever interpolated into SQL.

The feature reads conversation content that the content-export policy already
governs. It performs no egress beyond the LLM call the instance has already
configured, which is the distinction from `conversation_export` — the analysis
result stays on the instance.

## Later increments

Each gets its own spec.

- **2 — Embeddings & clustering.** Embed the distilled facet text (never the
  raw transcript), KMeans into leaf clusters, outliers into a miscellaneous
  bucket. Agnes already has self-hosted embeddings (`src/ingest/embeddings.py`,
  bge-small, 384-dim, opt-in extra, degrades gracefully) — no external
  embedding API required. Needs a clustering implementation; `scikit-learn` is
  not currently a dependency and adding it is a decision that belongs in that
  spec, not this one.
- **3 — Cluster naming.** LLM names each leaf cluster from a stratified sample.
- **4 — Hierarchy & projection.** Roll leaves into categories and themes; 2D
  coordinates for a map view.
- **5 — QA & deduplication.** The known failure mode of this pattern is
  distinct clusters collapsing to identical names. This stage exists solely to
  fix that and should not be skipped.
- **6 — Flatten.** Likely a view rather than a materialized table, since
  Agnes has no separate warehouse to flatten into.

## Out of scope

- Any clustering, naming or hierarchy (increments 2–5)
- Analyst-facing surfaces; this is admin-only
- Changing `conversation_export` — the push sink stays as it is, and an
  operator may reasonably run both
