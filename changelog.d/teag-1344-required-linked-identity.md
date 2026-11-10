### Added
- **A table's access rule can require a linked identity.** An admin sets
  `entra_oidc:<tenant GUID>` with the rule (`agnes admin update-table
  --require-identity`, `access_policy_required_identity` over REST); a reader
  whose Agnes account never signed in with SSO for that tenant gets 403
  `policy_requires_linked_identity` with the fix to sign in with SSO, on every
  read surface, instead of rows meant for someone else. Behind the
  `synced_row_rules` switch, which gates only setting it; a stored one is
  always enforced.
