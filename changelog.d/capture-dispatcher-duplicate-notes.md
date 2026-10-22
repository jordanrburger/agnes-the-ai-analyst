### Fixed
- **A note the person already saved in a conversation is no longer captured
  again in other words.** When someone asked Agnes to remember something in a
  chat, the later analysis of that chat could save a reworded copy as a second
  personal note, so both showed in search and both were loaded into every new
  conversation. Before saving a captured note, Agnes now checks the notes the
  same conversation already wrote, with one model comparison of meaning, and
  skips the statement when they already say it.
