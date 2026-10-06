### Fixed
- **Chat session ids are checked before they become filesystem paths.** A
  session can only be created with an id that is one safe path segment:
  letters, digits, `_` and `-`, at most 128 characters. Both id shapes Agnes
  generates still qualify. The admin live-log view, the session files
  browser, the embedded engine's preview-skill lookup, the session workspace
  setup and the chat transcript export now refuse any other id before
  touching the disk. The admin view also reads the log from the same
  per-user directory the session is written to.
