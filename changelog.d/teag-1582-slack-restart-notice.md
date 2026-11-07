### Fixed
- **Slack threads no longer get `:warning: server_restarting` and `:warning: subprocess_crashed` after an answer
  has finished.** When Agnes restarts, a Slack conversation with no answer in progress stays quiet, as web chat
  does. An answer cut off by the restart gets one plain message instead of the raw error names: that Agnes is
  trying again when it can pick the message up by itself, or that the reply stopped and the message should be sent
  again when it cannot.
