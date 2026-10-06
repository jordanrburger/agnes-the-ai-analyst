### Changed
- **Agnes's MCP server and its MCP connectors run on the MCP Python SDK 2.3.**
  Both Agnes MCP transports (Streamable HTTP at `/api/mcp/http` and the SSE
  endpoint), the `agnes mcp` stdio server and every outbound MCP source
  connection now use `mcp` 2.3.0 (up from 1.29). A client that speaks the
  2026-07-28 protocol revision negotiates it; every existing client keeps
  working through the initialize handshake it uses today, and the tools,
  OAuth flow, grants, audit rows and size limits it sees are unchanged.
  `claude-agent-sdk` moves to 0.2.140 or newer, the first release that
  accepts the 2.x SDK.
- **An upstream MCP source that answers outside the protocol is refused
  instead of half-used.** The 2.x client validates every `tools/list`,
  `tools/call` and handshake reply against the protocol schema, so a source
  whose tool advertises, for example, an `outputSchema` without
  `"type": "object"` now fails its listing with a validation error rather
  than failing later, per call. Spec-conforming sources are unaffected.
- **The chat sandbox image contract is now `8`.** Under `chat.provider:
  docker` the sandbox installs `mcp` 2.x, which the `agnes mcp` stdio server
  needs; the upgrade tick rebuilds the image on its own, and an operator who
  builds it by hand rebuilds it after upgrading (`docs/cloud-chat.md`).
- **OAuth for MCP clients follows the SDK's stricter wire rules.** A failed
  client authentication at `/token` answers `invalid_client` (RFC 6749 §5.2)
  instead of `unauthorized_client`, and a client's path-less metadata URL
  (e.g. `client_uri`) is stored as sent, without an added trailing slash.
  Existing registrations and their redirect URIs keep matching.
- **An oversized MCP request is refused before it is read.** A `POST` to
  either MCP transport larger than the Artifacts write cap
  (`6 × artifacts.limits.max_html_bytes + 1 MiB`, about 181 MiB by default)
  now answers `413 too_large`, so a client can no longer make the server
  buffer an unbounded body. A request any MCP tool can legitimately send,
  including the largest artifact publish, stays under it.
