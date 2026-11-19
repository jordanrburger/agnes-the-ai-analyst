### Fixed
- **A conversation captured again after the person kept working no longer leaves proposal evidence
  nothing backs.** With the `memory_reconcile_earlier_captures` switch on (off by default), the later
  capture re-points the earlier capture's evidence to a new signal with the same wording, keeps it
  while `memory_keep_quoted_evidence` is on and its quote is still in the conversation, or withdraws
  it, for chat and analyst sessions alike. A lesson corrected under the same subject reaches the
  agent as new, and a lesson found again word for word gets its withdrawn evidence back. When the
  agent attaches evidence from the same conversation to the same proposal, evidence kept by its
  quote gives way, so one conversation leaves one row. The audit log records each change as
  `memory.evidence_superseded`.
