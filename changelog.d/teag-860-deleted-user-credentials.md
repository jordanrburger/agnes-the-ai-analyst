### Fixed
- **Deleting a user now ends every credential it held.** Besides its personal access tokens, the
  delete revokes the user's MCP OAuth access and refresh tokens and removes its stored connector
  credentials (OAuth tokens and personal secrets for MCP sources), in the same transaction. Tokens
  and credentials left behind by users deleted earlier are revoked or removed on upgrade, so
  Admin → People → Tokens shows them as Revoked instead of Active.
