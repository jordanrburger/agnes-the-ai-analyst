### Added
- Session analysis records whose conversation each analysed row is and which agent profile drove it: every facet row now carries `user_id` and `agent_id`, the facets list in the admin API returns both, and `GET /api/admin/session-analysis/facets?agent_id=<id>` narrows the list to one agent. Rows analysed before the upgrade show neither until they are analysed again.
