### Fixed
- **A chat no longer fails with a raw git error when its agent runs `agnes refresh-marketplace`.**
  In a chat sandbox the command, and `agnes update`, `agnes onboard` and `agnes global enable`, now
  stop at once and say that plugins come with the conversation and a plugin added during a chat
  arrives in a new conversation; `agnes auth import-token` refuses, since the chat signs the CLI in.
  Adding or removing a plugin from a chat (`agnes marketplace add`/`remove`, the
  `marketplace_add`/`marketplace_remove` tools) says to start a new conversation instead of pointing
  at `/update-agnes-plugins`.
