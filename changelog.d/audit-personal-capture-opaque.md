### Fixed
- **What went into a person's own memory no longer shows in an admin's audit reads.** The audit rows for a
  personal-memory capture (`memory.personal_capture`) and a standing instruction captured from a chat
  (`standing_instruction.capture`) are now visible only to the person they belong to: `agnes_audit`, the Activity
  timeline, its filters and KPI cards, and the per-person activity page leave out another person's rows. The rows
  also stop recording the signal, the turns and the conversation they came from, and a migration removes those ids
  from rows already written.
