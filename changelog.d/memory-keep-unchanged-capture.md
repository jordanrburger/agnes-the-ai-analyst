### Fixed
- **Reading an unchanged conversation again no longer leaves memory proposals on evidence nothing backs.**
  When session analysis read a conversation again at the same point and signals prompt, for example after a
  facet prompt change, it replaced the lessons with a reworded set without settling the proposal evidence they
  backed, and lessons already used came back unused. With `corporate_memory_v2.keep_unchanged_capture` on, the
  lessons already captured from a chat conversation are kept as they are; personal notes are still proposed,
  and capture on request still replaces them. Off by default.
