### Fixed
- `agnes auth logout` revokes the stored telemetry token before it revokes the login token, so the telemetry revoke is no longer rejected by the already-revoked login and the helper stops answering after a logout.
- `agnes onboard --no-browser` with a saved token the server rejected now also deletes that token, so `agnes auth status` no longer reports a dead credential.
