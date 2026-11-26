### Changed
- **Chat memory is on by default.** Web chat remembers each person between conversations on
  every instance that runs the Postgres app-state backend with agent profiles on, unless the
  instance set `features.chat_user_memory` itself. An instance that never set it gets chat
  memory with this release; an admin turns it off in Server configuration, Chat, and saved
  notes are then kept and not used. Each person still chooses in Settings, Memory to be asked
  before a note is saved or to turn memory off for themselves, and starts one conversation
  without memory from the chat box.
