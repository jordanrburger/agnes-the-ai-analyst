### Fixed
- **A data-app ownership transfer no longer leaves the previous owner's app credentials live.**
  The app's service token, container git tokens and draft tokens are now revoked
  before the new owner is committed. A failed revocation answers `503
  credential_revocation_failed` and leaves the owner unchanged, so repeating the
  transfer finishes the cleanup instead of answering `409 already_owner`.
