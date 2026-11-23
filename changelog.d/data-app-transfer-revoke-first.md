### Fixed
- **A data-app ownership transfer no longer leaves the previous owner's app credentials live.**
  The app's service token, container git tokens and the tokens of its drafts are now
  revoked before the new owner is saved, while no deploy of the app or its drafts can
  run. If a revocation fails, the transfer answers `503 credential_revocation_failed`
  and the owner stays the same (the app may already be stopped), so repeating the
  transfer finishes the cleanup instead of answering `409 already_owner`. A deploy
  that was authorized before the transfer now answers `409 app_ownership_changed`
  instead of starting the app with the previous owner's credentials.
