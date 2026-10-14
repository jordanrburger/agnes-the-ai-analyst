### Fixed
- **Sign-in through Okta no longer refuses every user as "unverified".** Okta's
  org authorization server leaves `email_verified` out of the ID token and
  returns it only from the userinfo endpoint, so every `okta` (and `generic`)
  SSO sign-in ended in `sso_email_unverified`. When the ID token does not carry
  the claim, the sign-in now reads it from the issuer's userinfo endpoint,
  accepting the answer only when its `sub` and `email` match the ID token and
  the endpoint is on the issuer's host. An explicit `email_verified: false` in
  the ID token is still final. The admin test sign-in page says "false or
  missing" instead of "false". See `docs/auth-sso-okta.md`.
