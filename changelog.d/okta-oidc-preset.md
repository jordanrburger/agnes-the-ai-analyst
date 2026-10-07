### Added
- **Okta is a sign-in method.** The external SSO sign-in (`sso` provider) now
  has a preset — `entra`, `okta` or `generic` — chosen on `/admin/server-config`
  or with `agnes admin sso set --preset okta --issuer https://<org>.okta.com`.
  The `okta` and `generic` presets locate the identity provider by its issuer
  URL (discovery at `<issuer>/.well-known/openid-configuration`, pinned: the
  ID token's `iss` and `aud` must match the configured issuer and client ID),
  identify a user by the token's `sub` (the Okta user ID), take the email from
  the `email` claim (accepted only with `email_verified: true`) and the
  display name from `name`. The issuer must be a public host — a private,
  loopback or link-local destination is refused when the config is saved and
  by *Test config* — and the provider's discovery document must keep its
  authorization, token and keys endpoints on the issuer host over https;
  every request to the issuer goes through the guarded HTTP client. Bindings land in `user_external_identities` as
  `okta_oidc` / `generic_oidc` with the issuer in the tenant slot; first
  sign-in attaches by email, later sign-ins match by `(provider, issuer, sub)`,
  and a conflicting identity is refused — the same rules as Entra. Existing
  Entra configs read as the `entra` preset and behave as before. The admin
  panel and `agnes admin sso status` print what the identity provider's admin
  must register (redirect URI, app type, scopes, claims). New error codes:
  `sso_wrong_issuer`, `sso_wrong_audience`, `sso_email_unverified`. Setup and
  trust model: `docs/auth-sso-okta.md`.
