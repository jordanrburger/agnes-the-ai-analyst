### Fixed
- **Reading an unchanged conversation again no longer leaves memory proposals on evidence nothing backs.**
  When session analysis captured a conversation again at the same point and signals prompt, for example after
  a facet prompt change, it replaced the lessons without settling the proposal evidence they backed, and lessons
  already used came back unused. With `corporate_memory_v2.recapture_supersedes` on, that evidence is re-pointed
  to the new wording or withdrawn, and used lessons stay used. Off by default.
