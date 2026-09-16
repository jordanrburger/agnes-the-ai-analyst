### Added

- **On-instance conversation facet extraction now runs on a schedule.**
  Turning `session_analysis.enabled` on registers a scheduler row per
  enabled corpus — `session-processor:facets` for the analyst corpus and the
  `session-facets` worker job for the chat corpus — both hourly by default
  (`SCHEDULER_SESSION_FACETS_INTERVAL`, in seconds) and both omitted
  entirely while the feature or that corpus is off. Enabling the feature is
  therefore what starts the first pass over existing history, so estimate
  the cost before you do (`POST
  /api/admin/session-analysis/backfill/estimate`).
- **On-instance conversation facet extraction.** Every conversation — web
  chat, Slack, Telegram, the agent API, and uploaded analyst sessions — can
  now be distilled into a set of structured, PII-free facets: what the user
  wanted, which category of work it was, whether it succeeded, and how it
  failed. Aggregates are at `/admin/session-analysis` under Activity. Off by
  default; enable with `session_analysis.enabled` in `instance.yaml`. Costs
  one LLM call per conversation, cached on `(source, thread_id,
  conversation_end)` so a conversation is only re-priced when it actually
  changes, and priced into the existing `llm_calls` ledger under
  `purpose='session_facets'` so it shows up in `/admin/telemetry` like every
  other workload. Postgres-only under the existing app-state backend split —
  a DuckDB-backed instance answers a clean `501` instead of running the
  feature. See `docs/session-analysis.md`.

- **Session analysis is manageable from the admin page, not just
  configurable in a file.** `/admin/session-analysis` now carries a
  management strip: the feature toggle (`session_analysis` switch, env
  `AGNES_SESSION_ANALYSIS_ENABLED`), the resolved model and cadence, and a
  "run a batch now" button (`POST /api/admin/session-analysis/run`) so an
  operator who just turned it on sees real rows without restarting a
  service. `GET /api/admin/session-analysis/status` reports the same state
  for the page. The manual run takes the same per-processor lock as the
  scheduled pass and honours the same batch caps, so it cannot double-spend
  against a tick already in flight. The whole section is editable from
  `/admin/server-config` — model, corpora, cadence, batch cap and
  concurrency — so a small model can be pinned BEFORE the first charged
  pass.
- **A blank `session_analysis.model` inherits the instance's `ai.model`** —
  documented until now as "a cheap structured-extraction default", which it
  never was. Since the feature costs one call per conversation, pinning a
  small model is the cost control; the admin page shows which model actually
  resolved.

### Fixed

- **Two overlapping chat passes can no longer rewind the facet watermark.**
  The cursor is a keyset position `(last_message_at, id)`, but the
  monotonic guard compared only the timestamp, so a slower pass ending at
  the same second with a lower id overwrote a later cursor — and every row
  between the two was re-walked (and any failing extraction re-charged) on
  later ticks. It now compares the whole position, matching the order the
  walk itself uses.

- **A slower extraction of an older conversation state can no longer
  overwrite a newer one.** Two facet jobs can be in flight over one corpus —
  the queue dedupes a pending key, not a running one — and each reads and
  extracts independently, so completion order is not read order. The upsert
  is now guarded on the pair `(conversation_end, prompt_version)`, compared
  lexicographically, so the stale writer is refused instead of leaving
  permanently wrong facets behind a watermark that has already moved past
  the conversation. Both dimensions are load-bearing: `conversation_end`
  orders the states of a conversation, `prompt_version` orders extraction
  generations of one state, and during a prompt rollout two workers reach
  the same conversation state running different prompts.

- **Session-facet extraction over the chat corpus advances a real keyset
  watermark.** It was persisting the record's own `conversation_end`, which
  can sit past the session's `last_message_at` (a forked session) — silently
  skipping every conversation in the gap — or be absent entirely (a session
  with no message rows left), stalling the walk on the same page forever.
  The walk now stores and resumes from `iter_conversations`'s own
  `(last_message_at, id)` position, and lags its upper bound by the shared
  settle window so a conversation that is still mid-turn is left for the
  next tick instead of being extracted (and charged for) twice.
- `session_analysis.max_conversations_per_run` now bounds the analyst corpus
  too, not just the chat corpus. The platform-wide
  `SESSION_PROCESSOR_MAX_PER_RUN` ceiling still applies; the tighter of the
  two wins.
- Conversation language detection is seeded, so re-extracting an unchanged
  transcript can no longer report a different language.
