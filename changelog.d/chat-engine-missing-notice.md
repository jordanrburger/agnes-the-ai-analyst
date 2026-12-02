### Fixed
- **One clear notice when no chat engine is set up.** Sending a message on an
  instance without a chat engine showed two warnings, including a misleading
  "started before chat was upgraded" one, plus an Ask again button that could
  never work. Now it shows one notice ("Chat isn't set up on this instance
  yet"), no retry, and admins get a Set up chat action that opens the AI
  settings.
