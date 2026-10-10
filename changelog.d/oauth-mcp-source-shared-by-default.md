### Changed
- **A new MCP source that signs people in through OAuth is shared with
  Everyone the moment it is registered.** Members see it under My connections
  right away, can sign in with their own account, and get its read-only tools
  as they are added; tools that change data stay off until an admin allows
  them. Before, such a source showed **Access: Everyone** but stayed hidden
  from members until an admin set Member Access on its edit page. Choosing
  groups in the builder registers the source with exactly those groups, never
  passing through Everyone; `POST /api/admin/mcp-sources` takes them as
  `member_access_group_ids`. Sources registered earlier are
  unchanged: save **Access** once on the source's edit page to share them.
  Instances on the DuckDB app-state backend keep the previous behaviour.
