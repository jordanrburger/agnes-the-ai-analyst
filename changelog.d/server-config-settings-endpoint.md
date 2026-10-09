### Added

- **Typed endpoints for the redesigned Server config page.**
  `GET /api/admin/server-config/settings` (admin only) returns every setting
  as one list: label, area and group, whether it is one of the few
  essentials that lead its area (with the control to show), plain labels for
  choices, Basic or Advanced, kind, the value in force, where it came from
  (default, changed here, config file or an environment variable), whether it
  is locked, what a save does (live, restart or deploy) and whether it needs
  a confirmation, and (`only_when`) the other setting and values it depends
  on, so the page can fold settings the server ignores under the current
  choices. Secret values are never returned, only whether one is stored; a
  `*_env` leaf that holds an environment variable name is shown, anything else
  there stays masked.
  `GET /api/admin/server-config/overview` returns what needs attention
  (sign-in open to any Google account, no AI key, email can't be sent, chat
  on without a key), a one-line status for each area, setup progress, whether
  this server can restart itself, and the settings saved since the last start
  that still need a restart to apply (with the processes each one needs). A
  check that fails is reported as "couldn't check" instead of breaking the
  response.
  `GET /api/admin/server-config/history` lists recent configuration changes in
  plain language ("Web chat: off → on", "Slack secret: updated"), optionally
  for one area.

### Fixed

- The AI key saved from the Server config page is a vault secret
  (`ai/api_key`; `GET`/`PUT`/`DELETE /api/admin/ai/key`, admin only, CLI
  `agnes admin ai-key status|set|clear`). The AI features read it on every
  call and prefer it over `ai.api_key` in the configuration, so a rotation
  reaches every replica at once and the key is never written to a config file.

- Removing a token saved from an admin page (chat key, marketplace PAT,
  initial-workspace PAT) on a server with `AGNES_VAULT_KEY` set now also
  removes a copy left in the legacy `.env_overlay` file from before the vault,
  so it no longer comes back on the next restart.

### Internal

- `POST /api/admin/server-config` now declares a typed response
  (`ServerConfigUpdateResponse`); the response itself is unchanged.
- `GET`/`POST /api/admin/server-config/connection-tests` read and record the
  latest test result of each connection card (audited as `connection.test`).
  `DELETE /admin/chat/secrets/anthropic_api_key` removes a chat key saved from
  the admin page (a key set in the server environment answers 409), and chat
  readiness now says where the key comes from. History entries list each change
  with its area and setting.
- `GET /api/admin/slack-secrets` and the company sign-on `config` /
  `test-config` endpoints now declare typed responses; payloads are unchanged.
