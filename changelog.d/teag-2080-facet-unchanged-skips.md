### Added
- **Session analysis status shows the AI calls it skipped.** `skipped_unchanged_7d`
  and `last_skip_at` on `GET /api/admin/session-analysis/status`, `agnes admin
  session-analysis status` and the MCP tool `admin_session_analysis_status` count
  the session revisions recorded in the last 7 days with no facet call because
  they render the same prompt as the analysed one, which the LLM call log cannot show.
