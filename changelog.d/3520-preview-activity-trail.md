### Changed
- **The agent builder's Preview keeps a trail of the tools a turn used.**
  The busy row lists every tool the answer has run so far after the phase
  label, for example "Thinking… · ran agnes_catalog, agnes_schema", and keeps
  it under the streamed text until the answer lands. A short tool call no
  longer disappears from view the moment it finishes, so a long turn no
  longer reads as one long "Thinking…". The trail starts empty on each new
  message.
