### Fixed
- **`agnes chat conversations <agent>` lists your conversations with that
  agent again.** Two commands had registered the same name, so only the
  overview of your main conversations was reachable and the per-agent listing
  could not be opened. One command now does both: without an agent it shows the
  overview; with an agent, your main conversation with it where agent
  conversations are on, otherwise every web chat with it, newest first, each
  with the id `agnes chat conversation-runs --session` takes.
