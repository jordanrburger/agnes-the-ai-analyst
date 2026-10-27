### Fixed
- **Revoking a personal access token now also ends the tokens minted with it.**
  The `surface=all` token `agnes init --as-admin` mints (`POST
  /cli/auth/rescope-surface`) stops working when the token that asked for it is
  revoked, deleted or expires, and the telemetry token `agnes telemetry enable`
  mints (`POST /auth/tokens/telemetry`) stops working when that token is
  revoked or deleted. A telemetry token still outlives the expiry of the token
  it came from, and one minted from a browser session is not bound to it.
