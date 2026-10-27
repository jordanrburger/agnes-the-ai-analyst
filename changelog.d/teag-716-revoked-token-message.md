### Fixed
- **The CLI says a revoked token was revoked.** `agnes auth whoami` and every
  other command that reports a refused credential now name the server's reason
  ("Your token was revoked", "Your session was revoked", "The server does not
  recognize your token", "Your credential is invalid or expired") instead of
  always saying the credential expired; a refusal that gives no reason (for
  example an HTML 401 from a proxy) says "The server refused your credential".
  The `credential_expired` error code is unchanged.
