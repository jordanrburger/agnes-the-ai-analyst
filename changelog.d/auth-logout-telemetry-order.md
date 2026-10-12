### Fixed
- `agnes auth logout` revokes the stored telemetry token before it revokes the login token, so the revoke is no longer rejected by the already-revoked login and the headers helper stops answering after a logout. If the revoke still fails, the token is kept, a warning names `agnes telemetry disable`, and the helper keeps answering until then.
- `agnes onboard --no-browser` with a saved token the server rejected now also deletes that token, so `agnes auth status` no longer reports a dead credential.
