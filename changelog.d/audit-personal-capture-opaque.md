### Fixed
- **What went into a person's own memory no longer shows in an admin's audit reads.** The audit rows for a
  personal-memory capture (`memory.personal_capture`) and a standing instruction captured from a chat
  (`standing_instruction.capture`) are now visible only to the person they belong to: `agnes_audit`, the Activity
  timeline, its filters and KPI cards, the per-person activity page and the usage summary's slow-actions list leave
  out another person's rows, also while an admin views as that person. The rows no longer record the signal, the
  turns or the conversation they came from, and a call to `remember_standing_instruction` no longer writes a
  tool-call row naming it. On Postgres a migration removes those ids from rows already written.
