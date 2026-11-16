### Added
- **A cloud agent behind your company sign-in can get the same tools as any other MCP connection.** With the
  new switch `features.mcp_edge_full_tools` on, an agent such as Grok Bot that reaches MCP through the edge
  identity gets the tools the person's own account may use, including tools that change things and, for an
  admin, admin tools. **Tools the agent may use** is then the only narrowing: a filled list allows exactly the
  tools on it, an empty one every tool the person may use. Off by default, so a read-only setup keeps working
  as it is. See [Cloud agents through your company sign-in](/documentation/admin-edge-identity).

### Changed
- **Pick the edge agent's tools from a list instead of typing their names.** In Instance settings, **Tools the
  agent may use** is a search box over the tools this instance serves, grouped by what they work with (Data,
  Definitions, Knowledge, Documents, Artifacts, Agents, Skills and more, with the same icons as the steps in
  chat), then admin tools and each connected source. A tool that changes something says so, and picking a
  group's name adds every tool in it.
- **More chat steps show what they work with.** Steps that call the Store, the Library, design and content
  systems, a personal agent, documentation, Apify and a few more tools now carry their own icon in chat
  instead of the icon for a connected tool.

### Fixed
- **A list setting left empty no longer reads "any domain".** The **Use the default** link under a list setting
  other than **Who can sign in** named the wrong default.
