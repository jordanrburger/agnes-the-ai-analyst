### Fixed
- **Callers outside a browser get a clean answer while the server upgrades.**
  During the restart window the bundled Caddy proxy used to send its HTML
  "upgrading" page to every client, so API calls, the `agnes` CLI and MCP
  clients received a 502/503 with a large HTML body. It now sends that page
  only to requests that accept `text/html`; everyone else gets a JSON `503`
  (`{"error": "server_upgrading", ...}`) with `Retry-After` and
  `X-Agnes-Maintenance` headers. The CLI recognises the answer: `GET`
  requests wait for the server to come back (up to two minutes in total, one
  notice on stderr), and `POST`/`PUT`/`PATCH`/`DELETE` requests stop at once
  with a short message saying the outcome is unknown. The local MCP server
  never waits; it returns the same short error so the agent can retry. A
  502/503/504 that carries no upgrade marker is reported as the server being
  temporarily unavailable rather than upgrading — never as an HTML dump.
