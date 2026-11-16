### Fixed
- **A hosted data app starts even when parked chats fill the host's memory budget.** When the
  sandbox runner refused to start an app because the host could not reserve more memory, the
  app went to an error state while parked conversations kept their sandboxes. The start now
  frees the sandbox of the oldest parked conversation and retries, the same way a new chat
  does. The conversation keeps its history; its next message starts a fresh sandbox.
