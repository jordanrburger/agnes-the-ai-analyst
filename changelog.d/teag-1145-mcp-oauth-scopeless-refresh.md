### Fixed
- **An MCP connector authorized without a scope before the default `read`
  scope was introduced works again after its next token refresh.** Its grant
  was stored with no scope, so every refresh minted another access token that
  MCP calls refused with `403 insufficient_scope`. A refresh of such a grant
  now issues the client's default `read` scope, exactly what the same client
  gets by authorizing again today; a client not registered for `read` gets
  nothing more than before.
