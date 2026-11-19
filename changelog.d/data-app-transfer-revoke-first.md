### Fixed
- **A data-app ownership transfer no longer leaves the previous owner's app credentials live.**
  The app's service token, container git tokens, running-job credentials and the
  tokens of its drafts are now revoked before the new owner is saved. If a
  revocation fails, the transfer answers `503 credential_revocation_failed` and the
  owner stays the same (the app may already be stopped), so repeating the transfer
  finishes the cleanup instead of answering `409 already_owner`.
