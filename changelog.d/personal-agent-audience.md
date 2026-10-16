### Added
- **Admins can offer the personal artifact agent to some groups only.** New
  `personal_agent` settings in `/admin/server-config`: `include_groups` (empty =
  everyone), `exclude_groups` and `group_precedence` (`exclude` by default, or
  `include` to let an include group override an exclusion). A person it is not
  offered to gets `409 personal_artifact_agent_not_available` from the follow and
  personal-agent routes (and so from the CLI and MCP tools), no new follows,
  agent, wakes, messages or digests, and no navigation entry. Their follows,
  rules and agent are kept, and it resumes when they are included again unless
  they had paused it.
