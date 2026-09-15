### Added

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
