### Fixed
- **A restart no longer leaves chat conversations counting against the per-person limit.** A turn
  that was running when the app restarted, or whose sandbox was replaced, kept its
  `chat.concurrency_per_user` slot until its conversation was opened again, and Stop could not free
  it; people were refused new conversations ("you already have as many conversations running as you
  can at once") with nothing running. Such a turn now stops counting once no gateway holds its
  conversation.
