### Fixed
- **Sign-in through Okta no longer refuses every user as "unverified".** Okta's
  org authorization server leaves `email_verified` out of the ID token and
  returns it only from the userinfo endpoint, so every `okta` (and `generic`)
  SSO sign-in ended in `sso_email_unverified`. When the ID token does not carry
  the claim, the sign-in now reads it from the issuer's userinfo endpoint,
  accepting the answer only when its `sub` and `email` match the ID token and
  the endpoint is on the issuer's host. An explicit `email_verified: false` in
  the ID token is still final, and an unreachable or misplaced userinfo
  endpoint ends in `sso_oauth_failed` instead of a misleading "unverified
  email". The admin test sign-in page no longer claims the claim was "false"
  when it was only absent. See `docs/auth-sso-okta.md`; the extra userinfo
  request is listed in `docs/on-prem-deployment.md` → *Appendix A*.

### Changed
- **An SSO discovery document may no longer set HTTP client options.** A
  document for the `okta` or `generic` preset whose top level carries keys
  such as `proxy`, `verify`, `timeout`, `headers` or `token_placement` is
  refused when the config is saved, tested or used, because the OAuth library
  merged them into the client that sends the client secret and the access
  token. Okta, Google and Microsoft discovery documents carry none of them.
