### Fixed
- **Scheduled agents no longer fill their owner's Computer.** Every scheduled
  run left its runner paused in the Computer for up to seven days, so an agent
  that runs every hour filled a 4 GiB Computer in about fourteen hours. The
  Computer then thrashed, slowed the disk for everyone on the server, and other
  people's conversations missed the two-minute start and ended "Not answered".
  A Computer now keeps at most three paused runners and ends the oldest ones
  above that; their conversations start a fresh runner on the next message.
