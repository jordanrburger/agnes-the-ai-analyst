### Added
- **Session analysis now shows how many sessions are waiting and how long the
  oldest has waited.** The status gains `waiting_count` and `oldest_waiting_at`:
  sessions in the session store that have been quiet for 30 minutes and are not
  yet analysed at their latest revision. A count that keeps growing means the
  schedule does not keep up. Read it with the new `agnes admin session-analysis
  status` command, the `admin_session_analysis_status` MCP tool or
  `GET /api/admin/session-analysis/status`. See
  [Admin guide](/documentation/admin-guide).
