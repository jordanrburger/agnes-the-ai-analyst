### Fixed
- **An instance with its own workspace `CLAUDE.md` no longer shows "Sources —
  none declared" under every answer with a table in it.** The chat renders the
  ```` ```sources ```` block as platform chrome, but the instruction to write
  one lived only in the text Agnes itself authors: the shipped template and the
  rails a persona gets. A git initial-workspace template, which ships verbatim,
  and an admin's editor-mode Workspace Prompt both replace that text, so the
  model never learned the block. It named its source in prose ("Source: …")
  directly above a row claiming there was none. The workspace `CLAUDE.md` now
  gets the same provenance section a persona does whenever it does not
  already ask for a `sources` block, on the native sandbox and the embedded
  engine alike. A template that already carries the block ships unchanged.
