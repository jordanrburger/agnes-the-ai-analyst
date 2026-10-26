### Fixed

- The Conversation Taxonomy stays off until the `session_analysis_hierarchy` switch is on. While it is off, every route under `/api/admin/session-analysis/taxonomy` except `/taxonomy/findings` (the tree, a node, events, `/taxonomy/health`, rename, move, merge, retire and rebuilds) answers `404 session_analysis_hierarchy_disabled` to an admin instead of serving the feature; a non-admin still gets 403. `agnes admin session-analysis taxonomy` (except `refit`) and the `admin_session_taxonomy` MCP tool refuse with the same message.
