### Fixed
- **Revoking a personal access token now also ends the tokens minted with it,
  and the tokens minted with those.** The `surface=all` token `agnes init
  --as-admin` mints (`POST /cli/auth/rescope-surface`) stops working when the
  token that asked for it, or any token that one was minted from, is revoked,
  deleted or expires, and its expiry date is never later than that token's.
  The telemetry token `agnes telemetry enable` mints (`POST
  /auth/tokens/telemetry`) stops working when any token in that chain is
  revoked or deleted. Data-app git credentials, preview tokens, data-app viewer
  tokens, file links, artifact data tokens and artifact reader sessions minted
  from such a token follow the whole chain too. A
  telemetry token still outlives the expiry of the tokens it came from, and one
  minted from a browser session is not bound to it. Tokens minted before this release are not bound:
  after revoking a leaked token, revoke its `agnes init --as-admin` and
  telemetry tokens on the tokens page as well. Rescoping a rescoped token more
  than `auth.max_rescope_ancestors` times in a row (8 by default) is refused (`409`); `agnes auth login`, then
  `agnes init --as-admin`, starts over. Re-running `agnes init --as-admin` no
  longer extends the token's lifetime past the first token's expiry.
