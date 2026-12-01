### Fixed
- **Fixed an intermittent "chat sandbox could not start" when reopening an idle chat.** The idle reaper could
  pause the chat's sandbox while the server was reconnecting to it in memory, so the next write to it was refused.
