### Fixed
- Library lists and item lookups use the session's own scope for data packages
  and memory domains when called from a restricted session through the API,
  CLI or MCP.
