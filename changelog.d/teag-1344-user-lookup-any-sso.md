### Changed
- **Find users by linked identity works with every SSO provider.**
  `POST /api/users/lookup` with `by: identity` takes
  `<provider type>:<the SSO provider's tenant or issuer>` for Entra ID, Okta
  and any OpenID Connect provider, for example
  `okta_oidc:https://example.okta.com`. Okta and OpenID Connect subjects are
  compared exactly, because they are case-sensitive.
