### Fixed
- **Admin LLM telemetry no longer shows which of a person's conversations produced personal memory.** The
  personal signal pass, the note check and the standing-instruction capture are recorded with an opaque
  subject and no session or turn, and `GET /api/admin/telemetry/llm-calls` and the `agnes_llm_calls` table
  list those calls only to the person they belong to. Cost totals per user, per purpose and per instance are
  unchanged. A migration applies the same to calls recorded before.
