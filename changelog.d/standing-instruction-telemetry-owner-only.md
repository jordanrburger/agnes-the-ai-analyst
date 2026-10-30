### Fixed
- **An admin no longer sees in AI usage telemetry when a person saved a standing instruction.** The model call that
  captures a standing instruction is listed in `llm-calls` and `agnes_llm_calls` only to the person and to holders of
  the transcript right for that conversation, never to an admin viewing as the person. `llm-cost by=purpose` and the LLM
  routes page count it under chat's `completion` label; every total is unchanged, and session totals and run budgets
  still include it. A `remember_standing_instruction` tool call is no longer recorded as a usage event, so
  `agnes_telemetry`, the usage pages and the daily tool rollups no longer name it per person and session.
