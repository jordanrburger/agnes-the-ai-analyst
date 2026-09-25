### Changed
- **BREAKING** Every personal access token now expires within one year. `POST /auth/tokens`
  and the admin service-account token mint refuse `expires_in_days` above `365`,
  `ttl_seconds` above one year, and a request for no expiry (`expires_in_days: null` with no
  `ttl_seconds`) with `400`. The "Never" choice is gone from the token dialog on `/profile`,
  and `agnes auth token create` / `agnes admin service-account token` no longer accept
  `--ttl never`. Tokens already issued without an expiry keep working until revoked. Their
  owners should rotate them.
