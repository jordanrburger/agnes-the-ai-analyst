### Fixed
- **Callers outside a browser get a clean answer while the server upgrades.**
  During the restart window the bundled Caddy proxy (both the single-VM
  `Caddyfile` and the multi-tier `deploy/caddy/Caddyfile.mtier`) used to send
  its HTML "upgrading" page to every client, so API calls, the `agnes` CLI
  and MCP clients received a 502/503 with a large HTML body. It now sends
  that page only to requests that accept `text/html`; everyone else gets a
  JSON `503` (`{"error": "server_upgrading", ...}`) with `Retry-After` and
  `X-Agnes-Maintenance` headers. The CLI waits only on such a marked upgrade
  response, and only for plain `GET` requests (up to two minutes in total,
  one notice on stderr). Everything else reports at once with a short
  message and never an HTML dump: `POST`/`PUT`/`PATCH`/`DELETE` say the
  outcome is unknown, file and bundle downloads stop, the local MCP server
  returns the error so the agent can retry, and `agnes chat --jsonl` keeps
  its own deadlines. A 502/503/504 without the upgrade marker is reported as
  the server being temporarily unavailable, without waiting.
