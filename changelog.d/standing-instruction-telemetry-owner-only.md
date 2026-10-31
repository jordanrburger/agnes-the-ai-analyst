### Fixed
- **AI usage telemetry no longer shows an admin when a person saved a standing instruction, unless the admin may read
  that conversation.** The model call that captures a standing instruction is listed in `llm-calls` and
  `agnes_llm_calls` only to the person and to holders of the transcript right for that conversation, never to an admin
  viewing as the person; viewing as a person in `llm-calls` no longer shows their personal-memory calls either. The
  `agnes_ops_*` recent-call and recent-error lists leave it out. `llm-cost by=purpose`, the LLM routes page and the
  ops daily view count it under chat's `completion` label; every total is unchanged, and session totals and run
  budgets still include it. A `remember_standing_instruction` tool call is no longer recorded as a usage event, so
  `agnes_telemetry`, the usage pages and the daily tool rollups no longer name it per person and session; on Postgres
  a migration removes the rows already written.
