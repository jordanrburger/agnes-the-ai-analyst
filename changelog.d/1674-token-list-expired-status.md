### Fixed
- **`agnes auth token list` shows `expired` for a token past its expiry.** The
  STATUS column read `active` until the token was revoked, so the CLI could not
  tell which tokens still work; it now matches the web settings page.
