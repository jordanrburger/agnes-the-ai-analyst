### Fixed
- **`POST /auth/tokens` mints only `general` and `bootstrap-analyst` tokens.**
  Any other `scope` answers `400`. Before, any signed-in person could pick the
  scope: `telemetry` gave any number of never-expiring telemetry tokens, past
  the cap of 20 and the one-token-per-device rule of
  `POST /auth/tokens/telemetry` (`agnes telemetry enable`), which stays the
  only way to get one, and `data-app-preview:<slug>` gave a year-long token
  that opened that hosted data app without the viewer check. The admin route
  `POST /api/admin/service-accounts/{service_account_id}/tokens` likewise
  accepts only `general`, `bootstrap-analyst` and `telemetry`. Tokens already
  minted with another scope keep working until revoked: admins should look in
  the audit log for `token.create` entries from `POST /auth/tokens` whose
  `scope` is `telemetry` or starts with `data-app-preview:` or
  `data-app-git:`, and revoke those tokens.
