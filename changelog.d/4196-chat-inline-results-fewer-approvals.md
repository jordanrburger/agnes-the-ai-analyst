### Changed
- **Web chat no longer asks before the agent creates a private artifact or
  publishes a new version of your own artifact that nobody else can open
  yet.** The result appears
  in the conversation as a live preview with Open, plus Undo (moves a new
  artifact to the trash, with Restore) for the one just made. When an
  artifact the conversation made or edited is moved to the trash or restored
  (from the chat or anywhere else), the agent's next turn is told, so it
  stops editing or linking a trashed artifact. The agent still
  asks before anything others can reach: a public link, sharing, settings,
  passwords, trash and purge, and a version of someone else's artifact.
  Artifact conversations, agent-API runs and narrowed identities keep every
  card.
- **The approval card asks a question about the real thing.** Its title is
  the request itself ("Share Q3 board deck with 2 people as Editor?"), the
  one consequence that matters sits on its own line, and what will be
  published is shown as it will look (a page thumbnail, the comment text,
  the people and role), with the remaining facts and the raw arguments
  under Details. The buttons name the outcome ("Publish" / "Don't
  publish", "Delete forever" / "Keep it"). After an answer the card folds
  to one line ("You allowed: …"). A card taller than the screen opens at
  its question with the buttons pinned above the composer.
- **Web chat no longer offers "Allow for session".** Each approval is
  answered once; private artifact work no longer asks at all.

### Fixed
- **An approval or question card always lands in view.** It used to arrive
  below the fold when the reader had scrolled up mid-turn, leaving only
  "Jump to latest" to find its buttons; it now scrolls into view and stays
  there while it grows.
