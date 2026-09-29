### Added
- **Filter the Artifacts list by exact owner.** A new `owner` filter
  (`GET /api/artifacts?owner=<user_id>`, `agnes artifact list --owner
  <user_id>`, MCP `artifact_list(owner=…)`) narrows the list to exactly one
  owner, unlike the free-text search, which only ORs an owner name/email
  substring in with title, summary, keywords and tags. On `/artifacts`,
  clicking an owner's name (including "You") sets the filter, clears any
  active search and shows a removable "Owner: <name>" chip.
