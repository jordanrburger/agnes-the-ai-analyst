### Changed

- **The side panel that connects an MCP server on `/admin/mcp-sources` now
  shows which setup step the admin is on.** A numbered step list (connect,
  choose tools, who can use it, done; or connect, client details, sign-in
  ready for an app that signs in with OAuth) sits at the top of the panel and
  marks the current step for screen readers as well; a step the admin skipped
  (no tools reported, or access granted later) stays unticked. The OAuth redirect URL
  field and the server logos are now built from shared design-system
  patterns, with no change to how they behave.
