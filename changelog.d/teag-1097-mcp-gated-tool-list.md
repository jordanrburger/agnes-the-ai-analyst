### Fixed
- **MCP `tools/list` no longer offers tools of a feature that is off.** The responder-queue tools
  (`assigned_issues_list`, `resolve_assigned_issue`, `issue_reassign`) are hidden while responder
  queues are off, `admin_session_taxonomy` while the `session_analysis_hierarchy` switch is off,
  `data_app_query_cost` while the `data_app_query_cost` switch is off, and the `content_system_*`
  tools while artifacts are off. Their calls answered 404 before; they still do when called directly.
