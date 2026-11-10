### Fixed
- **A service account with an expired or revoked token is no longer told to run `agnes auth login`.**
  The CLI expiry nudge and the 401 messages now say to ask an admin to mint a new token
  (`agnes admin service-account token <slug> --name <label>`); messages for people are unchanged.
