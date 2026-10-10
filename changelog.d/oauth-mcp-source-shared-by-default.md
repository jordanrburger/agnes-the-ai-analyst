### Changed
- **A new MCP source that signs people in through OAuth is shared with
  Everyone the moment it is registered.** Members see it under My connections
  right away, can sign in with their own account, and get its read-only tools
  as they are added; tools that change data stay off until an admin allows
  them. Before, such a source showed **Access: Everyone** but stayed hidden
  from members until an admin set Member Access on its edit page. Choosing
  groups in the builder (or `agnes admin mcp source member-access set`) still
  replaces Everyone with exactly those groups. Sources registered earlier are
  unchanged: save **Access** once on the source's edit page to share them.
  Instances on the DuckDB app-state backend keep the previous behaviour.
