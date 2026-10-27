### Fixed
- **A long conversation's turn no longer kills its sandbox seat.** The chat
  runner read the manager's stdin frames with asyncio's default 64 KiB line
  limit, so a turn prompt carrying a long thread history failed before its
  first tool call and the turn stayed running until its lease expired. The
  runner now accepts frames up to 32 MiB.
