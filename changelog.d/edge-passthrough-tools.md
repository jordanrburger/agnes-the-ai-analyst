### Fixed
- **The edge MCP client can now use an upstream MCP source's tools.** A
  passthrough tool on `mcp_edge_identity.tool_allowlist` that is registered as
  read-only and granted to the caller is now listed and callable through the
  Cloudflare edge entry point; before, the edge served only Agnes's own tools.
  Admin rights stay off there for the listing and for the call: an admin sees
  and calls only the passthrough tools granted to their groups, and gets the
  same error text as anyone else. "Read-only" for a passthrough tool is the
  admin's registration flag, so keep the allowlist to tools you have checked.
