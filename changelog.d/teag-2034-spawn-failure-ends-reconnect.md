### Fixed
- **A chat that cannot start says so instead of reconnecting forever.** When the chat sandbox
  could not start (for example because the host was out of memory), the page reconnected every
  few seconds for as long as it stayed open and only showed "thinking". It now stops after a few
  attempts and says the conversation could not start and to try again in a moment.
