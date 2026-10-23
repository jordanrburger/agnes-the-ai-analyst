### Fixed
- **Deactivating a user now also cuts their remote MCP connector.** The
  connector's OAuth access token is refused on the MCP endpoint, and its
  refresh token and any pending authorization code no longer mint new tokens
  (`invalid_grant`), as REST, SSE and personal access tokens already did.
