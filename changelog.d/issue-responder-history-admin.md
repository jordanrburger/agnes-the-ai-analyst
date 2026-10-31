### Added
- **Admins see responder history across issue reports on `/admin/issues/triage`:**
  for a period they pick, how many reports each team and the support tracker
  received, passed on, had declined or withdrawn, and resolved, and every move
  of a report (triaged, reassigned, sent to or withdrawn from the support
  tracker, declined, sent to support again, resolved, reopened) with who made
  it and when, each linking to its report, searchable by report title or
  number, and filtered by responder or kind of move. Behind `issue_triage`; also `GET /api/admin/issue-triage/history`,
  `agnes admin issue triage-history` and the MCP tool
  `admin_issue_triage_history`.
