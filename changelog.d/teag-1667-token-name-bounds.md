### Fixed
- **A token name you choose is now at most 200 characters of plain text.**
  Creating a personal access token (`POST /auth/tokens`, the token page,
  `agnes auth token create`) or minting a service account token with a longer
  name, or with a line break, control character or invisible formatting
  character such as a bidi override, answers `422` and mints nothing, so such
  a name can no longer bloat the token lists or display as something else on
  the admin Tokens page. Tokens named before this change keep their names.
