### Fixed
- **A private session the server could not fully clear is no longer re-sent on
  every push.** When marking a session private answers with a store in
  `failed`, `agnes push` and `agnes update` now wait 1, 5 and 15 minutes, then
  an hour between attempts, and the update report names the time of the next
  attempt. `agnes mark-private` still sends at once.
