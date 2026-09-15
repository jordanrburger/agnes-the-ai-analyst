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

### Fixed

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
