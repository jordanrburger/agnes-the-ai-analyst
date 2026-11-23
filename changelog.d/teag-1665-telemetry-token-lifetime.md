### Fixed
- **Asking for a lifetime on a telemetry token is refused instead of ignored.**
  `POST /auth/tokens/telemetry` sent with `ttl_seconds` or `expires_in_days`
  used to drop the field and mint a token that never expires; it now answers
  `422` naming the field and mints nothing. The route takes `device` only, and
  any other unknown field is refused the same way. `agnes telemetry enable` is
  unchanged.
