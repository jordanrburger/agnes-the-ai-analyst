### Changed
- **`agnes agent tools`, the admin view `agnes admin mcp effective-tools` and the run-start warning now report the real tools of agents on the Docker engine** instead of "not checked". The list is the one the sandbox actually registers, evaluated the way a Docker run authenticates (admin authority closed), and every connected-service tool there needs approval on an unattended run, read-only ones included.
- The `approval_required` message no longer says a read-only tool "changes data".
- The passthrough tool listing used by the stdio MCP server now applies one input-schema policy (the one the HTTP transports use) and keeps one tool per `source.name` client name, so a tool with an invalid schema or a repeated name is left out of the listing and reported as unavailable.
