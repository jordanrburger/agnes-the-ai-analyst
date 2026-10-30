### Added
- **Responder groups work the issue reports triage assigns them** (behind the
  `issue_responders` switch, off by default, and only while `issue_triage`
  and its rubric are on). A member of a group the rubric names as a
  responder, or of the coordinators group, sees the reports assigned to that
  group on My reports under **Assigned to my teams**, and can reply to,
  resolve and reassign them without being an admin; each new assignment is a
  Needs you item in the Inbox. A reassign names another responder and a
  reason, carries the version of the assignment it was made from (a stale
  one is refused with "changed meanwhile, reload"), and sends a report
  reassigned to the support tracker there. A report already linked to a
  support tracker ticket cannot be moved elsewhere yet. The responder history
  is shown to the report's responders and to admins only. See
  `docs/issue-reporting.md`.
