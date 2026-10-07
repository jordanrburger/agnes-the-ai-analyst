### Fixed
- **An OAuth MCP server can be registered from the custom-server builder
  again.** Register source waited for Check connection, which cannot reach a
  server that answers only to a signed-in account, so it stayed disabled for
  every OAuth server. An OAuth source now registers without the check (as a
  per-user source, which the create endpoint requires) and its tools are
  listed on the source page after the first sign-in; groups are then granted
  per tool from each tool's Grants page. Switching the authentication method
  also clears an earlier connection check, so tools found over one method are
  not registered under another.
