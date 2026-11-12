### Fixed
- **Teams no longer says Agnes restarted after an answer was already delivered.**
  When the sandbox behind an idle Teams chat was replaced, the bot posted "restarted while
  answering" for the turn that had already finished. It now posts that notice only for a turn
  that is still running, as the Slack bot does.
