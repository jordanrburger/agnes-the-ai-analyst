### Fixed
- SR-M04: **Documentation only, no behaviour change.** `SECURITY.md` and the
  chat broker's module description no longer claim that a chat sandbox reaches
  only catalog, query and MCP routes. `SECURITY.md` now says what the broker
  refuses (admin-route changes and credential-minting routes), that read-only
  admin routes are replayed behind `chat.broker_admin_reads`, and that any
  other route the user could call, changing ones included, is replayed under
  their identity, with the chat's approval prompt covering only non-read-only
  MCP tools and a fixed list of `agnes` CLI commands.
