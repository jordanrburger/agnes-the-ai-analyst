### Added
- **A report filed to the support tracker says who triage picked and who
  passed it on** (while `issue_triage` is on). The filing's `context` carries
  `triage_responder` (the responder triage first picked) and, when a person's
  reassign sent the report to the tracker, `passed_on_by`, `passed_on_at` and
  `reported_at`. They are worked out when the report is sent, never stored on
  it, and never carry a triage or reassign reason, a confidence or an email
  address. The same keys in the reporter's captured context are dropped. See
  `docs/issue-reporting.md`.
