### Fixed
- **Reopening a chat that had been idle no longer fails now and then with "chat sandbox could not start".**
  The idle reaper could pause the chat's sandbox while the server was reconnecting to it, so the next write to
  it was refused. A chat that is reconnecting to its sandbox is no longer paused, and a reopen counts as activity.
