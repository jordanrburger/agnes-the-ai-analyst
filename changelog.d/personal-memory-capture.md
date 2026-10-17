### Added
- **Agnes can propose personal notes from your conversations.** With the new `personal_memory_capture`
  switch on (it needs corporate memory, session analysis and chat user memory), session analysis
  proposes a note when a person said something about themselves, their work or the people they work
  with, in a chat or Slack direct message they typed in the last 14 days. Every note waits
  on their notes page until they save or dismiss it, and is not proposed again once dismissed or removed.
  A note held back by a full notebook or the rate limit is proposed at the next improvement run. It is
  taken only from what they typed, never from tool results, quoted or pasted blocks, and is never
  shown to anyone else. Shared conversations and conversations started without memory are never used.

### Changed
- **Session analysis asks for personal facts only where personal capture is on.** With the
  `personal_memory_capture` switch on, the chat corpus's facet prompt gains the `user_stated_self` kind at
  a new prompt version, so those chat conversations are re-extracted once. Uploaded sessions, and every
  instance with the switch off (the default), keep the current prompt and re-extract nothing.

### Fixed
- **A lesson a guest teaches in a shared conversation is credited to the guest.** In a co-session, or a
  fork of one, session analysis credited every lesson to the conversation's owner. That made one person
  count twice towards a fact's support and left the guest uncounted. Each lesson now counts for the person
  who typed it.
