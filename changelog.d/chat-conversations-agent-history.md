### Fixed
- **`agnes chat conversations <agent>` lists your earlier conversations with
  that agent again.** Two commands had registered the same name, so only the
  overview of your main conversations was reachable and the per-agent history
  could not be opened. One command now does both: without an agent it shows the
  overview, with an agent every earlier conversation with it, newest first,
  with the id `agnes chat conversation-runs --session` takes.
