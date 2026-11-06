### Fixed
- **Signing in with Okta, or with any generic OIDC provider, works again.** Since the
  authlib 1.9 upgrade the external SSO client runs on `httpx2`, while its SSRF-guarded
  transport was still built for `httpx`, so every discovery request failed and the sign-in
  page answered "External SSO sign-in failed". The transport now matches the client
  (`SSRFGuardHttpx2AsyncTransport`) and the userinfo fallback catches `httpx2` errors.
  Entra sign-in was not affected.
