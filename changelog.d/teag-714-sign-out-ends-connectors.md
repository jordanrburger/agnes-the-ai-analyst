### Fixed
- **Signing out now signs out your MCP connectors too.** After you sign out, change or reset your
  password, or an admin ends your sessions, a connector that signed in through OAuth (Claude
  Desktop, Claude.ai, Gemini Enterprise) is refused on the MCP endpoint and can no longer refresh
  its token, so it asks you to sign in again. Before, the REST API refused its token while the MCP
  endpoint kept accepting it and a refresh minted a new one that worked everywhere. This applies on
  instances that keep their application state in Postgres, where sessions can be ended.
