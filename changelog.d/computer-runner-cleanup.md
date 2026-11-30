### Fixed
- **A Computer no longer fills up with runners nobody uses.** After a restart or deploy, a conversation's runner
  that no server holds any more is ended instead of only paused, so it gives its memory back; before, such runners
  stayed for up to a week and a 4 GiB Computer could stop answering. Deleting an agent now ends its runner and frees
  its screen on any Computer, including the owner's default one, not only on a Computer of the agent's own.
