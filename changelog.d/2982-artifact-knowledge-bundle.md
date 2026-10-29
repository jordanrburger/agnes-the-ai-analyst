### Added
- **An agent reads everything about one artifact in one call.** The knowledge bundle
  (`GET /api/artifacts/{id}/knowledge`, MCP `artifact_knowledge`, `agnes artifact knowledge`)
  returns, as the caller may see them, the artifact's details, the outline of its current
  version with character offsets for `artifact_read`, the decisions in force, open and recent
  comments, links, the latest versions and live data queries, within a `max_chars` budget that
  lists what it left out and the call that reads it. Behind the rollout switch
  `artifact_knowledge_spaces` (off by default; #2982), which later artifact knowledge-space
  features will share. Postgres only.
