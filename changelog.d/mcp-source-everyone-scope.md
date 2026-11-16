### Fixed
- **An MCP source shared with Everyone now reaches every person.** Registering
  an OAuth source without picking groups, choosing Everyone on its edit page,
  `agnes admin mcp source member-access set --group everyone` and tool grants
  given to Everyone (on the source page or with `agnes admin mcp tool grant`)
  used to reach only the members of the Everyone group, which on some
  instances is a fraction of the people. They now reach every person,
  like everything else shared with Everyone; service accounts are not
  included. An upgrade migration converts the existing MCP source grants on
  the Everyone group, so sources that were shared with Everyone appear under
  Settings > Connections for everyone.
