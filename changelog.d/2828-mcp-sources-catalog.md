### Added
- **MCP sources now offers a catalog of ~75 popular servers to connect in a couple of clicks** (GitHub, Slack, Linear, Cloudflare, HubSpot, Keboola's own regional endpoints, and more), instead of requiring every connection to go through the manual builder. Each catalog card pre-fills the transport/endpoint/auth for its service; connecting asks for at most one thing (an API token, or an OAuth sign-in) and runs a connection test immediately. The full custom-server builder is still there, now labeled "Add custom MCP", for anything not in the catalog.
- Connected MCP sources sharing an endpoint with another registered source (e.g. accidental duplicate registrations) are now flagged in the UI with a banner and a per-row badge — nothing is merged or deleted automatically.

### Fixed
- The MCP sources list page's TOOLS column always showed 0 for every source; it now reports the real count of enabled tools.
- The MCP sources list's STATUS column is now a proper connected/needs-auth/needs-setup/error/disabled state instead of a bare enabled/disabled flag, and the destructive Delete action is now visually secondary to Detail instead of an equal-weight button.
