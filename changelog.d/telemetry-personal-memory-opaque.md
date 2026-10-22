### Fixed
- **Admin LLM telemetry no longer shows which of a person's conversations produced personal memory.** The
  personal signal pass and the check a captured note passes are recorded with an opaque subject and no
  session or turn. `GET /api/admin/telemetry/llm-calls` and the `agnes_llm_calls` table no longer list another
  person's personal-memory calls to an admin, and `llm-cost by=purpose` reports them as one `personal_memory`
  group. Spend per user, per workload and per instance is unchanged. A migration scrubs the calls already
  recorded.
