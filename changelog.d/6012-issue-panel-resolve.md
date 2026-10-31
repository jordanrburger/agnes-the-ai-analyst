### Added
- **Admins see issue triage health on `/admin/issues/triage`:** each team's
  open reports and how long the oldest has waited, the reports still waiting
  for triage, and how often triage was unsure or failed over the last 7 days.
  Linked from the Issue reports menu while `issue_triage` is on; also
  `GET /api/admin/issue-triage/health`, `agnes admin issue triage-health` and
  the MCP tool `admin_issue_triage_health`.

### Changed
- **The responder history on an issue report shows resolves and reopens**,
  with who and when: a resolve here by an admin or a responder, and a resolve
  or reopen from the support tracker. A support decline now shows the name of
  the person who declined it, marked as coming from the support tracker.
  Staff only, as before.
- **Resolving an assigned report takes the version the responder read**
  (`POST /api/issues/{id}/resolve` `version`, `agnes issue resolve --version`,
  the MCP tool `resolve_assigned_issue`), as reassign does: a report reassigned
  or declined since then answers `409 changed_meanwhile`. Behind
  `issue_responders`.
