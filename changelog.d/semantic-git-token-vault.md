### Added
- **Give a private git semantic source its credential from the admin page.** With the new setting "Store
  semantic source git tokens in the vault" (rollout switch `semantic_source_vault_token`, off by default,
  #5762), an admin pastes the access token in the Add semantic source form, with **Set token** on a source's
  row, or with `agnes admin semantic source set-secret <id> --token-stdin`, instead of naming a server
  environment variable. The token is encrypted, never shown again and used for that source's clone ahead of
  `token_env`; the host allow-list applies to it, and changing the repository host or deleting the source
  removes it. Off: only `token_env` works, as before.
