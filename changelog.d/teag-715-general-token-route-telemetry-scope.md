### Fixed
- **`POST /auth/tokens` no longer mints telemetry tokens.** A request with
  `scope: "telemetry"` answers `400`; before, any signed-in person could mint
  any number of never-expiring telemetry tokens there, past the cap of 20 and
  the one-token-per-device rule of `POST /auth/tokens/telemetry`
  (`agnes telemetry enable`), which stays the only way to get one. Tokens
  already minted this way keep working until revoked.
