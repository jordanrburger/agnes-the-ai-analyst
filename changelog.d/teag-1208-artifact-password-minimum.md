### Fixed
- **A password on a public artifact link now needs at least 8 characters.** A shorter one, or one
  padded with whitespace to reach the length, is refused with `400 invalid_content` when an artifact
  is created, when its link is made public and when the password is set, in the web UI, the CLI and
  MCP alike. Passwords already stored keep unlocking their links. A refused create no longer leaves
  an empty artifact behind.
