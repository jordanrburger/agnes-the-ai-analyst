### Fixed
- **A team channel's posted answer no longer starts with the agent's
  "let me check" note.** A one-line note the agent writes right before a tool
  call (up to 120 characters) is left out of the answer posted to the
  channel; an answer that would be empty without it is posted unchanged.
