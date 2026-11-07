### Fixed
- **Slack threads no longer get `:warning: server_restarting` and `:warning: subprocess_crashed` after an answer
  has finished.** When Agnes restarts, a Slack conversation with no answer in progress stays quiet, as web chat
  does. An answer cut off by the restart gets one message: "Agnes restarted while answering, so this reply stopped
  here. Send your message again."
